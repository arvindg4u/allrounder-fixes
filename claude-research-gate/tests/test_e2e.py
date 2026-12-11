#!/usr/bin/env python3
"""End-to-end simulation of the research-gate hook lifecycle.

Drives ``scripts/gate.py`` exactly the way Claude Code would: a fresh process per
hook event, the event JSON on stdin, and the exit code as the verdict
(0 = allow, 2 = block). Uses a throwaway ``RESEARCH_GATE_HOME`` so nothing real
is touched.

Run: python3 tests/test_e2e.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "scripts" / "gate.py"


def run(command: str, payload: dict, home: str) -> tuple[int, str, str]:
    env = dict(os.environ, RESEARCH_GATE_HOME=home)
    proc = subprocess.run(
        [sys.executable, str(GATE), command],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=env,
    )
    return proc.returncode, proc.stdout, proc.stderr


def payload(session: str, **extra) -> dict:
    base = {"session_id": session, "cwd": "/tmp/project", "hook_event_name": "PreToolUse"}
    base.update(extra)
    return base


CHECKS: list[tuple[str, bool]] = []


def check(name: str, condition: bool) -> None:
    CHECKS.append((name, condition))
    print(f"{'PASS' if condition else 'FAIL'}  {name}")


def main() -> int:
    with tempfile.TemporaryDirectory() as home:
        session = "e2e-session"

        # --- 1. No first-run free pass: the very first mutation is gated ---
        code, _, _ = run("arm", payload(session), home)
        check("arm on a fresh install exits 0", code == 0)
        code, _, err = run(
            "gate",
            payload(session, tool_name="Write", tool_input={"file_path": "/tmp/project/a.py"}),
            home,
        )
        check("first-ever mutation is blocked (no free pass)", code == 2)
        check("refusal explains the next step on stderr", "BLOCKED by the research-gate" in err)

        # --- 2. A normal turn: block, research, allow ----------------------
        run("arm", payload(session), home)
        code, _, err = run(
            "gate",
            payload(session, tool_name="Write", tool_input={"file_path": "/tmp/project/b.py"}),
            home,
        )
        check("un-researched Write is blocked (exit 2)", code == 2)
        check("refusal explains the next step on stderr", "BLOCKED by the research-gate" in err)

        # A read-only Bash command is never blocked.
        code, _, _ = run("gate", payload(session, tool_name="Bash", tool_input={"command": "ls -la"}), home)
        check("read-only Bash passes", code == 0)

        # A docs/media write is never blocked.
        code, _, _ = run(
            "gate",
            payload(session, tool_name="Write", tool_input={"file_path": "/tmp/project/README.md"}),
            home,
        )
        check("documentation write passes", code == 0)

        # Recording a research tool satisfies the turn.
        code, _, _ = run(
            "track",
            payload(session, hook_event_name="PostToolUse", tool_name="WebFetch", tool_input={"url": "https://x"}),
            home,
        )
        check("track exits 0", code == 0)
        code, _, _ = run(
            "gate",
            payload(session, tool_name="Write", tool_input={"file_path": "/tmp/project/b.py"}),
            home,
        )
        check("Write is allowed after a lookup", code == 0)

        # --- 3. A new turn re-arms the gate --------------------------------
        run("arm", payload(session), home)
        code, _, _ = run(
            "gate",
            payload(session, tool_name="Edit", tool_input={"file_path": "/tmp/project/b.py"}),
            home,
        )
        check("a new turn re-arms and blocks again", code == 2)

        # --- 4. Fail-open after max_blocks ---------------------------------
        home2 = tempfile.mkdtemp()
        session2 = "fail-open-session"
        run("arm", payload(session2), home2)
        run("arm", payload(session2), home2)  # clear the first-run free pass
        results = [
            run(
                "gate",
                payload(session2, tool_name="Bash", tool_input={"command": "rm -rf /tmp/x"}),
                home2,
            )[0]
            for _ in range(5)
        ]
        check("first four mutating calls are blocked", results[:4] == [2, 2, 2, 2])
        check("the fifth call fails open", results[4] == 0)

        # --- 5. Bypass overrides the gate ----------------------------------
        home3 = tempfile.mkdtemp()
        session3 = "bypass-session"
        gatectl = ROOT / "scripts" / "gatectl.py"
        subprocess.run(
            [sys.executable, str(gatectl), "bypass", "30", "e2e"],
            env=dict(os.environ, RESEARCH_GATE_HOME=home3),
            capture_output=True,
        )
        code, _, _ = run(
            "gate",
            payload(session3, tool_name="Write", tool_input={"file_path": "/tmp/project/c.py"}),
            home3,
        )
        check("bypass allows a mutation without a lookup", code == 0)

        # --- 6. Audit log records decisions --------------------------------
        audit = Path(home) / "audit.log"
        check("audit log is written", audit.is_file() and audit.stat().st_size > 0)

        # --- 7. Periodic interval re-arm (long autonomous turn) ------------
        home4 = tempfile.mkdtemp()
        session4 = "interval-session"
        run("arm", payload(session4), home4)
        run(
            "track",
            payload(session4, hook_event_name="PostToolUse", tool_name="WebFetch", tool_input={"url": "https://x"}),
            home4,
        )
        code, _, _ = run(
            "gate",
            payload(session4, tool_name="Write", tool_input={"file_path": "/tmp/project/d.py"}),
            home4,
        )
        check("Write allowed right after a lookup", code == 0)

        # Backdate the last lookup so the 300s interval has elapsed (epoch 1 = long ago).
        state_file = Path(home4) / "sessions" / f"{session4}.json"
        state = json.loads(state_file.read_text())
        state["last_research"] = 1.0
        state_file.write_text(json.dumps(state))

        code, out, _ = run(
            "track",
            payload(session4, hook_event_name="PostToolUse", tool_name="Read", tool_input={"file_path": "/tmp/project/d.py"}),
            home4,
        )
        check("post-tool tick runs cleanly", code == 0)
        try:
            nudged = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        except Exception:
            nudged = ""
        check("interval tick injects a research nudge into context", "RESEARCH-GATE periodic" in nudged)

        code, _, err = run(
            "gate",
            payload(session4, tool_name="Write", tool_input={"file_path": "/tmp/project/d.py"}),
            home4,
        )
        check("mutations re-arm after the interval elapses", code == 2)

        # --- 8. Long turn with NO research at all still gets nudged -------
        home5 = tempfile.mkdtemp()
        session5 = "no-research-session"
        run("arm", payload(session5), home5)  # anchors last_activity to now
        state_file = Path(home5) / "sessions" / f"{session5}.json"
        state = json.loads(state_file.read_text())
        state["turn_start"] = 1.0  # simulate a turn started ~forever ago, no lookup ever
        state["last_research"] = 0.0
        state_file.write_text(json.dumps(state))
        code, out, _ = run(
            "track",
            payload(session5, hook_event_name="PostToolUse", tool_name="Read", tool_input={"file_path": "/tmp/x/a.py"}),
            home5,
        )
        try:
            nudged = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        except Exception:
            nudged = ""
        check("a long turn with no lookup is nudged", code == 0 and "RESEARCH-GATE periodic" in nudged)
        code, _, _ = run(
            "gate",
            payload(session5, tool_name="Bash", tool_input={"command": "rm -rf build"}),
            home5,
        )
        check("a long turn with no lookup blocks mutations", code == 2)

    failed = [name for name, ok in CHECKS if not ok]
    print()
    print(f"{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
