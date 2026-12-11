#!/usr/bin/env python3
"""research-gate — Claude Code hook entry point.

Mechanically enforces the RESEARCH-FIRST rule: a mutating tool call
(Write/Edit/MultiEdit/NotebookEdit on gated paths, a mutating Bash command,
Agent/Workflow, or a mutating MCP tool) is refused until the *current user
turn* has completed one external lookup (web/docs search, an MCP search
surface, a docs skill, or a registry/GitHub lookup over Bash).

Event wiring (see hooks/hooks.json):
  UserPromptSubmit -> `arm`      a new turn begins; research from earlier turns
                                 stops counting (scope "turn")
  PostToolUse      -> `track`    record a completed lookup / decision
  PreToolUse       -> `gate`     refuse a change when the turn is un-satisfied
  SessionStart     -> `reminder` inject the rule and prune stale session files
  SessionEnd       -> `cleanup`  drop this session's state file

The gate fails open after ``max_blocks`` refusals per turn and on any internal
error, so a task can never deadlock. Every decision is appended to an audit log
so a block is never silent.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

# The module sits next to this file; make the import work regardless of cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gate_lib as gate  # noqa: E402


def read_input() -> dict[str, Any]:
    try:
        raw = sys.stdin.read()
    except (OSError, ValueError):
        return {}
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _session_id(payload: dict[str, Any]) -> str:
    return str(payload.get("session_id") or "unknown")


def _tool_name_and_input(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    name = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input")
    return name, tool_input if isinstance(tool_input, dict) else {}


def _config(payload: dict[str, Any]) -> dict[str, Any]:
    # Allow a project-scoped override without a second file format: if
    # CLAUDE_PROJECT_DIR/.claude/research-gate.json exists it is merged on top.
    config = gate.load_config()[0]
    project_dir = payload.get("cwd") or payload.get("project_dir") or ""
    if project_dir:
        override = Path(str(project_dir)) / ".claude" / "research-gate.json"
        if override.is_file():
            try:
                extra = json.loads(override.read_text(encoding="utf-8"))
                if isinstance(extra, dict):
                    config.update(extra)
            except (OSError, ValueError):
                pass
    return config


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


def cmd_arm(payload: dict[str, Any]) -> int:
    """UserPromptSubmit: a new turn begins. Re-arm the gate."""
    session_id = _session_id(payload)
    config = _config(payload)
    if not config.get("enabled", True):
        return 0

    # Materialise the config on first use so the defaults are discoverable, but
    # never exempt the first mutation: every turn, including the first, must
    # perform a real lookup before a change is allowed.
    if not gate.config_path().exists():
        gate.save_config(config)

    state = gate.load_state(session_id)
    state["turn"] = int(state.get("turn") or 0) + 1
    # Anchor the periodic countdown to the start of this turn, so a long turn
    # that does NO research at all is still nudged (last_research may be 0).
    now = time.time()
    state["turn_start"] = now
    state["last_activity"] = now
    state["nudged_at"] = 0
    state["last_decision"] = "re-armed"
    gate.save_state(session_id, state)
    gate.audit("turn-armed", {"session_id": session_id, "turn": state["turn"]}, config)
    return 0


def _transcript_research(payload: dict[str, Any], config: dict[str, Any]) -> tuple[bool, str]:
    """Fallback: has a lookup completed in the current turn per the transcript?"""
    path = payload.get("transcript_path")
    if not path or not Path(str(path)).is_file():
        return False, ""
    try:
        text = Path(str(path)).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False, ""
    # Only the tail matters; cap the work for very long transcripts.
    lines = text.splitlines()[-4000:]

    pending: dict[str, str] = {}   # tool_use_id -> tool name
    results: set[str] = set()
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = entry.get("message") if isinstance(entry.get("message"), dict) else entry
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            continue
        if not isinstance(content, list):
            continue
        has_tool_result = any(isinstance(part, dict) and part.get("type") == "tool_result" for part in content)
        has_text = any(
            isinstance(part, dict) and part.get("type") == "text" and str(part.get("text") or "").strip()
            for part in content
        )
        if has_text and not has_tool_result:
            # A real user prompt starts a turn; reset the window.
            pending = {}
            results = set()
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_use":
                pending[str(part.get("id") or "")] = str(part.get("name") or "")
            elif part.get("type") == "tool_result":
                results.add(str(part.get("tool_use_id") or ""))

    for tool_id, name in pending.items():
        if tool_id in results and gate.is_research_tool(name, None, [], config):
            return True, gate.normalize_tool(name)
    return False, ""


def cmd_track(payload: dict[str, Any]) -> int:
    """PostToolUse: record lookups, then run the periodic re-arm check.

    This hook fires on every tool call inside a turn (no user prompt needed),
    which is how the 5-minute timer is driven: after any tool completes, if the
    interval has elapsed with no lookup, the gate re-arms and one nudge is
    injected into the agent's context so it researches its current work.
    """
    session_id = _session_id(payload)
    config = _config(payload)
    if not config.get("enabled", True):
        return 0
    name, tool_input = _tool_name_and_input(payload)

    # Only react to tools that completed successfully.
    response = payload.get("tool_response")
    if isinstance(response, dict) and response.get("is_error") is True:
        return 0

    state = gate.load_state(session_id)
    state["last_activity"] = time.time()
    decision: str | None = None

    if gate.is_research_tool(name, tool_input, [], config):
        state["satisfied_turn"] = int(state.get("turn") or 1)
        state["last_research"] = time.time()
        state["nudged_at"] = 0
        entry = {"tool": name, "at": gate._now_iso()}
        research = list(state.get("research") or [])
        research.append(entry)
        state["research"] = research[-10:]
        decision = f"research:{gate.normalize_tool(name)}"

    # Periodic re-arm: nudge at most once per elapsed interval.
    nudge = ""
    if gate.nudge_due(state, config):
        now = time.time()
        if config.get("inject_interval_nudge", True):
            work = gate.work_label_of(tool_input, payload.get("cwd"))
            elapsed = int(now - gate.interval_due_at(state))
            nudge = gate.interval_nudge(work, elapsed, int(config.get("interval_seconds") or 300))
        state["nudged_at"] = now
        decision = decision or "interval-rearm"
        gate.audit("interval-rearm", {"session_id": session_id, "tool": name, "nudged": bool(nudge)}, config)

    if decision:
        state["last_decision"] = decision
    gate.save_state(session_id, state)
    if gate.is_research_tool(name, tool_input, [], config):
        gate.audit("research-satisfied", {"session_id": session_id, "tool": name}, config)

    if nudge:
        # PostToolUse: this adds context next to the tool result for the model.
        sys.stdout.write(
            json.dumps(
                {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": nudge}}
            )
            + "\n"
        )
    return 0


def cmd_gate(payload: dict[str, Any]) -> int:
    """PreToolUse: refuse a change when the turn is un-satisfied."""
    session_id = _session_id(payload)
    config = _config(payload)
    if not config.get("enabled", True):
        return 0

    name, tool_input = _tool_name_and_input(payload)

    if gate.bypass_active(config):
        gate.audit("bypass", {"session_id": session_id, "tool": name}, config)
        return 0
    if not gate.is_mutating_tool(name, tool_input, [], config):
        return 0

    state = gate.load_state(session_id)

    # A file-writing tool whose target the config does not gate is allowed.
    if not gate.mutating_tool_gates_path(name, tool_input, config):
        state["last_decision"] = f"exempt-path:{gate.normalize_tool(name)}"
        gate.save_state(session_id, state)
        return 0

    if gate.is_satisfied(state, config):
        state["last_decision"] = f"allow:{gate.normalize_tool(name)}"
        gate.save_state(session_id, state)
        return 0

    # Transcript fallback: a lookup this turn that tracking somehow missed.
    # Skipped when the periodic re-arm is pending, so an old lookup from earlier
    # in the turn cannot silently satisfy a fresh interval.
    if not gate.interval_elapsed(state, config):
        found, source = _transcript_research(payload, config)
        if found:
            state["satisfied_turn"] = int(state.get("turn") or 1)
            state["last_research"] = time.time()
            state["last_decision"] = f"allow-transcript:{source}"
            gate.save_state(session_id, state)
            gate.audit("unlocked-from-transcript", {"session_id": session_id, "source": source}, config)
            return 0

    used = gate.blocks_this_turn(state)
    max_blocks = int(config.get("max_blocks") or 4)
    if used >= max_blocks:
        state["last_decision"] = "fail-open"
        gate.save_state(session_id, state)
        gate.audit("fail-open", {"session_id": session_id, "tool": name, "blocks": used}, config)
        return 0

    count = gate.add_block(state)
    state["last_decision"] = f"block:{gate.normalize_tool(name)}"
    gate.save_state(session_id, state)
    gate.audit(
        "blocked",
        {"session_id": session_id, "tool": name, "attempt": count, "remaining": max_blocks - count},
        config,
    )
    sys.stderr.write(gate.refusal_message(name, max_blocks - count, str(config.get("scope") or "turn")))
    return 2


def cmd_reminder(payload: dict[str, Any]) -> int:
    """SessionStart: prune stale state and inject the rule."""
    config = _config(payload)
    if not config.get("enabled", True):
        return 0
    removed = gate.prune_stale_sessions(config)
    if removed:
        gate.audit("prune", {"removed": removed}, config)
    if config.get("inject_reminder", True):
        sys.stdout.write(gate.system_reminder(str(config.get("scope") or "turn")) + "\n")
    return 0


def cmd_cleanup(payload: dict[str, Any]) -> int:
    """SessionEnd: drop this session's state file."""
    session_id = _session_id(payload)
    try:
        gate.session_path(session_id).unlink(missing_ok=True)
    except OSError:
        pass
    return 0


def cmd_status(payload: dict[str, Any]) -> int:
    """Emit the current config + state as JSON (used by the status skill)."""
    config = _config(payload)
    session_id = _session_id(payload)
    state = gate.load_state(session_id)
    report = {
        "config": {key: config.get(key) for key in sorted(config)},
        "session_id": session_id,
        "turn": state["turn"],
        "satisfied": gate.is_satisfied(state, config),
        "blocks_this_turn": gate.blocks_this_turn(state),
        "research_this_session": state["research"],
        "last_decision": state["last_decision"],
        "bypass_active": gate.bypass_active(config),
        "config_path": str(gate.config_path()),
        "audit_path": str(
            Path(str(config.get("log_path"))).expanduser()
            if config.get("log_path")
            else gate.gate_home() / gate.AUDIT_FILENAME
        ),
    }
    sys.stdout.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return 0


COMMANDS = {
    "arm": cmd_arm,
    "track": cmd_track,
    "gate": cmd_gate,
    "reminder": cmd_reminder,
    "cleanup": cmd_cleanup,
    "status": cmd_status,
}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in COMMANDS:
        sys.stderr.write(f"usage: gate.py {{{'|'.join(sorted(COMMANDS))}}}\n")
        return 0
    payload = read_input()
    try:
        return COMMANDS[argv[1]](payload)
    except Exception as exc:  # noqa: BLE001 - a crashed gate must fail open
        try:
            gate.audit("error", {"command": argv[1], "error": repr(exc)}, gate.load_config()[0])
        except Exception:  # noqa: BLE001
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
