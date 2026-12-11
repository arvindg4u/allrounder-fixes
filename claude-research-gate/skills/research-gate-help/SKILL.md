---
name: research-gate-help
description: Explain the research-gate rule and how to satisfy it — when the gate blocks a Write/Edit/Bash/Agent/MCP change, what counts as an acceptable external lookup, and how to cite it. Use when a mutation was refused, or the user asks what the gate is or how to get past it.
allowed-tools: Read
---

# research-gate — the research-first rule

The gate is a hook that refuses a **mutating** tool call until the current turn has
completed one **external lookup**. It exists because model recall can be outdated,
version-mismatched, or wrong, so a remembered API is not accepted as evidence for a change.

## What is gated

- `Write`, `Edit`, `MultiEdit`, `NotebookEdit` — unless the file is documentation/media
  (`.md`, `.txt`, images, archives, fonts) or the config only gates specific extensions.
- `Bash` commands that write, install, or mutate a repo/system/remote (file writes and
  redirects, `npm/pip/apt install`, `git commit/push`, `docker`, `kubectl`, `aws … create`,
  `curl -o`, …). Read-only commands (`ls`, `cat`, `git status`, `rg`) always pass.
- `Agent`, `Task`, `Workflow` — launching work is treated as a change.
- Mutating MCP tools (create/update/delete/apply/publish/send). Read tools pass.
- Outbound chat tools (Telegram) are exempt — sending a message is not implementing a change.

## What satisfies it

Any one of these, *in the current turn*, unlocks mutations for that turn:

- `WebFetch`, `WebSearch` (or the MCP equivalents `tavily`, `parallel`, `exa-search`, `firecrawl`).
- A docs lookup: `mcp__context7__resolve-library-id` + `query-docs`, `mcp__aws-mcp__aws___search_documentation`,
  `mcp__supabase-study__search_docs`.
- A research skill through the `Skill` tool: `docs-lookup`, `search-first`, `deep-research`, `literature-review`.
- A registry/repo lookup over `Bash`: `gh search code`, `gh search repos`, `npm view`, `pip index versions`, `cargo search`.

A local `Read`, `Glob`, or `Grep` does **not** count — those are not external sources. A skill
such as `ecc:code-review`, a product MCP tool, and a Drive file are also not sources.

## What to do when blocked

1. **Pin versions.** Read the manifest/lockfile/config first (`package.json`, `pyproject.toml`,
   `go.mod`, `Cargo.toml`, `requirements.txt`, `Dockerfile`). The version decides which advice is correct.
2. **Look it up.** Search for the current best practice for that exact version and task, and/or
   fetch the official documentation for the library, API, or service.
3. **Prefer primary sources.** Official docs, the upstream repo/CHANGELOG/tests, or the spec/RFC.
   Blog posts and AI summaries are only pointers, never the basis for a decision.
4. **Cite and retry.** State the URL and version you relied on, then retry the change.

## Scope and safety

- By default the gate re-arms on **every user turn** (`scope: "turn"`): a lookup from an earlier
  turn does not count. Set `scope: "session"` to widen it.
- During a long turn with no new prompts, a **periodic re-arm** fires every `interval_seconds`
  (default 5 min): the agent is nudged to research its current work and mutations pause until a
  fresh lookup. Set `interval_seconds: 0` to disable.
- It **fails open** after `max_blocks` refusals per turn, and on any internal error, so a task can
  never deadlock. Relying on that is a rule violation, not a workaround.
- `/research-gate-bypass` is a time-boxed, audited escape hatch. `/research-gate-status` shows
  the current state. `/research-gate-configure` tunes the behavior.
