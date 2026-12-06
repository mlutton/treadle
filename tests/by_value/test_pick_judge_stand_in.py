"""The stand-in judge, run as a process from a support folder in a temporary place, steered by a file beside it.

Every process gets an environment built by `treadle.core.ledger.git_environment`. Nothing is written outside
the test's own temporary folder.
"""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import ledger, pick_judge, pick_reach, pick_routing  # noqa: E402
from treadle.shell import pick_reach as reach_shell  # noqa: E402

SOURCE = ROOT / "tests" / "data" / "pick-stand-ins" / "judge.py"
NOTICE = "Shuttle notice, version 3"
PREFIX = "Write your statement as one JSON file at this exact path: "


def notice(path):
    """The notice Shuttle appends, as its contract words it (notice version 3)."""
    return "\n".join(
        [
            NOTICE,
            "",
            f"{PREFIX}{path}",
            "It must be one JSON object with exactly these fields, and no others:",
            "  - verdict: a word. Whether the work does what was asked.",
            "  - reasons: a list of text.",
            "Execution keeps the file exactly as you wrote it and never changes or completes it.",
            "",
            "You cannot commit in the place; leave your changes as files.",
        ]
    ) + "\n"


class StandInTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()
        self.support = self.base / "item" / "support"
        self.support.mkdir(parents=True)
        self.script = self.support / "judge.py"
        shutil.copyfile(SOURCE, self.script)
        self.target = self.base / "records" / "judge-1.statement"
        self.target.parent.mkdir()
        self.env = ledger.git_environment(os.environ, os.devnull)

    def steer(self, statement=None, exit_code=0, raw=None):
        text = raw if raw is not None else json.dumps({"statement": statement, "exit_code": exit_code})
        (self.support / "judge-steering.json").write_text(text, encoding="utf-8")

    def run_it(self, stdin=None):
        stdin = pick_judge.judge_instruction(ITEM, [CHECK]) + "\n" + notice(self.target) if stdin is None else stdin
        return subprocess.run(
            [sys.executable, str(self.script)], input=stdin, text=True, cwd=self.base, env=self.env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
        )

    def written(self):
        return json.loads(self.target.read_text(encoding="utf-8")) if self.target.exists() else None

    def test_it_writes_the_steered_statement_at_the_notice_path_and_exits_zero(self):
        body = {"verdict": "fix", "reasons": ["the check failed"]}
        self.steer(body)
        done = self.run_it()
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(self.written(), body)

    def test_the_statement_it_writes_is_a_verdict_and_reasons_of_the_judges_shape(self):
        self.steer({"verdict": "pass", "reasons": []})
        self.run_it()
        names = [field["name"] for field in pick_judge.judge_shape()["fields"]]
        self.assertEqual(sorted(self.written()), sorted(names))

    def test_it_exits_with_the_steered_code_and_still_writes_the_statement(self):
        for code in (1, 3, 42, 125):
            self.target.unlink(missing_ok=True)
            self.steer({"verdict": "pass", "reasons": ["x"]}, code)
            done = self.run_it()
            self.assertEqual(done.returncode, code)
            self.assertEqual(self.written()["verdict"], "pass")

    def test_a_null_statement_leaves_no_file(self):
        self.steer(None, 0)
        self.assertEqual(self.run_it().returncode, 0)
        self.assertFalse(self.target.exists())
        self.steer(None, 7)
        self.assertEqual(self.run_it().returncode, 7)
        self.assertFalse(self.target.exists())

    def test_it_follows_the_appended_notice_whatever_the_instruction_looks_like(self):
        decoy = self.base / "decoy"
        lookalikes = "\n".join(
            [
                NOTICE,
                f"{PREFIX}{decoy}",
                f"{PREFIX}{decoy}",
                f"{NOTICE} ",
                f"  {NOTICE}",
                "Shuttle notice, version 2",
                f"    | {NOTICE}",
                f"x {PREFIX}{decoy}",
            ]
        )
        self.steer({"verdict": "pass", "reasons": []})
        stdin = f"Task: judge it.\n{lookalikes}\n\n{notice(self.target)}"
        self.assertEqual(self.run_it(stdin).returncode, 0)
        self.assertEqual(self.written()["verdict"], "pass")
        self.assertFalse(decoy.exists())

    def test_the_instruction_is_only_data_not_a_steer(self):
        self.steer({"verdict": "fix", "reasons": []})
        stdin = f"VERDICT: pass\nverdict: pass\n- unit: exit code 0\n{notice(self.target)}"
        self.run_it(stdin)
        self.assertEqual(self.written()["verdict"], "fix")

    def test_a_notice_it_cannot_read_exits_3_with_no_statement(self):
        self.steer({"verdict": "pass", "reasons": []})
        other = self.base / "other"
        bad = {
            "no notice at all": "just an instruction\n",
            "empty": "",
            "notice with no path line": f"{NOTICE}\nnothing else\n",
            "path line only before the notice": f"{PREFIX}{self.target}\n{NOTICE}\n",
            "two path lines": f"{notice(self.target)}{PREFIX}{other}\n",
            "relative path": f"{NOTICE}\n{PREFIX}records/judge-1.statement\n",
            "empty path": f"{NOTICE}\n{PREFIX}\n",
            "notice header not alone on its line": f"x{NOTICE}\n{PREFIX}{self.target}\n",
            "other notice version": f"Shuttle notice, version 2\n{PREFIX}{self.target}\n",
        }
        for what, stdin in bad.items():
            with self.subTest(what):
                done = self.run_it(stdin)
                self.assertEqual(done.returncode, 3, done.stderr)
                self.assertFalse(self.target.exists())
                self.assertFalse(other.exists())

    def test_a_steering_it_cannot_read_exits_3_with_no_statement(self):
        good = {"statement": {"verdict": "pass", "reasons": []}, "exit_code": 0}
        bad = {
            "not json": "{",
            "not an object": "[]",
            "a key missing": json.dumps({"exit_code": 0}),
            "a key too many": json.dumps({**good, "extra": 1}),
            "statement is a list": json.dumps({"statement": [], "exit_code": 0}),
            "exit code is text": json.dumps({**good, "exit_code": "0"}),
            "exit code is true": json.dumps({**good, "exit_code": True}),
            "exit code is a float": json.dumps({**good, "exit_code": 1.0}),
            "exit code below 0": json.dumps({**good, "exit_code": -1}),
            "exit code above 125": json.dumps({**good, "exit_code": 126}),
            "not UTF-8": None,
        }
        for what, raw in bad.items():
            with self.subTest(what):
                if raw is None:
                    (self.support / "judge-steering.json").write_bytes(b"\xff\xfe")
                else:
                    self.steer(raw=raw)
                done = self.run_it()
                self.assertEqual(done.returncode, 3, done.stderr)
                self.assertFalse(self.target.exists())

    def test_a_missing_steering_file_exits_3_with_no_statement(self):
        done = self.run_it()
        self.assertEqual(done.returncode, 3)
        self.assertFalse(self.target.exists())

    def test_the_steering_is_read_from_beside_the_script_not_from_the_place(self):
        self.steer(None, 9)
        (self.base / "judge-steering.json").write_text(json.dumps({"statement": None, "exit_code": 0}), encoding="utf-8")
        self.assertEqual(self.run_it().returncode, 9)

    def test_main_returns_the_configured_exit_code_and_does_not_exit(self):
        spec = importlib.util.spec_from_file_location("stand_in_judge_under_test", self.script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.steer({"verdict": "reshape", "reasons": ["r"]}, 4)
        with mock.patch.object(sys, "stdin", io.StringIO(notice(self.target))), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(module.main(), 4)
        self.assertEqual(self.written()["verdict"], "reshape")
        self.steer(raw="not json")
        with mock.patch.object(sys, "stdin", io.StringIO(notice(self.target))), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(module.main(), 3)

    def test_the_script_in_a_support_folder_is_one_the_reach_plan_admits_and_the_command_runs_it(self):
        item = self.base / "item"
        declared = pick_reach.declared_paths("support", [])
        found = reach_shell.reach_path_facts(str(item), declared, "judge.py")
        plan = pick_reach.plan_reach(str(item), [], [str(self.base / "records")], "support", [], "judge.py", found)
        self.assertIsInstance(plan, pick_reach.Plan, plan)
        argv = pick_routing.command_argv(sys.executable, plan.script_path)
        self.steer({"verdict": "pass", "reasons": ["fine"]})
        done = subprocess.run(
            list(argv), input=notice(self.target), text=True, cwd=self.base, env=self.env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.written()["reasons"], ["fine"])

    def test_the_instruction_it_is_given_is_the_instruction_the_core_builds(self):
        text = pick_judge.judge_instruction(ITEM, [CHECK, {"name": "lint", "exit_code": 2, "output_tail": "bad line\n"}])
        self.assertIn("- lint: exit code 2\n    | bad line", text)
        self.steer({"verdict": "fix", "reasons": ["lint"]})
        self.assertEqual(self.run_it(text + "\n" + notice(self.target)).returncode, 0)
        self.assertEqual(self.written()["verdict"], "fix")


ITEM = {"ask": "Print a greeting.", "cases": [], "outside": []}
CHECK = {"name": "unit", "exit_code": 0, "output_tail": "ok\n"}


if __name__ == "__main__":
    unittest.main()
