"""The pick session's decisions, by value: no folder made, no process started."""

import unittest

from treadle.core import ledger as ledger_core
from treadle.core import pick_session as core


class PickIdTests(unittest.TestCase):
    def test_pick_session_ids_that_pass(self):
        for value in ("a", "0", "a-b", "a" + "-" * 62 + "b", "x" * 64, "2026-12-05-first"):
            with self.subTest(value=value):
                self.assertIsNone(core.check_pick_id(value))

    def test_pick_session_ids_that_are_refused(self):
        for value in ("", "-a", "A", "a_b", "a.b", "a/b", "a b", "a\n", "x" * 65, None, 7, b"a", ["a"]):
            with self.subTest(value=value):
                refusal = core.check_pick_id(value)
                self.assertEqual((refusal.kind, refusal.code), (ledger_core.FORM, "invalid_pick_id"))
                self.assertNotIn("\n", refusal.message)

    def test_pick_session_an_accepted_id_is_also_a_ledger_pick_form(self):
        for value in ("a", "x" * 64, "a-b-0"):
            self.assertIsNone(core.check_pick_id(value))
            self.assertIsNone(ledger_core.check_form("pick", value))


class UpdateTests(unittest.TestCase):
    def code(self, *args):
        refusal = core.check_update(*args)
        return None if refusal is None else (refusal.kind, refusal.code, refusal.message)

    def test_pick_session_a_started_or_running_pick_with_its_lock_may_write(self):
        for state in ("started", "running"):
            self.assertIsNone(core.check_update("p-1", "p-1", True, state))

    def test_pick_session_each_refusal_has_the_one_code_and_its_own_message(self):
        cases = {
            "not a session": (None, "p-1", True, "running"),
            "wrong pick": ("p-1", "p-2", True, "running"),
            "lock": ("p-1", "p-1", False, "running"),
            "state ended": ("p-1", "p-1", True, "ended"),
            "state abandoned": ("p-1", "p-1", True, "abandoned"),
            "state none": ("p-1", "p-1", True, None),
            "state not text": ("p-1", "p-1", True, ["running"]),
            "lock not a bool": ("p-1", "p-1", "yes", "running"),
        }
        messages = set()
        for name, args in cases.items():
            with self.subTest(name=name):
                kind, code, message = self.code(*args)
                self.assertEqual((kind, code), (ledger_core.WRITE, "invalid_pick_update"))
                messages.add(message)
        self.assertEqual(len(messages), 7)  # "lock" and "lock not a bool" share a message

    def test_pick_session_the_first_failing_check_names_the_refusal(self):
        self.assertIn("not a live pick session", self.code(None, "x", False, "ended")[2])
        self.assertIn("not the pick", self.code("p-1", "p-2", False, "ended")[2])
        self.assertIn("lock", self.code("p-1", "p-1", False, "ended")[2])


class LineTests(unittest.TestCase):
    def test_pick_session_a_running_line_gets_the_state_word(self):
        self.assertEqual(core.running_line({"phase": "steps"}), {"phase": "steps", "state": "running"})
        self.assertEqual(core.running_line({}), {"state": "running"})

    def test_pick_session_a_running_line_that_names_a_state_or_is_no_object_is_refused(self):
        for value in ({"state": "ended"}, {"state": "running"}, [], "x", None):
            refusal = core.running_line(value)
            self.assertEqual((refusal.kind, refusal.code), (ledger_core.FORM, "invalid_running_line"))

    def test_pick_session_an_ended_line_holds_the_ending_and_the_time(self):
        self.assertEqual(
            core.ended_line("pass", "2026-12-05T10:00:00Z"),
            {"state": "ended", "ending": "pass", "at": "2026-12-05T10:00:00Z"},
        )

    def test_pick_session_an_ending_or_time_that_is_not_one_line_is_refused(self):
        for ending, now in (("", "t"), ("a\nb", "t"), (None, "t"), ("pass", ""), ("pass", "a\nb"), ("pass", None)):
            refusal = core.ended_line(ending, now)
            self.assertEqual((refusal.kind, refusal.code), (ledger_core.FORM, "invalid_ending"))


if __name__ == "__main__":
    unittest.main()
