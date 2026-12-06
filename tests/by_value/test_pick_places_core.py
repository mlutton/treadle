"""A pick's places, decided by value: no folder made, no process started."""

import unittest

from treadle.core import pick_places as core
from treadle.core import place

OPENING, CLOSING, OTHER = "a" * 40, "b" * 40, "c" * 40
REQUEST = "run-1"


def running(request_id=REQUEST, settled=False, phase="step"):
    return {"state": "running", "phase": phase, "request_id": request_id, "settled": settled, "evidence": None, "commits": []}


def claim(opening=OPENING, before=OPENING, after=CLOSING, ended=True, verification=core.PRESENT):
    return core.check_closing_claim(opening, before, after, ended, verification)


def code(refusal):
    return None if refusal is None else (refusal.kind, refusal.code)


class FixtureSegmentTests(unittest.TestCase):
    def test_pick_places_a_fixture_of_plain_folders_is_accepted(self):
        self.assertIsNone(core.check_fixture_segments(["folder"]))
        self.assertIsNone(core.check_fixture_segments(["folder", "folder", "folder"]))

    def test_pick_places_a_segment_that_is_not_a_plain_folder_is_refused_whatever_it_is(self):
        for kind in ("link", "other", "missing"):
            with self.subTest(kind=kind):
                self.assertEqual(code(core.check_fixture_segments(["folder", kind])), ("form", "fixture_not_a_folder"))
                self.assertIn("segment 2 of 2", core.check_fixture_segments(["folder", kind]).message)

    def test_pick_places_a_fixture_with_no_segment_is_refused(self):
        self.assertEqual(code(core.check_fixture_segments([])), ("form", "fixture_not_a_folder"))


class RunningLineTests(unittest.TestCase):
    def test_pick_places_the_unsettled_running_line_of_the_request_allows_a_place(self):
        self.assertIsNone(core.check_running_line(running(), REQUEST))

    def test_pick_places_an_absent_latest_line_is_refused(self):
        for line in (None, "running", 3, [running()]):
            with self.subTest(line=line):
                self.assertEqual(code(core.check_running_line(line, REQUEST)), ("preparation_refused", "no_running_line"))

    def test_pick_places_a_latest_line_that_is_not_running_is_refused(self):
        for line in ({"state": "started", "seq": 1}, {"state": "ended", "ending": "pass"}, running(settled=True), {**running(), "settled": None}):
            with self.subTest(line=line):
                self.assertEqual(code(core.check_running_line(line, REQUEST)), ("preparation_refused", "line_not_running"))

    def test_pick_places_a_running_line_of_another_request_is_refused(self):
        self.assertEqual(code(core.check_running_line(running("run-0"), REQUEST)), ("preparation_refused", "line_names_another_request"))


class SourceTests(unittest.TestCase):
    def test_pick_places_a_first_place_needs_a_readable_source(self):
        self.assertIsNone(core.check_source({"fixture": "fx"}, "repo:a/b", None))
        self.assertIsNone(core.check_source({"repository": {"name": "repo:a/b", "commit": OPENING}}, "repo:a/b", None))
        self.assertIsNone(core.check_source({"outcome": {"closing_commit": OPENING}}, "repo:a/b", None))

    def test_pick_places_a_malformed_or_unresolvable_source_is_refused(self):
        bad = [  # (source, the line of work's repository, the refusal's code)
            ({}, "repo:a/b", "bad_place"),
            ({"fixture": "fx", "repository": {"name": "repo:a/b", "commit": OPENING}}, "repo:a/b", "bad_place"),
            ("fx", "repo:a/b", "bad_place"),
            ({"repository": "repo:a/b"}, "repo:a/b", "bad_place"),
            ({"repository": {"name": "repo:a/b", "commit": "xyz"}}, "repo:a/b", "bad_commit"),
            ({"outcome": {"closing_commit": OPENING}}, None, "no_repository"),
            ({"fixture": "../x"}, "repo:a/b", "bad_repository"),
        ]
        for source, repository, expected in bad:
            with self.subTest(source=source):
                self.assertEqual(code(core.check_source(source, repository, None)), ("form", expected))

    def test_pick_places_an_admitted_source_is_read_like_the_item_place_it_came_from(self):
        fixture = place.Source("fixture:fx", None, "fx")
        repo = place.Source("repo:a/b", OPENING)
        self.assertEqual(core.place_of(fixture), {"fixture": "fx"})
        self.assertEqual(core.place_of(repo), {"repository": {"name": "repo:a/b", "commit": OPENING}})
        self.assertEqual(core.place_of({"fixture": "fx"}), {"fixture": "fx"})
        self.assertIsNone(core.check_source(fixture, "fixture:fx", None))
        self.assertIsNone(core.check_source(repo, "repo:a/b", None))
        self.assertEqual(code(core.check_source(place.Source("repo:a/b", "xyz"), "repo:a/b", None)), ("form", "bad_commit"))

    def test_pick_places_a_next_place_needs_a_commit_id_and_the_repository_form_and_ignores_the_source(self):
        self.assertIsNone(core.check_source(None, "repo:a/b", OPENING))
        self.assertEqual(code(core.check_source(None, "repo:a/b", "nope")), ("form", "bad_commit"))
        self.assertEqual(code(core.check_source(None, "a/b", OPENING)), ("form", "bad_repository"))


class ClosingClaimTests(unittest.TestCase):
    def test_pick_places_a_claim_that_holds_is_accepted_before_and_after_the_keep(self):
        self.assertIsNone(claim(verification=core.PRESENT))
        self.assertIsNone(claim(verification=core.KEPT))

    def test_pick_places_a_run_that_changed_nothing_claims_the_opening_commit_and_is_accepted(self):
        self.assertIsNone(claim(after=OPENING, verification=core.KEPT))

    def test_pick_places_an_opening_that_differs_is_a_record_refusal(self):
        self.assertEqual(code(claim(before=OTHER)), ("record_refused", "opening_differs"))
        self.assertEqual(code(claim(before=None, after=CLOSING, ended=False)), ("record_refused", "opening_differs"))
        self.assertEqual(code(claim(before=None, after=None, ended=True)), ("record_refused", "opening_differs"))

    def test_pick_places_a_normal_completion_without_a_closing_id_is_a_record_refusal(self):
        self.assertEqual(code(claim(after=None, verification=None)), ("record_refused", "closing_missing"))

    def test_pick_places_a_closing_id_that_is_not_a_commit_id_is_a_record_refusal(self):
        for bad in ("", "xyz", "B" * 40, "b" * 39, 7, ["b" * 40]):
            for ended in (True, False):
                with self.subTest(bad=bad, ended=ended):
                    self.assertEqual(code(claim(after=bad, ended=ended)), ("record_refused", "closing_invalid"))

    def test_pick_places_a_claimed_object_that_is_not_in_the_place_is_a_record_refusal(self):
        self.assertEqual(code(claim(verification=core.ABSENT)), ("record_refused", "closing_absent"))

    def test_pick_places_a_reference_that_fails_verification_is_a_record_refusal(self):
        self.assertEqual(code(claim(verification=core.DIFFERS)), ("record_refused", "closing_not_kept"))

    def test_pick_places_a_claim_nobody_looked_at_is_never_accepted(self):
        for verification in (None, "", "ok", True):
            with self.subTest(verification=verification):
                self.assertEqual(code(claim(verification=verification)), ("record_refused", "closing_unverified"))

    def test_pick_places_the_first_matching_row_wins(self):
        self.assertEqual(code(claim(before=OTHER, after=None, verification=core.ABSENT)), ("record_refused", "opening_differs"))
        self.assertEqual(code(claim(after="xyz", verification=core.ABSENT)), ("record_refused", "closing_invalid"))
        self.assertEqual(code(claim(verification=core.ABSENT)), ("record_refused", "closing_absent"))

    def test_pick_places_an_early_stop_that_claims_no_closing_is_not_refused(self):
        self.assertIsNone(claim(before=OPENING, after=None, ended=False, verification=None))
        self.assertIsNone(claim(before=None, after=None, ended=False, verification=None))

    def test_pick_places_an_early_stop_that_claims_a_closing_is_judged_like_any_claim(self):
        self.assertIsNone(claim(ended=False, verification=core.KEPT))
        self.assertEqual(code(claim(ended=False, verification=core.ABSENT)), ("record_refused", "closing_absent"))

    def test_pick_places_a_bad_opening_commit_is_a_failure_not_a_record_refusal(self):
        self.assertEqual(code(core.check_closing_claim("nope", OPENING, CLOSING, True, core.KEPT)), ("form", "bad_commit"))


class ObjectStateTests(unittest.TestCase):
    def test_pick_places_gits_answer_about_an_object_is_present_or_absent_and_nothing_else_is_an_answer(self):
        self.assertEqual(core.object_state(f"{CLOSING} commit 232", CLOSING), core.PRESENT)
        self.assertEqual(core.object_state(f"{CLOSING} missing", CLOSING), core.ABSENT)
        for kind in ("tree", "blob", "tag"):
            self.assertEqual(core.object_state(f"{CLOSING} {kind} 12", CLOSING), core.ABSENT)
        for answer in (f"{CLOSING} commit", f"{CLOSING} commit x", f"{CLOSING} commit \u00b2", f"{CLOSING} commit \u0661\u0662", f"{CLOSING} 7 12",
                       f"{OTHER} missing", "", "fatal: not a git repository", None, 3):
            with self.subTest(answer=answer):
                self.assertIsNone(core.object_state(answer, CLOSING))


class KeepTests(unittest.TestCase):
    def failure(self, refusal):
        return core.keep_failure(OPENING, OPENING, CLOSING, True, refusal)

    def test_pick_places_a_closing_commit_is_claimed_only_as_a_commit_id(self):
        self.assertTrue(core.claims_closing(CLOSING))
        for value in (None, "", "xyz", "B" * 40, 7):
            self.assertFalse(core.claims_closing(value))

    def test_pick_places_a_reference_that_leads_elsewhere_is_a_claim_that_cannot_be_verified(self):
        refusal = self.failure(place.check_head(OTHER, CLOSING))
        self.assertEqual(code(refusal), ("record_refused", "closing_not_kept"))

    def test_pick_places_an_existing_reference_that_leads_elsewhere_stays_a_failure(self):
        refusal = place.check_reference_unused(OTHER, CLOSING, "refs/treadle/run/run-1")
        self.assertEqual(refusal.code, place.REFERENCE_REUSED)
        self.assertIs(self.failure(refusal), refusal)

    def test_pick_places_the_same_commit_may_be_kept_again(self):
        self.assertIsNone(place.check_reference_unused(CLOSING, CLOSING, "refs/treadle/run/run-1"))
        self.assertIsNone(place.check_reference_unused(None, CLOSING, "refs/treadle/run/run-1"))

    def test_pick_places_a_git_failure_is_not_a_verification_result(self):
        failure = place.git_failure("fetch", "no")
        self.assertIs(self.failure(failure), failure)


class CleanupTests(unittest.TestCase):
    def test_pick_places_a_place_may_go_once_its_run_is_settled(self):
        lines = [{"state": "started"}, running(settled=False), running(settled=True)]
        self.assertIsNone(core.cleanup_reason(lines, REQUEST))

    def test_pick_places_a_place_stays_until_the_settled_checkpoint_is_committed(self):
        for lines in ([], [{"state": "started"}], [{"state": "started"}, running()], None, "x", [running("run-0", settled=True)]):
            with self.subTest(lines=lines):
                self.assertEqual(core.cleanup_reason(lines, REQUEST), "no_settlement")

    def test_pick_places_the_settlement_is_the_latest_line_of_this_run_not_an_earlier_one(self):
        self.assertEqual(core.cleanup_reason([running(settled=True), running()], REQUEST), "no_settlement")

    def test_pick_places_a_later_ended_line_does_not_unsettle_the_run(self):
        lines = [running(settled=False), running(settled=True), {"state": "ended", "ending": "pass", "at": "2026-12-05T00:00:00Z"}]
        self.assertIsNone(core.cleanup_reason(lines, REQUEST))

    def test_pick_places_an_id_that_is_not_a_place_name_is_left(self):
        self.assertEqual(core.cleanup_reason([running("Run_1", settled=True)], "Run_1"), "removal_refused")

    def test_pick_places_a_line_that_is_not_a_running_line_proves_nothing(self):
        line = {"state": "ended", "request_id": REQUEST, "settled": True, "phase": "step"}
        self.assertEqual(core.cleanup_reason([line], REQUEST), "no_settlement")


class EndedNormallyTests(unittest.TestCase):
    def test_pick_places_only_a_run_that_ended_by_itself_ended_normally(self):
        from treadle.core.shuttle import Result, ended_normally

        self.assertTrue(ended_normally(Result(ending="ended_by_itself")))
        for ending in ("time_limit", "memory_limit", "stopped_from_outside", "could_not_start", "no_record"):
            self.assertFalse(ended_normally(Result(ending=ending)))


class ExitTests(unittest.TestCase):
    def test_pick_places_a_record_refusal_exits_1_and_every_other_refusal_exits_4(self):
        self.assertEqual(core.exit_for(claim(before=OTHER)), 1)
        for refusal in (
            core.check_running_line(None, REQUEST),
            core.check_fixture_segments(["link"]),
            core.place_exists("run-1"),
            core.local_failure("git", "not found"),
            place.check_head(OTHER, CLOSING),
            place.check_reference_unused(OTHER, CLOSING, "refs/treadle/run/run-1"),
            place.git_failure("fetch", "x"),
        ):
            with self.subTest(refusal=refusal):
                self.assertEqual(core.exit_for(refusal), 4)


if __name__ == "__main__":
    unittest.main()
