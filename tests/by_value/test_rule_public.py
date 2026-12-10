"""The public `rule` command, run as a process with a pseudo-terminal the test opens, after picks run on the stand-in
Shuttle. Every ledger here is made by the test in its own temporary folder; no other ledger is named."""

import dataclasses
import hashlib
import json
import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/by_value"))

import pick_harness as harness  # noqa: E402
import test_pick_command_public as public  # noqa: E402
import test_pick_fix_public as fix  # noqa: E402

from treadle.shell import inflight  # noqa: E402

RULER = "the owner"


def held_runs(verdict):
    """The step, the check and a judge that says `verdict`: with `reshape` or `cannot_rule` the line is held."""
    return [fix.ran(), fix.ran(), public.judged(verdict, ["why"])]


class Base(fix.Base):
    def environ(self, **changes):
        """The fixture's environment with the author set; a value of None takes a setting away."""
        found = {**self.fixture.environ, "TREADLE_RULER": RULER, **changes}
        return {name: value for name, value in found.items() if value is not None}

    def terminal(self):
        """A pseudo-terminal: (the end the test types into, the end the command reads)."""
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        return master, slave

    def rule(self, *args, typed=None, environ=None):
        """(exit, standard error) of `rule` with `typed` and a newline already typed at its terminal."""
        master, slave = self.terminal()
        if typed is not None:
            os.write(master, f"{typed}\n".encode())
        done = subprocess.run(
            [sys.executable, "-B", "-m", "treadle", "rule", *args], cwd=self.fixture.treadle,
            env=self.environ() if environ is None else environ, stdin=slave, capture_output=True, text=True,
            timeout=harness.COMMAND_TIMEOUT_SECONDS,
        )  # fmt: skip
        self.assertEqual(done.stdout, "")
        return done.returncode, done.stderr

    def accept(self, pick_id, **how):
        return self.rule(pick_id, "accept", "--reason", "looked at it", typed=how.pop("typed", pick_id), **how)

    def head(self):
        return public.git(self.fixture.ledger, "rev-parse", "HEAD")

    def refused(self, got, exit_code, words, before):
        self.assertEqual(got[0], exit_code, got[1])
        self.assertIn(words, got[1])
        self.assertEqual(self.head(), before)

    def rulings(self, pick_id):
        names = public.git(self.fixture.ledger, "ls-tree", "--name-only", "HEAD", f"picks/{pick_id}/").split()
        return [self.document(pick_id, name.rsplit("/", 1)[1]) for name in names if "/ruling-" in name]

    def blob_sha256(self, pick_id, name):
        text = subprocess.run(
            ["git", "show", f"HEAD:picks/{pick_id}/{name}"], cwd=self.fixture.ledger, env=self.fixture.environ,
            capture_output=True, check=True, timeout=harness.COMMAND_TIMEOUT_SECONDS,
        ).stdout  # fmt: skip
        return hashlib.sha256(text).hexdigest()

    def ejected(self, *after):
        self.make([*held_runs("cannot_rule"), *after])
        got, pick_id = self.new_pick(self.argv, [])
        self.assertEqual(self.document(pick_id, "outcome.json")["ending"], "ejected", got[2])
        return pick_id

    def two_fixes(self, *after):
        self.make([*fix.parent_runs(), *fix.parent_runs(change=False), *after])
        first = self.parent()
        got, second = self.new_pick(self.release(self.document(first, "fix-item.json")), [first])
        self.assertEqual(got[0], 1, got[2])
        return first, second


class Freeing(Base):
    def test_rule_public_accept_after_an_ejected_pick_frees_the_line(self):
        first = self.ejected(fix.ran(), fix.ran(), public.judged())
        self.assertFailed(self.command(), 3, "held")
        got = self.accept(first)
        self.assertEqual(got[0], 0, got[1])
        for words in ("repo:owner/name#12", first, "it ended ejected", f"Ruled: accept on {first}"):
            self.assertIn(words, got[1])
        [ruling] = self.rulings(first)
        self.assertEqual(
            (ruling["schema"], ruling["pick"], ruling["decision"], ruling["by"], ruling["reason"], ruling["item"]),
            ("ruling/1", first, "accept", RULER, "looked at it", None),
        )
        started, second = self.new_pick(self.argv, [first])
        self.assertEqual(started[0], 0, started[2])

    def test_rule_public_release_fix_is_for_the_second_fix_and_then_its_item_runs(self):
        first, second = self.two_fixes(fix.ran(), fix.ran(), public.judged())
        before = self.head()
        self.refused(self.rule(first, "release-fix", "--reason", "go", typed=first), 3, f"held by the pick {second}", before)
        got = self.rule(second, "release-fix", "--reason", "go", typed=second)
        self.assertEqual(got[0], 0, got[1])
        [ruling] = self.rulings(second)
        self.assertEqual(
            (ruling["decision"], ruling["item"]), ("release_fix", {"id": "greet-f3", "sha256": self.blob_sha256(second, "fix-item.json")})
        )
        started, third = self.new_pick(self.release(self.document(second, "fix-item.json")), sorted([first, second]))
        self.assertEqual(started[0], 0, started[2])

    def test_rule_public_release_reshaped_records_the_file_and_pick_runs_it(self):
        self.make([*held_runs("reshape"), fix.ran(), fix.ran(), public.judged()])
        got, first = self.new_pick(self.argv, [])
        self.assertEqual(self.document(first, "outcome.json")["ending"], "reshape", got[2])
        reshaped = {**fix.item(), "id": "greet-again", "sequence": 2, "parent": {"item": "greet", "link": "reshape", "reason": "smaller"}}
        argv = self.release(reshaped, "reshaped.json")
        ruled = self.rule(first, "release-reshaped", argv[1], "--reason", "reshaped", typed=first)
        self.assertEqual(ruled[0], 0, ruled[1])
        [ruling] = self.rulings(first)
        digest = hashlib.sha256(Path(argv[1]).read_bytes()).hexdigest()
        self.assertEqual((ruling["decision"], ruling["item"]), ("release_reshaped", {"id": "greet-again", "sha256": digest}))
        started, second = self.new_pick(argv, [first])
        self.assertEqual(started[0], 0, started[2])
        self.assertEqual(self.document(second, "item.json")["parent"]["link"], "reshape")


class Refusing(Base):
    def test_rule_public_standard_input_that_is_no_terminal_is_refused_whatever_it_carries(self):
        first = self.ejected()
        before = self.head()
        argv = [sys.executable, "-B", "-m", "treadle", "rule", first, "accept", "--reason", "why"]
        for name, how in (("a pipe that carries the id", {"input": f"{first}\n"}), ("the null device", {"stdin": subprocess.DEVNULL})):
            with self.subTest(name):
                done = subprocess.run(
                    argv, cwd=self.fixture.treadle, env=self.environ(), capture_output=True, text=True,
                    timeout=harness.COMMAND_TIMEOUT_SECONDS, **how,
                )  # fmt: skip
                self.refused((done.returncode, done.stderr), 3, "is not a terminal", before)

    def test_rule_public_each_refusal_writes_nothing_and_says_why(self):
        first = self.ejected()
        before = self.head()
        rows = {
            "an author argument": ((first, "accept", "--reason", "why", "--by", "x"), {}, 2, "usage:"),
            "a blank reason": ((first, "accept", "--reason", "  "), {}, 2, "--reason is blank"),
            "no author": ((first, "accept", "--reason", "why"), {"TREADLE_RULER": None}, 3, "TREADLE_RULER is not set"),
            "an unknown pick": (("greet-00000000", "accept", "--reason", "why"), {}, 3, "holds no pick greet-00000000"),
            "release-fix of an ejection": ((first, "release-fix", "--reason", "why"), {}, 3, "is for a pick that ended fix"),
            "a reshaped file that is not there": ((first, "release-reshaped", "none.json", "--reason", "why"), {}, 3, "cannot be read as a plain file"),
            "a first item as reshaped": ((first, "release-reshaped", str(self.fixture.item), "--reason", "why"), {}, 3, "parent.link must be 'reshape'"),
        }  # fmt: skip
        for name, (args, changes, exit_code, words) in rows.items():
            with self.subTest(name):
                self.refused(self.rule(*args, environ=self.environ(**changes)), exit_code, words, before)
        for name, typed in (("a wrong id", b"greet-00000000\n"), ("the end of input", b"\x04"), ("bytes that are no text", b"\xff\n")):
            with self.subTest(name):
                master, slave = self.terminal()
                os.write(master, typed)
                done = subprocess.run(
                    [sys.executable, "-B", "-m", "treadle", "rule", first, "accept", "--reason", "why"], cwd=self.fixture.treadle,
                    env=self.environ(PYTHONIOENCODING="utf-8:strict"),  # as under a UTF-8 locale, where a bad byte raises
                    stdin=slave, capture_output=True, text=True, timeout=harness.COMMAND_TIMEOUT_SECONDS,
                )  # fmt: skip
                self.refused((done.returncode, done.stderr), 3, "was not the pick id", before)

    def test_rule_public_a_free_line_and_a_line_whose_lock_is_taken_are_refused(self):
        first = self.ejected()
        fd = inflight.try_lock(self.fixture.state, public.LINE)
        self.assertIsNotNone(fd)
        try:
            self.refused(self.accept(first), 3, "is open", self.head())
        finally:
            os.close(fd)
        self.assertEqual(self.accept(first)[0], 0)
        self.refused(self.accept(first), 3, "is not held", self.head())

    def test_rule_public_a_ledger_that_is_not_there_is_not_made(self):
        first = self.ejected()
        for name, made in (("missing", False), ("empty", True)):
            with self.subTest(name):
                folder = self.fixture.root / f"ledger-{name}"
                if made:
                    folder.mkdir()
                got = self.accept(first, environ=self.environ(TREADLE_LEDGER=str(folder)))
                self.assertEqual(got[0], 3, got[1])
                self.assertIn("there is no ledger", got[1])
                self.assertEqual((folder.exists(), list(folder.iterdir()) if made else []), (made, []))

    def test_rule_public_a_stop_signal_at_the_prompt_exits_4_and_writes_nothing(self):
        first = self.ejected()
        before = self.head()
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(number.name):
                _master, slave = self.terminal()
                process = subprocess.Popen(
                    [sys.executable, "-B", "-m", "treadle", "rule", first, "accept", "--reason", "why"], cwd=self.fixture.treadle,
                    env=self.environ(), stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    start_new_session=True, preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL),
                )  # fmt: skip
                self.addCleanup(process.kill)
                for said in process.stderr:
                    if said.startswith("Type the pick id"):
                        break
                process.send_signal(number)
                _out, errors = process.communicate(timeout=harness.COMMAND_TIMEOUT_SECONDS)
                self.refused((process.returncode, errors), 4, f"stopped by {number.name}", before)


class Limit(Base):
    def test_rule_public_a_limit_of_3_lets_the_second_fix_item_run(self):
        self.make([*fix.parent_runs(), *fix.parent_runs(change=False), fix.ran(), fix.ran(), public.judged()])
        self.fixture = dataclasses.replace(self.fixture, environ={**self.fixture.environ, "TREADLE_MAX_FIXES": "3"})
        first = self.parent()
        got, second = self.new_pick(self.release(self.document(first, "fix-item.json")), [first])
        self.assertEqual(got[0], 1, got[2])
        self.refused(self.accept(second), 3, "is not held", self.head())
        got, third = self.new_pick(self.release(self.document(second, "fix-item.json")), sorted([first, second]))
        self.assertEqual(got[0], 0, got[2])

    def test_rule_public_a_limit_of_0_is_refused_by_pick_and_by_rule(self):
        first = self.ejected()
        before = self.head()
        self.refused(self.accept(first, environ=self.environ(TREADLE_MAX_FIXES="0")), 3, "TREADLE_MAX_FIXES must be", before)
        kept = self.fixture
        self.fixture = dataclasses.replace(kept, environ={**kept.environ, "TREADLE_MAX_FIXES": "0"})
        self.assertFailed(self.command(), 3, "TREADLE_MAX_FIXES must be")
        self.assertEqual(self.head(), before)


if __name__ == "__main__":
    unittest.main()
