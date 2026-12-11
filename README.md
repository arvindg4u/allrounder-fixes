# allrounder-fixes
Collection of practical fixes and scripts

## Plugins (Claude Code)

This repo is also a Claude Code **plugin marketplace**:

```bash
/plugin marketplace add arvindg4u/allrounder-fixes
/plugin install research-gate@allrounder-fixes
```

| Plugin | What it does |
|---|---|
| [research-gate](claude-research-gate) | Research-first enforcement: blocks mutating tool calls (`Write`/`Edit`, mutating `Bash`, `Agent`/`Workflow`, mutating MCP) until the current turn has consulted an external source, re-arms every user turn, and re-checks every 5 minutes during long autonomous turns. Claude Code port of `opencode-research-first-gate`. |

## Skills

| Skill | What it does |
|---|---|
| [pdf-paper-solver](skills/pdf-paper-solver) | Solves an exam/question-paper PDF end-to-end and produces **one Obsidian Flavored Markdown note** — wikilinked answer key, per-question callouts, web-verified explanations with sources, and a revision checklist. Single agent (no subagents), and each scanned page is read **exactly once** into a page-wise notes bank before any solving starts. Maths/reasoning answers are shown with a second independent verification method. Install: `bash skills/pdf-paper-solver/install.sh` · Use: `/solve-paper <paper.pdf>` |

Other folders hold the standalone fixes: [`fixes/`](fixes),
[`claude-research-gate/`](claude-research-gate),
[`opencode-research-first-gate/`](opencode-research-first-gate),
[`kiro-cli-mcp-restore-all/`](kiro-cli-mcp-restore-all),
[`kiro-cli-trust-all-fix/`](kiro-cli-trust-all-fix), [`tampermonkey/`](tampermonkey).
