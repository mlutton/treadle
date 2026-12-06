import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from contextlib import contextmanager
from unittest import mock

from treadle.core import ledger as ledger_core
from treadle.shell.ledger import (
    FormRefused,
    Ledger,
    LedgerError,
    LedgerDamaged,
    Settings,
    SettingsRefused,
    WriteFailed,
    WriteRefused,
)

ROOT = Path(__file__).resolve().parents[2]
TICKET = "repo:someone/project#12"
REPO = "repo:someone/project"
COMMIT_A = "a" * 40
COMMIT_B = "b" * 40


def git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=folder, env=ledger_core.git_environment(os.environ, os.devnull), check=True, capture_output=True, text=True
    ).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        self._scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self._scratch.cleanup)
        self.root = Path(self._scratch.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir()
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        self.settings = Settings(ledger=self.root / "ledger", state=self.state)
        self.ledger = Ledger.open(self.settings, checkout=self.checkout, git_ceiling=self.root)

    def start(self, pick="pick-1", **overrides):
        args = dict(
            item_id="item-1", repository=REPO, ticket=TICKET, line=TICKET,
            item={"ask": "do it"}, state={"state": "started"},
        )
        args.update(overrides)
        with self.ledger.write(f"start {pick}") as tx:
            tx.start_pick(pick, **args)

    def commits(self) -> int:
        return int(git(self.ledger.path, "rev-list", "--count", "HEAD"))


class SettingsTests(Base):


    def refused(self, ledger, state, worked_on=(), checkout=None):
        with self.assertRaises(SettingsRefused) as caught:
            Ledger.open(Settings(ledger, state), worked_on, checkout or self.checkout, git_ceiling=self.root)
        return str(caught.exception)




    def test_inside_treadle_checkout_by_default(self):
        with self.assertRaises(SettingsRefused):
            Ledger.open(Settings(ROOT / "ledger-here", self.state))


    def test_a_link_into_a_refused_place_does_not_get_round_it(self):
        repo = self.root / "worked"
        repo.mkdir()
        (self.root / "link").symlink_to(repo)
        self.assertIn("worked-on", self.refused(self.root / "link" / "ledger", self.state, [repo]))



    def test_reopening_a_ledger_is_fine(self):
        again = Ledger.open(self.settings, checkout=self.checkout, git_ceiling=self.root)
        self.assertEqual(again.picks(), [])




class WriteTests(Base):
    def test_a_pick_is_one_folder_one_commit_per_write(self):
        before = self.commits()
        self.start()
        self.assertEqual(self.commits(), before + 1)
        self.assertEqual(git(self.ledger.path, "status", "--porcelain"), "")
        self.assertEqual(
            sorted(p.name for p in (self.ledger.path / "picks" / "pick-1").iterdir()),
            ["item.json", "lines.jsonl"],
        )
        self.assertEqual(self.ledger.item("pick-1"), {"ask": "do it"})
        first = self.ledger.state("pick-1")
        self.assertEqual(
            first,
            {"state": "started", "item": "item-1", "repository": REPO,
             "ticket": TICKET, "line": TICKET, "seq": 1},
        )

    def test_lines_are_appended_and_numbered_and_the_last_is_current(self):
        self.start()
        for n in range(3):
            with self.ledger.write(f"line {n}") as tx:
                tx.append_state("pick-1", {"state": "running", "n": n})
        lines = self.ledger.lines("pick-1")
        self.assertEqual([line["seq"] for line in lines], [1, 2, 3, 4])
        self.assertEqual(self.ledger.state("pick-1")["n"], 2)
        text = (self.ledger.path / "picks/pick-1/lines.jsonl").read_text()
        self.assertEqual(len(text.splitlines()), 4)
        # Earlier lines are kept byte for byte: git shows only additions.
        diff = git(self.ledger.path, "diff", "HEAD~1", "HEAD", "--", "picks/pick-1/lines.jsonl")
        self.assertEqual([l for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")], [])

    def test_two_lines_in_one_write_are_numbered_in_order(self):
        self.start()
        with self.ledger.write("two") as tx:
            tx.append_state("pick-1", {"state": "a"})
            tx.append_state("pick-1", {"state": "b"})
        self.assertEqual([l["seq"] for l in self.ledger.lines("pick-1")], [1, 2, 3])




    def test_fix_order_one_write_commits_both_picks(self):
        self.start()
        before = self.commits()
        with self.ledger.write("fix") as tx:
            tx.write_outcome("pick-1", {"ending": "fix", "next": "item-2"})
            tx.start_pick(
                "pick-2", item_id="item-2", repository=REPO, ticket=TICKET, line=TICKET,
                item={"parent_outcome_sha256": "0" * 64}, state={"state": "written"},
            )
        self.assertEqual(self.commits(), before + 1)
        self.assertEqual(self.ledger.picks(), ["pick-1", "pick-2"])

    def test_commit_is_isolated_from_the_callers_git_environment(self):
        hostile = self.root / "global-config"
        hostile.write_text("[commit]\n\tgpgsign = true\n[user]\n\tname = caller\n")
        env = {
            "GIT_DIR": str(self.root / "unrelated.git"),
            "GIT_AUTHOR_NAME": "caller",
            "GIT_CONFIG_GLOBAL": str(hostile),
            "GIT_INDEX_FILE": str(self.root / "unrelated-index"),
        }
        with mock.patch.dict(os.environ, env):
            self.start()
        self.assertEqual(git(self.ledger.path, "log", "-1", "--format=%an %ae"), "treadle treadle@invalid")
        self.assertEqual(git(self.ledger.path, "remote"), "")
        self.assertFalse((self.root / "unrelated.git").exists())

    def test_a_hook_in_the_ledger_is_not_run(self):
        marker = self.root / "hook-ran"
        hook = self.ledger.path / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
        hook.chmod(0o755)
        self.start()
        self.assertFalse(marker.exists())


class FailureTests(Base):
    def test_a_state_folder_refusal_while_clearing_leftovers_is_the_ledgers_own_error(self):
        from unittest import mock

        from treadle.core import state_folder as folder_core
        from treadle.shell import state_folder

        refusal = folder_core.failure("cannot_look", "picks", "looked at", "Permission denied")
        with mock.patch.object(state_folder, "kind_of", side_effect=state_folder.StateFolderError(refusal)):
            with self.assertRaises(WriteFailed) as caught:
                self.start()
        self.assertIn("Permission denied", str(caught.exception))
        self.assertEqual(self.ledger.picks(), [])

    def assert_clean_and_unchanged(self, before):
        self.assertEqual(self.commits(), before)
        self.assertEqual(git(self.ledger.path, "status", "--porcelain"), "")
        self.assertEqual(self.ledger.picks(), [])
        picks = self.ledger.path / "picks"
        self.assertEqual(list(picks.iterdir()) if picks.exists() else [], [])

    @contextmanager
    def objects_read_only(self):
        """Git cannot store anything new: the add and the commit of a write fail for real."""
        if os.geteuid() == 0:
            self.skipTest("a read-only folder stops nothing for root")
        objects = self.ledger.path / ".git" / "objects"
        folders = [objects, *[p for p in objects.rglob("*") if p.is_dir()]]
        try:
            for folder in folders:
                folder.chmod(0o500)
            yield
        finally:
            for folder in [objects, *[p for p in objects.rglob("*") if p.is_dir()]]:
                folder.chmod(0o700)

    def test_a_forced_commit_failure_is_loud_and_leaves_nothing(self):
        before = self.commits()
        with self.objects_read_only():
            with self.assertRaises(WriteFailed) as caught:
                self.start()
        self.assertEqual(len(str(caught.exception).splitlines()), 1)
        self.assert_clean_and_unchanged(before)
        self.start()  # and the ledger still works
        self.assertEqual(self.ledger.picks(), ["pick-1"])

    def test_git_busy_is_loud_one_line_and_never_current(self):
        before = self.commits()
        lock = self.ledger.path / ".git" / "index.lock"
        lock.write_text("")  # another git holds the index
        for pick in ("pick-1", "pick-2"):
            with self.assertRaises(WriteFailed) as caught:
                self.start(pick)
            self.assertEqual(len(str(caught.exception).splitlines()), 1, str(caught.exception))
        self.assertEqual(self.commits(), before)
        self.assertEqual(self.ledger.picks(), [])
        self.assertIsNone(self.ledger.item("pick-1"))
        lock.unlink()
        self.start("pick-3")
        self.assertEqual(self.ledger.picks(), ["pick-3"])
        self.assertEqual(git(self.ledger.path, "status", "--porcelain"), "")

    def test_a_failed_append_does_not_change_the_current_state(self):
        self.start()
        with self.objects_read_only():
            with self.assertRaises(WriteFailed):
                with self.ledger.write("x") as tx:
                    tx.append_state("pick-1", {"state": "running"})
                    tx.write_outcome("pick-1", {"ending": "pass"})
        self.assertEqual(self.ledger.state("pick-1")["state"], "started")
        self.assertIsNone(self.ledger.outcome("pick-1"))
        self.assertEqual(len((self.ledger.path / "picks/pick-1/lines.jsonl").read_text().splitlines()), 1)
        self.assertEqual(git(self.ledger.path, "status", "--porcelain"), "")

    def test_a_refused_start_inside_a_block_leaves_nothing_to_commit(self):
        before = self.commits()
        for overrides in ({"state": {"seq": 1}}, {"item": {"x": "y" * 20000}}, {"item_id": "BAD"}):
            with self.ledger.write("x") as tx:
                with self.assertRaises(FormRefused):
                    tx.start_pick(
                        "pick-1", **{**dict(
                            item_id="item-1", repository=REPO, ticket=TICKET, line=TICKET,
                            item={"ask": "do it"}, state={"state": "started"}), **overrides},
                    )
                self.assertFalse((self.ledger.path / "picks" / "pick-1").exists())
        self.assertEqual(self.ledger.picks(), [])
        self.assertEqual(self.commits(), before + 3)  # empty commits only, no pick

    def test_a_step_that_fails_half_way_cannot_be_committed_even_if_the_caller_goes_on(self):
        if os.geteuid() == 0:
            self.skipTest("a read-only folder stops nothing for root")
        self.start()
        before = self.commits()
        folder = self.ledger.path / "picks" / "pick-1"
        folder.chmod(0o500)
        try:
            with self.assertRaises(WriteFailed):
                with self.ledger.write("x") as tx:
                    try:
                        tx.write_outcome("pick-1", {"ending": "pass"})
                    except OSError:
                        pass  # the caller carries on
                    tx.append_state("pick-1", {"state": "running"})
        finally:
            folder.chmod(0o700)
        self.assertEqual(self.commits(), before)
        self.assertIsNone(self.ledger.outcome("pick-1"))
        self.assertEqual(len(self.ledger.lines("pick-1")), 1)

    def test_an_error_inside_the_block_undoes_the_write(self):
        before = self.commits()
        with self.assertRaises(WriteFailed):
            with self.ledger.write("x") as tx:
                tx.start_pick(
                    "pick-1", item_id="item-1", repository=REPO, ticket=TICKET, line=TICKET,
                    item={}, state={"state": "started"},
                )
                raise RuntimeError("the caller failed")
        self.assert_clean_and_unchanged(before)

    def test_a_reader_never_sees_a_write_that_has_not_been_committed(self):
        self.start()
        seen = {}
        with self.ledger.write("x") as tx:
            tx.append_state("pick-1", {"state": "running"})
            seen["state"] = self.ledger.state("pick-1")["state"]
            seen["picks"] = self.ledger.picks()
        self.assertEqual(seen, {"state": "started", "picks": ["pick-1"]})
        self.assertEqual(self.ledger.state("pick-1")["state"], "running")

    def test_leftovers_of_a_process_that_died_mid_write_are_not_current_and_are_cleared(self):
        self.start()
        folder = self.ledger.path / "picks"
        with open(folder / "pick-1" / "lines.jsonl", "a") as handle:
            handle.write('{"state": "half"}\n')
        (folder / "pick-2").mkdir()
        (folder / "pick-2" / "item.json").write_text("{}")
        self.assertEqual(self.ledger.state("pick-1")["state"], "started")
        self.assertEqual(self.ledger.picks(), ["pick-1"])
        self.start("pick-3")
        self.assertEqual(self.ledger.picks(), ["pick-1", "pick-3"])
        self.assertEqual(len(self.ledger.lines("pick-1")), 1)
        self.assertFalse((folder / "pick-2").exists())

    def test_damage_is_reported_not_hidden(self):
        self.start()
        git(self.ledger.path, "config", "user.name", "x")
        (self.ledger.path / "picks/pick-1/item.json").write_text("not json")
        git(self.ledger.path, "add", "-A")
        git(self.ledger.path, "-c", "user.email=x@invalid", "commit", "-q", "-m", "damage")
        with self.assertRaises(LedgerDamaged):
            self.ledger.item("pick-1")


class LockTests(Base):
    def test_writers_in_two_processes_all_commit(self):
        code = (
            "import sys\n"
            "from pathlib import Path\n"
            "from treadle.shell.ledger import Ledger, Settings\n"
            "led = Ledger.open(Settings(Path(sys.argv[1]), Path(sys.argv[2])), checkout=Path(sys.argv[3]), git_ceiling=Path(sys.argv[3]).parent)\n"
            "for n in range(8):\n"
            "    with led.write('w') as tx:\n"
            "        tx.start_pick(f'{sys.argv[4]}-{n}', item_id='i', repository='repo:a/b',\n"
            "                      ticket='repo:a/b#1', line='repo:a/b#1', item={}, state={'state': 's'})\n"
        )
        args = [str(self.ledger.path), str(self.state), str(self.checkout)]
        procs = [
            subprocess.Popen([os.sys.executable, "-c", code, *args, tag], cwd=ROOT, env=ledger_core.git_environment(os.environ, os.devnull))
            for tag in ("x", "y")
        ]
        self.assertEqual([p.wait(timeout=60) for p in procs], [0, 0])
        self.assertEqual(len(self.ledger.picks()), 16)
        self.assertEqual(self.commits(), 1 + 16)
        self.assertEqual(git(self.ledger.path, "status", "--porcelain"), "")


class DamageTests(Base):
    def test_a_git_failure_is_not_read_as_absence(self):
        self.start()
        (self.ledger.path / ".git" / "HEAD").write_text("garbage\n")
        for read in (self.ledger.picks, lambda: self.ledger.lines("pick-1"), lambda: self.ledger.item("pick-1")):
            with self.assertRaises(WriteFailed):
                read()

    def test_a_non_object_line_is_damage(self):
        self.start()
        with open(self.ledger.path / "picks/pick-1/lines.jsonl", "a") as handle:
            handle.write("1\n")
        git(self.ledger.path, "add", "-A")
        git(self.ledger.path, "-c", "user.name=x", "-c", "user.email=x@invalid", "commit", "-q", "-m", "d")
        with self.assertRaises(LedgerDamaged):
            self.ledger.state("pick-1")

    def test_open_finishes_a_first_open_of_its_own_that_died(self):
        # Died after git init and before the first commit: the marker was written first.
        path = self.root / "l2"
        path.mkdir()
        (path / "LEDGER").write_text("treadle-ledger/1\n")
        git(path, "init", "-q")
        again = Ledger.open(Settings(path, self.state), checkout=self.checkout, git_ceiling=self.root)
        self.assertEqual(again.picks(), [])
        self.assertEqual(git(path, "rev-list", "--count", "HEAD"), "1")
        # Died after the marker and before git init.
        path = self.root / "l3"
        path.mkdir()
        (path / "LEDGER").write_text("treadle-ledger/1\n")
        Ledger.open(Settings(path, self.state), checkout=self.checkout, git_ceiling=self.root)
        self.assertEqual(git(path, "rev-list", "--count", "HEAD"), "1")

    def test_a_marker_that_is_a_link_is_never_written_through(self):
        path = self.root / "l4"
        path.mkdir()
        target = self.root / "elsewhere"
        (path / "LEDGER").symlink_to(target)
        with self.assertRaises(SettingsRefused):
            Ledger.open(Settings(path, self.state), checkout=self.checkout, git_ceiling=self.root)
        self.assertFalse(target.exists())

    def test_a_foreign_git_init_with_no_commit_is_refused_untouched(self):
        foreign = self.root / "foreign"
        foreign.mkdir()
        git(foreign, "init", "-q")
        before = sorted(p.name for p in foreign.iterdir()), sorted(os.listdir(foreign / ".git"))
        with self.assertRaises(SettingsRefused):
            Ledger.open(Settings(foreign, self.state), checkout=self.checkout, git_ceiling=self.root)
        self.assertEqual((sorted(p.name for p in foreign.iterdir()), sorted(os.listdir(foreign / ".git"))), before)
        self.assertEqual(subprocess.run(["git", "-C", str(foreign), "rev-parse", "--verify", "-q", "HEAD"],
                                        env=ledger_core.git_environment(os.environ, os.devnull)).returncode, 1)

    def test_a_write_cannot_be_used_after_its_block(self):
        with self.ledger.write("x") as tx:
            pass
        with self.assertRaises(WriteRefused):
            tx.write_outcome("pick-1", {})

    def test_state_folder_that_is_a_git_working_folder_is_refused(self):
        git(self.state, "init", "-q")
        with self.assertRaises(SettingsRefused):
            Ledger.open(Settings(self.root / "l3", self.state), checkout=self.checkout, git_ceiling=self.root)


class FixRoundTests(Base):
    def test_line_separators_in_a_state_line_do_not_split_it(self):
        self.start()
        for char in ("\u2028", "\u2029", "\u0085", "\x0b", "\x0c", "\x1c", "\r", "\n"):
            with self.subTest(char=repr(char)):
                with self.ledger.write("x") as tx:
                    tx.append_state("pick-1", {"state": "running", "note": f"a{char}b"})
                last = self.ledger.state("pick-1")
                self.assertEqual(last["note"], f"a{char}b")
                self.assertEqual(last["seq"], len(self.ledger.lines("pick-1")))
        self.assertEqual([l["seq"] for l in self.ledger.lines("pick-1")], list(range(1, 10)))

    def make_other_repo(self):
        other = self.root / "someone-elses"
        other.mkdir()
        git(other, "init", "-q")
        (other / "work.txt").write_text("committed\n")
        git(other, "add", "-A")
        git(other, "-c", "user.name=x", "-c", "user.email=x@invalid", "commit", "-q", "-m", "c")
        (other / "work.txt").write_text("uncommitted edit\n")
        (other / "new.txt").write_text("untracked\n")
        return other

    def test_an_existing_repository_is_refused_as_a_ledger_and_left_alone(self):
        other = self.make_other_repo()
        sorted_git_listing = os.listdir(other / ".git")
        with self.assertRaises(SettingsRefused):
            Ledger.open(Settings(other, self.state), checkout=self.checkout, git_ceiling=self.root)
        self.assertEqual((other / "work.txt").read_text(), "uncommitted edit\n")
        self.assertEqual((other / "new.txt").read_text(), "untracked\n")
        self.assertEqual(sorted(p.name for p in other.iterdir()), [".git", "new.txt", "work.txt"])
        self.assertEqual(git(other, "rev-list", "--count", "HEAD"), "1")
        self.assertEqual(os.listdir(other / ".git"), sorted_git_listing)


    def test_a_link_at_lines_is_refused_and_not_written_through(self):
        self.start()
        (self.ledger.path / "picks" / "pick-1" / "lines.jsonl").unlink()
        (self.ledger.path / "picks" / "pick-1" / "lines.jsonl").symlink_to(self.root / "elsewhere")
        git(self.ledger.path, "add", "-A")
        git(self.ledger.path, "-c", "user.name=x", "-c", "user.email=x@invalid", "commit", "-q", "-m", "l")
        with self.assertRaises(LedgerDamaged):
            with self.ledger.write("x") as tx:
                tx.append_state("pick-1", {"state": "x"})
        self.assertFalse((self.root / "elsewhere").exists())

    def test_first_opens_at_once_all_succeed(self):
        code = (
            "import sys\nfrom pathlib import Path\nfrom treadle.shell.ledger import Ledger, Settings\n"
            "Ledger.open(Settings(Path(sys.argv[1]), Path(sys.argv[2])), checkout=Path(sys.argv[3]), git_ceiling=Path(sys.argv[3]).parent)\n"
        )
        fresh = self.root / "fresh-ledger"
        procs = [
            subprocess.Popen([os.sys.executable, "-c", code, str(fresh), str(self.state), str(self.checkout)], cwd=ROOT, env=ledger_core.git_environment(os.environ, os.devnull))
            for _ in range(6)
        ]
        self.assertEqual([p.wait(timeout=60) for p in procs], [0] * 6)
        self.assertEqual(git(fresh, "rev-list", "--count", "HEAD"), "1")

    def test_the_ledger_it_made_is_reopened(self):
        self.start()
        again = Ledger.open(self.settings, checkout=self.checkout, git_ceiling=self.root)
        self.assertEqual(again.picks(), ["pick-1"])
        self.assertEqual(git(self.ledger.path, "show", "HEAD~1:LEDGER").strip(), "treadle-ledger/1")

    def test_restore_leaves_what_is_not_the_modules_alone(self):
        self.start()
        (self.ledger.path / "stray.txt").write_text("keep")
        self.start("pick-2")
        self.assertEqual((self.ledger.path / "stray.txt").read_text(), "keep")

    def test_a_picks_link_is_refused_before_anything_is_removed(self):
        outside = self.root / "outside"
        (outside / "empty1" / "e2").mkdir(parents=True)
        (outside / "keep.txt").write_text("keep")
        (self.ledger.path / "picks").symlink_to(outside)
        with self.assertRaises(LedgerDamaged):
            self.start()
        self.assertTrue((outside / "empty1" / "e2").is_dir())
        self.assertEqual((outside / "keep.txt").read_text(), "keep")

    def test_a_committed_picks_link_is_refused_before_anything_is_removed(self):
        outside = self.root / "outside"
        (outside / "empty1" / "e2").mkdir(parents=True)
        picks = self.ledger.path / "picks"
        picks.symlink_to(outside)
        git(self.ledger.path, "add", "picks")
        git(self.ledger.path, "-c", "user.name=x", "-c", "user.email=x@invalid", "commit", "-q", "-m", "link")
        with self.assertRaises(LedgerDamaged):
            self.start()
        picks.unlink()  # the link is still in the last commit, with a real folder on disk
        picks.mkdir()
        with self.assertRaises(LedgerDamaged):
            self.start()
        self.assertTrue((outside / "empty1" / "e2").is_dir())

    def test_an_untracked_link_inside_picks_is_removed_not_followed(self):
        self.start()
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep")
        (self.ledger.path / "picks" / "pick-1" / "away").symlink_to(outside)
        self.start("pick-2")
        self.assertFalse(os.path.lexists(self.ledger.path / "picks" / "pick-1" / "away"))
        self.assertEqual((outside / "keep.txt").read_text(), "keep")


class GitFolderTests(Base):
    def open_in(self, holder, ceiling=None):
        return Ledger.open(
            Settings(holder / "ledger", self.state), checkout=self.checkout, git_ceiling=ceiling or self.root
        )

    def test_an_empty_dot_git_above_is_not_a_working_folder(self):
        holder = self.root / "holder"
        (holder / ".git").mkdir(parents=True)
        self.assertEqual(self.open_in(holder).picks(), [])

    def test_a_real_working_folder_above_is_refused(self):
        holder = self.root / "real"
        holder.mkdir()
        git(holder, "init", "-q")
        with self.assertRaises(SettingsRefused):
            self.open_in(holder)

    def test_a_dot_git_file_that_names_a_real_git_folder_counts(self):
        real = self.root / "gitdir"
        real.mkdir()
        git(real, "init", "-q", "--bare")
        holder = self.root / "linked"
        holder.mkdir()
        (holder / ".git").write_text(f"gitdir: {real}\n")
        with self.assertRaises(SettingsRefused):
            self.open_in(holder)

    def test_the_ceiling_hides_what_is_above_it(self):
        git(self.root, "init", "-q")
        inner = self.root / "inner"
        inner.mkdir()
        self.assertEqual(self.open_in(inner, ceiling=inner).picks(), [])
        with self.assertRaises(SettingsRefused):
            self.open_in(inner, ceiling=self.root)

    def test_a_newline_in_a_configured_path_does_not_split_the_refusal(self):
        weird = self.root / "we\nird"
        weird.mkdir()
        with self.assertRaises(SettingsRefused) as caught:
            Ledger.open(Settings(weird / "l", self.state), [weird], self.checkout, git_ceiling=self.root)
        self.assertEqual(len(str(caught.exception).splitlines()), 1)
        self.assertIn("we\\nird", str(caught.exception))


class OverTests(Base):
    def test_a_write_cannot_be_used_after_its_block(self):
        self.start()
        with self.ledger.write("x") as tx:
            pass
        with self.assertRaises(WriteRefused):
            tx.append_state("pick-1", {"state": "x"})

    def test_a_lines_file_swapped_for_a_folder_is_put_back_by_the_next_write(self):
        self.start()
        lines = self.ledger.path / "picks/pick-1/lines.jsonl"
        lines.unlink()
        lines.mkdir()
        (lines / "x").write_text("x")
        with self.ledger.write("x") as tx:
            tx.append_state("pick-1", {"state": "x"})
        self.assertEqual([l["seq"] for l in self.ledger.lines("pick-1")], [1, 2])
        self.assertTrue(lines.is_file())


class LookupTests(Base):
    def test_walk_back_from_a_commit_to_its_pick(self):
        self.start("pick-1")
        self.start("pick-2", item_id="item-2")
        with self.ledger.write("ended") as tx:
            tx.append_state("pick-1", {"state": "ended", "commits": [COMMIT_A]})
        with self.ledger.write("ended") as tx:
            tx.append_state("pick-2", {"state": "ended", "commits": [COMMIT_B]})
        self.assertEqual(self.ledger.pick_for_commit(COMMIT_A), "pick-1")
        self.assertEqual(self.ledger.pick_for_commit(COMMIT_B), "pick-2")
        self.assertIsNone(self.ledger.pick_for_commit("c" * 40))
        with self.assertRaises(FormRefused):
            self.ledger.pick_for_commit("abc")




class ErrorCodeTests(Base):
    def test_a_refusal_keeps_its_code_and_its_message(self):
        self.start("pick-1")
        with self.assertRaises(WriteRefused) as caught:
            self.start("pick-1")
        self.assertEqual((caught.exception.code, str(caught.exception)), ("pick_exists", "pick already exists: pick-1"))
        with self.assertRaises(FormRefused) as caught:
            self.ledger.lines("Bad Pick")
        self.assertEqual(caught.exception.code, "bad_pick")

    def test_an_error_built_from_a_message_alone_has_no_code(self):
        error = WriteFailed("one line")
        self.assertEqual((error.code, str(error), error.args), (None, "one line", ("one line",)))
        self.assertEqual(LedgerError("x", code="c").code, "c")


class SeamTests(Base):
    def test_a_refused_write_makes_no_commit_and_leaves_no_file(self):
        before = self.commits()
        for call in (
            lambda: self.start(item_id="Bad Id"),
            lambda: self.start(state={"seq": 5}),
            lambda: self.start(item={"x": "y" * 20000}),
            lambda: self.start(pick="../escape"),
        ):
            with self.assertRaises(FormRefused):
                call()
        with self.assertRaises(FormRefused):
            with self.ledger.write("two\nlines"):
                pass
        self.assertEqual(self.commits(), before)
        self.assertEqual(self.ledger.picks(), [])
        self.assertEqual(git(self.ledger.path, "status", "--porcelain"), "")

    def test_the_ledger_has_no_remote_and_a_write_pushes_nothing(self):
        self.start()
        self.assertEqual(git(self.ledger.path, "remote"), "")

    def test_nothing_else_in_treadle_runs_git_on_the_ledger(self):
        # A structural check of the source: it cannot be made through the interface.
        shell = ROOT / "treadle" / "shell" / "ledger.py"
        for path in sorted((ROOT / "treadle").rglob("*.py")):
            if path != shell and re.search(r"ledger", path.read_text(), re.I):
                self.assertNotIn("subprocess", path.read_text(), str(path))


if __name__ == "__main__":
    unittest.main()
