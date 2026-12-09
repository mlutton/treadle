"""The pick command's boundary, in the test's own process: the real item, ledger, state folder and git, a stand-in Shuttle
checkout that is never run, no model, no real ledger.

`main` is called with the fixture's settings. `pick_admission.treadle_checkout` is replaced to name the fixture's Treadle
checkout, and `run_started_pick` by a double that raises `NotImplementedError`: these tests are of the boundary around
the loop, which reports that with exit 4. A test that needs another loop replaces the double. The loop's own tests are
in `test_pick_loop_shell.py`.
"""

import dataclasses
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/by_value"))

import pick_harness as harness  # noqa: E402

from treadle.core import ledger as ledger_core  # noqa: E402
from treadle.core import pick  # noqa: E402
from treadle.core import pick_loop as core  # noqa: E402
from treadle.shell import pick_admission, pick_command as shell  # noqa: E402
from treadle.shell.ledger import Ledger, LedgerError, Settings, WriteFailed, WriteRefused  # noqa: E402

LINE = "repo:owner/name#12"
ENTRY = {"adapter": "stand-in", "script": "judge.py", "vendor": "v", "model": "stand-in", "effort": "none", "time_limit_seconds": 60}
CABINET = {
    "routing.json": json.dumps({"version": 1, "roles": {"judge": ENTRY}}).encode(),
    "roles/judge/what.md": b"judge\n",
    "models/stand-in/words.md": b"words\n",
}
SUPPORT = {"judge.py": b"print('judge')\n"}


def item(**changes):
    made = {
        "schema": "item/1", "id": "greet", "request": LINE, "sequence": 1, "parent": None, "ask": "Print a greeting.",
        "place": {"fixture": "fixture", "repository": None, "outcome": None, "support": "support"},
        "may_see": [], "starting_facts": [],
        "steps": [{"name": "greet", "command": ["/usr/bin/echo", "hello"], "role": None, "time_limit_seconds": 60}],
        "cases": [], "checks": [], "inherits_checks_from": [], "earlier_observed": [], "outside": [], "additional_context": "",
    }
    made.update(changes)
    return made


def git(folder, *args):
    return subprocess.run(
        ["git", *args], cwd=folder, env=ledger_core.git_environment(os.environ, os.devnull), check=True, capture_output=True, text=True
    ).stdout.strip()


def draws(*suffixes):
    """A draw callback that gives each suffix in turn and counts its calls."""
    given = list(suffixes)

    def draw():
        draw.calls += 1
        return given[min(draw.calls, len(given)) - 1]

    draw.calls = 0
    return draw


def no_loop(admitted, session):
    """The double that stands in for the loop."""
    raise NotImplementedError("no loop in this test")


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()
        self.remade(item())
        loop = mock.patch.object(shell, "run_started_pick", no_loop)
        loop.start()
        self.addCleanup(loop.stop)
        self.handlers = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}

    def remade(self, document):
        folder = self.base / f"world{len(list(self.base.glob('world*')))}"
        folder.mkdir()
        data = document if isinstance(document, bytes) else json.dumps(document).encode()
        self.fixture = harness.make_pick_fixture(folder, data, CABINET, SUPPORT, [], {"PATH": os.environ["PATH"]})
        self.environ = dict(self.fixture.environ)
        return self.fixture

    def run_main(self, argv=None, environ=None, draw=None):
        """(exit, stderr text, stdout text) of `main` run in this process."""
        errors, out = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(pick_admission, "treadle_checkout", return_value=str(self.fixture.treadle)),
            mock.patch.object(sys, "stderr", errors),
            mock.patch.object(sys, "stdout", out),
        ):
            code = shell.main(["pick", str(self.fixture.item)] if argv is None else argv, self.environ if environ is None else environ, draw_suffix=draw)
        return code, errors.getvalue(), out.getvalue()

    def picks(self):
        folder = self.fixture.ledger / "picks"
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def head(self):
        return git(self.fixture.ledger, "rev-parse", "HEAD")

    def assertHandlersPutBack(self):
        for number, handler in self.handlers.items():
            self.assertIs(signal.getsignal(number), handler)


class BeforeAnyStart(Base):
    def test_pick_command_wrong_arguments_exit_two_with_the_usage_and_nothing_made(self):
        for argv in ([], ["pick"], ["pick", "a", "b"], ["pick", "-x"], ["place", "x"]):
            code, errors, out = self.run_main(argv)
            self.assertEqual((code, out), (2, ""), argv)
            self.assertEqual(errors, "usage: python3 -m treadle pick <item file>\n", argv)
        self.assertFalse(self.fixture.ledger.exists())

    def test_pick_command_an_item_that_is_refused_exits_three_with_one_line(self):
        for argv, text in ((["pick", str(self.base / "nothing.json")], "item"), (["pick", str(self.base)], "item")):
            code, errors, out = self.run_main(argv)
            self.assertEqual((code, out), (3, ""), argv)
            self.assertEqual(len(errors.splitlines()), 1, errors)
            self.assertIn(text, errors)
        self.remade(item(schema="item/0"))
        self.assertEqual(self.run_main()[0], 3)
        self.assertFalse(self.fixture.ledger.exists())

    def test_pick_command_settings_and_locations_that_are_refused_exit_three_and_make_no_ledger(self):
        for name in ("TREADLE_LEDGER", "TREADLE_STATE"):
            environ = {key: value for key, value in self.environ.items() if key != name}
            code, errors, out = self.run_main(environ=environ)
            self.assertEqual((code, out), (3, ""), name)
            self.assertEqual(len(errors.splitlines()), 1, errors)
        relative = dict(self.environ, TREADLE_LEDGER="relative/ledger")
        self.assertEqual(self.run_main(environ=relative)[0], 3)
        inside = dict(self.environ, TREADLE_STATE=str(self.fixture.ledger / "state"))
        self.assertEqual(self.run_main(environ=inside)[0], 3)
        self.assertFalse(self.fixture.ledger.exists())

    def test_pick_command_the_cabinet_the_shuttle_path_and_the_checkout_that_are_refused_exit_three(self):
        for name, value in (("TREADLE_SHUTTLE", "relative"), ("TREADLE_SHUTTLE", str(self.base / "absent")), ("TREADLE_CABINET", str(self.base / "absent"))):
            code, errors, _ = self.run_main(environ=dict(self.environ, **{name: value}))
            self.assertEqual(code, 3, name)
            self.assertEqual(len(errors.splitlines()), 1, errors)
        self.assertEqual(self.picks(), [])

    def test_pick_command_a_ledger_that_fails_at_open_exits_four_and_starts_nothing(self):
        with mock.patch.object(Ledger, "open", side_effect=LedgerError("the ledger is damaged")):
            code, errors, out = self.run_main()
        self.assertEqual((code, out), (4, ""))
        self.assertIn("the ledger is damaged", errors)
        self.assertEqual(self.picks(), [])

    def test_pick_command_a_committed_marker_that_is_not_treadles_exits_three_and_starts_nothing(self):
        """Pins unchanged behaviour: a ledger whose committed marker is not Treadle's is refused."""
        self.run_main(draw=draws("aaaaaaaa"))
        picks = self.picks()
        self.assertEqual(picks, ["greet-aaaaaaaa"])
        (self.fixture.ledger / "LEDGER").write_text("not a ledger\n")
        git(self.fixture.ledger, "add", "LEDGER")
        git(self.fixture.ledger, "commit", "-q", "-m", "damage")
        code, errors, out = self.run_main(draw=draws("bbbbbbbb"))
        self.assertEqual((code, out), (3, ""))
        self.assertIn("did not make", errors)
        self.assertEqual(len(errors.splitlines()), 1, errors)
        self.assertEqual(self.picks(), picks)

    def test_pick_command_a_dirty_treadle_checkout_exits_three_and_makes_no_ledger(self):
        """Pins unchanged behaviour: a dirty Treadle checkout is refused."""
        (self.fixture.treadle / "untracked").write_text("x\n")
        code, errors, out = self.run_main()
        self.assertEqual((code, out), (3, ""))
        self.assertIn("not clean", errors)
        self.assertEqual(len(errors.splitlines()), 1, errors)
        self.assertFalse(self.fixture.ledger.exists())

    def test_pick_command_a_treadle_path_that_is_no_checkout_exits_three_and_makes_no_ledger(self):
        """Pins unchanged behaviour: a path that is no checkout is refused."""
        plain = self.base / "plain"
        plain.mkdir()
        self.fixture = dataclasses.replace(self.fixture, treadle=plain)
        code, errors, out = self.run_main()
        self.assertEqual((code, out), (3, ""))
        self.assertIn("cannot be established", errors)
        self.assertEqual(len(errors.splitlines()), 1, errors)
        self.assertFalse(self.fixture.ledger.exists())


class Starting(Base):
    def test_pick_command_the_stub_commits_a_start_reports_exit_four_and_lets_the_line_go(self):
        code, errors, out = self.run_main(draw=draws("0a1b2c3d"))
        self.assertEqual((code, out), (4, ""))
        self.assertEqual(self.picks(), ["greet-0a1b2c3d"])
        committed = [line["state"] for line in self._lines("greet-0a1b2c3d")]
        self.assertEqual(committed, ["started"])
        self.assertIn("NotImplementedError", errors)
        self.assertEqual(len(errors.splitlines()), 1, errors)
        self.assertHandlersPutBack()
        # the lock was released: the next command is not refused as open, and abandons the earlier pick
        code, errors, _ = self.run_main(draw=draws("1a1a1a1a"))
        self.assertEqual(code, 4)
        self.assertIn("NotImplementedError", errors)
        self.assertEqual(self.picks(), ["greet-0a1b2c3d", "greet-1a1a1a1a"])
        self.assertEqual([line["state"] for line in self._lines("greet-0a1b2c3d")], ["started", "abandoned"])

    def _lines(self, pick_id):
        opened = Ledger.open(Settings.from_environment(self.environ), worked_on=[], checkout=self.fixture.treadle)
        return opened.lines(pick_id)

    def test_pick_command_the_default_draw_makes_an_eight_hex_character_suffix(self):
        self.run_main()
        (made,) = self.picks()
        self.assertRegex(made, r"^greet-[0-9a-f]{8}$")

    def test_pick_command_a_line_that_is_open_is_refused_with_exit_three(self):
        admitted = pick_admission.admit_at(["pick", str(self.fixture.item)], self.environ, str(self.fixture.treadle))
        with pick_admission.start_admitted_pick(admitted, "greet-aaaaaaaa"):
            code, errors, out = self.run_main(draw=draws("bbbbbbbb"))
        self.assertEqual((code, out), (3, ""))
        self.assertEqual(len(errors.splitlines()), 1, errors)
        self.assertEqual(self.picks(), ["greet-aaaaaaaa"])

    def test_pick_command_a_raising_draw_is_an_unexpected_error_with_exit_four(self):
        def draw():
            raise RuntimeError("no randomness")

        code, errors, _ = self.run_main(draw=draw)
        self.assertEqual(code, 4)
        self.assertIn("no randomness", errors)
        self.assertEqual(self.picks(), [])

    def test_pick_command_a_draw_that_is_not_a_suffix_is_refused_after_one_draw(self):
        draw = draws("not-a-suffix", "aaaaaaaa")
        code, errors, _ = self.run_main(draw=draw)
        self.assertEqual((code, draw.calls), (4, 1))
        self.assertEqual(self.picks(), [])
        self.assertEqual(len(errors.splitlines()), 1, errors)


class Collisions(Base):
    def occupied(self):
        """An earlier pick with the suffix `aaaaaaaa`, left started; the lock is free again."""
        self.run_main(draw=draws("aaaaaaaa"))
        self.assertEqual(self.picks(), ["greet-aaaaaaaa"])
        return self.head()

    def test_pick_command_a_used_suffix_is_drawn_again_and_the_fifth_use_in_a_row_ends_with_four(self):
        before = self.occupied()
        draw = draws("aaaaaaaa")
        code, errors, out = self.run_main(draw=draw)
        self.assertEqual((code, out, draw.calls), (4, "", 5))
        self.assertIn("5 pick ids", errors)
        self.assertEqual(len(errors.splitlines()), 1, errors)
        self.assertEqual(self.head(), before)
        self.assertEqual(self.picks(), ["greet-aaaaaaaa"])

    def test_pick_command_four_used_suffixes_then_a_free_one_starts_the_pick(self):
        self.occupied()
        draw = draws("aaaaaaaa", "aaaaaaaa", "aaaaaaaa", "aaaaaaaa", "bbbbbbbb")
        code, errors, _ = self.run_main(draw=draw)
        self.assertEqual((code, draw.calls), (4, 5))
        self.assertIn("NotImplementedError", errors)
        self.assertEqual(self.picks(), ["greet-aaaaaaaa", "greet-bbbbbbbb"])

    def test_pick_command_a_failure_that_is_not_a_collision_is_not_drawn_again(self):
        self.occupied()
        calls = []

        def refuse_for_another_reason(admitted, pick_id):
            calls.append(pick_id)
            raise WriteRefused("some other refusal", code="other_code")

        draw = draws("cccccccc", "dddddddd")
        with mock.patch.object(pick_admission, "start_admitted_pick", refuse_for_another_reason):
            code, errors, _ = self.run_main(draw=draw)
        self.assertEqual((code, draw.calls, calls), (4, 1, ["greet-cccccccc"]))
        self.assertIn("some other refusal", errors)

    def test_pick_command_a_refusal_with_no_code_is_not_a_collision(self):
        def refuse(admitted, pick_id):
            raise WriteRefused("no code")

        draw = draws("cccccccc", "dddddddd")
        with mock.patch.object(pick_admission, "start_admitted_pick", refuse):
            code, _, _ = self.run_main(draw=draw)
        self.assertEqual((code, draw.calls), (4, 1))


class FailedStarts(Base):
    def test_pick_command_a_ledger_folder_that_cannot_be_written_fails_before_the_commit(self):
        if os.getuid() == 0:
            self.skipTest("a read-only folder stops nobody who is root; the failure fixture needs an unprivileged user")
        self.run_main(draw=draws("aaaaaaaa"))
        before = self.head()
        picks = self.fixture.ledger / "picks"

        def draw():
            draw.calls += 1
            os.chmod(picks, 0o555)
            self.addCleanup(os.chmod, picks, 0o755)
            return "bbbbbbbb"

        draw.calls = 0
        code, errors, out = self.run_main(draw=draw)
        self.assertEqual((code, out, draw.calls), (4, "", 1))
        self.assertEqual(len(errors.splitlines()), 1, errors)
        os.chmod(picks, 0o755)
        self.assertEqual(self.head(), before)
        self.assertEqual(self.picks(), ["greet-aaaaaaaa"])

    def test_pick_command_a_commit_that_fails_after_the_staging_leaves_head_and_no_tentative_pick(self):
        self.run_main(draw=draws("aaaaaaaa"))
        before = self.head()
        real = Ledger._git
        attempted = []
        armed = []

        def git_that_fails_the_commit(self, *args):
            if armed and args[0] == "commit":
                attempted.append(args)
                raise WriteFailed("the commit failed")
            return real(self, *args)

        def draw():
            armed.append(True)
            return "bbbbbbbb"

        with mock.patch.object(Ledger, "_git", git_that_fails_the_commit):
            code, errors, out = self.run_main(draw=draw)
        self.assertEqual((code, out), (4, ""))
        self.assertTrue(attempted, "the commit step was not reached")
        self.assertIn("the commit failed", errors)
        self.assertEqual(self.head(), before)
        self.assertEqual(self.picks(), ["greet-aaaaaaaa"])


class Stops(Base):
    def stopped_by(self, number):
        def draw():
            os.kill(os.getpid(), number)
            return "aaaaaaaa"  # not reached: the handler raised

        return self.run_main(draw=draw)

    def test_pick_command_sigint_and_sigterm_exit_four_and_put_the_handlers_back(self):
        for number, name in ((signal.SIGINT, "SIGINT"), (signal.SIGTERM, "SIGTERM")):
            code, errors, out = self.stopped_by(number)
            self.assertEqual((code, out), (4, ""), name)
            self.assertIn(name, errors)
            self.assertEqual(len(errors.splitlines()), 1, errors)
            self.assertHandlersPutBack()
            self.assertEqual(self.picks(), [])

    def test_pick_command_the_handler_raises_a_pick_stopped_that_is_not_an_exception(self):
        for number, name in ((signal.SIGINT, "SIGINT"), (signal.SIGTERM, "SIGTERM")):
            with self.assertRaises(shell.PickStopped) as caught:
                shell.on_stop(number, None)
            self.assertEqual(caught.exception.name, name)
            self.assertNotIsInstance(caught.exception, Exception)
            self.assertIsInstance(caught.exception, BaseException)

    def test_pick_command_a_keyboard_interrupt_is_a_stop_with_exit_four(self):
        def draw():
            raise KeyboardInterrupt

        code, errors, _ = self.run_main(draw=draw)
        self.assertEqual(code, 4)
        self.assertIn("SIGINT", errors)
        self.assertHandlersPutBack()

    def test_pick_command_handlers_installed_before_are_the_ones_put_back(self):
        marker = lambda signum, frame: None  # noqa: E731
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=signal.Signals(number).name):
                before = signal.signal(number, marker)
                try:
                    self.run_main(draw=draws("aaaaaaaa"))
                    self.assertIs(signal.getsignal(number), marker)
                finally:
                    signal.signal(number, before)

    def test_pick_command_a_failure_to_install_the_second_handler_puts_the_first_back(self):
        real = signal.signal
        calls = []

        def second_fails(number, handler):
            calls.append(number)
            if len(calls) == 2:
                raise ValueError("cannot install")
            return real(number, handler)

        with mock.patch.object(signal, "signal", second_fails):
            code, errors, _ = self.run_main(draw=draws("aaaaaaaa"))
        self.assertEqual(code, 4)
        self.assertIn("cannot install", errors)
        self.assertHandlersPutBack()
        self.assertEqual(self.picks(), [])

    def test_pick_command_a_stop_after_the_start_releases_the_line_and_keeps_the_start(self):
        def stop(admitted, session):
            os.kill(os.getpid(), signal.SIGTERM)

        with mock.patch.object(shell, "run_started_pick", stop):
            code, errors, _ = self.run_main(draw=draws("aaaaaaaa"))
        self.assertEqual(code, 4)
        self.assertIn("SIGTERM", errors)
        self.assertEqual(self.picks(), ["greet-aaaaaaaa"])
        again, errors, _ = self.run_main(draw=draws("bbbbbbbb"))
        self.assertEqual(again, 4)
        self.assertNotIn("open", errors)


class Printing(Base):
    END = pick.End("pass", 0, None, None)

    def test_pick_command_the_path_is_written_with_a_newline_and_the_endings_exit_comes_back(self):
        for ending, expected in ((pick.End("pass", 0, None, None), 0), (pick.End("fix", 1, None, None), 1)):
            out = io.StringIO()
            with mock.patch.object(sys, "stdout", out):
                self.assertEqual(shell.print_pick_result("picks/greet-0a1b2c3d/outcome.json", ending), expected)
            self.assertEqual(out.getvalue(), "picks/greet-0a1b2c3d/outcome.json\n")

    def test_pick_command_a_write_that_raises_is_exit_four_and_says_the_outcome_is_committed(self):
        class Broken(io.StringIO):
            def write(self, text):
                raise OSError("the pipe is closed")

        errors = io.StringIO()
        with mock.patch.object(sys, "stdout", Broken()), mock.patch.object(sys, "stderr", errors):
            self.assertEqual(shell.print_pick_result("picks/x/outcome.json", self.END), 4)
        self.assertIn("picks/x/outcome.json", errors.getvalue())
        self.assertIn("the pipe is closed", errors.getvalue())
        self.assertEqual(len(errors.getvalue().splitlines()), 1)

    def test_pick_command_a_flush_that_raises_is_exit_four_though_the_bytes_may_have_been_written(self):
        class BrokenFlush(io.StringIO):
            def flush(self):
                raise OSError("flush failed")

        stream = BrokenFlush()
        errors = io.StringIO()
        with mock.patch.object(sys, "stdout", stream), mock.patch.object(sys, "stderr", errors):
            self.assertEqual(shell.print_pick_result("picks/x/outcome.json", pick.End("fix", 1, None, None)), 4)
        self.assertEqual(stream.getvalue(), "picks/x/outcome.json\n")  # written, then the flush refused
        self.assertIn("flush failed", errors.getvalue())

    def test_pick_command_a_closed_stream_is_exit_four(self):
        stream = io.StringIO()
        stream.close()
        with mock.patch.object(sys, "stdout", stream), mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(shell.print_pick_result("picks/x/outcome.json", self.END), 4)


class Unexpected(Base):
    def test_pick_command_an_error_in_admission_is_exit_four_and_one_line(self):
        with mock.patch.object(pick_admission, "admit_pick", side_effect=OSError("disk gone")):
            code, errors, out = self.run_main()
        self.assertEqual((code, out), (4, ""))
        self.assertIn("OSError", errors)
        self.assertIn("disk gone", errors)
        self.assertEqual(len(errors.splitlines()), 1, errors)

    def test_pick_command_a_message_with_a_newline_stays_one_line(self):
        with mock.patch.object(pick_admission, "admit_pick", side_effect=OSError("two\nlines")):
            _, errors, _ = self.run_main()
        self.assertEqual(len(errors.splitlines()), 1, errors)

    def test_pick_command_a_pick_that_ends_is_published_after_the_lock_is_released(self):
        ending = pick.End("pass", 0, None, None)
        seen = []

        def run(admitted, session):
            seen.append("run")
            return ending, "picks/greet-aaaaaaaa/outcome.json"

        def printing(path, end):
            seen.append("print")
            self.assertFalse(session_holds(), "the line's lock is still held while the path is printed")
            return 0

        def session_holds():
            return self._line_is_open()

        with mock.patch.object(shell, "run_started_pick", run), mock.patch.object(shell, "print_pick_result", printing):
            code, _, _ = self.run_main(draw=draws("aaaaaaaa"))
        self.assertEqual((code, seen), (0, ["run", "print"]))

    def _line_is_open(self):
        admitted = pick_admission.admit_at(["pick", str(self.fixture.item)], self.environ, str(self.fixture.treadle))
        try:
            with pick_admission.start_admitted_pick(admitted, "greet-eeeeeeee"):
                return False
        except Exception:
            return True


class Constants(unittest.TestCase):
    def test_pick_command_the_draw_limit_is_five(self):
        self.assertEqual(shell.MAX_DRAWS, 5)

    def test_pick_command_the_exits_come_from_the_core_table(self):
        self.assertEqual(core.exit_for(core.LOCAL), 4)


if __name__ == "__main__":
    unittest.main()
