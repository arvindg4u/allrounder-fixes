#!/usr/bin/env python3
"""research-gate CLI — status, bypass, and configuration operations.

Invoked by the plugin's user-facing skills (``/research-gate-status``,
``/research-gate-bypass``, ``/research-gate-configure``). Unlike ``gate.py`` this
does not read hook JSON from stdin.

Usage:
  gatectl.py status [--session ID]
  gatectl.py paths
  gatectl.py bypass <minutes> [reason]
  gatectl.py clear-bypass
  gatectl.py configure key=value [key=value ...]   # value parsed as JSON, else string
  gatectl.py reset [--session ID]
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gate_lib as gate  # noqa: E402


def _flag_value(argv: list[str], flag: str) -> str | None:
    if flag in argv:
        index = argv.index(flag)
        if index + 1 < len(argv):
            return argv[index + 1]
    return None


def cmd_status(argv: list[str]) -> int:
    config, config_exists = gate.load_config()
    session_id = _flag_value(argv, "--session") or "unknown"
    state = gate.load_state(session_id)
    report = {
        "enabled": bool(config.get("enabled", True)),
        "scope": config.get("scope"),
        "max_blocks": config.get("max_blocks"),
        "interval_seconds": config.get("interval_seconds"),
        "inject_reminder": config.get("inject_reminder"),
        "config_file_exists": bool(config_exists),
        "config_path": str(gate.config_path()),
        "audit_path": str(
            Path(str(config.get("log_path"))).expanduser()
            if config.get("log_path")
            else gate.gate_home() / gate.AUDIT_FILENAME
        ),
        "session_id": session_id,
        "turn": state["turn"],
        "satisfied_this_turn": gate.is_satisfied(state, config),
        "blocks_this_turn": gate.blocks_this_turn(state),
        "last_decision": state["last_decision"],
        "research_this_session": state["research"],
        "bypass_active": gate.bypass_active(config),
        "bypass_until": config.get("bypass_until") or 0,
        "bypass_reason": config.get("bypass_reason") or "",
    }
    sys.stdout.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return 0


def cmd_paths(_argv: list[str]) -> int:
    print(str(gate.gate_home()))
    print(str(gate.config_path()))
    print(str(gate.gate_home() / gate.AUDIT_FILENAME))
    print(str(gate.gate_home() / gate.SESSIONS_DIRNAME))
    return 0


def cmd_bypass(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write("usage: gatectl.py bypass <minutes> [reason]\n")
        return 1
    try:
        minutes = float(argv[1])
    except ValueError:
        sys.stderr.write("minutes must be a number\n")
        return 1
    reason = " ".join(argv[2:]).strip() or "manual override"
    config, _ = gate.load_config()
    config["bypass_until"] = time.time() + minutes * 60
    config["bypass_reason"] = reason
    gate.save_config(config)
    gate.audit("bypass-set", {"minutes": minutes, "reason": reason}, config)
    print(f"research-gate bypassed for {minutes:g} minute(s): {reason}")
    return 0


def cmd_clear_bypass(_argv: list[str]) -> int:
    config, _ = gate.load_config()
    config["bypass_until"] = 0
    config["bypass_reason"] = ""
    gate.save_config(config)
    gate.audit("bypass-cleared", {}, config)
    print("research-gate bypass cleared")
    return 0


def _coerce(value: str) -> object:
    try:
        return json.loads(value)
    except ValueError:
        return value


def cmd_configure(argv: list[str]) -> int:
    pairs = [item for item in argv[1:] if "=" in item]
    if not pairs:
        sys.stderr.write("usage: gatectl.py configure key=value [key=value ...]\n")
        return 1
    config, _ = gate.load_config()
    changed: dict[str, object] = {}
    for pair in pairs:
        key, _, value = pair.partition("=")
        key = key.strip()
        if key not in gate.DEFAULT_CONFIG:
            sys.stderr.write(f"unknown key: {key}\n")
            return 1
        config[key] = _coerce(value)
        changed[key] = config[key]
    gate.save_config(config)
    gate.audit("configure", {"changed": changed}, config)
    print(json.dumps({"changed": changed, "config_path": str(gate.config_path())}, indent=2))
    return 0


def cmd_reset(argv: list[str]) -> int:
    session_id = _flag_value(argv, "--session") or "unknown"
    path = gate.session_path(session_id)
    try:
        path.unlink(missing_ok=True)
        print(f"reset session state: {path}")
    except OSError as exc:
        sys.stderr.write(f"could not reset {path}: {exc}\n")
        return 1
    return 0


COMMANDS = {
    "status": cmd_status,
    "paths": cmd_paths,
    "bypass": cmd_bypass,
    "clear-bypass": cmd_clear_bypass,
    "configure": cmd_configure,
    "reset": cmd_reset,
}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in COMMANDS:
        sys.stderr.write(f"usage: gatectl.py {{{'|'.join(sorted(COMMANDS))}}} [args]\n")
        return 1
    return COMMANDS[argv[1]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
