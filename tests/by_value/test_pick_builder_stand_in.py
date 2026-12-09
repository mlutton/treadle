"""The stand-in builder, run as a process from a support folder in a temporary place, steered by a file beside it.

Every process gets an environment built by `treadle.core.ledger.git_environment`. Nothing is written outside
the test's own temporary folder.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import ledger, pick_builder  # noqa: E402

SOURCE = ROOT / "tests" / "data" / "pick-stand-ins" / "builder.py"
NOTICE = "Shuttle notice, version 3"
PREFIX = "Write your statement as one JSON file at this exact path: "
BODY = {"summary": "Done.", "evidence": ["the file is there"], "remaining_work": []}


class StandIn(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()
        support = self.base / "support"
        self.place = self.base / "place"
        for folder in (support, self.place, self.base / "records"):
            folder.mkdir()
        self.script = support / "builder.py"
        shutil.copyfile(SOURCE, self.script)
        self.steering = support / "builder-steering.json"
        self.target = self.base / "records" / "builder.statement"
        self.marker = self.place / "built.txt"

    def steer(self, statement=BODY, exit_code=0, write_marker=True, raw=None):
        made = {"statement": statement, "exit_code": exit_code, "write_marker": write_marker}
        self.steering.write_text(json.dumps(made) if raw is None else raw, encoding="utf-8")

    def run_it(self, stdin=None):
        if stdin is None:
            stdin = f"Task: do it.\n\n{NOTICE}\n\n{PREFIX}{self.target}\n"
        return subprocess.run(
            [sys.executable, "-B", str(self.script)], input=stdin, text=True, cwd=self.place,
            env=ledger.git_environment(os.environ, os.devnull), capture_output=True, timeout=60,
        )

    def written(self):
        return json.loads(self.target.read_text(encoding="utf-8")) if self.target.exists() else None

    def assertNothingWritten(self, done):
        self.assertEqual(done.returncode, 3, done.stderr)
        self.assertEqual((self.target.exists(), self.marker.exists()), (False, False))

    def test_pick_builder_stand_in_writes_the_statement_and_the_marker(self):
        self.steer()
        done = self.run_it()
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(self.written(), BODY)
        self.assertEqual(self.marker.read_bytes(), b"built\n")
        self.assertEqual(sorted(self.written()), sorted(field["name"] for field in pick_builder.builder_shape()["fields"]))

    def test_pick_builder_stand_in_exits_with_the_steered_code(self):
        self.steer(exit_code=7)
        self.assertEqual(self.run_it().returncode, 7)
        self.assertEqual(self.written(), BODY)

    def test_pick_builder_stand_in_leaves_out_what_it_is_steered_to_leave_out(self):
        self.steer(statement=None, write_marker=False)
        self.assertEqual(self.run_it().returncode, 0)
        self.assertEqual((self.target.exists(), self.marker.exists()), (False, False))

    def test_pick_builder_stand_in_reads_only_the_appended_notice(self):
        decoy = self.base / "decoy"
        self.steer()
        done = self.run_it(f"{NOTICE}\n{PREFIX}{decoy}\n{PREFIX}{decoy}\n\n{NOTICE}\n{PREFIX}{self.target}\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.written(), decoy.exists()), (BODY, False))

    def test_pick_builder_stand_in_refuses_a_notice_it_cannot_read(self):
        self.steer()
        bad = {
            "no notice": "just an instruction\n",
            "two path lines": f"{NOTICE}\n{PREFIX}{self.target}\n{PREFIX}{self.base / 'other'}\n",
            "relative path": f"{NOTICE}\n{PREFIX}records/builder.statement\n",
            "other notice version": f"Shuttle notice, version 2\n{PREFIX}{self.target}\n",
        }
        for what, stdin in bad.items():
            with self.subTest(what):
                self.assertNothingWritten(self.run_it(stdin))

    def test_pick_builder_stand_in_refuses_a_steering_it_cannot_read(self):
        good = {"statement": BODY, "exit_code": 0, "write_marker": True}
        bad = {
            "not json": "{",
            "not an object": "[]",
            "a key missing": json.dumps({"statement": BODY, "exit_code": 0}),
            "a key too many": json.dumps({**good, "extra": 1}),
            "statement is a list": json.dumps({**good, "statement": []}),
            "exit code is true": json.dumps({**good, "exit_code": True}),
            "exit code above 125": json.dumps({**good, "exit_code": 126}),
            "marker is a number": json.dumps({**good, "write_marker": 1}),
        }
        for what, raw in bad.items():
            with self.subTest(what):
                self.steer(raw=raw)
                self.assertNothingWritten(self.run_it())

    def test_pick_builder_stand_in_refuses_with_no_steering_file(self):
        self.assertNothingWritten(self.run_it())


if __name__ == "__main__":
    unittest.main()
