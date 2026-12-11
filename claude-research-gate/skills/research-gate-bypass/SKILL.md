---
name: research-gate-bypass
description: Temporarily bypass the research-gate so mutations are allowed without a lookup, then let it re-arm automatically. Use when the user needs to make a mechanical change immediately and consciously accepts skipping research, or wants to clear an active bypass.
argument-hint: "[minutes] [reason] | clear"
allowed-tools: Bash
disable-model-invocation: true
---

# research-gate bypass

A time-boxed, audited escape hatch. Only run this when the user explicitly asks to bypass.

## Set a bypass

Default to **30 minutes** when the user gives no duration. Run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" bypass "${1:-30}" "${2:-manual override via /research-gate-bypass}"
```

## Clear a bypass

If the first argument is `clear`, or the user asks to turn the bypass off:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gatectl.py" clear-bypass
```

## Rules

- State the new expiry and reason back to the user, and tell them the gate re-arms on its own
  when the window ends — no cleanup needed.
- Never set a bypass silently or for a duration longer than the user asked for. If they ask for
  a very long window ("all day"), confirm the number first.
- A bypass is recorded in the audit log, so warn the user that it is visible.
- For a permanent, non-bypass change of behavior (gating a different set of files, or turning the
  gate off entirely) use `/research-gate-configure` instead.
