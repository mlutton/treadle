"""The two decisions of the rehearsal's setup, by value: what of an environment reaches the pick, and whether it runs."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pick_rehearsal as rehearsal  # noqa: E402

GOOD = rehearsal.Facts(
    checkout="/shuttle", missing=frozenset(), refusal=None, differences=(), scope_works=True, box_works=True,
    interpreter=("/usr/bin/python3", "/usr/bin/python3.14"),
)  # fmt: skip

MISSING = "Shuttle rehearsal prerequisite missing: "
HIDDEN = "Shuttle rehearsal skipped: test interpreter cannot be made visible"

# One row of the table each, in order: what makes the row match, and its answer.
ROWS = (
    ({"checkout": None}, ("skip", "SHUTTLE_CHECKOUT is not set")),
    ({"missing": {"git"}}, ("fail", MISSING + "git")),
    ({"refusal": "not clean"}, ("fail", "Shuttle rehearsal checkout refused (SHUTTLE_CHECKOUT): not clean")),
    ({"differences": ("lock.json", "request.schema.json")}, ("fail", "Shuttle rehearsal contract differs: lock.json, request.schema.json")),
    ({"missing": {"systemd-run"}}, ("fail", MISSING + "systemd-run")),
    ({"missing": {"systemctl"}}, ("fail", MISSING + "systemctl")),
    ({"missing": {"bwrap"}}, ("fail", MISSING + "bwrap")),
    ({"scope_works": False}, ("fail", MISSING + "systemd user scope")),
    ({"box_works": False}, ("fail", MISSING + "box")),
    ({"interpreter": ("/opt/python/bin/python3", "/opt/python/bin/python3.12")}, ("skip", HIDDEN)),
)


def with_rows(rows):
    """Good facts made bad in each of these rows' ways."""
    changes = {}
    for change, _ in reversed(rows):
        missing = changes.get("missing", set()) | change.get("missing", set())
        changes = {**changes, **change, "missing": missing}
    return replace(GOOD, **{**changes, "missing": frozenset(changes.get("missing", ()))})


class TheTable(unittest.TestCase):
    def test_each_row_wins_over_every_later_one(self):
        for number, (_, answer) in enumerate(ROWS):
            with self.subTest(answer[1]):
                self.assertEqual(rehearsal.check_rehearsal_setup(with_rows(ROWS[number:])), answer)

    def test_an_empty_setting_is_as_unset(self):
        self.assertEqual(rehearsal.check_rehearsal_setup(replace(GOOD, checkout="")), ("skip", "SHUTTLE_CHECKOUT is not set"))

    def test_nothing_wrong_runs(self):
        self.assertEqual(rehearsal.check_rehearsal_setup(GOOD), ("run", ""))

    def test_either_interpreter_path_outside_usr_skips(self):
        for interpreter in (("/usr/bin/python3", "/opt/python3"), ("/opt/venv/python3", "/usr/bin/python3.14")):
            with self.subTest(interpreter):
                self.assertEqual(rehearsal.check_rehearsal_setup(replace(GOOD, interpreter=interpreter)), ("skip", HIDDEN))


class TheEnvironment(unittest.TestCase):
    def test_only_the_four_names_come_back_and_no_ledger_setting_or_home(self):
        kept = {"PATH": "/usr/bin", "XDG_RUNTIME_DIR": "/run/x", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/x/bus", "TMPDIR": "/scratch"}
        caller = {**kept, "TREADLE_LEDGER": "/real/ledger", "TREADLE_SHUTTLE": "/real/shuttle", "HOME": "/real/home"}
        self.assertEqual(rehearsal.rehearsal_environment(caller), kept)

    def test_a_name_the_caller_lacks_is_not_made_up(self):
        self.assertEqual(rehearsal.rehearsal_environment({"PATH": "/usr/bin", "HOME": "/real/home"}), {"PATH": "/usr/bin"})


if __name__ == "__main__":
    unittest.main()
