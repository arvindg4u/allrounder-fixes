"""Pure classification and config helpers for the research-gate plugin.

Nothing in this module performs I/O as a side effect, so every function here is
directly unit-testable. The process entry points live in ``gate.py``.

Port of the OpenCode ``research-first-gate`` classifier (``classify.ts``) to the
Claude Code tool vocabulary: Claude exposes ``Write``/``Edit``/``MultiEdit``/
``NotebookEdit``/``Bash``/``Agent``/``Skill`` instead of ``write``/``shell``/
``subagent``, and ``WebSearch``/``WebFetch`` may be disabled by policy, so the
research channels here include the MCP search surfaces (tavily, Parallel, Exa,
Context7, AWS docs) and registry lookups over Bash.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import time
from pathlib import Path
from typing import Any

CONFIG_FILENAME = ".gate.json"
SESSIONS_DIRNAME = "sessions"
AUDIT_FILENAME = "audit.log"

# --------------------------------------------------------------------------- #
# Raw configuration. Never read or reason from this at the call site; always go
# through load_config so unknown keys survive a plugin update.
# --------------------------------------------------------------------------- #

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    # "turn" re-arms on every user message (the OpenCode default). "session"
    # lets one lookup cover the whole session.
    "scope": "turn",
    # Refusals per turn before the gate fails open so a task cannot deadlock.
    "max_blocks": 4,
    # Keep the rule in front of the model on every user message.
    "inject_reminder": True,
    "audit": True,
    # Gate only these extensions when non-empty; otherwise gate everything that
    # is not exempt.
    "allowed_extensions": [],
    # Documentation and binary/media edits need no external research.
    "exempt_extensions": [
        "md", "mdx", "txt", "rst", "log", "csv",
        "png", "jpg", "jpeg", "gif", "webp", "ico", "bmp", "avif",
        "pdf", "mp4", "mov", "webm", "mp3", "wav", "ogg",
        "zip", "gz", "tar", "tgz", "7z", "rar",
        "woff", "woff2", "ttf", "otf", "eot",
        "lock", "map", "snap",
    ],
    # Exact tool names (fnmatch globs allowed) that are never gated.
    "exempt_tools": [
        "Write",  # overridden per-path below; kept here only as documentation
    ],
    "extra_research_tools": [],
    "extra_mutation_tools": [],
    # Periodic re-arm for long autonomous turns: after this many seconds with no
    # lookup, the gate re-arms and the agent is nudged to research its current
    # work. 0 disables the periodic behaviour.
    "interval_seconds": 300,
    "inject_interval_nudge": True,
    # Global escape hatch written by the bypass skill.
    "bypass_until": 0,
    "bypass_reason": "",
    "bypass_next": 0,
    # Kept for config compatibility; no longer consulted. A first turn is gated
    # like every other turn (see gate.cmd_arm).
    "first_run_done": True,
    "state_ttl_days": 14,
}

# Only outbound communications are exempt: sending a chat message is not
# "implementing a change", so requiring a web lookup for it would be noise.
# Written as a glob so every current and future Telegram tool is covered.
DEFAULT_EXEMPT_TOOLS = [
    "mcp__plugin_telegram_telegram__*",
]

# --------------------------------------------------------------------------- #
# Tool-name classification
# --------------------------------------------------------------------------- #

# A tool name counts as "consulted an authoritative external source" when it
# matches one of these. Kept deliberately narrow: a local note or a Drive file
# is not an external source.
RESEARCH_NAME_PATTERNS: tuple[str, ...] = (
    r"web[_-]?search",
    r"web[_-]?fetch",
    r"fetch[_-]?url",
    r"tavily",
    r"(^|[^a-z])exa([^a-z]|$)",
    r"firecrawl",
    r"perplexity",
    r"deepwiki",
    r"context7",
    r"resolve[_-]?library[_-]?id",
    r"get[_-]?library[_-]?docs",
    r"library[_-]?docs",
    r"search[_-]?documentation",
    r"read[_-]?documentation",
    r"search[_-]?docs?([^a-z]|$)",
    r"query[_-]?docs",
    r"docs?[_-]?lookup",
    r"retrieve[_-]?skill",
    r"web[_-]?research",
    r"deep[_-]?research",
    r"research[_-]?topic",
    r"(^|[^a-z])research([^a-z]|$)",
)

# Provider tokens matched against the FULL tool name, so namespaced MCP ids such
# as ``mcp__context7__query-docs`` still count even when the tail is generic.
PROVIDER_PATTERNS: tuple[str, ...] = (
    r"context7",
    r"tavily",
    r"firecrawl",
    r"perplexity",
    r"deepwiki",
    r"brave[_-]?search",
    r"duckduckgo",
    r"(^|[^a-z])exa([^a-z]|$)",
    r"parallel[_-]search",
    r"open[_-]websearch",
)

# File-writing tools handled by the per-path exemption logic rather than the
# unconditional mutation set.
FILE_WRITER_TOOLS: frozenset[str] = frozenset(
    {"write", "edit", "multiedit", "multi_edit", "notebookedit", "notebook_edit"}
)

# Skill ids that satisfy the gate when invoked through the Skill tool.
RESEARCH_SKILLS: frozenset[str] = frozenset(
    {
        "search-first",
        "docs-lookup",
        "documentation-lookup",
        "deep-research",
        "exa-search",
        "research",
        "research-methods",
        "literature-review",
        "using-research-powers",
    }
)

# First segment of an MCP tool means the call only reads.
READ_ONLY_FIRST: frozenset[str] = frozenset(
    {
        "get", "list", "describe", "search", "read", "query", "fetch", "resolve",
        "view", "inspect", "preview", "download", "show", "find", "count",
        "exists", "check", "validate", "diagnose", "advise", "advisors", "status",
        "history", "changes", "analyze", "analyse", "map", "crawl", "scrape",
        "extract", "render", "help", "info", "blocks",
    }
)

# Verbs that make a tool a change when they name a tool segment.
MUTATION_VERBS: frozenset[str] = frozenset(
    {
        "write", "edit", "patch", "create", "delete", "remove", "update", "modify",
        "put", "set", "insert", "upsert", "drop", "truncate", "apply", "deploy",
        "publish", "release", "push", "commit", "merge", "rebase", "rollback",
        "revert", "restore", "migrate", "import", "install", "uninstall",
        "move", "rename", "copy", "mkdir", "rmdir", "chmod", "chown", "sync",
        "register", "subscribe", "unsubscribe", "cancel", "kill", "reset", "purge",
        "destroy", "start", "stop", "restart", "terminate", "enable", "disable",
        "pause", "resume", "rotate", "attach", "detach", "grant", "revoke",
        "upload", "execute", "run", "generate", "build", "clone",
        "transact", "manage", "export", "import_", "batch", "seed",
    }
)

# Exact tool names (already lowercased, tail form) that are changes.
MUTATION_TOOLS: frozenset[str] = frozenset(
    {
        "patch", "apply_patch", "applypatch", "str_replace", "str_replace_editor",
        "create_file", "delete_file", "move_file", "rename_file", "agent", "task",
        "workflow", "delegate", "subagent", "deploy", "publish", "release",
    }
)

SHELL_TOOLS: frozenset[str] = frozenset(
    {"bash", "sh", "zsh", "fish", "shell", "terminal", "run_command", "execute_command"}
)

# MCP tools that run arbitrary code or an arbitrary CLI call under a name that
# carries no mutation verb. The payload is opaque from the name alone, so they
# are gated conservatively. Matched against the full lowercased tool name.
OPAQUE_MUTATION_PATTERNS: tuple[str, ...] = (
    r"call_aws",
    r"aws___call",
    r"run_script",
    r"aws___run_script",
)

# A shell command is a change when it writes files, installs, or mutates a
# system, a repo, or a remote. Ported verbatim from the OpenCode classifier so
# the two gates agree on what counts.
MUTATING_SHELL = re.compile(
    "|".join(
        [
            r"(^|[\s;&|(])(rm|rmdir|mv|cp|mkdir|touch|chmod|chown|chgrp|truncate|dd|tee|ln|mkfifo|mknod|patch)(\s|$)",
            r"\bsed\b[^|;&]*\s-i",
            r"\bperl\b[^|;&]*\s-i",
            # A redirect to a character-device sink discards output; only a
            # redirect to a real target is a file write.
            r">>?\s*(?!&)(?!>)(?!\/dev\/(?:null|zero|stdout|stderr|tty|fd\/\d+)(?![\w/]))\S",
            r"\b(npm|pnpm|yarn|bun)\s+(i|install|add|remove|rm|uninstall|upgrade|update|link|publish|init)\b",
            r"\b(pip|pip3)\s+(install|uninstall|upgrade)\b",
            r"\bpython3?\s+-m\s+pip\s+(install|uninstall|upgrade)\b",
            r"\b(apt|apt-get|dnf|yum|apk|brew|pacman|snap|choco|winget)\s+(install|remove|purge|upgrade|update|add)\b",
            r"\bgit\s+(commit|push|pull|checkout|switch|reset|clean|merge|rebase|cherry-pick|stash|apply|am|tag|init|clone|add|rm|mv|restore|revert|fetch)\b",
            r"\b(docker|podman)\s+(run|build|rm|rmi|stop|start|restart|exec|push|compose)\b",
            r"\bkubectl\s+(apply|delete|patch|create|replace|edit|scale|rollout|set|drain|cordon)\b",
            r"\b(systemctl|service|launchctl|pm2)\s+(start|stop|restart|enable|disable|reload|delete)\b",
            r"\b(terraform|tofu)\s+(apply|destroy|import|taint|state)\b",
            r"\baws\s+\S+\s+(create|delete|put|update|modify|terminate|start|stop|attach|detach|set)\S*",
            r"\bsupabase\s+(db|migration|migrations|functions|secrets|projects)\b",
            r"\b(npx|pnpx)\b",
            r"\bnode\s+-e\b",
            r"\bpython3?\s+-c\b",
            r"\b(curl|wget)\b[^|;&]*\s(-o|-O|--output)\b",
            r"\b(kill|pkill|killall|reboot|shutdown|mount|umount|useradd|usermod|groupadd|passwd)\b",
            r"\bmake\s+(install|clean|all)\b",
        ]
    ),
    re.MULTILINE,
)

# External-source lookups performed through the shell. These satisfy the gate.
RESEARCH_SHELL_PATTERNS: tuple[str, ...] = (
    r"\bgh\s+search\b",
    r"\bgh\s+api\b(?![^|;&]*(-X|--method)\s*(POST|PATCH|PUT|DELETE))",
    r"\b(npm|pnpm|yarn)\s+(view|info|show)\b",
    r"\bpip\s+index\s+versions\b",
    r"\bpip3?\s+download\b",
    r"\bcargo\s+search\b",
    r"\bgo\s+list\s+-m\b",
    r"\bgem\s+(info|search)\b",
    r"\bnuget\s+list\b",
    r"\bhelm\s+search\b",
)


def normalize_tool(name: str | None) -> str:
    """``mcp__aws-mcp__aws___put_object`` -> ``put_object``; ``Write`` -> ``write``."""
    raw = str(name or "")
    if "__" in raw:
        raw = raw.rsplit("__", 1)[-1]
    return raw.strip("_.").lower()


def segments_of(name: str | None) -> list[str]:
    return [part for part in re.split(r"[^a-z0-9]+", str(name or "").lower()) if part]


def _matches_any(patterns: tuple[str, ...], text: str) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


def _exempt(name: str, exempt: list[str]) -> bool:
    lower = str(name or "").lower()
    return any(fnmatch.fnmatch(lower, str(pattern).lower()) for pattern in exempt)


def read_shell_command(tool_input: Any) -> str | None:
    """Return the shell command string, or None when the input carries none."""
    if not isinstance(tool_input, dict):
        return None
    for key in ("command", "cmd", "script"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def skill_id(tool_input: Any) -> str:
    if not isinstance(tool_input, dict):
        return ""
    raw = str(tool_input.get("skill") or "")
    tail = re.split(r"[:/]", raw)[-1]
    return tail.strip().lower().replace("_", "-")


def is_research_tool(
    name: str | None,
    tool_input: Any = None,
    extra: list[str] | None = None,
    config: dict[str, Any] | None = None,
) -> bool:
    """Did this call consult an authoritative external source?"""
    extra = list(extra or [])
    if config:
        extra += list(config.get("extra_research_tools") or [])
    lower = str(name or "").lower()
    if any(lower == item.lower() for item in extra):
        return True

    resolved = normalize_tool(name)
    if _matches_any(RESEARCH_NAME_PATTERNS, resolved):
        return True
    # Provider tokens are matched against the full name so a generic tail like
    # ``query-docs`` under ``context7`` still counts.
    if _matches_any(PROVIDER_PATTERNS, lower):
        return True

    # The Skill tool is research when it loads a research-oriented skill.
    if resolved == "skill":
        return skill_id(tool_input) in RESEARCH_SKILLS

    # Shell lookups against registries and GitHub count as external sources.
    if resolved in SHELL_TOOLS:
        command = read_shell_command(tool_input)
        if command and _matches_any(RESEARCH_SHELL_PATTERNS, command):
            return True

    return False


def is_mutating_shell_command(command: str | None) -> bool:
    return bool(MUTATING_SHELL.search(str(command or "")))


def file_path_of(tool_input: Any) -> str | None:
    if not isinstance(tool_input, dict):
        return None
    for key in ("file_path", "path", "filePath", "notebook_path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def extension_of(path: str | None) -> str:
    if not path:
        return ""
    base = os.path.basename(str(path))
    if "." not in base:
        return ""
    return base.rsplit(".", 1)[-1].lower()


def path_is_gated(path: str | None, config: dict[str, Any]) -> bool:
    """Documentation and media edits need no external research.

    Falls back to the shipped defaults when a key is absent, so a caller passing
    a partial (or empty) config still gets the documented behaviour.
    """
    ext = extension_of(path)
    allowed = [
        str(item).lower().lstrip(".")
        for item in (config.get("allowed_extensions", DEFAULT_CONFIG["allowed_extensions"]) or [])
    ]
    exempt = {
        str(item).lower().lstrip(".")
        for item in (config.get("exempt_extensions", DEFAULT_CONFIG["exempt_extensions"]) or [])
    }
    if allowed:
        return ext in allowed
    return ext not in exempt


def is_mutating_tool(
    name: str | None,
    tool_input: Any = None,
    extra: list[str] | None = None,
    config: dict[str, Any] | None = None,
) -> bool:
    """Would this call change code, config, a repo, a system, or a remote?"""
    config = config or {}
    if is_research_tool(name, tool_input, [], config):
        return False

    if _exempt(str(name or ""), list(config.get("exempt_tools") or DEFAULT_EXEMPT_TOOLS)):
        return False

    lower = str(name or "").lower()
    extra_mutation = list(extra or []) + list(config.get("extra_mutation_tools") or [])
    if any(lower == str(item).lower() for item in extra_mutation):
        return True

    # Arbitrary-execution MCP tools with a neutral name.
    if _matches_any(OPAQUE_MUTATION_PATTERNS, lower):
        return True

    resolved = normalize_tool(name)

    if resolved in SHELL_TOOLS:
        command = read_shell_command(tool_input)
        if command is None:
            return True
        return is_mutating_shell_command(command)

    # File writers depend on the target path, not the tool name alone.
    if resolved in FILE_WRITER_TOOLS:
        return path_is_gated(file_path_of(tool_input), config)

    if resolved in MUTATION_TOOLS:
        return True

    # Unknown file-writing tool with no readable path: gate conservatively.
    if resolved in MUTATION_VERBS and resolved not in READ_ONLY_FIRST:
        return True

    # MCP and multi-word tools: a read verb in front means read-only.
    segments = segments_of(name)
    if segments and segments[0] in READ_ONLY_FIRST:
        return False
    return any(segment in MUTATION_VERBS for segment in segments)


def mutating_tool_gates_path(name: str | None, tool_input: Any, config: dict[str, Any]) -> bool:
    """True when a file-writing tool targets a path the config does not exempt."""
    if normalize_tool(name) in FILE_WRITER_TOOLS:
        return path_is_gated(file_path_of(tool_input), config)
    return True


# --------------------------------------------------------------------------- #
# Messages
# --------------------------------------------------------------------------- #

_SOURCE_HINT = (
    "Research channels available here: WebFetch, "
    "mcp__tavily__tavily_search / tavily_extract, "
    "mcp__plugin_parallel_parallel-search__web_search / web_fetch / web_research, "
    "mcp__context7__resolve-library-id + query-docs, "
    "mcp__aws-mcp__aws___search_documentation, "
    "mcp__supabase-study__search_docs, "
    "or `gh search code` / `gh search repos` via Bash."
)


def refusal_message(tool: str | None, remaining: int, scope: str = "turn") -> str:
    label = normalize_tool(tool) or str(tool)
    unit = "this session" if scope == "session" else "this turn"
    lines = [
        f'BLOCKED by the research-gate: "{label}" was refused before it ran.',
        "",
        "You tried to change something without consulting an external source first.",
        "Your recall may be outdated, version-mismatched, or simply wrong, so it is not",
        "accepted as evidence for a change.",
        "",
        "Do this now, in order:",
        "1. Pin the exact versions in play: read the manifest/lockfile/config",
        "   (package.json, pyproject.toml, go.mod, Cargo.toml, requirements.txt, Dockerfile).",
        "2. Look it up: search the web for the current best practice for that exact version",
        "   and task, and/or fetch the official documentation for the library, API, or service.",
        "3. Prefer primary sources: official docs, upstream repo/CHANGELOG/tests, spec or RFC.",
        "   Blog posts and AI summaries are only pointers, never the basis for a decision.",
        "4. State the URL and version you relied on, then retry this call.",
        "",
        _SOURCE_HINT,
        "",
    ]
    if remaining > 0:
        lines.append(
            f"Read-only tools always work. The gate re-arms for every turn, so a lookup is "
            f"required in {unit} before the next change. {remaining} attempt(s) before the "
            "gate fails open."
        )
    else:
        lines.append(f"The gate is failing open for {unit} so the task cannot deadlock. The rule still applies.")
    return "\n".join(lines)


def system_reminder(scope: str = "turn") -> str:
    unit = "session" if scope == "session" else "user turn"
    return (
        "RESEARCH-GATE (mechanically enforced every "
        f"{unit}). Your recall is not evidence. Before any mutating change (Write, Edit, "
        "Bash that writes/installs/deploys, Agent, or a mutating MCP tool), pin the exact "
        "versions in play, look up the current best practice in the official docs or "
        "upstream repository for that exact version, cite the URL, and only then implement. "
        + _SOURCE_HINT
    )


def interval_nudge(work_label: str, elapsed_seconds: int, interval_seconds: int) -> str:
    work = f" You appear to be working on: {work_label}." if work_label else ""
    return (
        f"RESEARCH-GATE periodic check — roughly {elapsed_seconds // 60} minute(s) have passed "
        f"since the last external lookup (the gate re-checks every {interval_seconds // 60} min "
        "during long work). Before you continue, do ONE web/docs lookup for the thing you are "
        f"working on right now — its current best practice and how it is done in practice.{work} "
        "Then carry on. Mutating calls are paused until that lookup happens; read-only tools "
        "still work. " + _SOURCE_HINT
    )


# --------------------------------------------------------------------------- #
# Config + state persistence
# --------------------------------------------------------------------------- #


def gate_home() -> Path:
    override = os.environ.get("RESEARCH_GATE_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".claude" / "research-gate"


def config_path(base: Path | None = None) -> Path:
    return (base or gate_home()) / CONFIG_FILENAME


def load_config(base: Path | None = None) -> tuple[dict[str, Any], bool]:
    """Return (config, existed). Unknown keys are preserved across upgrades."""
    path = config_path(base)
    existed = path.exists()
    config = dict(DEFAULT_CONFIG)
    config["exempt_tools"] = list(DEFAULT_EXEMPT_TOOLS)
    if existed:
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                config.update(stored)
        except (OSError, ValueError):
            existed = False
    return config, existed


def save_config(config: dict[str, Any], base: Path | None = None) -> None:
    path = config_path(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def session_path(session_id: str, base: Path | None = None) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(session_id or "unknown"))[:120] or "unknown"
    return (base or gate_home()) / SESSIONS_DIRNAME / f"{safe}.json"


def load_state(session_id: str, base: Path | None = None) -> dict[str, Any]:
    path = session_path(session_id, base)
    state: dict[str, Any] = {}
    if path.exists():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                state = stored
        except (OSError, ValueError):
            state = {}
    turn = int(state.get("turn") or 1)
    satisfied_turn = int(state.get("satisfied_turn") or 0)
    return {
        "session_id": session_id,
        "turn": turn,
        "satisfied_turn": satisfied_turn,
        "blocks": dict(state.get("blocks") or {}),
        "research": list(state.get("research") or []),
        "last_decision": state.get("last_decision") or "",
        "last_research": float(state.get("last_research") or 0),
        "last_activity": float(state.get("last_activity") or 0),
        "turn_start": float(state.get("turn_start") or 0),
        "nudged_at": float(state.get("nudged_at") or 0),
        "updated": state.get("updated") or "",
    }


def save_state(session_id: str, state: dict[str, Any], base: Path | None = None) -> None:
    path = session_path(session_id, base)
    path.parent.mkdir(parents=True, exist_ok=True)
    state = dict(state)
    state["session_id"] = session_id
    state["updated"] = _now_iso()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def work_label_of(tool_input: Any, cwd: str | None = None) -> str:
    """Best-effort label of what the agent is working on, for the interval nudge."""
    if isinstance(tool_input, dict):
        for key in ("file_path", "notebook_path", "path", "filePath"):
            value = tool_input.get(key)
            if isinstance(value, str) and value.strip():
                base = os.path.basename(value.strip())
                return base or value.strip()
    base = os.path.basename(str(cwd or "").rstrip("/"))
    return base or ""


def interval_due_at(state: dict[str, Any]) -> float:
    """The reference timestamp the interval countdown runs from.

    Uses the last lookup when there has been one, otherwise the turn start, so a
    long turn that performs no research at all is still nudged.
    """
    return float(state.get("last_research") or 0) or float(state.get("turn_start") or 0)


def interval_elapsed(state: dict[str, Any], config: dict[str, Any], now: float | None = None) -> bool:
    """Has the periodic re-arm interval passed since the last lookup or turn start?"""
    interval = float(config.get("interval_seconds") or 0)
    if interval <= 0:
        return False
    reference = interval_due_at(state)
    if reference <= 0:
        return False
    now = time.time() if now is None else now
    return (now - reference) >= interval


def nudge_due(state: dict[str, Any], config: dict[str, Any], now: float | None = None) -> bool:
    """True when the interval has elapsed AND no nudge was already given for it."""
    if not interval_elapsed(state, config, now):
        return False
    return float(state.get("nudged_at") or 0) < interval_due_at(state)


def is_satisfied(state: dict[str, Any], config: dict[str, Any]) -> bool:
    turn_ok = int(state.get("satisfied_turn") or 0) == int(state.get("turn") or 1)
    if config.get("scope") == "session":
        turn_ok = int(state.get("satisfied_turn") or 0) > 0
    if not turn_ok:
        return False
    # Periodic re-arm: even inside a satisfied turn, a stale lookup re-arms the
    # gate so long autonomous work keeps researching.
    return not interval_elapsed(state, config)


def blocks_this_turn(state: dict[str, Any]) -> int:
    return int((state.get("blocks") or {}).get(str(state.get("turn") or 1)) or 0)


def add_block(state: dict[str, Any]) -> int:
    blocks = dict(state.get("blocks") or {})
    key = str(state.get("turn") or 1)
    blocks[key] = int(blocks.get(key) or 0) + 1
    # Keep only the last few turns so a long session cannot grow unbounded.
    if len(blocks) > 30:
        for stale in sorted(blocks, key=lambda item: int(item))[:-20]:
            blocks.pop(stale, None)
    state["blocks"] = blocks
    return blocks[key]


def bypass_active(config: dict[str, Any], now: float | None = None) -> bool:
    now = time.time() if now is None else now
    return float(config.get("bypass_until") or 0) > now


def audit(event: str, detail: dict[str, Any], config: dict[str, Any], base: Path | None = None) -> None:
    """Append-only audit trail. Logging must never break enforcement."""
    if not config.get("audit", True):
        return
    try:
        path = Path(str(config.get("log_path") or "")).expanduser() if config.get("log_path") else (
            (base or gate_home()) / AUDIT_FILENAME
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"time": _now_iso(), "event": event, **detail}
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        pass


def prune_stale_sessions(config: dict[str, Any], base: Path | None = None) -> int:
    ttl_days = int(config.get("state_ttl_days") or 14)
    cutoff = time.time() - ttl_days * 86400
    removed = 0
    sessions = (base or gate_home()) / SESSIONS_DIRNAME
    if not sessions.is_dir():
        return 0
    for entry in sessions.iterdir():
        try:
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")
