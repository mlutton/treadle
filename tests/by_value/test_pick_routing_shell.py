"""The cabinet on real disk: read without following a link, and read again before a role call is sent.

Each test makes its own folders under a temporary one and removes them. No process is started.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from treadle.core import pick_routing as core
from treadle.core import shuttle
from treadle.shell import pick_routing as shell


def entry(**changes):
    made = {"adapter": "stand-in", "script": "x.py", "vendor": "v", "model": "stand-in", "effort": "none", "time_limit_seconds": 60}
    made.update(changes)
    return made


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.cabinet = self.root / "cabinet"
        for relative in ("roles/builder", "roles/judge", "models/stand-in"):
            (self.cabinet / relative).mkdir(parents=True)
        self.write("routing.json", json.dumps({"version": 1, "roles": {"builder": entry(), "judge": entry()}}))
        self.write("roles/builder/what.md", "build\n")
        self.write("roles/judge/what.md", "judge\n")
        self.write("models/stand-in/wording.md", "words\n")

    def write(self, relative, text):
        path = self.cabinet / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def load(self, setting=None, forbidden=(), roles=("builder",)):
        return shell.load_cabinet(str(self.cabinet) if setting is None else setting, forbidden, roles)

    def code(self, found):
        self.assertIsInstance(found, core.Refusal)
        self.assertEqual((found.kind, found.exit_code), ("admission", 3))
        return found.code


class AdmissionTests(Base):
    def test_a_good_cabinet_is_admitted_with_the_references_of_each_used_role(self):
        found = self.load()
        self.assertIsInstance(found, core.Cabinet)
        self.assertEqual(found.path, str(self.cabinet))
        self.assertEqual(sorted(found.references), ["builder", "judge"])
        self.assertEqual([r.name for r in found.references["builder"]], ["models-stand-in-wording", "roles-builder-what"])
        what = found.references["builder"][1]
        self.assertEqual((what.path, what.size), (str(self.cabinet / "roles/builder/what.md"), 6))
        self.assertEqual(what, shuttle.make_reference(what.name, what.path, b"build\n"))

    def test_an_empty_role_folder_sends_no_references(self):
        os.remove(self.cabinet / "roles/judge/what.md")
        os.remove(self.cabinet / "models/stand-in/wording.md")
        self.assertEqual(self.load().references["judge"], ())

    def test_files_below_a_folder_are_found_in_path_order(self):
        self.write("roles/builder/sub/deep/z.md", "z")
        self.write("roles/builder/sub/a.md", "a")
        names = [r.name for r in self.load().references["builder"]]
        self.assertEqual(names, ["models-stand-in-wording", "roles-builder-sub-a", "roles-builder-sub-deep-z", "roles-builder-what"])

    def test_the_setting_rows(self):
        self.assertEqual(self.code(self.load(setting="")), "cabinet_missing")
        self.assertEqual(self.code(shell.load_cabinet(None, (), ["builder"])), "cabinet_missing")
        self.assertEqual(self.code(self.load(setting="cabinet")), "cabinet_relative")
        self.assertEqual(self.code(self.load(setting=str(self.root / "nowhere"))), "cabinet_unreadable")
        self.assertEqual(self.code(self.load(setting=str(self.cabinet / "routing.json"))), "cabinet_unreadable")

    def test_a_cabinet_reached_through_a_link_is_refused(self):
        link = self.root / "link"
        link.symlink_to(self.cabinet)
        self.assertEqual(self.code(self.load(setting=str(link))), "cabinet_linked")
        inside = self.root / "outer"
        inside.mkdir()
        (inside / "c").symlink_to(self.cabinet)
        self.assertEqual(self.code(self.load(setting=str(inside / "c"))), "cabinet_linked")

    def test_a_dangling_link_is_unreadable(self):
        link = self.root / "dangling"
        link.symlink_to(self.root / "nowhere")
        self.assertEqual(self.code(self.load(setting=str(link))), "cabinet_unreadable")

    def test_a_cabinet_that_overlaps_a_forbidden_root_is_refused_either_way(self):
        self.assertEqual(self.code(self.load(forbidden=[("the worked-on repository", self.root)])), "cabinet_overlap")
        self.assertEqual(self.code(self.load(forbidden=[("Shuttle's checkout", self.cabinet / "roles")])), "cabinet_overlap")
        self.assertEqual(self.code(self.load(forbidden=[("Treadle's checkout", self.cabinet)])), "cabinet_overlap")
        other = self.root / "other"
        other.mkdir()
        self.assertIsInstance(self.load(forbidden=[("the worked-on repository", other)]), core.Cabinet)

    def test_a_cabinet_that_goes_between_the_look_and_the_read_is_refused_not_raised(self):
        real = shell.state_folder.open_state
        calls = []

        def once(path):
            calls.append(path)
            if len(calls) > 1:
                raise shell.StateFolderError(core.Refusal("x", "x", "gone", 3))
            return real(path)

        with mock.patch.object(shell.state_folder, "open_state", once):
            self.assertEqual(self.code(self.load()), "cabinet_unreadable")

    def test_a_forbidden_root_is_judged_by_its_real_path(self):
        link = self.root / "tolink"
        link.symlink_to(self.root)
        self.assertEqual(self.code(self.load(forbidden=[("the worked-on repository", link)])), "cabinet_overlap")

    def test_the_routing_file_rows(self):
        path = self.cabinet / "routing.json"
        os.remove(path)
        self.assertEqual(self.code(self.load()), "routing_unreadable")
        (self.cabinet / "other.json").write_text("{}")
        path.symlink_to(self.cabinet / "other.json")
        self.assertEqual(self.code(self.load()), "routing_unreadable")
        os.remove(path)
        path.mkdir()
        self.assertEqual(self.code(self.load()), "routing_unreadable")
        os.rmdir(path)
        path.write_bytes(b"\xff")
        self.assertEqual(self.code(self.load()), "routing_unreadable")
        path.write_bytes(b'{"version":1,"version":1}')
        self.assertEqual(self.code(self.load()), "routing_duplicate_key")
        path.write_text(json.dumps({"version": 1, "roles": {"judge": entry()}}))
        self.assertEqual(self.code(self.load()), "role_missing")
        path.write_text(json.dumps({"version": 1, "roles": {"builder": entry(adapter="other"), "judge": entry()}}))
        self.assertEqual(self.code(self.load()), "adapter_unsupported")

    def test_a_routing_file_over_the_cap_is_unreadable(self):
        with mock.patch.object(core, "ROUTING_CAP", 10):
            self.assertEqual(self.code(self.load()), "routing_unreadable")

    def test_the_routing_hash_is_of_the_bytes_read(self):
        found = self.load()
        self.assertEqual(found.routing.sha256, shuttle.sha256_bytes((self.cabinet / "routing.json").read_bytes()))

    def test_editing_a_reference_changes_its_hash_and_neither_routing_hash(self):
        before = self.load()
        self.write("roles/builder/what.md", "edited\n")
        after = self.load()
        self.assertEqual(before.routing, after.routing)
        changed = [(a, b) for a, b in zip(before.references["builder"], after.references["builder"]) if a != b]
        self.assertEqual([(a.name, a.sha256 == b.sha256) for a, b in changed], [("roles-builder-what", False)])

    def test_a_missing_or_wrong_required_folder_is_refused(self):
        os.remove(self.cabinet / "models/stand-in/wording.md")
        os.rmdir(self.cabinet / "models/stand-in")
        self.assertEqual(self.code(self.load()), "folder_unusable")
        (self.cabinet / "models/stand-in").write_text("a file, not a folder")
        self.assertEqual(self.code(self.load()), "folder_unusable")

    def test_a_folder_the_run_cannot_enter_is_unusable(self):
        locked = self.cabinet / "roles/builder/locked"
        locked.mkdir()
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        if os.access(locked, os.R_OK):
            self.skipTest("this user can read a folder with no permissions")
        self.assertEqual(self.code(self.load()), "file_unusable")

    def test_a_file_that_is_not_a_plain_file_is_unusable(self):
        os.mkfifo(self.cabinet / "roles/builder/pipe")
        self.assertEqual(self.code(self.load()), "file_unusable")

    def test_a_file_over_the_cap_is_unusable(self):
        with mock.patch.object(core, "REFERENCE_CAP", 3):
            self.assertEqual(self.code(self.load()), "file_unusable")

    def test_too_many_files_or_too_deep_a_tree_is_unusable(self):
        with mock.patch.object(core, "MAX_REFERENCE_ENTRIES", 1):
            self.assertEqual(self.code(self.load()), "file_unusable")
        self.write("roles/builder/a/b/c.md", "c")
        with mock.patch.object(core, "MAX_REFERENCE_DEPTH", 2):
            self.assertEqual(self.code(self.load()), "file_unusable")

    def test_a_linked_file_or_folder_is_refused_and_never_followed(self):
        target = self.root / "outside.md"
        target.write_text("outside")
        link = self.cabinet / "roles/builder/link.md"
        link.symlink_to(target)
        self.assertEqual(self.code(self.load()), "reference_linked")
        os.remove(link)
        (self.cabinet / "roles/builder/dir").symlink_to(self.root)
        self.assertEqual(self.code(self.load()), "reference_linked")

    def test_a_required_folder_that_is_a_link_is_refused(self):
        (self.cabinet / "roles/judge/what.md").unlink()
        (self.cabinet / "roles/judge").rmdir()
        (self.cabinet / "roles/judge").symlink_to(self.cabinet / "roles/builder")
        self.assertEqual(self.code(self.load()), "reference_linked")

    def test_reference_names_that_do_not_fit_or_collide_are_refused(self):
        self.write("roles/builder/Upper.md", "x")
        self.assertEqual(self.code(self.load()), "reference_name_form")
        os.remove(self.cabinet / "roles/builder/Upper.md")
        self.write("roles/builder/what.txt", "x")
        self.assertEqual(self.code(self.load()), "reference_name_collides")

    def test_a_role_only_the_judge_uses_is_not_read_for_the_builder(self):
        self.write("roles/judge/Bad.md", "x")
        self.assertEqual(self.code(self.load()), "reference_name_form")
        self.assertEqual(self.code(self.load(roles=())), "reference_name_form", "the judge is a used role for every pick")


class RecheckTests(Base):
    def references(self):
        return self.load().references["builder"]

    def test_references_as_admitted_pass(self):
        self.assertIsNone(shell.recheck_references(self.references()))
        self.assertIsNone(shell.recheck_references(()))

    def test_a_swapped_reference_before_launch_stops_the_role_run_with_exit_4(self):
        references = self.references()
        self.write("roles/builder/what.md", "swapped\n")
        refusal = shell.recheck_references(references)
        self.assertEqual((refusal.code, refusal.kind, refusal.exit_code), ("reference_changed", "role_run", 4))

    def test_a_reference_that_cannot_be_read_again_stops_the_run(self):
        references = self.references()
        os.remove(self.cabinet / "roles/builder/what.md")
        self.assertEqual(shell.recheck_references(references).code, "reference_unreadable")

    def test_a_reference_replaced_by_a_link_stops_the_run(self):
        references = self.references()
        path = self.cabinet / "roles/builder/what.md"
        other = self.root / "same.md"
        other.write_text("build\n")
        os.remove(path)
        path.symlink_to(other)
        self.assertEqual(shell.recheck_references(references).code, "reference_unreadable")

    def test_a_folder_replaced_by_a_link_stops_the_run(self):
        references = self.references()
        moved = self.root / "moved"
        os.rename(self.cabinet / "roles/builder", moved)
        (self.cabinet / "roles/builder").symlink_to(moved)
        self.assertEqual(shell.recheck_references(references).code, "reference_unreadable")

    def test_a_reference_that_grew_past_the_cap_stops_the_run(self):
        references = self.references()
        with mock.patch.object(core, "REFERENCE_CAP", 3):
            self.assertEqual(shell.recheck_references(references).code, "reference_unreadable")

    def test_the_hash_that_shuttle_observed_is_compared_with_the_one_sent(self):
        references = self.references()
        sent = {r.name: r.sha256 for r in references}
        self.assertIs(core.reference_hashes_match(sent, dict(sent)), True)
        self.write("roles/builder/what.md", "swapped\n")
        observed = {r.name: shuttle.sha256_bytes(Path(r.path).read_bytes()) for r in references}
        self.assertIs(core.reference_hashes_match(sent, observed), False)


if __name__ == "__main__":
    unittest.main()
