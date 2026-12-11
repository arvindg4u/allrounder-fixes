# research-gate

A Claude Code plugin that mechanically enforces a **research-first** workflow. Before any
mutating change — `Write`, `Edit`, a mutating `Bash` command, `Agent`/`Workflow`, or a
mutating MCP tool — the current turn must have consulted an external source (web/docs
lookup). If it hasn't, the call is refused with instructions instead of running.

It is a faithful port of the OpenCode `research-first-gate` plugin, adapted to the Claude
Code hook model and tool vocabulary.

## The rule in one line

> Your recall is not evidence. Pin the exact versions, look up the current best practice in
> the official docs or upstream repo for that exact version, cite the URL, then implement.

## How it works

| Event | Command | Job |
|-------|---------|-----|
| `UserPromptSubmit` | `gate.py arm` | A new turn begins; the gate re-arms. |
| `PostToolUse` | `gate.py track` | Record a completed lookup as satisfying the turn. |
| `PreToolUse` | `gate.py gate` | Refuse a change when the turn is un-satisfied. |
| `SessionStart` | `gate.py reminder` | Inject the rule; prune stale session files. |
| `SessionEnd` | `gate.py cleanup` | Drop this session's state file. |

State lives under `~/.claude/research-gate/`:

```
~/.claude/research-gate/
├── .gate.json          # config (created on first change; safe to edit)
├── audit.log           # append-only JSON Lines of every decision
└── sessions/<id>.json  # per-session turn / blocks / research
```

### What is gated

Mutating tool calls: file writers (except docs/media), mutating shell, orchestration tools,
and mutating MCP tools. Outbound chat tools (Telegram) are exempt.

### What satisfies it (any one, in the current turn)

`WebFetch` / `WebSearch`; the `tavily`, `parallel`, `exa`, `firecrawl`, `perplexity`,
`deepwiki`, `context7`, or AWS/Supabase docs MCP tools; a research `Skill`
(`docs-lookup`, `search-first`, `deep-research`, `literature-review`); or a registry/GitHub
lookup over `Bash` (`gh search code`, `npm view`, `pip index versions`, …).

A local `Read`/`Glob`/`Grep` does **not** count.

## Periodic re-arm (long autonomous turns)

The gate normally re-arms per user message. When you start a long task and then leave the agent
to work with no new prompts, there is no user message to re-arm on — so besides the per-turn
rule there is a **periodic re-arm**.

On every tool call (`PostToolUse` fires after each one, with no user prompt needed), the gate
checks how long it has been since the last lookup. If `interval_seconds` have passed (default
**300s / 5 min**), it:

1. injects a nudge into the agent's context — naming what it appears to be working on and
   telling it to research that thing's current best practice, then carry on;
2. re-arms the gate, so mutating calls are refused until a fresh lookup happens (read-only
   tools keep working). Long turns therefore cannot drift into hours of un-researched edits.

Set `interval_seconds: 0` to disable, or a smaller value to research more often. The nudge is
injected at most once per interval, so it does not spam the context.

> Claude Code has no built-in timer hook; the check is driven by tool activity, so it only
> fires while the agent is actually doing something. A truly idle session (no tool calls)
> cannot be nudged — that is expected, since there is no work to research.

## Safety properties

- **No first-run free pass.** The very first turn is gated like every other: the first
  mutation is refused until a real lookup is done. The only way a change gets through without
  research is the fail-open below.
- **Fails open.** After `max_blocks` refusals per turn (default 4), and on any internal error,
  the gate allows the call so a task can never deadlock.
- **Turn-scoped by default.** A lookup from an earlier turn does not satisfy the current one
  (`scope: "turn"`). Set `scope: "session"` to widen it.
- **Audited.** Every decision is appended to `audit.log`; a block is never silent.
- **Escape hatches.** A time-boxed, audited `bypass`, and a hard `enabled: false`.

## Install (local, for development)

```bash
claude --plugin-dir "$PWD"          # run from the plugin root
# or point at the checkout explicitly:
claude --plugin-dir /path/to/claude-research-gate
```

Or add it to a marketplace and install. See the plugin-dev docs for marketplace setup.

## Commands

| Command | Purpose |
|---------|---------|
| `/research-gate-help` | Explain the rule and how to satisfy it. |
| `/research-gate-status` | Show turn, satisfaction, block count, bypass, paths. |
| `/research-gate-bypass [min] [reason]` | Time-boxed override (`clear` to end early). |
| `/research-gate-configure [key=value]` | Tune settings without editing JSON. |

## Configuration

Settings live in `~/.claude/research-gate/.gate.json` and are merged over the defaults, so
unknown keys are preserved across upgrades. A project can override them with
`<project>/.claude/research-gate.json`.

| Key | Default | Meaning |
|-----|---------|---------|
| `enabled` | `true` | Master switch. |
| `scope` | `"turn"` | `"turn"` re-arms per user message; `"session"` does not. |
| `max_blocks` | `4` | Refusals per turn before failing open. |
| `inject_reminder` | `true` | Add the rule to every user message. |
| `audit` | `true` | Append decisions to the audit log. |
| `allowed_extensions` | `[]` | If non-empty, gate **only** these extensions. |
| `exempt_extensions` | docs/media list | Never gate these extensions. |
| `extra_research_tools` | `[]` | Extra tool names that satisfy the gate. |
| `extra_mutation_tools` | `[]` | Extra tool names to gate. |
| `interval_seconds` | `300` | Periodic re-arm interval during long turns (`0` disables). |
| `inject_interval_nudge` | `true` | Inject the periodic nudge into the agent's context. |
| `log_path` | `~/.claude/research-gate/audit.log` | Audit log location. |

## Known limits

- MCP tools with a neutral name and an opaque payload are gated conservatively. The resolver
  catches `call_aws` / `aws___call` and `run_script` / `aws___run_script` explicitly; any other
  arbitrary-execution surface can be added with `extra_mutation_tools`.
- A mutation the classifier cannot see through (e.g. an unlisted MCP tool that writes via a
  name with no mutation verb) is not blocked. The gate is a strong default, not a sandbox.
- Outbound chat tools (`mcp__plugin_telegram_telegram__*`) are exempt, since sending a message
  is not implementing a change.

## Requirements

- `python3` on `PATH` (the hooks are command hooks that call `python3`).
- `~/.claude/settings.json` must not itself deny `WebSearch`, or a primary research channel is
  unavailable (other channels still work).

## Development

```bash
python3 -m unittest discover -s tests -p 'test_*.py'   # unit tests
python3 tests/test_e2e.py                              # end-to-end hook simulation
```

Classification logic is pure and lives in `scripts/gate_lib.py`; the process entry points are
in `scripts/gate.py` (hook driver) and `scripts/gatectl.py` (CLI for the skills).
