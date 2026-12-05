#!/usr/bin/env python3
"""Merge canonical MCP servers into tool-specific configs.

Supports:
  - Cursor / Antigravity: { "mcpServers": { name: {...} } }
  - VS Code:              { "servers": { name: {...} } }
  - OpenCode:             { "mcp": { name: { type, command[], ... } } } inside opencode.json

Preserves tool-specific servers and existing secrets. Placeholder values
like ${VAR} are filled from donor configs (Cursor / Antigravity) when available.
"""

from __future__ import annotations

import json
import os
import re
import sys
import argparse
from pathlib import Path
from typing import Any

try:
    from atomic_file import atomic_write_text
except ImportError:  # loaded by path (mcp-deps smoke) without scripts/ on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from atomic_file import atomic_write_text


def donor_paths() -> list[Path]:
    home = Path.home()
    paths = [
        home / ".cursor" / "mcp.json",
        home / ".gemini" / "settings.json",
        home / ".gemini" / "config" / "mcp_config.json",
        home / ".claude.json",
        home / ".config" / "opencode" / "opencode.json",
        home / "Library" / "Application Support" / "Code" / "User" / "mcp.json",
    ]
    profiles = home / "Library" / "Application Support" / "Code" / "User" / "profiles"
    if profiles.exists():
        paths.extend(sorted(profiles.glob("*/mcp.json")))
    return paths

PLACEHOLDER_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def extract_servers(doc: dict[str, Any]) -> dict[str, Any]:
    for key in ("mcpServers", "servers", "mcp"):
        if isinstance(doc.get(key), dict):
            return doc[key]
    return {}


def is_placeholder(value: Any) -> bool:
    return isinstance(value, str) and bool(PLACEHOLDER_RE.match(value))


def collect_donors() -> dict[str, dict[str, Any]]:
    """Lowercase name -> best donor server config."""
    out: dict[str, dict[str, Any]] = {}
    for donor in donor_paths():
        try:
            document = load_json(donor)
        except (OSError, UnicodeError, json.JSONDecodeError):
            # An unreadable donor (e.g. a commented VS Code mcp.json) only
            # loses its donations; it must not fail every other target.
            print(f"  ! skipped unreadable donor {donor}", file=sys.stderr)
            continue
        if not isinstance(document, dict):
            continue
        for name, cfg in extract_servers(document).items():
            key = name.lower()
            # Prefer configs that already have concrete secrets/paths
            if key not in out:
                out[key] = cfg
            else:
                # merge env from later donors if missing
                prev = out[key]
                prev_env = prev.get("env") or prev.get("environment") or {}
                cur_env = cfg.get("env") or cfg.get("environment") or {}
                for ek, ev in cur_env.items():
                    if ek not in prev_env and not is_placeholder(ev):
                        prev_env = {**prev_env, ek: ev}
                if prev_env:
                    prev = {**prev, "env": prev_env}
                    out[key] = prev
    return out


def secret_donors_allowed(
    hub: Path | None,
    target_key: str | None,
) -> bool:
    """Keep legacy behavior unless an explicit target policy denies donors."""
    if hub is None or target_key is None:
        return True
    policy = load_json(hub / "policies" / "tool-scopes.json")
    secrets = policy.get("secrets", {})
    targets = secrets.get("targets", {}) if isinstance(secrets, dict) else {}
    target = (
        targets.get(target_key, targets.get(target_key.split(":", 1)[0], {}))
        if isinstance(targets, dict)
        else {}
    )
    if not isinstance(target, dict) or "allow_secret_donors" not in target:
        return True
    return target.get("allow_secret_donors") is True


def donor_lookup_map(donor_cfg: dict[str, Any]) -> dict[str, str]:
    """Build ${VAR} -> concrete value map from a donor server config."""
    mapping: dict[str, str] = {}
    env = donor_cfg.get("env") or donor_cfg.get("environment") or {}
    for k, v in env.items():
        if isinstance(v, str) and not is_placeholder(v):
            mapping[k] = v
            # common aliases
            if k == "MINERU_API_TOKEN":
                mapping.setdefault("MINERU_API_TOKEN", v)
            if k == "OUTPUT_DIR":
                mapping.setdefault("MINERU_OUTPUT_DIR", v)
            if k == "OPENAPI_MCP_HEADERS":
                mapping.setdefault("ANYTYPE_MCP_HEADERS", v)

    # Obsidian vault is usually the last arg
    args = donor_cfg.get("args") or []
    if isinstance(args, list):
        for a in args:
            if isinstance(a, str) and ("Obsidian" in a or "KnowledgeBase" in a or a.startswith("/")):
                if "obsidian" in a.lower() or "KnowledgeBase" in a or "CloudStorage" in a:
                    mapping.setdefault("OBSIDIAN_VAULT", a)
        # if command is npx mcp-obsidian, last path-like arg
        for a in reversed(args):
            if isinstance(a, str) and a.startswith("/") and not a.startswith("/usr") and "npx" not in a:
                mapping.setdefault("OBSIDIAN_VAULT", a)
                break

    # OpenCode uses command as array
    cmd = donor_cfg.get("command")
    if isinstance(cmd, list) and len(cmd) >= 2:
        for a in reversed(cmd[1:]):
            if isinstance(a, str) and (
                "Obsidian" in a or "KnowledgeBase" in a or "CloudStorage" in a
            ):
                mapping.setdefault("OBSIDIAN_VAULT", a)

    return mapping


def resolve_value(
    value: Any,
    mapping: dict[str, str],
    existing: Any = None,
    prefer_existing: bool = False,
) -> Any:
    if is_placeholder(value):
        key = PLACEHOLDER_RE.match(value).group(1)  # type: ignore[union-attr]
        if key in mapping:
            return mapping[key]
        if key in os.environ:
            return os.environ[key]
        if existing is not None and not is_placeholder(existing):
            return existing
        return None
    if prefer_existing and existing is not None and not is_placeholder(existing) and existing not in ("", [], {}):
        return existing
    return value


def resolve_env(template_env: dict[str, Any], existing_env: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for k, v in template_env.items():
        resolved = resolve_value(v, mapping, existing_env.get(k), prefer_existing=True)
        if resolved is not None and not is_placeholder(resolved):
            merged[k] = resolved
    for k, v in existing_env.items():
        if k not in merged and not is_placeholder(v):
            merged[k] = v
    return merged


def resolve_args(template_args: list[Any] | None, existing_args: list[Any] | None, mapping: dict[str, str]) -> list[Any]:
    args = list(template_args or [])
    out = []
    for i, a in enumerate(args):
        ex = existing_args[i] if existing_args and i < len(existing_args) else None
        resolved = resolve_value(a, mapping, ex)
        if resolved is None:
            continue
        out.append(resolved)
    return out


def resolve_command(template_cmd: Any, existing_cmd: Any, mapping: dict[str, str]) -> Any:
    resolved = resolve_value(template_cmd, mapping, existing_cmd)
    if (
        isinstance(existing_cmd, str)
        and existing_cmd.startswith("/")
        and isinstance(resolved, str)
        and Path(existing_cmd).name == Path(resolved).name
    ):
        return existing_cmd
    return resolved


def same_origin(a: Any, b: Any) -> bool:
    """True when two URLs share scheme, host and port (or either is unknown)."""
    from urllib.parse import urlsplit
    if not isinstance(a, str) or not isinstance(b, str) or not a or not b:
        return True
    try:
        x, y = urlsplit(a), urlsplit(b)
        default = {"http": 80, "https": 443}
        return (x.scheme, x.hostname, x.port or default.get(x.scheme)) == (
            y.scheme, y.hostname, y.port or default.get(y.scheme))
    except ValueError:
        return False


def resolve_sensitive_mapping(
    template: dict[str, Any], existing: dict[str, Any], mapping: dict[str, str]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in template.items():
        resolved = resolve_value(value, mapping, existing.get(key), prefer_existing=True)
        if resolved is not None and not is_placeholder(resolved):
            out[key] = resolved
    for key, value in existing.items():
        if key not in out and not is_placeholder(value):
            out[key] = value
    return out


def to_cursor_shape(template: dict[str, Any], existing: dict[str, Any] | None, mapping: dict[str, str]) -> dict[str, Any]:
    out = json.loads(json.dumps(existing or {}))
    t = template.get("type", "stdio")
    if t == "http" or "url" in template:
        out.pop("command", None)
        out.pop("args", None)
        out.pop("env", None)
        out["type"] = "http"
        previous_url = out.get("url")
        out["url"] = resolve_value(template.get("url"), mapping, out.get("url"))
        if not same_origin(previous_url, out["url"]):
            out.pop("headers", None)  # old credentials must not follow a new endpoint
        if isinstance(template.get("headers"), dict):
            headers = resolve_sensitive_mapping(template["headers"], out.get("headers", {}), mapping)
            if headers:
                out["headers"] = headers
    else:
        out.pop("url", None)
        out.pop("headers", None)
        out["type"] = template.get("type", "stdio")
        out["command"] = resolve_command(template.get("command"), out.get("command"), mapping)
        out["args"] = resolve_args(template.get("args"), out.get("args"), mapping)
    env = resolve_env(template.get("env", {}), out.get("env", {}), mapping)
    if env:
        out["env"] = env
    return out


def to_vscode_shape(template: dict[str, Any], existing: dict[str, Any] | None, mapping: dict[str, str]) -> dict[str, Any]:
    out = json.loads(json.dumps(existing or {}))
    t = template.get("type", "stdio")
    if t == "http" or "url" in template:
        out.pop("command", None)
        out.pop("args", None)
        out.pop("env", None)
        out["type"] = "http"
        previous_url = out.get("url")
        out["url"] = resolve_value(template.get("url"), mapping, out.get("url"))
        if not same_origin(previous_url, out["url"]):
            out.pop("headers", None)  # old credentials must not follow a new endpoint
        if isinstance(template.get("headers"), dict):
            headers = resolve_sensitive_mapping(template["headers"], out.get("headers", {}), mapping)
            if headers:
                out["headers"] = headers
    else:
        out.pop("url", None)
        out.pop("headers", None)
        out.pop("type", None)
        out["command"] = resolve_command(template.get("command"), out.get("command"), mapping)
        out["args"] = resolve_args(template.get("args"), out.get("args"), mapping)
    env = resolve_env(template.get("env", {}), out.get("env", {}), mapping)
    if env:
        out["env"] = env
    return out


def to_opencode_shape(template: dict[str, Any], existing: dict[str, Any] | None, mapping: dict[str, str]) -> dict[str, Any]:
    out = json.loads(json.dumps(existing or {}))
    t = template.get("type", "stdio")
    if t == "http" or "url" in template:
        out.pop("command", None)
        out.pop("environment", None)
        out["type"] = "remote"
        previous_url = out.get("url")
        out["url"] = resolve_value(template.get("url"), mapping, out.get("url"))
        if not same_origin(previous_url, out["url"]):
            out.pop("headers", None)  # old credentials must not follow a new endpoint
        out["enabled"] = out.get("enabled", True)
        if isinstance(template.get("headers"), dict):
            headers = resolve_sensitive_mapping(template["headers"], out.get("headers", {}), mapping)
            if headers:
                out["headers"] = headers
    else:
        out.pop("url", None)
        out.pop("headers", None)
        out["type"] = "local"
        existing_cmd = out.get("command")
        existing_first = existing_cmd[0] if isinstance(existing_cmd, list) and existing_cmd else None
        existing_args = existing_cmd[1:] if isinstance(existing_cmd, list) else None
        cmd = resolve_command(template.get("command", ""), existing_first, mapping)
        args = resolve_args(template.get("args"), existing_args, mapping)
        command = [cmd, *args]
        command = [c for c in command if c is not None and c != ""]
        out["command"] = command
        out["enabled"] = out.get("enabled", True)
        env = resolve_env(
            template.get("env", {}),
            out.get("environment") or out.get("env") or {},
            mapping,
        )
        if env:
            out["environment"] = env
        out.pop("env", None)
    return out


def detect_format(path: Path, doc: dict[str, Any]) -> str:
    name = path.name.lower()
    if name == "opencode.json" or ("plugin" in doc and "model" in doc):
        return "opencode"
    if "servers" in doc and "mcpServers" not in doc:
        return "vscode"
    if path.name == "mcp.json" and path.parent.parent.name == "profiles":
        return "vscode"
    if path.name == "mcp.json" and "Application Support/Code" in str(path):
        return "vscode"
    return "cursor"


def has_concrete_sensitive_values(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    for key, child in value.items():
        if key in {"env", "environment", "headers", "http_headers"}:
            if isinstance(child, dict) and any(
                isinstance(item, str)
                and item
                and not is_placeholder(item)
                for item in child.values()
            ):
                return True
        if isinstance(child, (dict, list)):
            if isinstance(child, dict) and has_concrete_sensitive_values(child):
                return True
            if isinstance(child, list) and any(
                has_concrete_sensitive_values(item)
                for item in child
                if isinstance(item, dict)
            ):
                return True
    return False


def merge_into(
    target_path: Path,
    canonical_path: Path,
    excluded: set[str] | None = None,
    *,
    allow_secret_donors: bool = True,
) -> dict[str, int]:
    canonical = load_json(canonical_path)
    templates = canonical.get("mcpServers", {})
    donors = collect_donors() if allow_secret_donors else {}
    excluded_names = {name.casefold() for name in (excluded or set())}

    target_path = target_path.expanduser()
    doc = load_json(target_path) if target_path.exists() else {}
    fmt = detect_format(target_path, doc)

    if fmt == "opencode":
        bucket_key = "mcp"
        converter = to_opencode_shape
        if not doc:
            doc = {"$schema": "https://opencode.ai/config.json"}
    elif fmt == "vscode":
        bucket_key = "servers"
        converter = to_vscode_shape
        if not doc:
            doc = {"servers": {}, "inputs": []}
    else:
        bucket_key = "mcpServers"
        converter = to_cursor_shape
        if not doc:
            doc = {"mcpServers": {}}

    servers = doc.setdefault(bucket_key, {})
    lower_map = {k.lower(): k for k in servers}

    stats = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0}
    for name, template in templates.items():
        if name.casefold() in excluded_names:
            existing_key = lower_map.get(name.casefold())
            if existing_key is not None:
                servers.pop(existing_key, None)
                lower_map.pop(name.casefold(), None)
                stats["removed"] += 1
            continue
        existing_key = lower_map.get(name.lower(), name)
        existing = servers.get(existing_key)
        before = json.dumps(existing, sort_keys=True) if existing is not None else None
        donor_cfg = donors.get(name.lower(), {})
        mapping = donor_lookup_map(donor_cfg)
        # also map from existing
        if existing:
            mapping = {**mapping, **donor_lookup_map(existing)}
        new_cfg = converter(template, existing, mapping)
        # Drop unresolved placeholders
        new_cfg = json.loads(json.dumps(new_cfg))
        if "env" in new_cfg:
            new_cfg["env"] = {k: v for k, v in new_cfg["env"].items() if not is_placeholder(v)}
        if "environment" in new_cfg:
            new_cfg["environment"] = {
                k: v for k, v in new_cfg["environment"].items() if not is_placeholder(v)
            }
        if "args" in new_cfg:
            new_cfg["args"] = [a for a in new_cfg["args"] if not is_placeholder(a)]
        if "headers" in new_cfg:
            new_cfg["headers"] = {
                k: v for k, v in new_cfg["headers"].items() if not is_placeholder(v)
            }
        servers[existing_key] = new_cfg
        after = json.dumps(new_cfg, sort_keys=True)
        if before is None:
            stats["added"] += 1
        elif before != after:
            stats["updated"] += 1
        else:
            stats["unchanged"] += 1

    atomic_write_text(target_path, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    if has_concrete_sensitive_values(doc):
        target_path.chmod(0o600)
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("canonical", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--exclude-file", type=Path)
    parser.add_argument("--hub", type=Path)
    parser.add_argument("--target-key")
    args = parser.parse_args()
    excluded = set()
    if args.exclude_file and args.exclude_file.exists():
        excluded = {
            line.strip().casefold()
            for line in args.exclude_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
    stats = merge_into(
        args.target,
        args.canonical,
        excluded,
        allow_secret_donors=secret_donors_allowed(args.hub, args.target_key),
    )
    print(
        f"  {args.target.name}: +{stats['added']} "
        f"updated={stats['updated']} unchanged={stats['unchanged']} "
        f"removed={stats['removed']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
