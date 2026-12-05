# Security policy

agent-sync writes configuration for other AI tools, so a bug here can change
what those tools load. Please report suspected vulnerabilities privately.

## Reporting

Use GitHub's private vulnerability reporting for this repository
(**Security → Report a vulnerability**). Do not open a public issue for a
security problem. Include the command you ran, what changed on disk, and the
version from `agent-sync version` or the `VERSION` file.

## Scope

In scope: anything that could make agent-sync leak a credential, write outside
the directories it manages, overwrite a file it does not own, push a private
Hub to the wrong place, or run code the user did not choose.

Out of scope: the behavior of the AI tools themselves and of MCP servers that a
Hub chooses to install.

## What agent-sync does not do

- It does not upload anything except when you run `agent-sync push` (your own
  Hub, to its own remote) or `agent-sync deploy HOST` (over your SSH).
- It never prints credential values on purpose. If you see one in output,
  that is a bug worth reporting.
