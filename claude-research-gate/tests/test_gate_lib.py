"""Unit tests for the research-gate plugin.

Run: python3 -m pytest -q tests/    (or) python3 tests/test_gate_lib.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import gate_lib as gate  # noqa: E402


class TestResearchTools(unittest.TestCase):
    def test_recognises_web_and_mcp_lookups(self) -> None:
        for name in (
            "WebSearch", "WebFetch",
            "mcp__tavily__tavily_search", "mcp__tavily__tavily_extract",
            "mcp__plugin_parallel_parallel-search__web_search",
            "mcp__plugin_parallel_parallel-search__web_fetch",
            "mcp__plugin_parallel_parallel-search__web_research",
            "mcp__context7__resolve-library-id",
            "mcp__context7__query-docs",
            "mcp__aws-mcp__aws___search_documentation",
            "mcp__supabase-study__search_docs",
        ):
            self.assertTrue(gate.is_research_tool(name), name)

    def test_skill_tool_needs_a_research_skill(self) -> None:
        self.assertTrue(gate.is_research_tool("Skill", {"skill": "docs-lookup"}))
        self.assertTrue(gate.is_research_tool("Skill", {"skill": "ecc:deep-research"}))
        self.assertFalse(gate.is_research_tool("Skill", {"skill": "ecc:code-review"}))
        self.assertFalse(gate.is_research_tool("Skill", {}))

    def test_shell_registry_and_github_lookups(self) -> None:
        self.assertTrue(gate.is_research_tool("Bash", {"command": "gh search repos react"}))
        self.assertTrue(gate.is_research_tool("Bash", {"command": "npm view zod version"}))
        self.assertTrue(gate.is_research_tool("Bash", {"command": "pip index versions requests"}))
        self.assertFalse(gate.is_research_tool("Bash", {"command": "ls -la"}))
        # A mutating gh api call is not research.
        self.assertFalse(
            gate.is_research_tool("Bash", {"command": "gh api -X POST /repos/x/y/issues"})
        )

    def test_plain_read_is_not_research(self) -> None:
        for name in ("Read", "Glob", "Grep", "TodoWrite", "AskUserQuestion"):
            self.assertFalse(gate.is_research_tool(name), name)


class TestMutatingTools(unittest.TestCase):
    def test_file_writers_are_gated(self) -> None:
        for name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            self.assertTrue(gate.is_mutating_tool(name, {"file_path": "/x/app.py"}), name)

    def test_doc_and_media_writes_are_exempt(self) -> None:
        for path in ("/x/README.md", "/x/notes.txt", "/x/logo.png", "/x/bundle.lock"):
            self.assertFalse(gate.is_mutating_tool("Write", {"file_path": path}), path)

    def test_orchestration_tools_are_gated(self) -> None:
        for name in ("Agent", "Workflow", "Task"):
            self.assertTrue(gate.is_mutating_tool(name, {}), name)

    def test_shell_mutations(self) -> None:
        for command in (
            "rm -rf build", "mkdir -p src/x", "npm install", "pip install requests",
            "git commit -m x", "git push origin main", "echo hi > out.txt",
            "sed -i s/a/b/ f.txt", "curl -o f.txt https://example.com",
            "docker build .", "kubectl apply -f x.yaml", "aws s3 rm s3://b/k",
        ):
            self.assertTrue(gate.is_mutating_tool("Bash", {"command": command}), command)

    def test_shell_reads_allowed(self) -> None:
        for command in (
            "ls -la", "cat package.json", "git status", "git diff", "rg foo src",
            "ls -la 2>/dev/null", "find . -name '*.ts'", "docker ps", "npm ls",
        ):
            self.assertFalse(gate.is_mutating_tool("Bash", {"command": command}), command)

    def test_mcp_mutation_heuristics(self) -> None:
        self.assertTrue(gate.is_mutating_tool("mcp__aws-mcp__aws___put_object", {}))
        self.assertTrue(gate.is_mutating_tool("mcp__supabase-study__apply_migration", {}))
        self.assertTrue(gate.is_mutating_tool("mcp__aws-mcp__aws___call_aws", {}))
        self.assertTrue(gate.is_mutating_tool("mcp__aws-mcp__aws___run_script", {}))
        self.assertFalse(gate.is_mutating_tool("mcp__aws-mcp__aws___get_presigned_url", {}))
        self.assertFalse(gate.is_mutating_tool("mcp__supabase-study__list_tables", {}))
        self.assertFalse(gate.is_mutating_tool("mcp__supabase-study__get_project", {}))

    def test_outbound_comms_are_exempt(self) -> None:
        # Sending a chat message is not implementing a change; never gate it.
        self.assertFalse(gate.is_mutating_tool("mcp__plugin_telegram_telegram__reply", {}))
        self.assertFalse(gate.is_mutating_tool("mcp__plugin_telegram_telegram__edit_message", {}))

    def test_research_tools_are_never_mutations(self) -> None:
        for name in ("WebSearch", "mcp__tavily__tavily_search", "mcp__aws-mcp__aws___search_documentation"):
            self.assertFalse(gate.is_mutating_tool(name, {}), name)


class TestConfigAndState(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_roundtrip_preserves_unknown_keys(self) -> None:
        config, existed = gate.load_config(self.base)
        self.assertFalse(existed)
        config["my_custom_key"] = {"nested": True}
        config["max_blocks"] = 7
        gate.save_config(config, self.base)
        reloaded, existed2 = gate.load_config(self.base)
        self.assertTrue(existed2)
        self.assertEqual(reloaded["my_custom_key"], {"nested": True})
        self.assertEqual(reloaded["max_blocks"], 7)

    def test_turn_scoping(self) -> None:
        config, _ = gate.load_config(self.base)
        state = gate.load_state("s1", self.base)
        state["turn"] = 2
        self.assertFalse(gate.is_satisfied(state, config))
        state["satisfied_turn"] = 2
        self.assertTrue(gate.is_satisfied(state, config))
        # A new turn re-arms in "turn" scope.
        state["turn"] = 3
        self.assertFalse(gate.is_satisfied(state, config))

    def test_session_scope_survives_new_turns(self) -> None:
        config, _ = gate.load_config(self.base)
        config["scope"] = "session"
        state = gate.load_state("s1", self.base)
        state["turn"] = 5
        state["satisfied_turn"] = 2
        self.assertTrue(gate.is_satisfied(state, config))

    def test_block_counter_and_bypass(self) -> None:
        config, _ = gate.load_config(self.base)
        state = gate.load_state("s1", self.base)
        state["turn"] = 1
        self.assertEqual(gate.blocks_this_turn(state), 0)
        gate.add_block(state)
        gate.add_block(state)
        self.assertEqual(gate.blocks_this_turn(state), 2)
        self.assertFalse(gate.bypass_active(config, now=1000.0))
        config["bypass_until"] = 2000.0
        self.assertTrue(gate.bypass_active(config, now=1000.0))
        self.assertFalse(gate.bypass_active(config, now=3000.0))

    def test_bypass_via_gatectl(self) -> None:
        import gatectl

        self.base.mkdir(parents=True, exist_ok=True)
        # Point the gate at the temp home and drive the CLI.
        import os

        os.environ["RESEARCH_GATE_HOME"] = str(self.base)
        try:
            self.assertEqual(gatectl.cmd_bypass(["bypass", "5", "testing"]), 0)
            config, _ = gate.load_config()
            self.assertTrue(gate.bypass_active(config))
            self.assertEqual(gatectl.cmd_clear_bypass(["clear-bypass"]), 0)
            self.assertFalse(gate.bypass_active(gate.load_config()[0]))
            self.assertEqual(gatectl.cmd_configure(["configure", "max_blocks=9"]), 0)
            self.assertEqual(gate.load_config()[0]["max_blocks"], 9)
            self.assertEqual(gatectl.cmd_configure(["configure", "nope=1"]), 1)
        finally:
            os.environ.pop("RESEARCH_GATE_HOME", None)


class TestIntervalRearm(unittest.TestCase):
    def _cfg(self, **over):
        config, _ = gate.load_config()
        config.update(over)
        return config

    def test_interval_disabled_by_default_zero(self) -> None:
        config = self._cfg(interval_seconds=0)
        state = {"turn": 1, "satisfied_turn": 1, "last_research": 0}
        self.assertFalse(gate.interval_elapsed(state, config, now=10_000))
        self.assertTrue(gate.is_satisfied(state, config))

    def test_fresh_lookup_is_satisfied_stale_is_not(self) -> None:
        import time

        config = self._cfg(interval_seconds=300)
        fresh = {"turn": 1, "satisfied_turn": 1, "last_research": time.time()}
        stale = {"turn": 1, "satisfied_turn": 1, "last_research": time.time() - 400}
        self.assertTrue(gate.is_satisfied(fresh, config))
        self.assertFalse(gate.is_satisfied(stale, config))
        # Boundary: 299s is fine, 300s re-arms.
        self.assertFalse(gate.interval_elapsed({"last_research": 1000.0}, config, now=1000.0 + 299))
        self.assertTrue(gate.interval_elapsed({"last_research": 1000.0}, config, now=1000.0 + 300))

    def test_work_label(self) -> None:
        self.assertEqual(gate.work_label_of({"file_path": "/a/b/design.py"}), "design.py")
        self.assertEqual(gate.work_label_of({}, "/home/u/myproject"), "myproject")
        self.assertEqual(gate.work_label_of(None), "")

    def test_interval_nudge_mentions_work_and_interval(self) -> None:
        message = gate.interval_nudge("design.py", 320, 300)
        self.assertIn("design.py", message)
        self.assertIn("5 minute", message)
        self.assertIn("WebFetch", message)


class TestMessages(unittest.TestCase):
    def test_refusal_names_tool_and_next_step(self) -> None:
        message = gate.refusal_message("Write", 3)
        self.assertIn("write", message)
        self.assertIn("3 attempt(s)", message)
        self.assertIn("WebFetch", message)

    def test_refusal_announces_fail_open(self) -> None:
        self.assertIn("failing open", gate.refusal_message("Bash", 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
