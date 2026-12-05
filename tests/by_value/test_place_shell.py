"""Clones and places on real disk, with git. No Shuttle and no network: a closing commit is made
the way Shuttle does, by hand in a place."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from treadle.core import ledger as ledger_core
from treadle.core import place as core
from treadle.shell import place, state_folder

ROOT = Path(__file__).resolve().parents[2]
REPO = "repo:acme/widget"


def git(folder, *args, env=None):
    full = ledger_core.git_environment(os.environ, os.devnull)
    full.update(env or {})
    return subprocess.run(
        ["git", *ledger_core.GIT_OPTIONS, *args], cwd=folder, env=full, check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ).stdout.strip()


def close(folder, name, text, ref=True):
    """Make a closing commit in a place the way Shuttle does: the files as they are, child of HEAD."""
    (Path(folder) / name).write_text(text)
    before = git(folder, "rev-parse", "HEAD")
    git(folder, "add", "--force", "--all")
    tree = git(folder, "write-tree")
    after = git(folder, "commit-tree", tree, "-p", before, "-m", "closing")
    if ref:
        git(folder, "update-ref", "refs/shuttle/freeze/" + name, after)
    return after


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.items = self.root / "items"
        (self.items / "fx").mkdir(parents=True)
        (self.items / "fx" / "hello.txt").write_text("hello\n")
        run = self.items / "fx" / "run"
        run.write_text("#!/bin/sh\n")
        run.chmod(0o755)

    def first(self, place_id="p1"):
        return place.first_place(self.state, place_id, {"fixture": "fx"}, self.items)


class FirstPlaceTests(Base):
    def test_a_fixture_gives_a_clone_of_its_own_and_a_place(self):
        folder, commit = self.first()
        self.assertEqual(folder, self.state / "places" / "p1")
        self.assertEqual(git(folder, "rev-parse", "HEAD"), commit)
        self.assertEqual((folder / "hello.txt").read_text(), "hello\n")
        self.assertEqual((folder / "run").stat().st_mode & 0o777, 0o755)
        clone = self.state / "clones" / "fixture" / "fx.git"
        self.assertEqual(git(clone, "rev-parse", f"{core.START_REFERENCE}{commit}"), commit)

    def test_the_same_files_give_the_same_commit(self):
        _, one = self.first("p1")
        _, two = self.first("p2")
        self.assertEqual(one, two)

    def test_a_place_shows_no_reference_and_no_other_commit(self):
        folder, commit = self.first()
        self.assertEqual(git(folder, "for-each-ref"), "")
        self.assertEqual(git(folder, "rev-list", "--all"), commit)

    def test_a_repository_commit_is_fetched_into_its_clone(self):
        upstream = self.root / "upstream"
        upstream.mkdir()
        git(upstream, *core.init_args())
        (upstream / "a.txt").write_text("a\n")
        git(upstream, "add", "-A")
        git(upstream, "commit", "-q", "-m", "one")
        start = git(upstream, "rev-parse", "HEAD")
        folder, commit = place.first_place(
            self.state, "p1", {"repository": {"name": REPO, "commit": start}}, self.items, remote=str(upstream)
        )
        self.assertEqual(commit, start)
        self.assertEqual((folder / "a.txt").read_text(), "a\n")
        self.assertEqual(git(folder, "for-each-ref"), "")

    def test_a_place_id_is_never_reused(self):
        self.first("p1")
        with self.assertRaises(FileExistsError):
            self.first("p1")

    def test_a_bad_fixture_is_refused(self):
        with self.assertRaises(place.PlaceError):
            place.first_place(self.state, "p1", {"fixture": "nothing"}, self.items)


class NextPlaceTests(Base):
    def next_after(self, change, ref):
        folder, base = self.first()
        closing = close(folder, "out.txt", "changed\n", ref) if change else base
        reference = place.keep_closing(self.state, "fixture:fx", "p1", "run-1", closing)
        clone = self.state / "clones" / "fixture" / "fx.git"
        self.assertEqual(git(clone, "rev-parse", reference), closing)
        again = place.next_place(self.state, "fixture:fx", "p2", closing)
        self.assertEqual(git(again, "rev-parse", "HEAD"), closing)
        return again, closing, base

    def test_a_run_that_changed_nothing_gives_the_next_place(self):
        again, closing, base = self.next_after(False, False)
        self.assertEqual(closing, base)
        self.assertEqual((again / "hello.txt").read_text(), "hello\n")

    def test_a_run_that_changed_something_gives_the_next_place(self):
        again, closing, base = self.next_after(True, True)
        self.assertNotEqual(closing, base)
        self.assertEqual((again / "out.txt").read_text(), "changed\n")

    def test_the_closing_commit_needs_no_reference_in_the_place(self):
        again, closing, _ = self.next_after(True, False)
        self.assertEqual((again / "out.txt").read_text(), "changed\n")

    def test_the_next_place_shows_nothing_of_another_attempt(self):
        folder, base = self.first("p1")
        other, _ = self.first("p2")
        mine = close(folder, "out.txt", "mine\n")
        theirs = close(other, "out.txt", "theirs\n")
        place.keep_closing(self.state, "fixture:fx", "p1", "run-1", mine)
        place.keep_closing(self.state, "fixture:fx", "p2", "run-2", theirs)
        again = place.next_place(self.state, "fixture:fx", "p3", mine)
        self.assertEqual(git(again, "for-each-ref"), "")
        self.assertEqual(git(again, "rev-list", "--all").split(), [mine, base])
        self.assertEqual(git(again, "rev-list", "HEAD").split(), [mine, base])
        probe = subprocess.run(["git", "-C", str(again), "cat-file", "-e", theirs], capture_output=True,
                               env=ledger_core.git_environment(os.environ, os.devnull))
        self.assertNotEqual(probe.returncode, 0)

    def test_the_guard_fires_when_the_record_names_a_commit_the_place_lacks(self):
        folder, _ = self.first()
        close(folder, "out.txt", "changed\n")
        with self.assertRaises(place.PlaceError) as caught:
            place.keep_closing(self.state, "fixture:fx", "p1", "run-1", "c" * 40)
        self.assertEqual(caught.exception.refusal.kind, "failed")
        clone = self.state / "clones" / "fixture" / "fx.git"
        self.assertEqual(git(clone, "for-each-ref", "refs/treadle/run"), "")

    def test_the_guard_fires_when_the_reference_does_not_lead_to_the_closing_commit(self):
        folder, base = self.first()
        closing = close(folder, "out.txt", "changed\n")
        place.keep_closing(self.state, "fixture:fx", "p1", "run-1", closing)
        # the same closing commit again (a keep that crashed after its fetch) is accepted
        self.assertEqual(place.keep_closing(self.state, "fixture:fx", "p1", "run-1", closing), "refs/treadle/run/run-1")
        # the same run id and another commit, a child of the first as well as not: refused by the core
        later = close(folder, "more.txt", "more\n")
        for other in (later, base):
            with self.assertRaises(place.PlaceError) as caught:
                place.keep_closing(self.state, "fixture:fx", "p1", "run-1", other)
            self.assertEqual(caught.exception.refusal.code, "run_id_reused")
        clone = self.state / "clones" / "fixture" / "fx.git"
        self.assertEqual(git(clone, "rev-parse", "refs/treadle/run/run-1"), closing)

    def test_an_unknown_closing_commit_gives_no_place(self):
        self.first()
        with self.assertRaises(place.PlaceError):
            place.next_place(self.state, "fixture:fx", "p2", "d" * 40)
        self.assertFalse((self.state / "places" / "p2").exists())


class ReadBackGuardTests(Base):
    def test_the_read_back_refuses_a_reference_that_leads_elsewhere(self):
        from unittest import mock

        folder, _ = self.first()
        closing = close(folder, "out.txt", "changed\n")
        real = place._git

        def lying(cwd, *args, **kwargs):
            out = real(cwd, *args, **kwargs)
            return "e" * 40 if args[0] == "rev-parse" else out

        with mock.patch.object(place, "_git", lying):
            with self.assertRaises(place.PlaceError) as caught:
                place.keep_closing(self.state, "fixture:fx", "p1", "run-1", closing)
        self.assertEqual(caught.exception.refusal.code, "head_is_not_closing_commit")
        clone = self.state / "clones" / "fixture" / "fx.git"
        self.assertEqual(git(clone, "for-each-ref", "refs/treadle/run"), "")  # the refused keep left no reference


class OpenPlacesTests(Base):
    def test_a_state_folder_that_cannot_be_written_says_why(self):
        self.state.chmod(0o500)
        self.addCleanup(self.state.chmod, 0o700)
        if os.access(self.state, os.W_OK):
            self.skipTest("permissions are not enforced for this user")
        with self.assertRaises(place.PlaceError) as caught:
            place.sweep(self.state, keep=())
        self.assertEqual(caught.exception.refusal.code, "cannot_open_places")


class RefusalsAreThePlaceModulesOwnTests(Base):
    def test_a_clones_folder_that_cannot_be_made_has_its_own_code(self):
        self.state.chmod(0o500)
        self.addCleanup(self.state.chmod, 0o700)
        if os.access(self.state, os.W_OK):
            self.skipTest("permissions are not enforced for this user")
        with self.assertRaises(place.PlaceError) as caught:
            place.ensure_clone(self.state, "fixture:fx")
        self.assertEqual(caught.exception.refusal.code, "cannot_open_clones")

    def test_a_failure_to_make_a_place_other_than_an_existing_one_is_a_place_error(self):
        from unittest import mock

        folder, commit = self.first("p1")
        clone = self.state / "clones" / "fixture" / "fx.git"
        real_mkdir = os.mkdir

        def refuse_p2(name, *args, **kwargs):
            if name == "p2":
                raise PermissionError(13, "Permission denied")
            return real_mkdir(name, *args, **kwargs)

        with mock.patch.object(place.state_folder.os, "mkdir", refuse_p2):
            with self.assertRaises(place.PlaceError) as caught:
                place.make_place(self.state, clone, "p2", commit)
        self.assertEqual(caught.exception.refusal.code, "cannot_make")

    def test_a_link_swapped_into_the_clone_path_is_not_followed_by_the_fixture_snapshot(self):
        self.first("p1")
        clone = self.state / "clones" / "fixture" / "fx.git"
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        os.rename(clone, self.root / "moved.git")
        clone.symlink_to(elsewhere)
        with self.assertRaises(place.PlaceError):
            place.snapshot_fixture(self.state, clone, self.items / "fx")
        self.assertEqual(list(elsewhere.iterdir()), [])


class SnapshotReferenceTests(Base):
    def test_a_mount_at_clones_is_refused_on_the_snapshot_path(self):
        from unittest import mock

        self.first("p1")
        clone = self.state / "clones" / "fixture" / "fx.git"
        real = place.state_folder.mount_id
        patched = lambda fd: real(fd) + 1 if os.readlink(f"/proc/self/fd/{fd}").endswith("/state/clones") else real(fd)
        with mock.patch.object(place.state_folder, "mount_id", patched):
            with self.assertRaises(place.PlaceError) as caught:
                place.snapshot_fixture(self.state, clone, self.items / "fx")
        self.assertEqual(caught.exception.refusal.code, "other_mount")

    def test_a_clone_outside_the_state_folder_is_refused(self):
        with self.assertRaises(place.PlaceError) as caught:
            place.snapshot_fixture(self.state, self.root / "elsewhere.git", self.items / "fx")
        self.assertEqual(caught.exception.refusal.code, "leaves_folder")


class RelativePathTests(Base):
    def test_a_relative_state_and_items_folder_work(self):
        here = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, here)
        folder, commit = place.first_place(Path("state"), "r1", {"fixture": "fx"}, Path("items"))
        closing = close(folder, "out.txt", "x\n")
        self.assertNotEqual(closing, commit)
        place.keep_closing(Path("state"), "fixture:fx", "r1", "run-1", closing)
        again = place.next_place(Path("state"), "fixture:fx", "r2", closing)
        self.assertEqual(git(again, "rev-parse", "HEAD"), closing)
        self.assertEqual((again / "out.txt").read_text(), "x\n")

    def test_the_fixture_clone_keeps_no_scratch_index(self):
        self.first()
        clone = self.state / "clones" / "fixture" / "fx.git"
        self.assertEqual([n for n in os.listdir(clone) if n.startswith("index") or n == "treadle-index"], [])


class FixtureLinkTests(Base):
    def test_a_link_at_any_segment_of_a_fixture_path_is_refused(self):
        outside = self.root / "outside"
        (outside / "sub").mkdir(parents=True)
        (outside / "sub" / "f.txt").write_text("x\n")
        os.symlink(outside, self.items / "via")
        for fixture in ("via/sub", "via"):
            with self.assertRaises(place.PlaceError, msg=fixture):
                place.first_place(self.state, "p9", {"fixture": fixture}, self.items)
        (self.items / "real").mkdir()
        os.symlink(outside / "sub", self.items / "real" / "last")
        with self.assertRaises(place.PlaceError):
            place.first_place(self.state, "p9", {"fixture": "real/last"}, self.items)


class RemovalTests(Base):
    def test_the_finished_place_is_deleted(self):
        folder, _ = self.first()
        place.remove_place(self.state, "p1")
        self.assertFalse(os.path.lexists(folder))

    def test_a_link_planted_as_a_place_is_unlinked_not_followed(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep\n")
        (self.state / "places").mkdir()
        os.symlink(outside, self.state / "places" / "evil")
        place.remove_place(self.state, "evil")
        self.assertFalse(os.path.lexists(self.state / "places" / "evil"))
        self.assertEqual((outside / "keep.txt").read_text(), "keep\n")

    def test_a_link_inside_a_place_is_not_followed(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep\n")
        folder, _ = self.first()
        os.symlink(outside, folder / "trap")
        place.remove_place(self.state, "p1")
        self.assertFalse(os.path.lexists(folder))
        self.assertEqual((outside / "keep.txt").read_text(), "keep\n")

    def test_the_sweep_does_not_follow_links_and_keeps_the_alive(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep\n")
        self.first("old-1")
        self.first("alive")
        os.symlink(outside, self.state / "places" / "evil")
        os.symlink(outside / "keep.txt", self.state / "places" / "evil-file")
        plan = place.sweep(self.state, keep={"alive"})
        self.assertEqual(sorted(plan.removed), ["evil", "evil-file", "old-1"])
        self.assertEqual(sorted(os.listdir(self.state / "places")), ["alive"])
        self.assertEqual((outside / "keep.txt").read_text(), "keep\n")

    def test_the_sweep_leaves_a_name_that_is_not_ours(self):
        self.first("old-1")
        (self.state / "places" / "Not Ours").mkdir()
        plan = place.sweep(self.state, keep=())
        self.assertEqual(plan.left, ("Not Ours",))
        self.assertTrue((self.state / "places" / "Not Ours").is_dir())

    def test_a_places_folder_that_is_a_link_is_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "victim").mkdir()
        os.symlink(outside, self.state / "places")
        with self.assertRaises(place.PlaceError):
            place.sweep(self.state, keep=())
        with self.assertRaises(place.PlaceError):
            place.remove_place(self.state, "victim")
        self.assertTrue((outside / "victim").is_dir())

    def test_a_name_that_climbs_out_is_refused(self):
        self.first()
        outside = self.root / "outside"
        outside.mkdir()
        for name in ("..", "../outside", "p1/x"):
            with self.assertRaises(place.PlaceError):
                place.remove_place(self.state, name)
        self.assertTrue(outside.is_dir())


class CommandTests(Base):
    def test_the_place_command_still_makes_a_place_with_a_base_commit(self):
        item = self.root / "item.json"
        item.write_text((ROOT / "tests/data/item-minimal.json").read_text())
        (self.root / "fixture").mkdir()
        (self.root / "fixture" / "run").write_text("#!/bin/sh\n")
        (self.root / "fixture" / "run").chmod(0o755)
        results = [
            subprocess.run(
                [sys.executable, "-m", "treadle", "place", str(item), str(self.root / name)],
                cwd=ROOT, env={**ledger_core.git_environment(os.environ, os.devnull),
                               "GIT_DIR": str(self.root / "unrelated.git"), "GIT_AUTHOR_NAME": "caller"},
                check=True, capture_output=True, text=True,
            ).stdout.strip()
            for name in ("one", "two")
        ]
        self.assertRegex(results[0], r"^[a-f0-9]{40}$")
        self.assertEqual(results[0], results[1])
        self.assertEqual((self.root / "one" / "run").stat().st_mode & 0o777, 0o755)
        self.assertEqual(git(self.root / "one", "for-each-ref"), "")


class PlaceCommandCleanUpTests(Base):
    """The `place` command, when a step fails after it made the destination."""

    def failing_command(self):
        folder = self.root / "made"
        fixture = self.root / "fixture-to-fail"
        from unittest import mock

        fixture.mkdir()
        (fixture / "a.txt").write_text("a", encoding="utf-8")
        return fixture, folder, mock.patch.object(place.core, "checkout_args", return_value=("no-such-command",))

    def test_the_destination_it_made_is_removed(self):
        """Pins unchanged behaviour: the destination was removed before."""
        from unittest import mock

        fixture, folder, fail = self.failing_command()
        with fail, self.assertRaises(place.PlaceError):
            place.make_fixture_place(fixture, folder)
        self.assertFalse(os.path.lexists(folder))

    def test_a_removal_the_helper_refuses_leaves_the_first_failure_to_be_reported(self):
        from unittest import mock

        fixture, folder, fail = self.failing_command()
        refusal = state_folder.StateFolderError(state_folder.core.failure("not_removed", "made", "removed", "stuck"))
        real_remove, asked = state_folder.Folder.remove, []

        def remove(held, name):
            if name != "made":  # the snapshot's own scratch folder is removed as usual
                return real_remove(held, name)
            asked.append(name)
            raise refusal

        with fail, mock.patch.object(state_folder.Folder, "remove", remove):
            with self.assertRaises(place.PlaceError) as raised:
                place.make_fixture_place(fixture, folder)
        self.assertEqual(asked, ["made"])
        self.assertIn("no-such-command", str(raised.exception))
        self.assertTrue(folder.is_dir())


class RemovalSafetyTests(Base):
    def make_victim(self):
        victim = self.root / "victim"
        (victim / "p4").mkdir(parents=True)
        (victim / "p4" / "precious").write_text("keep\n")
        return victim

    def test_swapping_places_for_a_link_mid_removal_does_not_leave_it(self):
        from unittest import mock

        victim = self.make_victim()
        self.first("p4")
        real = state_folder._remove_entry
        swapped = []

        def swap_then_remove(parent_fd, name, root):
            if not swapped:
                swapped.append(True)
                os.rename(self.state / "places", self.state / "places-moved")
                os.symlink(victim, self.state / "places")
            return real(parent_fd, name, root)

        with mock.patch.object(state_folder, "_remove_entry", swap_then_remove):
            place.remove_place(self.state, "p4")
        self.assertEqual((victim / "p4" / "precious").read_text(), "keep\n")
        self.assertFalse((self.state / "places-moved" / "p4").exists())  # it removed its own place

    def _refuses_mnt(self, patched, expect):
        from unittest import mock

        self.first("p1")
        mnt = self.state / "places" / "p1" / "mnt"
        mnt.mkdir()
        (mnt / "inside").write_text("keep\n")
        with mock.patch.object(state_folder, patched[0], patched[1](self)):
            with self.assertRaises(place.PlaceError) as caught:
                place.remove_place(self.state, "p1")
        self.assertIn(expect, caught.exception.refusal.message)
        self.assertEqual((mnt / "inside").read_text(), "keep\n")

    @staticmethod
    def _is_mnt(fd):
        return os.readlink(f"/proc/self/fd/{fd}").endswith("/p1/mnt")

    def test_a_folder_on_another_device_is_not_entered(self):
        from types import SimpleNamespace

        real, real_lstat = os.fstat, os.lstat

        def fake_for(test):
            def fake(fd):
                seen = real(fd)
                if test._is_mnt(fd):
                    return SimpleNamespace(st_mode=seen.st_mode, st_dev=seen.st_dev + 1, st_ino=seen.st_ino)
                return seen
            return fake

        def fake_lstat(path, *args, **kwargs):
            seen = real_lstat(path, *args, **kwargs)
            if path == "mnt":
                return SimpleNamespace(st_mode=seen.st_mode, st_dev=seen.st_dev + 1, st_ino=seen.st_ino)
            return seen

        from unittest import mock

        self.first("p1")
        mnt = self.state / "places" / "p1" / "mnt"
        mnt.mkdir()
        (mnt / "inside").write_text("keep\n")
        with mock.patch.object(place.os, "fstat", fake_for(self)), mock.patch.object(place.os, "lstat", fake_lstat):
            with self.assertRaises(place.PlaceError) as caught:
                place.remove_place(self.state, "p1")
        self.assertIn("another device", caught.exception.refusal.message)
        self.assertEqual((mnt / "inside").read_text(), "keep\n")

    def test_a_folder_on_another_mount_of_the_same_device_is_not_entered(self):
        real = state_folder.mount_id
        self._refuses_mnt(("mount_id", lambda test: lambda fd: real(fd) + 1 if test._is_mnt(fd) else real(fd)), "another mount")

    def test_an_unreadable_mount_id_refuses_rather_than_goes_on(self):
        real = state_folder.mount_id
        self._refuses_mnt(("mount_id", lambda test: lambda fd: None if test._is_mnt(fd) else real(fd)), "could not be read")

    def test_a_real_bind_mount_is_not_entered(self):
        import shutil as _shutil

        if not _shutil.which("unshare") or subprocess.run(["unshare", "-r", "-m", "true"], capture_output=True,
                                                       env=ledger_core.git_environment(os.environ, os.devnull)).returncode != 0:
            self.skipTest("no user and mount namespace here")
        victim = self.root / "victim"
        victim.mkdir()
        (victim / "keep.txt").write_text("keep\n")
        script = (
            "import sys; from pathlib import Path; from treadle.shell import place\n"
            "state, victim = Path(sys.argv[1]), Path(sys.argv[2])\n"
            "items = state.parent / 'items'\n"
            "folder, _ = place.first_place(state, 'p1', {'fixture': 'fx'}, items)\n"
            "(folder / 'mnt').mkdir()\n"
            "import subprocess\n"
            "if subprocess.run(['mount', '--bind', str(victim), str(folder / 'mnt')]).returncode: sys.exit(77)\n"
            "try:\n    place.remove_place(state, 'p1')\nexcept place.PlaceError as e:\n    print('refused', e)\n"
            "else:\n    sys.exit(3)\n"
        )
        done = subprocess.run(
            ["unshare", "-r", "-m", sys.executable, "-c", script, str(self.state), str(victim)],
            cwd=ROOT, capture_output=True, text=True, env=ledger_core.git_environment(os.environ, os.devnull),
        )
        if done.returncode == 77:
            self.skipTest("mount is not allowed here")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("another mount", done.stdout)
        self.assertEqual((victim / "keep.txt").read_text(), "keep\n")

    def test_a_read_only_folder_inside_a_place_is_removed(self):
        folder, _ = self.first("p1")
        (folder / "ro" / "deeper").mkdir(parents=True)
        (folder / "ro" / "deeper" / "f").write_text("x\n")
        (folder / "ro" / "deeper").chmod(0o500)
        (folder / "ro").chmod(0o500)
        (folder / "zero").mkdir()
        (folder / "zero" / "f").write_text("x\n")
        (folder / "zero").chmod(0o000)
        place.remove_place(self.state, "p1")
        self.assertFalse(os.path.lexists(folder))

    def test_one_stuck_place_does_not_stop_the_sweep(self):
        from unittest import mock

        self.first("a-stuck")
        self.first("b-fine")
        real = os.rmdir

        def stuck(path, *args, **kwargs):
            if path == "a-stuck":
                raise PermissionError(13, "Permission denied")
            return real(path, *args, **kwargs)

        with mock.patch.object(place.os, "rmdir", stuck):
            report = place.sweep(self.state, keep=())
        self.assertEqual(report.removed, ("b-fine",))
        self.assertEqual([name for name, _ in report.failed], ["a-stuck"])
        self.assertTrue((self.state / "places" / "b-fine").exists() is False)


if __name__ == "__main__":
    unittest.main()