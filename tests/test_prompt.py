import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "launchers/bin/dogwatch-prompt"

# Answers from a JSON state file and logs each call, one JSON line per call.
FAKE_HERDR = """#!{python}
import json, sys
from pathlib import Path
here = Path(__file__).parent
state = json.loads((here / "state.json").read_text())
with (here / "calls.log").open("a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
command = sys.argv[1:3]
if command == ["agent", "get"]:
    agent = state["agents"].get(sys.argv[3])
    if agent is None:
        sys.exit("agent_not_found")
    print(json.dumps({{"result": {{"type": "agent_info", "agent": agent}}}}))
elif command == ["agent", "prompt"] and state.get("prompt_error"):
    sys.exit(state["prompt_error"])
"""


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        herdr = self.dir / "herdr"
        herdr.write_text(FAKE_HERDR.format(python=sys.executable))
        herdr.chmod(0o755)
        self.target = {"agent": "claude", "agent_session": {"value": "s1"}, "name": "lead",
                       "pane_id": "w:p2", "focused": False, "agent_status": "idle"}
        self.write_state()
        self.env = {**os.environ, "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}",
                    "HERDR_PANE_ID": "w:p1"}

    def write_state(self, prompt_error=None):
        sender = {"agent": "claude", "name": "dev", "pane_id": "w:p1", "focused": False}
        agents = {"lead": self.target, "w:p2": self.target, "w:p1": sender}
        temporary = self.dir / "state.tmp"
        temporary.write_text(json.dumps({"agents": agents, "prompt_error": prompt_error}))
        temporary.replace(self.dir / "state.json")

    def calls(self, command=None):
        path = self.dir / "calls.log"
        lines = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [line for line in lines if command is None or line[:2] == command]

    def run_prompt(self, *args):
        return subprocess.run([str(WRAPPER), *args], env=self.env, capture_output=True,
                              text=True, timeout=10)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.1)
        return False

    def test_unfocused_target_is_prompted_directly(self):
        result = self.run_prompt("lead", "PR 2 is ready")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(["agent", "prompt"]), [["agent", "prompt", "lead", "PR 2 is ready"]])
        self.assertEqual(self.calls(["notification", "show"]), [])

    def test_direct_prompt_errors_reach_the_caller(self):
        self.write_state(prompt_error="agent_blocked")
        result = self.run_prompt("lead", "hello")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("agent_blocked", result.stderr)

    def test_focused_target_is_held_until_the_user_leaves(self):
        self.target["focused"] = True
        self.write_state()
        result = self.run_prompt("lead", "PR 2 is ready")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Held", result.stdout)
        notices = self.calls(["notification", "show"])
        self.assertEqual(len(notices), 1)
        self.assertIn("lead", notices[0][2])
        self.assertIn("From dev", notices[0][4])
        time.sleep(1.5)
        self.assertEqual(self.calls(["agent", "prompt"]), [])

        self.target["focused"] = False
        self.write_state()
        self.assertTrue(self.wait_for(lambda: self.calls(["agent", "prompt"])))
        self.assertEqual(self.calls(["agent", "prompt"]), [["agent", "prompt", "w:p2", "PR 2 is ready"]])

    def test_held_prompt_is_dropped_when_the_agent_changes(self):
        self.target["focused"] = True
        self.write_state()
        self.assertEqual(self.run_prompt("lead", "hello").returncode, 0)
        self.target.update(focused=False, agent_session={"value": "s2"})
        self.write_state()
        self.assertTrue(self.wait_for(lambda: len(self.calls(["notification", "show"])) == 2))
        self.assertIn("dropped", self.calls(["notification", "show"])[1][2])
        self.assertEqual(self.calls(["agent", "prompt"]), [])

    def test_unknown_target_and_bad_usage_fail(self):
        result = self.run_prompt("nobody", "hello")
        self.assertEqual(result.returncode, 1)
        self.assertIn("agent_not_found", result.stderr)
        for args in ((), ("lead",), ("lead", "a", "b"), ("--wait", "x")):
            with self.subTest(args=args):
                self.assertNotEqual(self.run_prompt(*args).returncode, 0)
        self.assertEqual(self.calls(["agent", "prompt"]), [])


if __name__ == "__main__":
    unittest.main()
