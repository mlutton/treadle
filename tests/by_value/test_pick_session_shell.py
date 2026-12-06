"""The pick session on real disk, with real processes for the line's lock. Every ledger and state folder is made in a temporary folder."""

import dataclasses
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from treadle.core import inflight as inflight_core
from treadle.core import ledger as ledger_core
from treadle.shell.inflight import InFlightRefused, LineHeld, LineOpen, Pick
from treadle.shell.ledger import FormRefused, Ledger, LedgerDamaged, Settings, WriteFailed, WriteRefused
from treadle.shell.pick_session import (
    PickSession,
    append_running,
    exit_for_start_error,
    finish_pick,
    start_pick,
)

ROOT = Path(__file__).resolve().parents[2]
REPO = "repo:someone/project"
LINE = "repo:someone/project#12"
OTHER = "repo:someone/project#13"

# The first process: opens the ledger, starts a pick, says so, then waits until its input closes.
CHILD = """
import json, sys
from pathlib import Path
from treadle.shell.ledger import Ledger, Settings
from treadle.shell.pick_session import start_pick
a = json.loads(sys.argv[1])
ledger = Ledger.open(Settings(Path(a["ledger"]), Path(a["state"])), checkout=Path(a["checkout"]), git_ceiling=Path(a["root"]))
session = start_pick(ledger, Path(a["state"]), a["pick"], "item-1", a["repo"], a["line"], {"ask": "x"})
print("started", flush=True)
sys.stdin.read()
"""


def git(folder, *args):
    return subprocess.run(
        ["git", *args], cwd=folder, env=ledger_core.git_environment(os.environ, os.devnull),
        check=True, capture_output=True, text=True,
    ).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir()
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        self.ledger = Ledger.open(Settings(self.root / "ledger", self.state), checkout=self.checkout, git_ceiling=self.root)
        self.children = []
        self.addCleanup(self._stop_children)

    def _stop_children(self):
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.wait()
            for stream in (child.stdin, child.stdout, child.stderr):
                if stream:
                    stream.close()

    def spawn(self, pick, line=LINE):
        args = json.dumps(
            dict(ledger=str(self.root / "ledger"), state=str(self.state), checkout=str(self.checkout),
                 root=str(self.root), pick=pick, repo=REPO, line=line)
        )
        child = subprocess.Popen(
            [sys.executable, "-c", CHILD, args], cwd=ROOT,
            env={**ledger_core.git_environment(os.environ, os.devnull), "PYTHONPATH": str(ROOT)},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.children.append(child)
        said = child.stdout.readline()
        self.assertEqual(said.strip(), "started", child.stderr.read() if child.poll() is not None else "")
        return child

    def start(self, pick, line=LINE):
        session = start_pick(self.ledger, self.state, pick, "item-1", REPO, line, {"ask": "x"})
        self.addCleanup(session.pick.release)
        return session

    def head(self):
        return git(self.ledger.path, "rev-parse", "HEAD")

    def states(self, pick):
        return [line["state"] for line in self.ledger.lines(pick)]

    def lock_path(self):
        return self.state / "locks" / inflight_core.lock_file_name(LINE)


class StartTests(Base):
    def test_pick_session_a_free_line_and_a_fresh_id_start_in_one_commit(self):
        before = self.head()
        with self.start("first") as session:
            self.assertIsInstance(session, PickSession)
            self.assertEqual((session.pick.pick, session.abandoned), ("first", ()))
            self.assertEqual(self.states("first"), ["started"])
            self.assertEqual(self.ledger.item("first"), {"ask": "x"})
            self.assertEqual(git(self.ledger.path, "rev-list", "--count", f"{before}..HEAD"), "1")

    def test_pick_session_an_invalid_generated_id_is_refused_before_anything_is_taken(self):
        before = self.head()
        for bad in ("", "-x", "A", "x" * 65, "a_b"):
            with self.subTest(bad=bad):
                with self.assertRaises(FormRefused) as caught:
                    start_pick(self.ledger, self.state, bad, "item-1", REPO, LINE, {"ask": "x"})
                self.assertEqual(caught.exception.code, "invalid_pick_id")
                self.assertEqual(exit_for_start_error(caught.exception), 4)
        self.assertEqual((self.head(), self.ledger.picks()), (before, []))
        self.assertFalse(self.lock_path().exists())  # the lock was never set up

    def test_pick_session_another_process_holding_the_line_refuses_with_no_new_state(self):
        child = self.spawn("first")
        before = self.head()
        with self.assertRaises(LineOpen) as caught:
            self.start("second")
        self.assertEqual(exit_for_start_error(caught.exception), 3)
        self.assertEqual((self.head(), self.ledger.picks()), (before, ["first"]))
        child.stdin.close()
        child.wait()

    def test_pick_session_a_free_lock_with_a_line_that_awaits_a_ruling_is_held(self):
        with self.start("first") as session:
            finish_pick(session, {"result": "x"}, "ejected")
        before = self.head()
        with self.assertRaises(LineHeld) as caught:
            self.start("second")
        self.assertEqual(exit_for_start_error(caught.exception), 3)
        self.assertEqual((self.head(), self.ledger.picks()), (before, ["first"]))

    def test_pick_session_a_lock_that_cannot_be_set_up_is_refused(self):
        (self.state / "locks").write_text("not a folder")
        before = self.head()
        with self.assertRaises(InFlightRefused) as caught:
            self.start("first")
        self.assertEqual(exit_for_start_error(caught.exception), 3)
        self.assertEqual((self.head(), self.ledger.picks()), (before, []))

    def test_pick_session_damaged_history_is_a_ledger_failure_with_no_new_state(self):
        folder = self.ledger.path / "picks" / "broken"
        folder.mkdir(parents=True)
        (folder / "lines.jsonl").write_text("this is not json\n")
        git(self.ledger.path, "add", "--all")
        git(self.ledger.path, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "damage")
        before = self.head()
        with self.assertRaises(LedgerDamaged) as caught:
            self.start("first")
        self.assertEqual(exit_for_start_error(caught.exception), 4)
        self.assertEqual(self.head(), before)
        self.assertFalse((self.ledger.path / "picks" / "first").exists())

    def test_pick_session_unreadable_history_is_a_ledger_failure_with_no_new_state(self):
        hidden = self.ledger.path / ".git-hidden"
        (self.ledger.path / ".git").rename(hidden)
        try:
            with self.assertRaises(WriteFailed) as caught:
                self.start("first")
            self.assertEqual(exit_for_start_error(caught.exception), 4)
        finally:
            hidden.rename(self.ledger.path / ".git")
        self.assertEqual(self.ledger.picks(), [])

    def test_pick_session_an_occupied_id_reaches_the_caller_unchanged_and_rolls_the_abandonment_back(self):
        with self.start("taken", line=OTHER) as session:
            finish_pick(session, {"result": "x"}, "pass")
        self.start("old").pick.release()  # started on LINE, never ended, its lock let go: abandoned by the next start
        before = self.head()
        with self.assertRaises(WriteRefused) as caught:
            self.start("taken")
        self.assertEqual((caught.exception.code, str(caught.exception)), ("pick_exists", "pick already exists: taken"))
        self.assertEqual(exit_for_start_error(caught.exception), 4)
        self.assertEqual((self.head(), self.states("old")), (before, ["started"]))
        self.assertEqual(self.states("taken"), ["started", "ended"])
        with self.start("fresh") as session:  # the lock was let go, and the line still starts
            self.assertEqual(session.abandoned, ("old",))

    def test_pick_session_other_failures_exit_four(self):
        self.assertEqual(exit_for_start_error(RuntimeError("x")), 4)
        self.assertEqual(exit_for_start_error(WriteFailed("x")), 4)
        self.assertEqual((exit_for_start_error(LineOpen("x")), exit_for_start_error(LineHeld("x"))), (3, 3))
        self.assertEqual(exit_for_start_error(InFlightRefused("x")), 3)


class TwoProcessTests(Base):
    def test_pick_session_a_killed_first_process_is_abandoned_in_the_next_start(self):
        child = self.spawn("first")
        with self.assertRaises(LineOpen):
            self.start("second")
        self.assertEqual(self.ledger.picks(), ["first"])
        child.send_signal(signal.SIGKILL)
        child.wait()
        self.assertEqual(self.states("first"), ["started"])  # the ledger alone cannot tell
        with self.start("second") as session:
            self.assertEqual(session.abandoned, ("first",))
            self.assertEqual(self.states("first"), ["started", "abandoned"])  # committed before the next work
            self.assertEqual(self.states("second"), ["started"])
            start_commit = git(self.ledger.path, "log", "-1", "--format=%s")
        self.assertEqual(start_commit, "start second")  # abandonment and start are one commit


class UpdateTests(Base):
    def test_pick_session_running_lines_then_one_atomic_final_write(self):
        with self.start("first") as session:
            append_running(session, {"phase": "steps"})
            append_running(session, {"phase": "checks"})
            self.assertEqual(self.states("first"), ["started", "running", "running"])
            self.assertEqual(self.ledger.lines("first")[1]["phase"], "steps")
            before = self.head()
            self.assertIsNone(finish_pick(session, {"result": "x"}, "pass"))
            self.assertEqual(git(self.ledger.path, "rev-list", "--count", f"{before}..HEAD"), "1")
            self.assertEqual(git(self.ledger.path, "show", "--name-only", "--format=", "HEAD").splitlines(),
                             ["picks/first/lines.jsonl", "picks/first/outcome.json"])
            self.assertEqual(self.ledger.outcome("first"), {"result": "x"})
            self.assertEqual(self.ledger.state("first")["ending"], "pass")
            self.assertEqual(self.lock_path().exists(), True)
            with self.assertRaises(LineOpen):  # the lock is still taken: the line refuses
                self.start("second")
        # closed: the lock is let go and the finished line is free
        with self.start("second"):
            pass

    def test_pick_session_ending_is_terminal(self):
        with self.start("first") as session:
            finish_pick(session, {"result": "x"}, "pass")
            before = self.head()
            for write in (lambda: append_running(session, {"a": 1}), lambda: finish_pick(session, {"r": 2}, "pass")):
                with self.assertRaises(WriteRefused) as caught:
                    write()
                self.assertEqual(caught.exception.code, "invalid_pick_update")
            self.assertEqual(self.head(), before)

    def test_pick_session_a_value_that_is_not_the_live_session_is_refused(self):
        with self.start("first") as session:
            before = self.head()
            for stranger in (None, session.pick, "first"):
                with self.subTest(stranger=stranger):
                    with self.assertRaises(WriteRefused) as caught:
                        append_running(stranger, {"a": 1})
                    self.assertEqual(caught.exception.code, "invalid_pick_update")
            self.assertEqual(self.head(), before)

    def test_pick_session_another_pick_is_refused(self):
        with self.start("first") as session:
            impostor = Pick("someone-else", LINE, (), os.dup(0))
            self.addCleanup(impostor.release)
            fake = dataclasses.replace(session, pick=impostor)
            before = self.head()
            with self.assertRaises(WriteRefused) as caught:
                append_running(fake, {"a": 1})
            self.assertEqual(caught.exception.code, "invalid_pick_update")
            self.assertEqual(self.head(), before)

    def test_pick_session_a_lock_no_longer_taken_is_refused(self):
        with self.start("first") as session:
            os.unlink(self.lock_path())  # removed under it
            before = self.head()
            with self.assertRaises(WriteRefused) as caught:
                finish_pick(session, {"r": 1}, "pass")
            self.assertEqual(caught.exception.code, "invalid_pick_update")
            self.assertIn("lock", str(caught.exception))
            self.assertEqual((self.head(), self.states("first")), (before, ["started"]))
        with self.start("second") as second:  # a closed session's lock is let go too
            pass
        with self.assertRaises(WriteRefused):
            append_running(second, {"a": 1})

    def test_pick_session_a_running_line_may_not_name_its_own_state(self):
        with self.start("first") as session:
            before = self.head()
            with self.assertRaises(FormRefused) as caught:
                append_running(session, {"state": "ended"})
            self.assertEqual(caught.exception.code, "invalid_running_line")
            self.assertEqual(self.head(), before)

    def test_pick_session_a_failed_commit_leaves_the_prior_state_and_the_session_usable(self):
        with self.start("first") as session:
            append_running(session, {"phase": "steps"})
            before = self.head()
            for write in (
                lambda: append_running(session, {"phase": "checks"}),
                lambda: finish_pick(session, {"result": "x"}, "pass"),
            ):
                with mock.patch.object(Ledger, "_commit", side_effect=OSError("disk full")):
                    with self.assertRaises(WriteFailed):
                        write()
                self.assertEqual((self.head(), self.states("first")), (before, ["started", "running"]))
                self.assertIsNone(self.ledger.outcome("first"))
            finish_pick(session, {"result": "x"}, "pass")
            self.assertEqual(self.states("first"), ["started", "running", "ended"])

    def test_pick_session_a_failed_start_commit_leaves_no_pick_and_no_lock(self):
        before = self.head()
        with mock.patch.object(Ledger, "_commit", side_effect=OSError("disk full")):
            with self.assertRaises(WriteFailed) as caught:
                self.start("first")
        self.assertEqual(exit_for_start_error(caught.exception), 4)
        self.assertEqual((self.head(), self.ledger.picks()), (before, []))
        with self.start("first"):  # the lock was let go
            pass

    def test_pick_session_an_outcome_that_cannot_be_written_leaves_no_ended_line(self):
        with self.start("first") as session:
            with self.ledger.write("early outcome") as tx:  # an outcome is written once; make it exist
                tx.write_outcome("first", {"early": True})
            outcome_commit = self.head()
            with self.assertRaises(WriteRefused):
                finish_pick(session, {"r": 1}, "pass")
            self.assertEqual((self.head(), self.states("first")), (outcome_commit, ["started"]))
            self.assertEqual(self.ledger.outcome("first"), {"early": True})


if __name__ == "__main__":
    unittest.main()
