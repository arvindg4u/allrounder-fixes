---
name: research-gate-configure
description: Read or change research-gate settings — enable/disable the gate, switch turn vs session scope, set the fail-open threshold, exempt file extensions or tools, and add custom research or mutation tools. Use when the user wants to tune what the gate blocks.
argument-hint: "[key=value ...] | show"
allowed-tools: Bash
disable-model-invocation: true
---

# research-gate configure

## Show current configuration

```bash
cat "$(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" paths | sed -n 2p)"
```

## Change settings

Values are parsed as JSON when possible, otherwise as a string. Quote values containing spaces.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" configure "$@"
```

Examples:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" configure 'max_blocks=6'
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" configure 'scope="session"'
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" configure 'enabled=false'
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" configure 'exempt_extensions=["md","json"]'
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" configure 'extra_research_tools=["mcp__my__lookup"]'
```

## Keys

| Key | Type | Default | Meaning |
|-----|------|---------|---------|
| `enabled` | bool | `true` | Master switch. |
| `scope` | `"turn"` \| `"session"` | `"turn"` | How often the gate re-arms. |
| `max_blocks` | int | `4` | Refusals per turn before it fails open. |
| `inject_reminder` | bool | `true` | Add the rule to every user message. |
| `audit` | bool | `true` | Append decisions to the audit log. |
| `allowed_extensions` | string[] | `[]` | If non-empty, gate **only** these. |
| `exempt_extensions` | string[] | docs/media list | Never gate these extensions. |
| `extra_research_tools` | string[] | `[]` | Extra tool names that satisfy the gate. |
| `extra_mutation_tools` | string[] | `[]` | Extra tool names to gate. |
| `interval_seconds` | int | `300` | Periodic re-arm during long turns; `0` disables. |
| `inject_interval_nudge` | bool | `true` | Inject the periodic nudge into context. |
| `log_path` | string | `~/.claude/research-gate/audit.log` | Audit log location. |

Unknown keys are preserved, so a forward-compatible config is never lost. `enabled=false`
turns the gate off without uninstalling it.
