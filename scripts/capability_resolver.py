#!/usr/bin/env python3
"""Resolve effective Skill and MCP ownership for one Agent target.

The resolver treats an installed-and-enabled product plugin as the owner of
capabilities it actually exposes. Cached marketplace payloads alone are not
evidence that a plugin is active.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit, urlunsplit

try:
    from scripts.host_policy import HostPolicyError, load_host_policy
    from scripts.hub_manifest import (
        ManifestError,
        read_target_exclusions,
        unlisted_exclusions,
    )
    from scripts.plugin_adapters import (
        PluginSource,
        discover_plugins,
        normalize_plugin_id,
    )
except ModuleNotFoundError:  # Direct execution from the scripts directory.
    from host_policy import HostPolicyError, load_host_policy
    from hub_manifest import (
        ManifestError,
        read_target_exclusions,
        unlisted_exclusions,
    )
    from plugin_adapters import PluginSource, discover_plugins, normalize_plugin_id


@dataclass(frozen=True)
class McpIdentity:
    transport: str
    endpoint: str
    args: tuple[str, ...]
    # True when the URL could not be parsed; endpoint is then a digest.
    unparsed: bool = False


@dataclass(frozen=True)
class CapabilityDecision:
    capability: str
    target: str
    selection: str
    desired_owner: str
    effective_owner: str | None
    state: str
    reason: str
    hub_skills: frozenset[str]
    hub_mcp: frozenset[str]
    suppressed_skills: frozenset[str]
    suppressed_mcp: frozenset[str]
    fallback_owner: str | None
    selection_source: str
    active_providers: tuple[str, ...]
    active_competitors: tuple[str, ...]
    evidence: tuple[str, ...]
    execution_location: str
    data_destination: str


@dataclass(frozen=True)
class TargetResolution:
    suppressed_skills: frozenset[str]
    suppressed_mcp: frozenset[str]
    skill_owners: Mapping[str, str]
    mcp_owners: Mapping[str, str]
    mcp_collisions: frozenset[str]
    active_plugins: tuple[PluginSource, ...]
    capabilities: Mapping[str, CapabilityDecision] = field(default_factory=dict)
    findings: tuple[str, ...] = ()
    uncertain: tuple[str, ...] = ()


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


class _DuplicateJsonKeyError(ValueError):
    pass


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, child in pairs:
        if key in value:
            raise _DuplicateJsonKeyError
        value[key] = child
    return value


def _load_policy_json(path: Path) -> tuple[dict[str, Any], str | None]:
    if not path.exists():
        return {}, None
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_json_object,
        )
    except _DuplicateJsonKeyError:
        return {}, "capability ownership policy has duplicate JSON keys"
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}, "capability ownership policy is unreadable JSON"
    if not isinstance(value, dict):
        return {}, "capability ownership policy root is not an object"
    return value, None


def _enabled(config: Mapping[str, Any]) -> bool:
    return config.get("enabled", True) is not False and config.get("disabled") is not True


_PLACEHOLDER_RE = re.compile(r"(\$\{[^}]*\})")
_PLAIN_IPV6_RE = re.compile(r"[0-9A-Fa-f:.]+")


def _normalized_host(netloc: str) -> str:
    """Host text for identity, lowercased only where case carries no meaning.

    Host names and plain IPv6 addresses are case-insensitive. ${VAR}
    placeholders, IPv6 zone identifiers and other bracketed literals keep
    their spelling, so distinct hosts never collapse into one.
    """
    host = netloc.rpartition("@")[2]
    if host.startswith("["):
        literal, bracket, rest = host[1:].partition("]")
        # Only ":port" may follow the bracket; older Pythons accept other text.
        if not bracket or not literal or (rest and not rest.startswith(":")):
            return ""
        address, zone_marker, zone = literal.partition("%")
        if _PLAIN_IPV6_RE.fullmatch(address):
            literal = address.lower() + zone_marker + zone
        return f"[{literal}]"
    if "[" in host or "]" in host:
        # Brackets are only valid around a whole IPv6 literal. Newer Pythons
        # reject "foo[::1]"; older ones accept it, so reject it here too.
        return ""
    name = host.rpartition(":")[0] if ":" in host else host
    if not name:
        return ""
    # Host names are case-insensitive, but ${VAR} names are not.
    pieces = _PLACEHOLDER_RE.split(name)
    return "".join(
        piece if index % 2 else piece.lower()
        for index, piece in enumerate(pieces)
    )


def normalize_mcp_identity(config: Mapping[str, Any]) -> McpIdentity:
    """Return a transport identity for an MCP configuration.

    User info, query strings and fragments are dropped. The URL path is kept
    because it tells services apart, so do not print or log the identity.
    """
    url = config.get("url")
    if isinstance(url, str) and url.strip():
        transport = str(config.get("type") or "http").casefold()
        try:
            parts = urlsplit(url.strip())
            scheme = parts.scheme.lower()
            host = _normalized_host(parts.netloc)
            port = f":{parts.port}" if parts.port is not None else ""
        except ValueError:
            host = ""
        if host:
            unparsed = False
            path = parts.path.rstrip("/") or ""
            endpoint = urlunsplit((scheme, host + port, path, "", ""))
        else:
            # No usable network host: unresolved placeholders such as ${PORT},
            # malformed hosts, or text with no "//" authority. Store only a
            # digest so the identity stays secret-free, and flag it so it can
            # never equal a parsed endpoint.
            unparsed = True
            endpoint = hashlib.sha256(
                url.strip().encode("utf-8", errors="surrogatepass")
            ).hexdigest()
        if transport in {"remote", "sse"}:
            transport = "http" if transport == "remote" else transport
        return McpIdentity(transport, endpoint, (), unparsed)

    command = config.get("command", "")
    command_args: Sequence[Any]
    raw_args = config.get("args", [])
    if isinstance(command, list):
        endpoint = os.path.basename(str(command[0])) if command else ""
        # A non-list args value is malformed; mcp_identity_matches rejects it.
        extra = raw_args if isinstance(raw_args, list) else []
        command_args = [*command[1:], *extra]
    else:
        endpoint = os.path.basename(str(command))
        command_args = raw_args if isinstance(raw_args, list) else []

    args = tuple(
        "<absolute-path>" if os.path.isabs(str(value)) else str(value)
        for value in command_args
    )
    return McpIdentity("stdio", endpoint, args)


def mcp_identity_matches(
    actual: Mapping[str, Any],
    canonical: Mapping[str, Any],
) -> bool:
    """Compare transport shape while treating canonical placeholders as slots."""
    for config in (actual, canonical):
        if (
            isinstance(config.get("command"), list)
            and "args" in config
            and not isinstance(config.get("args"), list)
        ):
            return False
    actual_identity = normalize_mcp_identity(actual)
    canonical_identity = normalize_mcp_identity(canonical)
    if (
        actual_identity.transport != canonical_identity.transport
        or actual_identity.unparsed != canonical_identity.unparsed
        or actual_identity.endpoint != canonical_identity.endpoint
        or len(actual_identity.args) != len(canonical_identity.args)
    ):
        return False
    for actual_arg, canonical_arg in zip(
        actual_identity.args,
        canonical_identity.args,
    ):
        if re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", canonical_arg):
            continue
        if actual_arg != canonical_arg:
            return False
    return True


def active_plugin_sources(
    target: str,
    home: Path | None = None,
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    declared_ids: frozenset[str] | None = None,
) -> list[PluginSource]:
    """Compatibility wrapper around reviewed product plugin discovery."""
    discovery = discover_plugins(
        target,
        (home or Path.home()).expanduser(),
        declared_ids if declared_ids is not None else frozenset({"*"}),
        runner=runner,
    )
    return list(discovery.sources)


def _manifest_skills(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    in_skills = False
    skills: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not line.startswith((" ", "\t")) and stripped.endswith(":"):
            in_skills = stripped == "skills:"
            continue
        if in_skills:
            match = re.match(r"^\s*-\s+([^\s#]+)", line)
            if match:
                skills.append(match.group(1).casefold())
            elif stripped and not line.startswith((" ", "\t")):
                break
    return skills


def _plugin_identity(value: str, target_family: str) -> str:
    normalized = value.strip().casefold()
    if target_family == "codex":
        return normalized
    return normalize_plugin_id(normalized)


def _source_plugin_identity(source: PluginSource) -> str:
    return _plugin_identity(source.plugin_id, source.target.split(":", 1)[0])


def _plugin_policy_matches(policy_id: str, source: PluginSource) -> bool:
    target_family = source.target.split(":", 1)[0]
    return (
        _plugin_identity(policy_id, target_family)
        == _source_plugin_identity(source)
    )


def _capability_contract(policy: Mapping[str, Any]) -> Mapping[str, Any]:
    value = policy.get("capability_ownership", {})
    return value if isinstance(value, dict) else {}


def _string_list(value: Any) -> list[str] | None:
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        return None
    return [item.casefold() for item in value]


def _capability_target_policy(
    capability: Mapping[str, Any],
    target_name: str,
    target_family: str,
) -> Mapping[str, Any]:
    targets = capability.get("targets", {})
    if not isinstance(targets, dict):
        return {}
    value = targets.get(target_name, targets.get(target_family, {}))
    return value if isinstance(value, dict) else {}


def _declared_plugin_ids(
    policy: Mapping[str, Any],
    target_name: str,
    target_family: str,
) -> frozenset[str]:
    declared: set[str] = set()
    contract = _capability_contract(policy)
    capabilities = contract.get("capabilities", {})
    if isinstance(capabilities, dict):
        for capability in capabilities.values():
            if not isinstance(capability, dict):
                continue
            target_policy = _capability_target_policy(
                capability, target_name, target_family
            )
            values = _string_list(target_policy.get("official_plugins", []))
            if values is not None:
                declared.update(values)

    plugins_policy = policy.get("plugins", {})
    target_plugins = (
        plugins_policy.get(target_name, plugins_policy.get(target_family, {}))
        if isinstance(plugins_policy, dict)
        else {}
    )
    preferred = (
        target_plugins.get("prefer_marketplace", {})
        if isinstance(target_plugins, dict)
        else {}
    )
    if isinstance(preferred, dict):
        declared.update(str(plugin_id).casefold() for plugin_id in preferred)
    return frozenset(declared)


def _active_official_sources(
    official_plugins: Sequence[str],
    sources: Sequence[PluginSource],
) -> list[PluginSource]:
    by_id: dict[str, PluginSource] = {}
    for source in sources:
        if not any(
            _plugin_policy_matches(plugin_id, source)
            for plugin_id in official_plugins
        ):
            continue
        by_id.setdefault(_source_plugin_identity(source), source)
    return list(by_id.values())


def resolve_target_policy(
    target: str,
    home: Path | None = None,
    hub: Path | None = None,
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> TargetResolution:
    """Resolve capabilities suppressed by product plugins or target policy."""
    resolved_home = (home or Path.home()).expanduser()
    resolved_hub = (
        hub or resolved_home / ".config" / "agent-hub"
    ).expanduser()
    target_name = target.casefold()
    target_family = target_name.split(":", 1)[0]

    skills = _manifest_skills(resolved_hub / "manifest.yaml")
    shared_document = _load_json(resolved_hub / "mcp" / "shared-servers.json")
    shared_value = shared_document.get("mcpServers", {})
    shared = shared_value if isinstance(shared_value, dict) else {}
    policy, policy_issue = _load_policy_json(
        resolved_hub / "policies" / "tool-scopes.json"
    )
    discovery = discover_plugins(
        target_name,
        resolved_home,
        _declared_plugin_ids(policy, target_name, target_family),
        runner=runner,
    )
    sources = list(discovery.sources)

    suppressed_skills: set[str] = set()
    suppressed_mcp: set[str] = set()
    skill_owners: dict[str, str] = {}
    mcp_owners: dict[str, str] = {}
    mcp_collisions: set[str] = set()
    capability_decisions: dict[str, CapabilityDecision] = {}
    findings: list[str] = [policy_issue] if policy_issue else []
    contract_skills: set[str] = set()
    contract_mcp: set[str] = set()

    shared_identities = {
        name.casefold(): normalize_mcp_identity(config)
        for name, config in shared.items()
        if isinstance(name, str) and isinstance(config, dict) and _enabled(config)
    }
    shared_configs = {
        name.casefold(): config
        for name, config in shared.items()
        if isinstance(name, str) and isinstance(config, dict) and _enabled(config)
    }
    for source in sources:
        owner = f"plugin:{_source_plugin_identity(source)}"
        plugin_names = {
            name.casefold()
            for name in source.mcp_servers
            if isinstance(name, str)
        }
        for skill in source.skills:
            if skill in skills:
                suppressed_skills.add(skill)
                skill_owners[skill] = owner
        for name in shared_identities:
            canonical = shared_configs.get(name, {})
            transport_match = any(
                isinstance(config, dict)
                and isinstance(canonical, dict)
                and mcp_identity_matches(config, canonical)
                for config in source.mcp_servers.values()
            )
            if transport_match:
                suppressed_mcp.add(name)
                mcp_owners[name] = owner
            elif name in plugin_names:
                mcp_collisions.add(name)

    raw_contract = policy.get("capability_ownership", {})
    if not isinstance(raw_contract, dict):
        findings.append("capability_ownership is invalid")
        contract: Mapping[str, Any] = {}
    else:
        contract = raw_contract
    defaults = contract.get("defaults", {})
    if not isinstance(defaults, dict):
        findings.append("capability_ownership.defaults is invalid")
        defaults = {}
    default_selection = defaults.get("selection", "auto")
    if not isinstance(default_selection, str):
        default_selection = "auto"
        findings.append("capability_ownership.defaults.selection is invalid")
    capabilities = contract.get("capabilities", {})
    if not isinstance(capabilities, dict):
        findings.append("capability_ownership.capabilities is invalid")
        capabilities = {}
    # ~/.config/agent-sync/host-policy.json can disable a capability for a
    # target on this host only; it is never part of the Hub or a deployment.
    try:
        host_overrides = load_host_policy(
            resolved_home,
            known_capabilities={str(name).casefold() for name in capabilities},
        )
    except HostPolicyError as error:
        findings.append(str(error))
        host_overrides = {}
    if isinstance(capabilities, dict):
        for raw_name, raw_capability in sorted(capabilities.items()):
            capability_name = str(raw_name).casefold()
            if not isinstance(raw_capability, dict):
                findings.append(f"{capability_name}: capability policy is invalid")
                continue
            hub_bundle = raw_capability.get("hub", {})
            if not isinstance(hub_bundle, dict):
                findings.append(f"{capability_name}: hub bundle is invalid")
                continue
            declared_skills = _string_list(hub_bundle.get("skills", []))
            declared_mcp = _string_list(hub_bundle.get("mcp", []))
            if declared_skills is None:
                findings.append(f"{capability_name}: hub skills list is invalid")
                declared_skills = []
            if declared_mcp is None:
                findings.append(f"{capability_name}: hub mcp list is invalid")
                declared_mcp = []
            valid_skills = {
                name for name in declared_skills if name in skills
            }
            valid_mcp = {
                name for name in declared_mcp if name in shared_identities
            }
            contract_skills.update(valid_skills)
            contract_mcp.update(valid_mcp)
            for name in sorted(set(declared_skills) - valid_skills):
                findings.append(f"{capability_name}: unknown Hub Skill {name}")
            for name in sorted(set(declared_mcp) - valid_mcp):
                findings.append(f"{capability_name}: unknown Hub MCP {name}")

            raw_targets = raw_capability.get("targets", {})
            if not isinstance(raw_targets, dict):
                findings.append(f"{capability_name}: targets policy is invalid")
                raw_targets = {}
            canonical_target_keys: set[str] = set()
            for raw_target_key, raw_target_policy in raw_targets.items():
                canonical_target_key = raw_target_key.strip().casefold()
                if not canonical_target_key or raw_target_key != canonical_target_key:
                    findings.append(f"{capability_name}: target key is invalid")
                if canonical_target_key in canonical_target_keys:
                    findings.append(f"{capability_name}: duplicate target key")
                canonical_target_keys.add(canonical_target_key)
                if not isinstance(raw_target_policy, dict):
                    findings.append(f"{capability_name}: target policy is invalid")
            selected_target_key = (
                target_name
                if target_name in raw_targets
                else target_family if target_family in raw_targets else None
            )
            raw_target_capability = (
                raw_targets.get(selected_target_key, {})
                if selected_target_key is not None
                else {}
            )
            if not isinstance(raw_target_capability, dict):
                findings.append(f"{capability_name}: target policy is invalid")
                target_capability: Mapping[str, Any] = {}
            else:
                target_capability = raw_target_capability
            selection = target_capability.get("selection", default_selection)
            selection_source = (
                "explicit-target"
                if "selection" in target_capability
                else "default"
            )
            if not isinstance(selection, str):
                selection = "auto"
                findings.append(f"{capability_name}: selection is invalid")
            selection = selection.casefold()
            host_override = host_overrides.get(
                (capability_name, target_name)
            ) or host_overrides.get((capability_name, target_family))
            if host_override is not None:
                selection = host_override.selection
                selection_source = "host-policy"
            official_plugins = _string_list(
                target_capability.get("official_plugins", [])
            )
            if official_plugins is None:
                official_plugins = []
                findings.append(
                    f"{capability_name}: official_plugins list is invalid"
                )
            target_providers = _string_list(
                target_capability.get("target_providers", [])
            )
            if target_providers is None:
                target_providers = []
                findings.append(
                    f"{capability_name}: target_providers list is invalid"
                )
            active_officials = _active_official_sources(
                official_plugins,
                sources,
            )
            active_official = (
                active_officials[0] if len(active_officials) == 1 else None
            )

            for name in valid_skills:
                suppressed_skills.discard(name)
                skill_owners.pop(name, None)
            for name in valid_mcp:
                suppressed_mcp.discard(name)
                mcp_owners.pop(name, None)
                mcp_collisions.discard(name)

            desired_owner = selection
            effective_owner: str | None = None
            state = "owner-missing"
            reason = "selected owner is unavailable"
            fallback_owner: str | None = None
            capability_skills: set[str] = set()
            capability_mcp: set[str] = set()
            evidence_sources: list[PluginSource] = []

            if selection == "auto":
                fallback_owner = "hub"
                if not active_officials:
                    desired_owner = "hub"
                    effective_owner = "hub"
                    state = "hub-managed"
                    reason = "no active reviewed official plugin"
                elif len(active_officials) > 1:
                    desired_owner = "auto"
                    state = "ownership-conflict"
                    reason = "multiple reviewed official plugins are active"
                    capability_skills.update(valid_skills)
                    capability_mcp.update(valid_mcp)
                    evidence_sources.extend(active_officials)
                else:
                    assert active_official is not None
                    desired_owner = f"plugin:{_source_plugin_identity(active_official)}"
                    effective_owner = desired_owner
                    state = "plugin-owned"
                    reason = f"active reviewed plugin via {active_official.evidence}"
                    capability_skills.update(valid_skills)
                    capability_mcp.update(valid_mcp)
                    evidence_sources.append(active_official)
            elif selection == "hub":
                desired_owner = "hub"
                effective_owner = "hub"
                if not active_officials:
                    state = "hub-managed"
                    reason = "Hub explicitly selected"
                else:
                    state = "ownership-conflict"
                    reason = (
                        "Hub explicitly selected while an equivalent official "
                        "plugin is active"
                    )
                    evidence_sources.extend(active_officials)
            elif selection.startswith("plugin:"):
                requested = _plugin_identity(
                    selection.removeprefix("plugin:"), target_family
                )
                desired_owner = f"plugin:{requested}"
                requested_source = next(
                    (
                        source
                        for source in sources
                        if _source_plugin_identity(source) == requested
                        and any(
                            _plugin_policy_matches(plugin_id, source)
                            for plugin_id in official_plugins
                        )
                    ),
                    None,
                )
                capability_skills.update(valid_skills)
                capability_mcp.update(valid_mcp)
                competing_sources = [
                    source
                    for source in active_officials
                    if _source_plugin_identity(source) != requested
                ]
                if requested_source is not None and not competing_sources:
                    effective_owner = desired_owner
                    state = "plugin-owned"
                    reason = f"explicit plugin via {requested_source.evidence}"
                    evidence_sources.append(requested_source)
                elif requested_source is not None:
                    effective_owner = desired_owner
                    state = "ownership-conflict"
                    reason = (
                        "explicit plugin selected while another equivalent "
                        "official plugin is active"
                    )
                    evidence_sources.extend([requested_source, *competing_sources])
                elif discovery.uncertain:
                    # Discovery failed (e.g. a slow `codex plugin list`), so
                    # absence of the plugin is unproven; do not call it missing.
                    state = "plugin-state-uncertain"
                    reason = "plugin discovery was uncertain"
                    evidence_sources.extend(active_officials)
                else:
                    reason = "explicit plugin is not active"
                    evidence_sources.extend(active_officials)
            elif selection == "disabled":
                desired_owner = "disabled"
                capability_skills.update(valid_skills)
                capability_mcp.update(valid_mcp)
                if not active_officials and host_override is not None:
                    state = "disabled-on-host"
                    reason = f"disabled on this host: {host_override.reason}"
                elif not active_officials:
                    state = "disabled-by-policy"
                    reason = "capability explicitly disabled"
                else:
                    effective_owner = "plugin:multiple" if len(active_officials) > 1 else (
                        f"plugin:{_source_plugin_identity(active_officials[0])}"
                    )
                    state = "ownership-conflict"
                    reason = (
                        "capability explicitly disabled while an equivalent "
                        "official plugin is active"
                    )
                    evidence_sources.extend(active_officials)
            elif selection.startswith("target:"):
                desired_owner = selection
                provider_id = selection.removeprefix("target:").strip()
                capability_skills.update(valid_skills)
                capability_mcp.update(valid_mcp)
                if not provider_id:
                    findings.append(
                        f"{capability_name}: target provider id is empty"
                    )
                    reason = "target provider id is empty"
                elif provider_id not in target_providers:
                    findings.append(
                        f"{capability_name}: target provider {provider_id} is not declared"
                    )
                    reason = "explicit target provider is not declared"
                else:
                    effective_owner = desired_owner
                    if not active_officials:
                        state = "target-owned"
                        reason = "target provider explicitly selected"
                    else:
                        state = "ownership-conflict"
                        reason = (
                            "target provider explicitly selected while an "
                            "equivalent official plugin is active"
                        )
                        evidence_sources.extend(active_officials)
            else:
                findings.append(
                    f"{capability_name}: unsupported selection {selection}"
                )

            component_owner = effective_owner or (
                "disabled"
                if state in {"disabled-by-policy", "disabled-on-host"}
                else desired_owner
            )
            for name in capability_skills:
                suppressed_skills.add(name)
                skill_owners[name] = component_owner
            for name in capability_mcp:
                suppressed_mcp.add(name)
                mcp_owners[name] = component_owner
            data_boundary = raw_capability.get("data_boundary", {})
            owner_boundary = (
                data_boundary.get(effective_owner or desired_owner, {})
                if isinstance(data_boundary, dict)
                else {}
            )
            if not isinstance(owner_boundary, dict):
                owner_boundary = {}
            active_provider_ids = tuple(
                sorted(
                    f"plugin:{_source_plugin_identity(source)}"
                    for source in active_officials
                )
            )
            selected_plugin = (
                desired_owner if desired_owner.startswith("plugin:") else None
            )
            capability_decisions[capability_name] = CapabilityDecision(
                capability=capability_name,
                target=target_name,
                selection=selection,
                desired_owner=desired_owner,
                effective_owner=effective_owner,
                state=state,
                reason=reason,
                hub_skills=frozenset(valid_skills),
                hub_mcp=frozenset(valid_mcp),
                suppressed_skills=frozenset(capability_skills),
                suppressed_mcp=frozenset(capability_mcp),
                fallback_owner=fallback_owner,
                selection_source=selection_source,
                active_providers=active_provider_ids,
                active_competitors=tuple(
                    provider
                    for provider in active_provider_ids
                    if provider != selected_plugin
                ),
                evidence=tuple(
                    sorted({source.evidence for source in evidence_sources})
                ),
                execution_location=str(
                    owner_boundary.get("execution_location", "unknown")
                ),
                data_destination=str(
                    owner_boundary.get("data_destination", "unknown")
                ),
            )

    plugins_policy = policy.get("plugins", {})
    target_plugins = (
        plugins_policy.get(target_name, plugins_policy.get(target_family, {}))
        if isinstance(plugins_policy, dict)
        else {}
    )
    preferred = (
        target_plugins.get("prefer_marketplace", {})
        if isinstance(target_plugins, dict)
        else {}
    )
    if isinstance(preferred, dict):
        for policy_id, capabilities in preferred.items():
            if not any(
                _plugin_policy_matches(str(policy_id), source)
                for source in sources
            ):
                continue
            owner = f"plugin:{_plugin_identity(str(policy_id), target_family)}"
            if not isinstance(capabilities, dict):
                continue
            for skill in capabilities.get("skills", []):
                canonical = str(skill).casefold()
                if canonical in skills and canonical not in contract_skills:
                    suppressed_skills.add(canonical)
                    skill_owners[canonical] = owner
            for server in capabilities.get("mcp", []):
                canonical = str(server).casefold()
                if canonical in shared_identities and canonical not in contract_mcp:
                    suppressed_mcp.add(canonical)
                    mcp_owners[canonical] = owner

    distribution = policy.get("distribution", {})
    target_distribution = (
        distribution.get(target_name, distribution.get(target_family, {}))
        if isinstance(distribution, dict)
        else {}
    )
    if isinstance(target_distribution, dict):
        for skill in target_distribution.get("exclude_skills", []):
            canonical = str(skill).casefold()
            if canonical in skills:
                suppressed_skills.add(canonical)
                skill_owners[canonical] = "excluded"
        for server in target_distribution.get("exclude_mcp", []):
            canonical = str(server).casefold()
            if canonical in shared_identities:
                suppressed_mcp.add(canonical)
                mcp_owners[canonical] = "excluded"

    # manifest.yaml `targets.<target>.exclude` narrows one Skill target.
    try:
        manifest_exclusions = read_target_exclusions(resolved_hub / "manifest.yaml")
    except ManifestError as error:
        findings.append(f"manifest targets section is invalid: {error}")
        manifest_exclusions = {}
    for skill in manifest_exclusions.get(
        target_name, manifest_exclusions.get(target_family, ())
    ):
        if skill in skills:
            suppressed_skills.add(skill)
            skill_owners[skill] = "excluded"

    mcp_collisions.difference_update(suppressed_mcp)
    return TargetResolution(
        suppressed_skills=frozenset(suppressed_skills),
        suppressed_mcp=frozenset(suppressed_mcp),
        skill_owners=skill_owners,
        mcp_owners=mcp_owners,
        mcp_collisions=frozenset(mcp_collisions),
        active_plugins=tuple(sources),
        capabilities=capability_decisions,
        findings=tuple(findings),
        uncertain=discovery.uncertain,
    )


def host_policy_status(home: Path, hub: Path) -> tuple[int, str | None]:
    """(number of host overrides, error message) without any plugin discovery."""
    policy, _issue = _load_policy_json(hub.expanduser() / "policies" / "tool-scopes.json")
    capabilities = _capability_contract(policy).get("capabilities", {})
    known = (
        {str(name).casefold() for name in capabilities}
        if isinstance(capabilities, dict)
        else set()
    )
    try:
        return len(load_host_policy(home, known)), None
    except HostPolicyError as error:
        return 0, str(error)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument(
        "--hub",
        type=Path,
        default=Path.home() / ".config" / "agent-hub",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    suppressed_skills = subparsers.add_parser("suppressed-skills")
    suppressed_skills.add_argument("target")
    suppressed_mcp = subparsers.add_parser("suppressed-mcp")
    suppressed_mcp.add_argument("target")
    subparsers.add_parser("validate")
    args = parser.parse_args()

    if args.command == "validate":
        policy_path = args.hub.expanduser() / "policies" / "tool-scopes.json"
        policy, policy_issue = _load_policy_json(policy_path)
        if policy_issue:
            print(
                f"Invalid capability ownership policy: {policy_issue}",
                file=sys.stderr,
            )
            return 2
        targets: set[str] = {"cursor"}
        capabilities = _capability_contract(policy).get("capabilities", {})
        if isinstance(capabilities, dict):
            for capability in capabilities.values():
                if not isinstance(capability, dict):
                    continue
                target_policies = capability.get("targets", {})
                if isinstance(target_policies, dict):
                    targets.update(
                        str(target).casefold() for target in target_policies
                    )
        findings = sorted(
            {
                finding
                for target in targets
                for finding in resolve_target_policy(
                    target,
                    args.home,
                    args.hub,
                ).findings
            }
        )
        try:
            findings.extend(
                f"manifest targets exclude an unlisted Skill: {pair}"
                for pair in unlisted_exclusions(
                    args.hub.expanduser() / "manifest.yaml"
                )
            )
        except ManifestError:
            pass  # Already reported by resolve_target_policy above.
        if findings:
            for finding in findings:
                print(
                    f"Invalid capability ownership policy: {finding}",
                    file=sys.stderr,
                )
            return 2
        return 0

    resolution = resolve_target_policy(
        args.target,
        args.home,
        args.hub,
    )
    if resolution.findings:
        for finding in resolution.findings:
            print(
                f"Invalid capability ownership policy: {finding}",
                file=sys.stderr,
            )
        return 2
    values = (
        resolution.suppressed_skills
        if args.command == "suppressed-skills"
        else resolution.suppressed_mcp
    )
    for value in sorted(values):
        print(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
