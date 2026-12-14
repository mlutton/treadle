"""The public `pick` command, run as a process from the fixture's Treadle checkout: the stand-in Shuttle, the real item,
state folder and git, and a ledger each test makes in its own temporary folder. No box, no model, no network.

The one test that runs `pick_command.main` in this process (recovery paused) says what it replaces and why.
"""

import dataclasses
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/by_value"))

import pick_harness as harness  # noqa: E402

from treadle.core import ledger as ledger_core  # noqa: E402
from treadle.shell import pick_admission, pick_command as shell, place as place_shell  # noqa: E402
from treadle.shell.ledger import Ledger, Settings  # noqa: E402

LINE = "repo:owner/name#12"
ENTRY = {"adapter": "stand-in", "script": "judge.py", "vendor": "v", "model": "stand-in", "effort": "none", "time_limit_seconds": 60}
CABINET = {
    "routing.json": json.dumps({"version": 1, "roles": {"judge": ENTRY}}).encode(),
    "roles/judge/what.md": b"judge\n",
    "models/stand-in/words.md": b"words\n",
}
SUPPORT = {"judge.py": b"print('judge')\n"}
USAGE = "usage: python3 -m treadle pick <item file>\n"
WAIT_SECONDS = 30
STARTED, RUNNING, SETTLED, ENDED = ("started", None), ("running", False), ("running", True), ("ended", None)
NOT_ROOT = unittest.skipIf(os.geteuid() == 0, "root is not stopped by a narrowed mode")


def item(check=False):
    """One command step, and with `check` one check after it; the judge's call follows either way."""
    command = {"command": ["/usr/bin/true"], "time_limit_seconds": 60}
    return {
        "schema": "item/1", "id": "greet", "request": LINE, "sequence": 1, "parent": None, "ask": "Print a greeting.",
        "place": {"fixture": "fixture", "repository": None, "outcome": None, "support": "support"},
        "may_see": [], "starting_facts": [], "steps": [{"name": "step", "role": None, **command}], "cases": [],
        "checks": [{"name": "check", **command}] if check else [],
        "inherits_checks_from": [], "earlier_observed": [], "outside": [], "additional_context": "",
    }  # fmt: skip


def ran(sample="plain-ended-by-itself", mode="record", statement=None):
    return dict(sample=sample, mode=mode, exit_code=0, stdout="", stderr="", statement=statement, change_place=False)


def judged(verdict="pass", reasons=()):
    return ran("statement_in_notice-ended-by-itself", statement={"verdict": verdict, "reasons": list(reasons)})


def waiting(sample="plain-ended-by-itself"):
    return ran(sample, mode="wait")


def git(folder, *args):
    return subprocess.run(
        ["git", *args], cwd=folder, env=ledger_core.git_environment(os.environ, os.devnull), check=True, capture_output=True,
        text=True, timeout=harness.COMMAND_TIMEOUT_SECONDS,
    ).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()

    def make(self, scenario, document=None, place=True):
        folder = self.base / "world"
        folder.mkdir()
        data = json.dumps(item() if document is None else document).encode()
        self.fixture = harness.make_pick_fixture(folder, data, CABINET, SUPPORT, scenario, {"PATH": os.environ["PATH"]})
        if place:
            (folder / "fixture").mkdir()
            (folder / "fixture/file.txt").write_text("one\n")
        self.argv = ["pick", str(self.fixture.item)]

    # The command

    def command(self, argv=None):
        """(exit, stdout, stderr) of the command, waited for."""
        done = harness.run_pick_command(self.fixture, self.argv if argv is None else argv)
        return done.exit, done.stdout, done.stderr

    def start(self, **how):
        process = harness.start_pick_command(self.fixture, self.argv, **how)

        def end():
            if process.poll() is None:
                process.terminate()  # the command stops its own stand-in on SIGTERM
            try:
                process.communicate(timeout=WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=WAIT_SECONDS)

        self.addCleanup(end)
        return process

    def finish(self, process):
        out, errors = process.communicate(timeout=harness.COMMAND_TIMEOUT_SECONDS)
        return process.returncode, out, errors

    def wait_in_run(self, process, ordinal):
        """The pick id and the `waiting` file once the stand-in waits in the run of this ordinal."""
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            found = list((self.fixture.state / "bulk").glob(f"*/*-r{ordinal}/documents/waiting"))
            if found:
                return found[0].parents[2].name, found[0]
            if process.poll() is not None:
                break
            time.sleep(0.02)
        ended = process.poll() is not None
        self.fail(f"the command {self.finish(process) if ended else 'is still going'} and no run {ordinal} waits")

    def crash(self):
        """Kill the command while its second run waits, let the orphaned stand-in finish, and return the pick id."""
        process = self.start()
        pick_id, marker = self.wait_in_run(process, 2)
        process.kill()
        process.wait(timeout=WAIT_SECONDS)
        harness.release_wait(marker)  # before anything can fail: nothing else would end the orphaned stand-in
        self.assertEqual(self.finish(process)[0], -signal.SIGKILL)
        record = self.record(pick_id, 2)
        deadline = time.monotonic() + WAIT_SECONDS
        while not record.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(record.exists(), "the orphaned stand-in did not finish")
        return pick_id

    def record(self, pick_id, ordinal):
        run_id = f"{pick_id}-r{ordinal}"
        return self.fixture.state / "bulk" / pick_id / run_id / "records" / f"{run_id}.outcome.json"

    def narrowed(self, path, mode):
        before = path.stat().st_mode
        path.chmod(mode)
        self.addCleanup(path.chmod, before)

    # What was left behind

    def picks(self):
        folder = self.fixture.ledger / "picks"
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def one_pick(self):
        picks = self.picks()
        self.assertEqual(len(picks), 1, picks)
        return picks[0]

    def states(self, pick_id):
        opened = Ledger.open(Settings.from_environment(self.fixture.environ), worked_on=[], checkout=self.fixture.treadle)
        return [(line["state"], line.get("settled")) for line in opened.lines(pick_id)]

    def at_head(self, pick_id, name):
        """The text of a pick's file at the ledger's HEAD, or None."""
        path = f"picks/{pick_id}/{name}"
        return git(self.fixture.ledger, "show", f"HEAD:{path}") if git(self.fixture.ledger, "ls-tree", "--name-only", "HEAD", path) else None

    def head_states(self, pick_id):
        return [(line["state"], line.get("settled")) for line in map(json.loads, self.at_head(pick_id, "lines.jsonl").splitlines())]

    def assertCommitted(self, pick_id, ending):
        outcome = self.at_head(pick_id, "outcome.json")
        self.assertIsNotNone(outcome)
        self.assertEqual(json.loads(outcome)["ending"], ending)
        self.assertEqual(self.head_states(pick_id)[-1], ENDED)

    def assertFailed(self, got, exit_code, *words):
        """This exit, nothing on standard output and one line on standard error holding each word."""
        code, out, errors = got
        self.assertEqual((code, out), (exit_code, ""), errors)
        self.assertEqual(len(errors.splitlines()), 1, errors)
        for word in words:
            self.assertIn(word, errors)

    def during_run(self, scenario, ordinal, act, document=None):
        """Run the command, do `act(pick id)` while the run of this ordinal waits, release it; the command's result."""
        self.make(scenario, document)
        process = self.start()
        pick_id, marker = self.wait_in_run(process, ordinal)
        act(pick_id)
        harness.release_wait(marker)
        return pick_id, self.finish(process)


class Refusals(Base):
    def test_pick_public_wrong_arguments_exit_two_with_the_usage(self):
        self.make([])
        for argv in (["pick"], ["pick", "a", "b"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.command(argv), (2, "", USAGE))
        self.assertFalse(self.fixture.ledger.exists())

    def test_pick_public_the_top_level_usage_names_the_command(self):
        self.make([])
        code, _, errors = self.command([])
        self.assertEqual(code, 2)
        self.assertIn("python3 -m treadle pick <item file>", errors)

    def test_pick_public_an_absent_item_exits_three_and_makes_no_ledger(self):
        self.make([])
        self.assertFailed(self.command(["pick", str(self.base / "nothing.json")]), 3, "item")
        self.assertFalse(self.fixture.ledger.exists())

    def test_pick_public_a_missing_ledger_setting_exits_three_and_makes_no_ledger(self):
        self.make([])
        environ = {name: value for name, value in self.fixture.environ.items() if name != "TREADLE_LEDGER"}
        ledger = self.fixture.ledger
        self.fixture = dataclasses.replace(self.fixture, environ=environ)
        self.assertFailed(self.command(), 3, "TREADLE_LEDGER")
        self.assertFalse(ledger.exists())

    def test_pick_public_an_open_line_refuses_a_second_command_with_three(self):
        self.make([waiting(), judged()])
        first = self.start()
        pick_id, marker = self.wait_in_run(first, 1)
        self.assertFailed(self.command(), 3, "the pick was not started")
        self.assertEqual(self.picks(), [pick_id])
        self.assertEqual(self.states(pick_id), [STARTED, RUNNING])
        harness.release_wait(marker)
        self.assertEqual(self.finish(first), (0, f"picks/{pick_id}/outcome.json\n", ""))

    def test_pick_public_a_held_line_refuses_the_next_command_with_three(self):
        self.make([ran(), judged("assumed")])
        self.assertEqual(self.command()[0], 1)
        pick_id = self.one_pick()
        before = self.states(pick_id)
        self.assertEqual(before[-1], ENDED)
        self.assertFailed(self.command(), 3, "the pick was not started")
        self.assertEqual((self.picks(), self.states(pick_id)), ([pick_id], before))


class LocalFailures(Base):
    def test_pick_public_a_ledger_that_fails_at_open_exits_four(self):
        self.make([ran(), judged()])
        self.assertEqual(self.command()[0], 0)
        pick_id = self.one_pick()
        name = git(self.fixture.ledger, "rev-parse", "HEAD:LEDGER")
        (self.fixture.ledger / ".git/objects" / name[:2] / name[2:]).unlink()
        lines = self.fixture.ledger / "picks" / pick_id / "lines.jsonl"
        before = lines.read_bytes()
        self.assertFailed(self.command(), 4, "bad object")
        self.assertEqual((self.picks(), lines.read_bytes()), ([pick_id], before))

    @NOT_ROOT
    def test_pick_public_a_start_commit_that_cannot_be_written_exits_four(self):
        self.make([ran(), judged()])
        self.assertEqual(self.command()[0], 0)
        pick_id = self.one_pick()
        before = self.states(pick_id)
        self.narrowed(self.fixture.ledger / "picks", 0o555)
        self.assertFailed(self.command(), 4, "the pick was not started")
        self.assertEqual((self.picks(), self.states(pick_id)), ([pick_id], before))

    def test_pick_public_bulk_folders_that_cannot_be_made_exit_four(self):
        self.make([])
        (self.fixture.state / "bulk").write_text("a file\n")
        self.assertFailed(self.command(), 4, "the pick failed", "bulk")
        self.assertEqual(self.states(self.one_pick()), [STARTED, RUNNING])

    def test_pick_public_a_place_that_cannot_be_prepared_exits_four(self):
        self.make([], place=False)
        self.assertFailed(self.command(), 4, "the pick failed", "fixture")
        self.assertEqual(self.states(self.one_pick()), [STARTED, RUNNING])

    def test_pick_public_a_reference_changed_during_a_pick_exits_four(self):
        pick_id, got = self.during_run(
            [waiting(), judged()], 1, lambda _: (self.fixture.cabinet / "roles/judge/what.md").write_bytes(b"changed\n")
        )
        self.assertFailed(got, 4, "reference_changed")
        self.assertEqual(self.states(pick_id), [STARTED, RUNNING, SETTLED, RUNNING])

    def test_pick_public_a_reach_folder_changed_during_a_pick_exits_four(self):
        pick_id, got = self.during_run([waiting(), judged()], 1, lambda _: (self.fixture.support / "judge.py").unlink())
        self.assertFailed(got, 4, "reach_changed")
        self.assertEqual(self.states(pick_id), [STARTED, RUNNING, SETTLED, RUNNING])

    def test_pick_public_an_inventory_that_cannot_be_kept_exits_four(self):
        def occupy(pick_id):
            (self.fixture.state / "bulk" / pick_id / f"{pick_id}-r1" / "inventory.json").write_text("theirs\n")

        pick_id, got = self.during_run([waiting(), judged()], 1, occupy)
        self.assertFailed(got, 4, "inventory_not_written")
        self.assertEqual(self.states(pick_id), [STARTED, RUNNING])

    def test_pick_public_shuttles_checkout_gone_before_a_later_call_exits_four(self):
        pick_id, got = self.during_run(
            [waiting(), judged()], 1, lambda _: self.fixture.shuttle.rename(self.fixture.root / "shuttle-gone")
        )
        self.assertFailed(got, 4, "shuttle_path_absent", str(self.fixture.shuttle))
        self.assertEqual(self.states(pick_id), [STARTED, RUNNING, SETTLED, RUNNING])

    @NOT_ROOT
    def test_pick_public_a_settled_line_that_cannot_be_written_exits_four(self):
        # The file, not its folder: a read-only folder does not stop an append.
        def narrow(pick_id):
            self.narrowed(self.fixture.ledger / "picks" / pick_id / "lines.jsonl", 0o444)

        pick_id, got = self.during_run([waiting(), judged()], 1, narrow)
        self.assertFailed(got, 4, "the pick failed")
        self.assertEqual(self.head_states(pick_id), [STARTED, RUNNING])
        self.assertIsNone(self.at_head(pick_id, "outcome.json"))

    @NOT_ROOT
    def test_pick_public_a_final_commit_that_cannot_be_written_exits_four(self):
        def narrow(pick_id):
            self.narrowed(self.fixture.ledger / "picks" / pick_id, 0o555)

        pick_id, got = self.during_run([waiting("execution-failed")], 1, narrow)
        code, out, errors = got
        self.assertEqual((code, out), (4, ""), errors)
        said = errors.splitlines()
        self.assertEqual(said[:-1], [f"Place left: {pick_id}-r1 no_settlement"], errors)
        self.assertIn("the pick failed", said[-1])
        self.assertEqual(self.head_states(pick_id), [STARTED, RUNNING])
        self.assertIsNone(self.at_head(pick_id, "outcome.json"))

    def test_pick_public_judge_reasons_over_the_size_limit_commit_an_outcome(self):
        self.make([ran(), judged("fix", ["x" * 14000] * 40)])
        code, out, errors = self.command()
        pick_id = self.one_pick()
        self.assertEqual((code, out), (1, f"picks/{pick_id}/outcome.json\n"), errors)
        self.assertCommitted(pick_id, "fix")
        reasons = json.loads(self.at_head(pick_id, "outcome.json"))["judge"]["reasons"]
        self.assertEqual(reasons, ["not_copied: the outcome is full; 40 reasons; the statement file holds them"])

    def test_pick_public_a_judge_reason_over_the_text_limit_is_kept_in_the_statement_file(self):
        reason = "y" * 17000
        self.make([ran(), judged("fix", [reason])])
        code, out, errors = self.command()
        pick_id = self.one_pick()
        self.assertEqual((code, out), (1, f"picks/{pick_id}/outcome.json\n"), errors)
        self.assertCommitted(pick_id, "fix")
        outcome = json.loads(self.at_head(pick_id, "outcome.json"))
        self.assertEqual(outcome["judge"]["reasons"], ["not_copied: 17000 characters; the statement file holds it"])
        kept = self.fixture.state / "bulk" / pick_id / outcome["runs"][1]["observed"]["statement_file"]["path"]
        self.assertEqual(json.loads(kept.read_text(encoding="utf-8"))["reasons"], [reason])

    def stopped_by(self, number, **how):
        self.make([waiting(), judged()])
        process = self.start(**how)
        pick_id, marker = self.wait_in_run(process, 1)
        os.kill(process.pid, number)
        self.assertFailed(self.finish(process), 4, f"stopped by {signal.Signals(number).name}")
        self.assertEqual(self.states(pick_id), [STARTED, RUNNING])
        # The stand-in is gone: released now, it writes no record.
        harness.release_wait(marker)
        time.sleep(2)
        self.assertFalse(self.record(pick_id, 1).exists())

    def test_pick_public_sigint_during_a_run_exits_four_and_stops_shuttle(self):
        self.stopped_by(signal.SIGINT)

    def test_pick_public_sigterm_during_a_run_exits_four_and_stops_shuttle(self):
        self.stopped_by(signal.SIGTERM)

    def test_pick_public_sighup_during_a_run_exits_four_and_stops_shuttle(self):
        self.stopped_by(signal.SIGHUP, sighup=signal.SIG_DFL)

    def test_pick_public_an_ignored_sighup_stays_ignored_and_the_pick_finishes(self):
        """Pins behaviour that was already there: a pick started under `nohup` is not stopped by a hang-up. The
        name holds `sighup`, so that both tests of it are picked by that word."""
        self.make([waiting(), judged()])
        process = self.start(sighup=signal.SIG_IGN)
        pick_id, marker = self.wait_in_run(process, 1)
        os.kill(process.pid, signal.SIGHUP)
        time.sleep(0.5)
        harness.release_wait(marker)
        self.assertEqual(self.finish(process), (0, f"picks/{pick_id}/outcome.json\n", ""))


class Committed(Base):
    def ended(self, verdict, exit_code):
        self.make([ran(), judged(verdict)])
        got = self.command()
        pick_id = self.one_pick()
        errors = f"Fix item: picks/{pick_id}/fix-item.json\n" if verdict == "fix" else ""
        self.assertEqual(got, (exit_code, f"picks/{pick_id}/outcome.json\n", errors))
        self.assertEqual(self.states(pick_id), [STARTED, RUNNING, SETTLED, RUNNING, SETTLED, ENDED])
        self.assertCommitted(pick_id, verdict)

    def test_pick_public_a_judged_pass_exits_zero_and_prints_the_outcomes_path(self):
        self.ended("pass", 0)

    def test_pick_public_another_committed_ending_exits_one_and_prints_the_outcomes_path(self):
        self.ended("fix", 1)


class TokenCounts(Base):
    """A role step's counts reach the committed outcome, and a count Treadle will not take is null."""

    BUILDER = {**ENTRY, "script": "builder.py", "model": "other-model", "time_limit_seconds": 600}
    CLAIM = {"summary": "All done.", "evidence": [], "remaining_work": []}

    def build(self, tokens=None):
        """Run a pick of one role step, one check and the judge; the committed outcome's runs, by their names."""
        cabinet = {**CABINET, "routing.json": json.dumps({"version": 1, "roles": {"judge": ENTRY, "builder": self.BUILDER}}).encode(),
                   "roles/builder/what.md": b"build\n", "models/other-model/words.md": b"other words\n"}
        document = item(check=True)
        document["steps"] = [{"name": "build", "command": None, "role": "builder", "time_limit_seconds": 45}]
        built = ran("statement_in_closing_call-ended-by-itself", statement=self.CLAIM)
        built["change_place"] = True
        if tokens is not None:
            built["tokens"] = tokens
        folder = self.base / "world"
        folder.mkdir()
        self.fixture = harness.make_pick_fixture(
            folder, json.dumps(document).encode(), cabinet, {**SUPPORT, "builder.py": b"print('builder')\n"}, [built, ran(), judged()],
            {"PATH": os.environ["PATH"]},
        )
        (folder / "fixture").mkdir()
        (folder / "fixture/file.txt").write_text("one\n")
        code, out, errors = self.command(["pick", str(self.fixture.item)])
        self.assertEqual(code, 0, errors)
        outcome = out.strip()
        self.outcome_path = self.fixture.ledger / outcome
        return {run["name"]: run["observed"] for run in json.loads(self.outcome_path.read_text(encoding="utf-8"))["runs"]}

    def counts(self, observed):
        return [observed[name] for name in ("tokens_in", "tokens_out", "tokens_cached")]

    def test_pick_public_the_builders_counts_are_in_the_outcome_and_a_command_runs_are_null(self):
        runs = self.build({"in": 120, "out": 30, "cached": 80})
        self.assertEqual(self.counts(runs["build"]), [120, 30, 80])
        self.assertEqual(self.counts(runs["check"]), [None, None, None])
        checked = subprocess.run(
            [sys.executable, "-B", "-m", "treadle", "validate", "outcome", str(self.outcome_path)],
            cwd=self.fixture.treadle, env=self.fixture.environ, capture_output=True, text=True, timeout=harness.COMMAND_TIMEOUT_SECONDS,
        )
        self.assertEqual((checked.returncode, checked.stdout.strip()), (0, "valid"), checked.stderr)

    def test_pick_public_a_count_that_is_not_taken_is_null_and_the_pick_ends_as_before(self):
        runs = self.build({"in": "7", "omit": ["out"], "cached": 80})
        self.assertEqual(self.counts(runs["build"]), [None, None, 80])

    def test_pick_public_a_pick_with_no_counts_sent_has_null_counts(self):
        self.assertEqual(self.counts(self.build()["build"]), [None, None, None])


class BrokenStreams(Base):
    def broken(self, redirect="", **streams):
        """The command with the given streams (default: pipes), under `sh` with `redirect` after its argument list."""
        argv = ["/bin/sh", "-c", f'exec "$@" {redirect}', "sh", sys.executable, "-B", "-m", "treadle", *self.argv]
        streams = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, **streams}
        done = subprocess.run(
            argv, cwd=self.fixture.treadle, env=self.fixture.environ, text=True, timeout=harness.COMMAND_TIMEOUT_SECONDS, **streams
        )
        return done.returncode, done.stdout, done.stderr

    def full(self):
        stream = open("/dev/full", "w")
        self.addCleanup(stream.close)
        return stream

    def passing(self, verdict="pass"):
        self.make([ran(), judged(verdict)])

    def assertNamesTheCommit(self, errors, ending="pass"):
        pick_id = self.one_pick()
        self.assertIn(f"committed at picks/{pick_id}/outcome.json", errors)
        self.assertCommitted(pick_id, ending)

    def test_pick_public_a_pass_with_a_full_standard_output_exits_four_and_names_the_commit(self):
        self.passing()
        code, _, errors = self.broken(stdout=self.full())
        self.assertEqual(code, 4, errors)
        self.assertNamesTheCommit(errors)

    def test_pick_public_a_pass_whose_standard_output_has_no_reader_exits_four(self):
        self.passing()
        read, write = os.pipe()
        os.close(read)
        self.addCleanup(os.close, write)
        code, _, errors = self.broken(stdout=write)
        self.assertEqual(code, 4, errors)
        self.assertNamesTheCommit(errors)

    def test_pick_public_another_ending_with_a_full_standard_output_exits_four(self):
        self.passing("fix")
        code, _, errors = self.broken(stdout=self.full())
        self.assertEqual(code, 4, errors)
        self.assertNamesTheCommit(errors, "fix")

    def test_pick_public_a_pass_with_standard_output_closed_exits_four_and_names_the_commit(self):
        self.passing()
        code, _, errors = self.broken(">&-")
        self.assertEqual(code, 4, errors)
        self.assertNamesTheCommit(errors)

    def test_pick_public_a_pass_with_both_streams_full_exits_four(self):
        self.passing()
        code, _, _ = self.broken(stdout=self.full(), stderr=self.full())
        self.assertEqual(code, 4)
        self.assertCommitted(self.one_pick(), "pass")

    def test_pick_public_a_refusal_with_a_full_standard_error_exits_three(self):
        self.make([])
        self.argv = ["pick", str(self.base / "nothing.json")]
        self.assertEqual(self.broken(stderr=self.full())[:2], (3, ""))

    def test_pick_public_a_refusal_with_standard_error_closed_exits_three(self):
        self.make([])
        self.argv = ["pick", str(self.base / "nothing.json")]
        self.assertEqual(self.broken("2>&-")[:2], (3, ""))

    def test_pick_public_a_pass_after_a_crash_with_a_full_standard_error_exits_zero(self):
        self.make([ran(), waiting(), ran(), ran(), judged()], item(check=True))
        old = self.crash()
        code, out, _ = self.broken(stderr=self.full())
        (new,) = set(self.picks()) - {old}
        self.assertEqual((code, out), (0, f"picks/{new}/outcome.json\n"))
        self.assertCommitted(new, "pass")

    def left_during_a_run(self, redirect="", **streams):
        """A failed step leaves its place, so a line is due on standard error while the loop runs."""
        self.make([ran("execution-failed")])
        code, out, _ = self.broken(redirect, **streams)
        pick_id = self.one_pick()
        self.assertEqual((code, out), (1, f"picks/{pick_id}/outcome.json\n"))
        self.assertCommitted(pick_id, "stopped")

    def test_pick_public_a_place_left_during_a_run_with_a_full_standard_error_exits_one(self):
        self.left_during_a_run(stderr=self.full())

    def test_pick_public_a_place_left_during_a_run_with_standard_error_closed_exits_one(self):
        self.left_during_a_run("2>&-")


class CrashAndRecovery(Base):
    def setUp(self):
        super().setUp()
        self.make([ran(), waiting(), ran(), ran(), judged()], item(check=True))

    def test_pick_public_the_command_after_a_crash_reports_the_abandoned_pick_and_the_place_left(self):
        old = self.crash()
        code, out, errors = self.command()
        (new,) = set(self.picks()) - {old}
        self.assertEqual((code, out), (0, f"picks/{new}/outcome.json\n"), errors)
        self.assertEqual(errors, f"Abandoned pick: {old}\nPlace left: {old}-r2 no_settlement\n")
        self.assertEqual(self.states(old)[-1], ("abandoned", None))
        # One commit holds the new start and the abandonment.
        added = git(self.fixture.ledger, "log", "-1", "--format=%s", "--", f"picks/{old}/lines.jsonl")
        self.assertEqual(added, f"start {new}")

    def test_pick_public_a_second_command_while_recovery_is_going_is_refused_and_writes_nothing(self):
        # `main` runs here so that `remove_place` can be replaced: it is the one place to hold recovery still. `main`
        # installs signal handlers, so this is the main thread, with no thread or event.
        old = self.crash()
        remove, seen = place_shell.remove_place, []

        def written():
            """The ledger's commit, its uncommitted changes and what is under the state folder's bulk and places."""
            state = [str(path) for name in ("bulk", "places") for path in sorted((self.fixture.state / name).rglob("*"))]
            return git(self.fixture.ledger, "rev-parse", "HEAD"), git(self.fixture.ledger, "status", "--porcelain"), state

        def paused(state, place_id):
            if place_id == f"{old}-r1":  # recovery's call; each run's own cleanup calls this too
                before = written()
                second = self.command()
                seen.append((second, before, written()))
            return remove(state, place_id)

        errors, out = io.StringIO(), io.StringIO()
        with (
            mock.patch.dict(os.environ, {harness.SCENARIO_SETTING: str(self.fixture.scenario)}),
            mock.patch.object(pick_admission, "treadle_checkout", return_value=str(self.fixture.treadle)),
            mock.patch.object(place_shell, "remove_place", paused),
            mock.patch.object(sys, "stderr", errors),
            mock.patch.object(sys, "stdout", out),
        ):
            code = shell.main(self.argv, self.fixture.environ)
        self.assertEqual(code, 0, errors.getvalue())
        self.assertEqual(len(seen), 1, seen)
        second, before, after = seen[0]
        self.assertFailed(second, 3, "the pick was not started")
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
