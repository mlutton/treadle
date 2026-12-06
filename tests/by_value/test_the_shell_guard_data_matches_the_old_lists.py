"""The shell guard's two lists, now in data files, equal what they were when they were Python literals.

The two dicts below are `MODULE_EXCEPTIONS` and `ALLOWED_CALLS` of
`test_the_shell_leaves_the_state_folder_to_the_helper.py` as they stood at commit 68532f1, with the shared reason
constants written out. The test compares the loaded lists with them, entry for entry, reason text included. It says
nothing about the lists as they should be later, so it is deleted in the first change that edits an entry.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_the_shell_leaves_the_state_folder_to_the_helper as guard  # noqa: E402

OLD_MODULE_EXCEPTIONS = {
    'treadle.shell.commands': {
        'pathlib': "annotations only: substitute_support's item_file (its .resolve call is listed in ALLOWED_CALLS)",
    },
    'treadle.shell.inflight': {
        'os': "try_lock, Pick.release, begin_pick and line_report close the helper's descriptors; try_lock names open flags; begin_pick reads the process id",
        'pathlib': 'annotations only: try_lock, line_report and begin_pick name Path for the state folder',
    },
    'treadle.shell.ledger': {
        'fcntl': "Ledger._locked locks the ledger repository's folder",
        'open': "Write._do writes a pick's files in the ledger repository",
        'os': 'Ledger._open_at, _locked, _restore and Write._facts call the disk; from_environment and _run_git read the environment; check_locations and _is_git_folder use os.path on text',
        'pathlib': "from_environment, check_locations and _restore construct Path (the module's Path method calls are listed in ALLOWED_CALLS)",
    },
    'treadle.shell.checkout_facts': {
        'os': '_git passes the environment and the null device on to git; no file call',
    },
    'treadle.shell.pick_admission': {
        'pathlib': "annotations, and Path wraps a path text for the ledger's own settings and checks (no Path method is called)",
    },
    'treadle.shell.pick_places': {
        'pathlib': 'annotations only: prepare_place, preserve_closing and clean_place name Path for the state folder and the item root; no function constructs a Path',
    },
    'treadle.shell.pick_reach': {
        'os': 'reach_path_facts and its helpers open each folder below the item root without following a link, stat each name and find the real path of the item root; _barred asks for the user id',
    },
    'treadle.shell.pick_routing': {
        'os': 'read_regular names open flags, turns the descriptor the helper opened into a file object and looks at its mode; no path is given to any os call',
    },
    'treadle.shell.pick_session': {
        'pathlib': 'annotations only: PickSession and start_pick name Path for the state folder; no function constructs a Path',
    },
    'treadle.shell.place': {
        'os': '_git passes the environment on to git; no file call',
        'pathlib': "annotations only: no function constructs a Path (the module's Path method calls are listed in ALLOWED_CALLS)",
        'tempfile': "make_fixture_place makes the `place` command's scratch folder",
    },
    'treadle.shell.shuttle': {
        'os': "read_kept calls the disk; _wait passes the environment on; _stop signals Shuttle's process group",
        'pathlib': "make_reference and read_record construct Path (the module's Path method calls are listed in ALLOWED_CALLS)",
    },
}

OLD_ALLOWED_CALLS = {
    ('treadle.shell.ledger', 'Ledger._open_at', '.mkdir'): (
        1,
        'the folder of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Ledger._open_at', '.iterdir'): (
        1,
        'the folder of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Ledger._open_at', 'os.open'): (
        1,
        'the marker file of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Ledger._open_at', 'os.fdopen'): (
        1,
        'the marker file of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', '_read_marker', '.read_text'): (
        1,
        'the marker file of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', '_read_marker', '.is_file'): (
        1,
        'the marker file of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', '_read_marker', '.is_symlink'): (
        1,
        'the marker file of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Ledger._restore', '.unlink'): (
        1,
        'an untracked file under picks/ of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Ledger._restore', '.is_dir'): (
        1,
        'picks/ of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Ledger._restore', 'os.walk'): (
        1,
        'picks/ of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Ledger._restore', 'os.rmdir'): (
        1,
        'an empty folder under picks/ of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Ledger._restore', '.mkdir'): (
        1,
        'picks/ of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Ledger._locked', 'os.open'): (
        1,
        'the folder of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check), locked while a write is made',
    ),
    ('treadle.shell.ledger', 'Ledger._locked', 'fcntl.flock'): (
        1,
        'the lock on the folder of the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)',
    ),
    ('treadle.shell.ledger', 'Write._facts', '.is_symlink'): (
        1,
        "a pick's state-lines file in the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)",
    ),
    ('treadle.shell.ledger', 'Write._facts', '.read_text'): (
        1,
        "a pick's state-lines file in the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)",
    ),
    ('treadle.shell.ledger', 'Write._facts', '.is_file'): (
        1,
        "a pick's state-lines file in the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)",
    ),
    ('treadle.shell.ledger', 'Write._facts', 'os.listdir'): (
        1,
        "a pick's folder in the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)",
    ),
    ('treadle.shell.ledger', 'Write._do', '.mkdir'): (
        1,
        "a pick's folder in the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)",
    ),
    ('treadle.shell.ledger', 'Write._do', 'open'): (
        2,
        "a pick's files in the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)",
    ),
    ('treadle.shell.ledger', 'Ledger._open_at', '._git'): (
        3,
        "a private method of the Ledger class, called by the class's own classmethod on the instance it just made; no disk call of its own",
    ),
    ('treadle.shell.ledger', 'Ledger._open_at', '._locked'): (
        1,
        "a private method of the Ledger class, called by the class's own classmethod on the instance it just made",
    ),
    ('treadle.shell.ledger', 'Ledger._open_at', '._show'): (
        1,
        "a private method of the Ledger class, called by the class's own classmethod on the instance it just made",
    ),
    ('treadle.shell.ledger', 'Ledger._open_at', '._succeeds'): (
        1,
        "a private method of the Ledger class, called by the class's own classmethod on the instance it just made",
    ),
    ('treadle.shell.ledger', 'Ledger.write', '._open'): (
        1,
        'the private state of the Write object that Ledger.write made and closes',
    ),
    ('treadle.shell.ledger', 'Ledger.write', '._broken'): (
        1,
        'the private state of the Write object that Ledger.write made and checks',
    ),
    ('treadle.shell.pick_routing', 'read_regular', 'os.fdopen'): (
        1,
        "a file of the cabinet, which the check of its location refuses to overlap the worked-on repositories, Treadle's checkout and Shuttle's; the helper opened the file without following a link, so the descriptor is of a file below the cabinet (nothing yet refuses a cabinet inside the state folder)",
    ),
    ('treadle.shell.pick_routing', 'read_regular', 'os.fstat'): (
        1,
        "a file of the cabinet, which the check of its location refuses to overlap the worked-on repositories, Treadle's checkout and Shuttle's; the helper opened the file without following a link, so the descriptor is of a file below the cabinet (nothing yet refuses a cabinet inside the state folder)",
    ),
    ('treadle.shell.place', 'make_fixture_place', '.mkdir'): (
        2,
        "the scratch clone (in a temporary folder) and the destination of the `place` command: the `place` command's own folder, named on the command line; nothing refuses one inside the state folder",
    ),
    ('treadle.shell.place', 'make_fixture_place', 'tempfile.TemporaryDirectory'): (
        1,
        "the `place` command's scratch folder, in the system's temporary folder",
    ),
    ('treadle.shell.place', 'make_place_from_item', '.read_bytes'): (
        1,
        'the item file named on the command line; nothing refuses one inside the state folder',
    ),
    ('treadle.shell.commands', 'substitute_support', '.resolve'): (
        1,
        'a support path named in an item, beside the item file; nothing refuses one inside the state folder, and it is only resolved, not opened',
    ),
    ('treadle.shell.pick_admission', 'admit_at', '.open'): (
        1,
        "Ledger.open, the ledger's own method, not a file open: the ledger repository, which Ledger.open refuses to be inside the state folder or to hold it (a Ledger made directly skips that check)",
    ),
    ('treadle.shell.pick_reach', '_open_folder', 'os.open'): (
        1,
        "a folder under the item root, opened without following a link: read only, and never created or changed; the item's tree is trusted owner input, and nothing refuses one inside the state folder (a pick's places and ledger are checked as overlaps by `treadle.core.pick_reach`)",
    ),
    ('treadle.shell.pick_reach', '_open_root', 'os.open'): (
        1,
        "the item root, named in the item's own location: read only, and never created or changed; the item's tree is trusted owner input, and nothing refuses one inside the state folder (a pick's places and ledger are checked as overlaps by `treadle.core.pick_reach`)",
    ),
    ('treadle.shell.pick_reach', '_identity', 'os.fstat'): (
        1,
        "a folder under the item root already opened: read only, and never created or changed; the item's tree is trusted owner input, and nothing refuses one inside the state folder (a pick's places and ledger are checked as overlaps by `treadle.core.pick_reach`)",
    ),
    ('treadle.shell.pick_reach', '_look', 'os.stat'): (
        1,
        "a name under the item root, looked at without following a link: read only, and never created or changed; the item's tree is trusted owner input, and nothing refuses one inside the state folder (a pick's places and ledger are checked as overlaps by `treadle.core.pick_reach`)",
    ),
    ('treadle.shell.pick_reach', '_real', 'os.path.realpath'): (
        1,
        "the item root's real path, checked after against the folder it names, and the account's home and runtime folders: read only, and never created or changed; the item's tree is trusted owner input, and nothing refuses one inside the state folder (a pick's places and ledger are checked as overlaps by `treadle.core.pick_reach`)",
    ),
    ('treadle.shell.schema', 'load_schema', '.read_text'): (
        1,
        "the shape files of Treadle's own data in the package, not the state folder (the settings refuse a state folder inside Treadle's checkout)",
    ),
    ('treadle.shell.shuttle', 'make_reference', '.read_bytes'): (
        1,
        "a file Shuttle was asked to keep: a path the caller passes to the evidence-only reader (`read_record`, `read_kept`, `make_reference`); nothing keeps it out of the state folder, so whoever connects it must, or must go through the helper. A pick's call (`run_pick_call`) reads and writes through the helper",
    ),
    ('treadle.shell.shuttle', 'read_kept', 'os.open'): (
        1,
        "a file Shuttle kept, read without following a link: a path the caller passes to the evidence-only reader (`read_record`, `read_kept`, `make_reference`); nothing keeps it out of the state folder, so whoever connects it must, or must go through the helper. A pick's call (`run_pick_call`) reads and writes through the helper",
    ),
    ('treadle.shell.shuttle', 'read_kept', 'os.fdopen'): (
        1,
        "a file Shuttle kept: a path the caller passes to the evidence-only reader (`read_record`, `read_kept`, `make_reference`); nothing keeps it out of the state folder, so whoever connects it must, or must go through the helper. A pick's call (`run_pick_call`) reads and writes through the helper",
    ),
    ('treadle.shell.shuttle', 'read_kept', 'os.fstat'): (
        1,
        "a file Shuttle kept: a path the caller passes to the evidence-only reader (`read_record`, `read_kept`, `make_reference`); nothing keeps it out of the state folder, so whoever connects it must, or must go through the helper. A pick's call (`run_pick_call`) reads and writes through the helper",
    ),
    ('treadle.shell.shuttle', '_record_bytes', '.open'): (
        1,
        "the record Shuttle wrote: a path the caller passes to the evidence-only reader (`read_record`, `read_kept`, `make_reference`); nothing keeps it out of the state folder, so whoever connects it must, or must go through the helper. A pick's call (`run_pick_call`) reads and writes through the helper",
    ),
}


class TheLoadedListsAreTheOldOnes(unittest.TestCase):
    def test_module_exceptions_are_equal_to_the_old_literal(self):
        self.assertEqual(guard.MODULE_EXCEPTIONS, OLD_MODULE_EXCEPTIONS)

    def test_allowed_calls_are_equal_to_the_old_literal(self):
        self.assertEqual(guard.ALLOWED_CALLS, OLD_ALLOWED_CALLS)

    def test_the_counts_are_those_of_the_old_lists(self):
        self.assertEqual((len(guard.MODULE_EXCEPTIONS), sum(map(len, guard.MODULE_EXCEPTIONS.values()))), (11, 18))
        self.assertEqual(len(guard.ALLOWED_CALLS), 44)


if __name__ == "__main__":
    unittest.main()
