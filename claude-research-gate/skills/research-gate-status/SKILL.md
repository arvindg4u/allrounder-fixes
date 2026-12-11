---
name: research-gate-status
description: Show the research-gate state for the current session — whether the gate is armed or satisfied, the current turn, how many mutations it has refused, the last decision, and whether a bypass is active. Use when the user asks why a write was blocked, whether research is required, or for the gate's status.
argument-hint: "[session id]"
allowed-tools: Bash
disable-model-invocation: true
---

# research-gate status

Report the gate's current state. Run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" status ${1:+--session "$1"}
```

Present a short, human-readable summary — do not dump raw JSON unless the user asks:

- **Enabled / scope** — is the gate on, and does one lookup cover a turn or the whole session.
- **Satisfied this turn** — whether the next `Write`/`Edit`/mutating `Bash` will be allowed right now.
- **Blocks this turn** — how many mutations it has refused (before it fails open at `max_blocks`).
- **Last decision** — e.g. `allow:Write`, `block:Bash`, `fail-open`, `bypass`.
- **Bypass** — active until when and the reason, if set.
- **Paths** — print the config file and audit log paths so the user can inspect or edit them.

If `satisfied_this_turn` is false and the user wants to make a change, tell them the fastest
way to satisfy the gate: read the exact versions from the manifest/lockfile, then run one
lookup (`WebFetch` on the official docs, a `tavily`/`parallel` search, `gh search code`/`repos`,
or `Skill(docs-lookup)`), cite the URL, and retry the change.
