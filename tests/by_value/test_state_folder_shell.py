"""The state-folder helper on real disk: no link followed, no path left, no mount entered, one descriptor held.

Each test makes its own folders under a temporary one and removes them. A few tests go through the helper only;
the places and the lock file that use it have their own tests in the place and in-flight test files.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from treadle.core import ledger as ledger_core
from treadle.core import state_folder as core
from treadle.shell import state_folder as helper
from treadle.shell.state_folder import Folder, StateFolderError

ROOT = Path(__file__).resolve().parents[2]


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir()
        self.victim = self.root / "victim"  # what a swapped-in link points at: it must never change
        (self.victim / "inner").mkdir(parents=True)
        (self.victim / "keep.txt").write_text("keep\n")

    def assertVictimUntouched(self):
        self.assertEqual(sorted(p.name for p in self.victim.iterdir()), ["inner", "keep.txt"])
        self.assertEqual((self.victim / "keep.txt").read_text(), "keep\n")
        self.assertEqual(list((self.victim / "inner").iterdir()), [])

    def open_state(self):
        folder = helper.open_state(self.state)
        self.addCleanup(folder.close)
        return folder

    def refusal(self, call, *args, **kwargs):
        with self.assertRaises(StateFolderError) as caught:
            call(*args, **kwargs)
        return caught.exception.refusal


class PathsTests(Base):
    def test_a_path_is_made_absolute_once_and_a_link_in_it_is_resolved(self):
        link = self.root / "link"
        link.symlink_to(self.state)
        self.assertEqual(helper.real_path(link), self.state)
        here = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, here)
        self.assertEqual(helper.real_path("state"), self.state)

    def test_the_kind_of_a_path_is_looked_at_without_following_a_link(self):
        (self.root / "file").write_text("x")
        (self.root / "link").symlink_to(self.state)
        (self.root / "dangling").symlink_to(self.root / "nowhere")
        kinds = {name: helper.kind_of(self.root / name) for name in ("state", "file", "link", "dangling", "nowhere", "file/under")}
        self.assertEqual(kinds, {"state": "folder", "file": "other", "link": "link", "dangling": "link", "nowhere": "missing", "file/under": "missing"})

    def test_is_folder_follows_a_link(self):
        (self.root / "link").symlink_to(self.state)
        self.assertTrue(helper.is_folder(self.root / "link"))
        self.assertFalse(helper.is_folder(self.root / "nowhere"))


class OpeningTests(Base):
    def test_a_folder_below_the_state_folder_is_made_and_opened(self):
        with self.open_state().descend("clones", "repo") as folder:
            self.assertEqual(Path(folder.path), self.state / "clones" / "repo")
        self.assertTrue((self.state / "clones" / "repo").is_dir())

    def test_a_runs_bulk_folder_is_reached_through_the_owned_bulk_area(self):
        bulk = getattr(core, "BULK", None)
        self.assertEqual(bulk, "bulk")
        with self.open_state().descend(bulk, "pick-a", "pick-a-r1", "records") as folder:
            self.assertEqual(Path(folder.path), self.state / "bulk" / "pick-a" / "pick-a-r1" / "records")
        self.assertTrue((self.state / "bulk" / "pick-a" / "pick-a-r1" / "records").is_dir())

    def test_without_make_a_missing_folder_is_a_refusal_and_nothing_is_made(self):
        refusal = self.refusal(self.open_state().descend, "places", make=False)
        self.assertEqual((refusal.kind, refusal.code), ("failed", "cannot_open"))
        self.assertFalse((self.state / "places").exists())

    def test_no_name_gives_the_same_folder_again(self):
        state = self.open_state()
        with state.descend() as again:
            self.assertNotEqual(again.fd, state.fd)
            self.assertEqual(again.path, state.path)

    def test_a_file_in_place_of_a_folder_is_refused(self):
        (self.state / "places").write_text("x")
        refusal = self.refusal(self.open_state().descend, "places")
        self.assertEqual(refusal.code, "not_a_folder")

    def test_a_link_in_place_of_the_state_folder_is_not_followed(self):
        link = self.root / "state-link"
        link.symlink_to(self.victim)
        self.assertEqual(self.refusal(Folder._open_at, link).code, "not_a_folder")
        self.assertVictimUntouched()

    def test_a_link_in_place_of_a_folder_is_not_followed(self):
        (self.state / "places").symlink_to(self.victim)
        refusal = self.refusal(self.open_state().descend, "places")
        self.assertEqual(refusal.code, "not_a_folder")
        self.assertVictimUntouched()

    def test_a_link_in_place_of_an_intermediate_folder_is_not_followed(self):
        (self.state / "clones").mkdir()
        (self.state / "clones" / "repo").symlink_to(self.victim)
        refusal = self.refusal(self.open_state().descend_path, "clones/repo/acme/widget.git")
        self.assertEqual(refusal.code, "not_a_folder")
        self.assertVictimUntouched()  # nothing was made through the link

    def test_a_link_in_place_of_the_last_entry_is_not_followed(self):
        clones = self.open_state().descend("clones")
        (self.state / "clones" / "x.git").symlink_to(self.victim)
        refusal = self.refusal(clones.make_child, "x.git")
        self.assertEqual(refusal.code, "not_a_folder")
        self.assertEqual(self.refusal(clones.open_file, "x.git", os.O_RDWR | os.O_CREAT).code, "cannot_open")
        self.assertVictimUntouched()

    def test_a_link_to_a_file_is_not_opened_for_writing_or_created_through(self):
        locks = self.open_state().descend("locks")
        (self.state / "locks" / "a.lock").symlink_to(self.victim / "keep.txt")
        self.refusal(locks.open_file, "a.lock", os.O_RDWR | os.O_CREAT)
        (self.state / "locks" / "b.lock").symlink_to(self.victim / "new-file")
        self.refusal(locks.open_file, "b.lock", os.O_RDWR | os.O_CREAT)  # a dangling link: not created through
        self.assertFalse((self.victim / "new-file").exists())
        self.assertEqual((self.victim / "keep.txt").read_text(), "keep\n")  # the target of the first link is unchanged

    def test_a_state_folder_that_cannot_be_written_says_why(self):
        self.state.chmod(0o500)
        self.addCleanup(self.state.chmod, 0o700)
        if os.access(self.state, os.W_OK):
            self.skipTest("permissions are not enforced for this user")
        refusal = self.refusal(self.open_state().descend, "places")
        self.assertEqual((refusal.kind, refusal.code), ("failed", "cannot_open"))
        self.assertIn("Permission denied", refusal.message)
        self.assertNotIn("\n", refusal.message)
        self.assertEqual(self.refusal(self.open_state().make, "x").code, "cannot_make")

    def test_a_read_only_folder_that_already_has_what_is_wanted_can_still_be_opened(self):
        (self.state / "places").mkdir()
        self.state.chmod(0o500)
        self.addCleanup(self.state.chmod, 0o700)
        with self.open_state().descend("places") as places:
            self.assertEqual(places.entries(), [])


class LeavingTheFolderTests(Base):
    def test_a_path_that_goes_up_or_is_absolute_is_refused_before_anything_is_opened(self):
        state = self.open_state()
        for path in ("..", "../victim", "clones/../../victim", "/", str(self.victim), "a//b", ""):
            with self.subTest(path):
                self.assertEqual(self.refusal(state.descend_path, path).kind, "unsafe")
        self.assertEqual(list(self.state.iterdir()), [])  # not even the first folder of a bad path was made

    def test_a_name_that_is_not_one_plain_entry_is_refused_by_every_operation(self):
        state = self.open_state()
        (self.state / "inner").mkdir()
        for name in ("..", ".", "", "a/b", str(self.victim)):
            with self.subTest(name):
                for call, args in ((state.descend, (name,)), (state.kind, (name,)), (state.make, (name,)),
                                   (state.make_child, (name,)), (state.open_file, (name, os.O_RDWR)),
                                   (state.identity_of, (name,)), (state.remove, (name,)), (state.place, (name,))):
                    self.assertEqual(self.refusal(call, *args).code, "bad_name", (call.__name__, name))
        self.assertVictimUntouched()
        self.assertTrue((self.state / "inner").is_dir())

    def test_remove_by_a_path_up_the_tree_does_not_remove_the_parent(self):
        (self.state / "places").mkdir()
        places = self.open_state().descend("places")
        self.refusal(places.remove, "..")
        self.assertTrue(self.state.is_dir())


class SwappedAtEachStepTests(Base):
    """A link put where a folder was, after the folder was opened, changes nothing: work follows the descriptor."""

    def swap_for_link(self, path: Path):
        os.rename(path, path.with_name(path.name + "-moved"))
        path.symlink_to(self.victim)

    def test_the_state_folder_swapped_after_it_was_opened(self):
        state = self.open_state()
        self.swap_for_link(self.state)
        with state.descend("places") as places:
            places.make("p1")
        self.assertVictimUntouched()
        self.assertTrue((self.root / "state-moved" / "places" / "p1").is_dir())  # it worked in the folder it opened

    def test_an_intermediate_folder_swapped_after_it_was_opened(self):
        clones = self.open_state().descend("clones")
        self.swap_for_link(self.state / "clones")
        with clones.descend("repo") as repo:
            repo.make("x.git")
        self.assertVictimUntouched()
        self.assertTrue((self.state / "clones-moved" / "repo" / "x.git").is_dir())

    def test_the_last_entry_swapped_between_the_check_and_the_use(self):
        locks = self.open_state().descend("locks")
        (self.state / "locks" / "a.lock").write_text("x")
        self.assertEqual(locks.kind("a.lock"), "other")  # the check
        (self.state / "locks" / "a.lock").unlink()
        (self.state / "locks" / "a.lock").symlink_to(self.victim / "keep.txt")  # the swap
        self.assertEqual(self.refusal(locks.open_file, "a.lock", os.O_RDWR).code, "cannot_open")  # the use
        self.assertEqual((self.victim / "keep.txt").read_text(), "keep\n")

    def test_a_folder_swapped_for_another_between_the_look_and_the_open_is_refused_on_removal(self):
        places = self.open_state().descend("places")
        (self.state / "places" / "p1").mkdir()
        real_open, swapped = os.open, []

        def swap_then_open(path, flags, *args, **kwargs):
            if path == "p1" and flags & os.O_PATH and not swapped:
                swapped.append(True)
                os.rename(self.state / "places" / "p1", self.state / "places" / "p1-moved")
                (self.state / "places" / "p1").mkdir()
            return real_open(path, flags, *args, **kwargs)

        with mock.patch.object(helper.os, "open", swap_then_open):
            refusal = self.refusal(places.remove, "p1")
        self.assertEqual(refusal.code, "swapped")
        self.assertTrue((self.state / "places" / "p1-moved").is_dir())  # nothing of the other folder was removed

    def test_a_folder_swapped_for_a_link_between_the_look_and_the_open_is_not_followed(self):
        places = self.open_state().descend("places")
        (self.state / "places" / "p1").mkdir()
        real_open, swapped = os.open, []

        def swap_then_open(path, flags, *args, **kwargs):
            if path == "p1" and flags & os.O_PATH and not swapped:
                swapped.append(True)
                shutil.rmtree(self.state / "places" / "p1")
                (self.state / "places" / "p1").symlink_to(self.victim)
            return real_open(path, flags, *args, **kwargs)

        with mock.patch.object(helper.os, "open", swap_then_open):
            self.refusal(places.remove, "p1")
        self.assertVictimUntouched()


class FilesTests(Base):
    def test_a_file_is_made_once_and_never_replaced_or_followed(self):
        folder = self.open_state()
        folder.create_file("a.json", b"one")
        self.assertEqual((self.state / "a.json").read_bytes(), b"one")
        with self.assertRaises(FileExistsError):
            folder.create_file("a.json", b"two")
        (self.state / "b.json").symlink_to(self.victim / "new")
        with self.assertRaises(FileExistsError):
            folder.create_file("b.json", b"two")
        self.assertEqual((self.state / "a.json").read_bytes(), b"one")
        self.assertFalse((self.victim / "new").exists())
        self.assertEqual(self.refusal(folder.create_file, "../x", b"").code, "bad_name")

    def test_a_regular_file_is_read_in_blocks_and_stops_when_told(self):
        (self.state / "f").write_bytes(b"abcdefghij")
        blocks = []
        self.open_state().read_regular("f", lambda block: blocks.append(block) or True, block=4)
        self.assertEqual(blocks, [b"abcd", b"efgh", b"ij"])
        blocks.clear()
        self.open_state().read_regular("f", lambda block: blocks.append(block) and False, block=4)
        self.assertEqual(blocks, [b"abcd"])

    def test_what_is_not_a_regular_file_says_why(self):
        folder = self.open_state()
        (self.state / "real").write_text("x")
        (self.state / "link").symlink_to(self.state / "real")
        (self.state / "dir").mkdir()
        os.mkfifo(self.state / "pipe")
        codes = {name: self.refusal(folder.read_regular, name, lambda block: True).code for name in ("nothing", "link", "dir", "pipe")}
        self.assertEqual(codes, {"nothing": "absent", "link": "linked", "dir": "not_regular", "pipe": "not_regular"})


class RemovalTests(Base):
    def folder(self):
        (self.state / "places" / "p1" / "a" / "b").mkdir(parents=True)
        (self.state / "places" / "p1" / "a" / "b" / "f").write_text("x\n")
        return self.open_state().descend("places")

    def test_a_tree_is_removed_entry_by_entry(self):
        places = self.folder()
        places.remove("p1")
        self.assertEqual(places.entries(), [])

    def test_a_link_is_unlinked_as_itself_and_what_it_points_at_is_kept(self):
        places = self.open_state().descend("places")
        (self.state / "places" / "p1").symlink_to(self.victim)
        (self.state / "places" / "p2").mkdir()
        (self.state / "places" / "p2" / "inside").symlink_to(self.victim)
        places.remove("p1")
        places.remove("p2")
        self.assertEqual(places.entries(), [])
        self.assertVictimUntouched()

    def test_a_missing_name_is_a_refusal(self):
        self.assertEqual(self.refusal(self.open_state().remove, "nothing").code, "not_there")

    def test_a_read_only_tree_is_removed(self):
        places = self.folder()
        deep = self.state / "places" / "p1" / "a" / "b"
        deep.chmod(0o500)
        deep.parent.chmod(0o500)
        (self.state / "places" / "p1" / "zero").mkdir()
        (self.state / "places" / "p1" / "zero" / "f").write_text("x\n")
        (self.state / "places" / "p1" / "zero").chmod(0o000)
        places.remove("p1")
        self.assertEqual(places.entries(), [])

    def test_a_folder_that_cannot_be_removed_is_a_refusal_with_a_fixed_code(self):
        places = self.folder()
        with mock.patch.object(helper.os, "rmdir", side_effect=PermissionError(13, "Permission denied")):
            refusal = self.refusal(places.remove, "p1")
        self.assertEqual((refusal.kind, refusal.code), ("failed", "not_removed"))
        self.assertIn("p1 could not be removed", refusal.message)

    def test_a_tree_deeper_than_the_interpreter_allows_is_a_refusal_not_a_crash(self):
        places = self.folder()
        with mock.patch.object(helper, "_remove_entry", side_effect=RecursionError("deep")):
            self.assertEqual(self.refusal(places.remove, "p1").code, "not_removed")


class MountTests(Base):
    def folder(self):
        mnt = self.state / "places" / "p1" / "mnt"
        mnt.mkdir(parents=True)
        (mnt / "inside").write_text("keep\n")
        return self.open_state().descend("places"), mnt

    @staticmethod
    def is_mnt(fd):
        return os.readlink(f"/proc/self/fd/{fd}").endswith("/p1/mnt")

    def test_a_folder_on_another_mount_of_the_same_device_is_not_entered(self):
        places, mnt = self.folder()
        real = helper.mount_id
        with mock.patch.object(helper, "mount_id", lambda fd: real(fd) + 1 if self.is_mnt(fd) else real(fd)):
            refusal = self.refusal(places.remove, "p1")
        self.assertEqual((refusal.kind, refusal.code), ("unsafe", "other_mount"))
        self.assertEqual((mnt / "inside").read_text(), "keep\n")

    def test_an_unreadable_mount_id_refuses_rather_than_goes_on(self):
        places, mnt = self.folder()
        real = helper.mount_id
        with mock.patch.object(helper, "mount_id", lambda fd: None if self.is_mnt(fd) else real(fd)):
            self.assertEqual(self.refusal(places.remove, "p1").code, "mount_unknown")
        self.assertEqual((mnt / "inside").read_text(), "keep\n")

    def test_the_mount_id_of_a_real_descriptor_is_read_and_a_bad_one_is_none(self):
        with self.open_state() as state:
            self.assertIsInstance(helper.mount_id(state.fd), int)
        self.assertIsNone(helper.mount_id(-1))

    def test_a_real_bind_mount_is_not_entered(self):
        if not shutil.which("unshare") or subprocess.run(["unshare", "-r", "-m", "true"], capture_output=True,
                                                      env=ledger_core.git_environment(os.environ, os.devnull)).returncode != 0:
            self.skipTest("no user and mount namespace here")
        script = (
            "import subprocess, sys\n"
            "from pathlib import Path\n"
            "from treadle.shell import state_folder\n"
            "state, victim = Path(sys.argv[1]), Path(sys.argv[2])\n"
            "places = state_folder.open_state(state).descend('places')\n"
            "places.make('p1')\n"
            "(state / 'places' / 'p1' / 'mnt').mkdir()\n"
            "if subprocess.run(['mount', '--bind', str(victim), str(state / 'places' / 'p1' / 'mnt')]).returncode: sys.exit(77)\n"
            "try:\n    places.remove('p1')\nexcept state_folder.StateFolderError as error:\n    print(error.refusal.code, error)\n"
            "else:\n    sys.exit(3)\n"
        )
        done = subprocess.run(
            ["unshare", "-r", "-m", sys.executable, "-c", script, str(self.state), str(self.victim)],
            cwd=ROOT, capture_output=True, text=True, env={**ledger_core.git_environment(os.environ, os.devnull), "PYTHONPATH": str(ROOT)},
        )
        if done.returncode == 77:
            self.skipTest("mount is not allowed here")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("other_mount", done.stdout)
        self.assertVictimUntouched()


class MakeChildSwapTests(Base):
    def test_a_link_put_in_between_the_look_and_the_make_is_refused_and_not_reported_as_made(self):
        clones = self.open_state().descend("clones")
        real_mkdir = os.mkdir

        def plant_link_then_make(name, *args, **kwargs):
            if name == "x.git":
                (self.state / "clones" / "x.git").symlink_to(self.victim)
            return real_mkdir(name, *args, **kwargs)  # fails: the name is there now

        with mock.patch.object(helper.os, "mkdir", plant_link_then_make):
            refusal = self.refusal(clones.make_child, "x.git")
        self.assertEqual(refusal.code, "not_a_folder")
        self.assertVictimUntouched()

    def test_a_folder_another_process_made_in_between_is_accepted(self):
        clones = self.open_state().descend("clones")
        real_mkdir = os.mkdir

        def other_makes_first(name, *args, **kwargs):
            if name == "x.git":
                real_mkdir(self.state / "clones" / "x.git")
            return real_mkdir(name, *args, **kwargs)

        with mock.patch.object(helper.os, "mkdir", other_makes_first):
            self.assertTrue(clones.make_child("x.git"))  # it was missing when looked at; the folder is real
        self.assertEqual(clones.kind("x.git"), "folder")


class ReferenceMountTests(Base):
    """The state folder's own device and mount are the reference for every folder under it."""

    @staticmethod
    def is_places(fd):
        return os.readlink(f"/proc/self/fd/{fd}").endswith("/state/places")

    def test_a_top_level_folder_on_another_mount_is_refused_when_opened(self):
        (self.state / "places").mkdir()
        real = helper.mount_id
        with mock.patch.object(helper, "mount_id", lambda fd: real(fd) + 1 if self.is_places(fd) else real(fd)):
            refusal = self.refusal(self.open_state().descend, "places")
        self.assertEqual((refusal.kind, refusal.code), ("unsafe", "other_mount"))

    def test_a_top_level_folder_with_an_unreadable_mount_is_refused(self):
        (self.state / "places").mkdir()
        real = helper.mount_id
        with mock.patch.object(helper, "mount_id", lambda fd: None if self.is_places(fd) else real(fd)):
            self.assertEqual(self.refusal(self.open_state().descend, "places").code, "mount_unknown")

    def test_a_top_level_folder_on_another_device_is_refused(self):
        (self.state / "places").mkdir()
        real = helper.identity
        with mock.patch.object(helper, "identity", lambda fd: (real(fd)[0] + 1, real(fd)[1]) if self.is_places(fd) else real(fd)):
            self.assertEqual(self.refusal(self.open_state().descend, "places").code, "other_device")

    def test_a_folder_below_a_top_level_one_is_judged_against_the_state_folder_too(self):
        (self.state / "clones" / "repo").mkdir(parents=True)
        real = helper.mount_id
        with mock.patch.object(helper, "mount_id", lambda fd: real(fd) + 1 if os.readlink(f"/proc/self/fd/{fd}").endswith("/clones/repo") else real(fd)):
            self.assertEqual(self.refusal(self.open_state().descend, "clones", "repo").code, "other_mount")

    def test_a_real_bind_mount_at_places_is_not_opened_or_swept(self):
        if not shutil.which("unshare") or subprocess.run(["unshare", "-r", "-m", "true"], capture_output=True,
                                                      env=ledger_core.git_environment(os.environ, os.devnull)).returncode != 0:
            self.skipTest("no user and mount namespace here")
        (self.victim / "p1").mkdir()
        (self.state / "places").mkdir()
        script = (
            "import subprocess, sys\n"
            "from pathlib import Path\n"
            "from treadle.shell import place, state_folder\n"
            "state, victim = Path(sys.argv[1]), Path(sys.argv[2])\n"
            "if subprocess.run(['mount', '--bind', str(victim), str(state / 'places')]).returncode: sys.exit(77)\n"
            "try:\n    place.sweep(state, keep=())\nexcept place.PlaceError as error:\n    print(error.refusal.code, error)\n"
            "else:\n    sys.exit(3)\n"
        )
        done = subprocess.run(
            ["unshare", "-r", "-m", sys.executable, "-c", script, str(self.state), str(self.victim)],
            cwd=ROOT, capture_output=True, text=True, env={**ledger_core.git_environment(os.environ, os.devnull), "PYTHONPATH": str(ROOT)},
        )
        if done.returncode == 77:
            self.skipTest("mount is not allowed here")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("other_mount", done.stdout)
        self.assertTrue((self.victim / "p1").is_dir())  # the mount's source was not swept


class OpenAtTests(Base):
    def test_a_link_at_a_middle_part_of_the_path_is_not_followed(self):
        (self.victim / "inner" / "deep").mkdir()
        (self.state / "a").symlink_to(self.victim)
        refusal = self.refusal(Folder._open_at, self.state / "a" / "inner" / "deep")
        self.assertEqual(refusal.code, "not_a_folder")

    def test_a_link_at_the_last_part_is_not_followed(self):
        (self.state / "a").symlink_to(self.victim)
        self.assertEqual(self.refusal(Folder._open_at, self.state / "a").code, "not_a_folder")

    def test_a_real_path_is_opened_and_its_own_device_and_mount_are_its_reference(self):
        with Folder._open_at(self.victim / "inner") as folder:
            self.assertEqual(folder.path, str(self.victim / "inner"))
            self.assertEqual(folder.root, (helper.identity(folder.fd)[0], helper.mount_id(folder.fd)))

    def test_a_path_that_is_not_absolute_or_has_dots_is_refused(self):
        for path in ("state", "./state", f"{self.state}/../state", f"{self.state}/."):
            with self.subTest(path):
                self.assertEqual(self.refusal(Folder._open_at, path).code, "cannot_open")

    def test_an_ancestor_that_can_be_searched_but_not_read_does_not_stop_it(self):
        ancestor = self.root / "ancestor"
        (ancestor / "state").mkdir(parents=True)
        ancestor.chmod(0o311)
        self.addCleanup(ancestor.chmod, 0o700)
        if os.access(ancestor, os.R_OK):
            self.skipTest("permissions are not enforced for this user")
        with helper.open_state(ancestor / "state") as folder:
            folder.make("places")
        self.assertTrue((ancestor / "state" / "places").is_dir())

    def test_it_is_private_to_the_helper(self):
        self.assertFalse(hasattr(Folder, "open_at"))

    def test_a_missing_or_file_part_is_a_refusal(self):
        (self.state / "f").write_text("x")
        self.assertEqual(self.refusal(Folder._open_at, self.state / "nothing").code, "cannot_open")
        self.assertEqual(self.refusal(Folder._open_at, self.state / "f" / "x").code, "not_a_folder")


class RelativeToTests(unittest.TestCase):
    def test_a_path_strictly_inside_gives_its_relative_text(self):
        from treadle.core import state_folder as core

        self.assertEqual(core.relative_to("/s", "/s/clones/a.git"), "clones/a.git")
        self.assertEqual(core.relative_to("/s/", "/s/clones"), "clones")

    def test_anything_else_is_refused(self):
        from treadle.core import state_folder as core

        for path in ("/s", "/s/", "/other/x", "/sx/y", "/s/../x", "/s/a/../b", "/s//a", "relative", None):
            self.assertIsInstance(core.relative_to("/s", path), core.Refusal, path)


class NoRawErrorTests(Base):
    def test_kind_of_a_path_that_cannot_be_looked_at_is_a_refusal(self):
        (self.state / "closed").mkdir()
        (self.state / "closed" / "x").write_text("x")
        (self.state / "closed").chmod(0o000)
        self.addCleanup((self.state / "closed").chmod, 0o700)
        if os.access(self.state / "closed", os.X_OK):
            self.skipTest("permissions are not enforced for this user")
        refusal = self.refusal(helper.kind_of, self.state / "closed" / "x")
        self.assertEqual((refusal.kind, refusal.code), ("failed", "cannot_look"))

    def test_kind_of_a_link_loop_is_a_refusal_and_a_missing_parent_is_missing(self):
        (self.root / "loop").symlink_to(self.root / "loop")
        self.assertEqual(self.refusal(helper.kind_of, self.root / "loop" / "x").code, "cannot_look")
        self.assertEqual(helper.kind_of(self.root / "loop"), "link")

    def test_identity_and_identity_of_and_the_copy_of_a_folder_are_refusals(self):
        state = self.open_state()
        self.assertEqual(self.refusal(helper.identity, -1).code, "cannot_look")
        (self.state / "closed").mkdir()
        (self.state / "closed" / "x").write_text("x")
        folder = state.descend("closed")
        (self.state / "closed").chmod(0o000)
        self.addCleanup((self.state / "closed").chmod, 0o700)
        if not os.access(self.state / "closed", os.X_OK):
            self.assertEqual(self.refusal(folder.identity_of, "x").code, "cannot_look")
        with mock.patch.object(helper.os, "dup", side_effect=OSError(24, "Too many open files")):
            self.assertEqual(self.refusal(state.descend).code, "cannot_open")

    def test_the_kind_of_a_name_that_cannot_be_looked_at_is_a_refusal(self):
        state = self.open_state()
        with mock.patch.object(helper.os, "lstat", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(self.refusal(state.kind, "x").code, "cannot_look")


class ScratchModeAndPinTests(Base):
    def test_a_scratch_folder_is_private_to_its_owner(self):
        state = self.open_state()
        old = os.umask(0)
        self.addCleanup(os.umask, old)
        name = state.make_scratch("index-")
        self.assertEqual((self.state / name).stat().st_mode & 0o777, 0o700)

    def test_the_removal_pin_is_opened_without_following_a_link(self):
        places = self.open_state().descend("places")
        (self.state / "places" / "p1").mkdir()
        flags_seen = []
        real_open = os.open

        def record(path, flags, *args, **kwargs):
            if path == "p1" and flags & os.O_PATH:
                flags_seen.append(flags)
            return real_open(path, flags, *args, **kwargs)

        with mock.patch.object(helper.os, "open", record):
            places.remove("p1")
        self.assertEqual(len(flags_seen), 1)
        self.assertTrue(flags_seen[0] & os.O_NOFOLLOW, "the pin must not follow a link")
        self.assertTrue(flags_seen[0] & os.O_DIRECTORY)


class MakingTests(Base):
    def test_a_name_already_there_is_not_made_again_unless_asked(self):
        state = self.open_state()
        self.assertTrue(state.make("a"))
        with self.assertRaises(FileExistsError):
            state.make("a")
        self.assertFalse(state.make("a", exist_ok=True))

    def test_a_child_folder_is_made_once_and_a_link_or_file_in_the_way_is_refused(self):
        state = self.open_state()
        self.assertTrue(state.make_child("clones"))
        self.assertFalse(state.make_child("clones"))
        (self.state / "file").write_text("x")
        (self.state / "link").symlink_to(self.victim)
        self.assertEqual(self.refusal(state.make_child, "file").code, "not_a_folder")
        self.assertEqual(self.refusal(state.make_child, "link").code, "not_a_folder")
        self.assertVictimUntouched()

    def test_a_scratch_folder_has_a_name_of_its_own_every_time(self):
        state = self.open_state()
        names = {state.make_scratch("index-") for _ in range(5)}
        self.assertEqual(len(names), 5)
        for name in names:
            self.assertRegex(name, r"^index-[0-9a-f]{12}$")
            self.assertEqual(state.kind(name), "folder")
        self.assertEqual(self.refusal(state.make_scratch, "../x").code, "bad_name")

    def test_scratch_names_that_are_taken_are_skipped_and_all_taken_is_a_refusal(self):
        state = self.open_state()
        with mock.patch.object(helper.os, "urandom", side_effect=[bytes(6), bytes(6), b"\x01" * 6]):
            first = state.make_scratch("s-")
            second = state.make_scratch("s-")
        self.assertEqual((first, second), ("s-000000000000", "s-010101010101"))
        with mock.patch.object(helper.os, "urandom", return_value=bytes(6)):
            self.assertEqual(self.refusal(state.make_scratch, "s-").code, "cannot_make")

    def test_entries_are_listed_by_name_with_their_kind_and_a_link_is_not_followed(self):
        state = self.open_state()
        (self.state / "b").mkdir()
        (self.state / "a").write_text("x")
        (self.state / "c").symlink_to(self.victim)
        self.assertEqual(state.entries(), [("a", "other"), ("b", "folder"), ("c", "link")])

    def test_the_path_of_an_entry_is_checked(self):
        self.assertEqual(self.open_state().place("p1"), self.state / "p1")


class FileTests(Base):
    def locks(self):
        return self.open_state().descend("locks")

    def test_a_file_is_opened_relative_to_the_folder_and_not_inherited_by_a_command(self):
        locks = self.locks()
        fd = locks.open_file("a.lock", os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, fd)
        self.assertTrue((self.state / "locks" / "a.lock").is_file())
        self.assertEqual((self.state / "locks" / "a.lock").stat().st_mode & 0o777, 0o600 & ~os.umask(0))
        self.assertFalse(os.get_inheritable(fd))

    def test_a_missing_file_without_create_is_a_refusal_not_a_made_file(self):
        self.assertEqual(self.refusal(self.locks().open_file, "a.lock", os.O_RDWR).code, "cannot_open")
        self.assertFalse((self.state / "locks" / "a.lock").exists())

    def test_a_file_replaced_between_the_check_and_the_use_is_seen_by_its_identity(self):
        locks = self.locks()
        fd = locks.open_file("a.lock", os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, fd)
        self.assertEqual(helper.identity(fd), locks.identity_of("a.lock"))
        (self.state / "locks" / "a.lock").unlink()
        self.assertIsNone(locks.identity_of("a.lock"))  # removed
        (self.state / "locks" / "a.lock").write_text("a stale file")
        self.assertNotEqual(helper.identity(fd), locks.identity_of("a.lock"))  # replaced: the opened file is not the one there

    def test_a_link_has_its_own_identity_and_is_not_followed(self):
        locks = self.locks()
        (self.state / "locks" / "l").symlink_to(self.victim / "keep.txt")
        target = os.stat(self.victim / "keep.txt")
        self.assertNotEqual(locks.identity_of("l"), (target.st_dev, target.st_ino))

    def test_a_lock_is_exclusive_and_goes_with_its_descriptor(self):
        locks = self.locks()
        first = locks.open_file("a.lock", os.O_RDWR | os.O_CREAT)
        second = locks.open_file("a.lock", os.O_RDWR | os.O_CREAT)
        self.addCleanup(os.close, second)
        self.assertTrue(helper.try_flock(first))
        self.assertFalse(helper.try_flock(second))
        os.close(first)
        self.assertTrue(helper.try_flock(second))

    def test_a_lock_that_fails_for_another_reason_is_a_refusal(self):
        with mock.patch.object(helper.fcntl, "flock", side_effect=OSError(5, "Input/output error")):
            refusal = self.refusal(helper.try_flock, 0)
        self.assertEqual((refusal.kind, refusal.code), ("failed", "cannot_lock"))


class ClosingTests(Base):
    def test_a_folder_closes_its_descriptor_once(self):
        folder = helper.open_state(self.state)
        fd = folder.fd
        folder.close()
        folder.close()  # no second close of a number another file may now hold
        self.assertEqual(folder.fd, -1)
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_a_failed_descent_leaves_no_descriptor_open(self):
        before = len(os.listdir("/proc/self/fd"))
        (self.state / "a").mkdir()
        (self.state / "a" / "b").symlink_to(self.victim)
        for _ in range(3):
            with self.assertRaises(StateFolderError):
                with helper.open_state(self.state) as state:
                    state.descend("a", "b")
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)


if __name__ == "__main__":
    unittest.main()
