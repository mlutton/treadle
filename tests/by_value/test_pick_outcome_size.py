"""Tests of the size rule of `treadle.core.pick.assemble_outcome`, by value: no process started, no folder made.

Whatever text a run's record, a statement or the judge left, the outcome is one the ledger takes: each text the
ledger would refuse is replaced by a `not_copied` marker, and an outcome over the document cap has whole texts
replaced, in a fixed order, until it fits. The ledger's own `document_text` judges every document here.
"""

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "by_value"))

import test_pick_outcome_core as core  # noqa: E402
from treadle.core import ledger, pick  # noqa: E402

CAP = 524288  # the ledger's cap on a document, in bytes
HELD = "; the statement file holds it"
FULL_CLAIM = {"not_copied": "the outcome is full; the statement file holds it"}
FULL_TEXT = "not_copied: the outcome is full"
EMOJI = "\U0001F600"  # four bytes as UTF-8


def judged_with(reasons, exit_code=0):
    """The outcome of the whole item, the judge saying `fix` for these reasons."""
    res = core.judge_result("fix", exit_code=exit_code)
    res.statement = {"verdict": "fix", "reasons": reasons}
    return core.assemble(core.judged(res))


def stopped_with(**fields):
    """The outcome of a pick that its second call stopped, with these fields on that call's result."""
    res = core.result(None, "time_limit", commit_before=core.SHA[1], **fields)
    return core.assemble(core.early(core.STEP_AT, core.accepted(core.run_id(2), res)))


def claim(length):
    return {"summary": EMOJI * length, "evidence": [], "remaining_work": []}


def too_long(reasons):
    """The per-text marker of a judge's `fix` statement with these reasons."""
    characters = len(json.dumps({"verdict": "fix", "reasons": reasons}, ensure_ascii=False))
    return {"not_copied": f"{characters} characters{HELD}"}


def role_item(count):
    """An item of `count` role steps, with no fact and no check."""
    item = copy.deepcopy(core.ITEM)
    item["starting_facts"], item["checks"] = [], []
    item["steps"] = [{"name": f"s{number}", "command": None, "role": "builder", "time_limit_seconds": 60} for number in range(count)]
    return item


def many_steps(claims, judge=None, stop=None, sent=pick.Sent()):
    """The outcome of a pick of one role step for each of `claims`. With `stop`, those fields are set on the last step's
    result, which ends the pick at its time limit; else every step passes and the judge's result is `judge` (a pass)."""
    item = role_item(len(claims))
    action = pick.next_action(item, pick.Progress(core.PICK_ID), None)
    runs = []
    while True:
        number = len(runs)
        if number == len(claims):
            res = judge or core.judge_result("pass")
        elif stop is not None and number == len(claims) - 1:
            res = core.result(None, "time_limit", commit_before=core.SHA[0], statement=claims[number], **stop)
        else:
            res = core.result(0, commit_before=core.SHA[0], commit_after=core.SHA[0], statement=claims[number])
        verdict = core.accepted(core.run_id(number + 1), res, "statement", "standard output", "standard error")
        runs.append(pick.RunFacts(core.run_id(number + 1), sent, "previous_run" if number else "fixture", core.SHA[0], verdict))
        following = pick.next_action(item, action.progress, pick.Event(action.phase, action.progress.position, None, verdict))
        if isinstance(following, pick.End):
            return pick.assemble_outcome(item, core.ATTEMPT, action.progress, following, tuple(runs), core.STARTED, core.ENDED)
        action = following


class Sized(unittest.TestCase):
    def fits(self, document):
        """The ledger takes the document and it has the outcome's shape."""
        core.valid(self, document)
        try:
            got = ledger.document_text(document)
        except UnicodeEncodeError as error:
            self.fail(f"the ledger cannot write the document: {error}")
        self.assertIsInstance(got, str, got)

    def too_big(self, document):
        got = ledger.document_text(document)
        return getattr(got, "code", None) == "document_too_big"

    def claims(self, document):
        return [run["claimed"] for run in document["runs"]]


class OneTextTooMany(Sized):
    def test_pick_size_a_judge_reason_over_the_cap_is_replaced_and_the_short_one_stays(self):
        document = judged_with(["y" * 16385, "short."])
        self.assertEqual(document["judge"]["reasons"], ["not_copied: 16385 characters" + HELD, "short."])
        self.assertEqual((document["judge"]["verdict"], document["ending"]), ("fix", "fix"))
        self.fits(document)

    def test_pick_size_a_judge_reason_at_the_cap_stays_and_the_judges_claim_is_a_marker(self):
        reason = "y" * 16384
        document = judged_with([reason])
        self.assertEqual(document["runs"][5]["claimed"], too_long([reason]))
        self.assertEqual(document["judge"]["reasons"], [reason])
        self.fits(document)

    def test_pick_size_a_lone_surrogate_in_a_judge_reason(self):
        document = judged_with(["bad \ud800"])
        marker = "text that cannot be written as UTF-8" + HELD
        self.assertEqual(document["judge"]["reasons"], ["not_copied: " + marker])
        self.assertEqual(document["runs"][5]["claimed"], {"not_copied": marker})
        self.fits(document)

    def test_pick_size_a_judge_that_exited_3_with_a_long_reason(self):
        document = judged_with(["y" * 17000], exit_code=3)
        self.assertEqual(document["runs"][5]["claimed"], too_long(["y" * 17000]))
        self.assertEqual((document["judge"]["verdict"], document["judge"]["reasons"], document["ending"]), ("none", [], "ejected"))
        self.fits(document)

    def test_pick_size_a_text_of_a_runs_record_that_the_ledger_would_refuse(self):
        rows = {
            "reason over the cap": ("reason", "o" * 17000, "not_copied: 17000 characters"),
            "reason_text over the cap": ("reason_text", "o" * 17000, "not_copied: 17000 characters"),
            "a surrogate in reason_text": ("reason_text", "bad \ud800", "not_copied: text that cannot be written as UTF-8"),
            "reason_text of spaces": ("reason_text", " \n\t", "not_copied: blank text"),
            "over the cap with a surrogate": ("reason_text", "\ud800" * 17000, "not_copied: 17000 characters"),
        }
        for what, (name, text, marker) in rows.items():
            with self.subTest(what):
                document = stopped_with(**{name: text})
                self.assertEqual(document["runs"][1]["observed"][name], marker)
                self.assertEqual((document["ending"], document["stopped_at"]), ("stopped", core.run_id(2)))
                self.fits(document)


class TheWholeOutcomeTooBig(Sized):
    def test_pick_size_reasons_that_overflow_together_become_one_marker(self):
        document = judged_with(["x" * 14000] * 40)
        self.assertEqual(document["runs"][5]["claimed"], too_long(["x" * 14000] * 40))
        self.assertEqual(document["judge"]["reasons"], ["not_copied: the outcome is full; 40 reasons; the statement file holds them"])
        self.assertEqual((document["judge"]["verdict"], document["ending"]), ("fix", "fix"))
        self.fits(document)

    def test_pick_size_equal_claims_are_replaced_earliest_first_and_no_more_than_needed(self):
        statement = claim(16200)
        document = many_steps([statement] * 9)
        judges = {"verdict": "pass", "reasons": ["one.", "two."]}  # shorter than the marker, so it stays
        self.assertEqual(self.claims(document), [FULL_CLAIM, FULL_CLAIM] + [statement] * 7 + [judges])
        self.fits(document)
        one_fewer = copy.deepcopy(document)
        one_fewer["runs"][1]["claimed"] = statement
        self.assertTrue(self.too_big(one_fewer))

    def test_pick_size_the_largest_claim_is_replaced_first(self):
        small, large = claim(15000), claim(16200)
        document = many_steps([small] * 8 + [large])
        self.assertEqual(self.claims(document)[:9], [small] * 8 + [FULL_CLAIM])
        self.fits(document)

    def test_pick_size_a_reason_text_larger_than_the_claims_is_replaced_before_them(self):
        statement = claim(15000)
        document = many_steps([statement] * 8, stop={"reason_text": EMOJI * 16000})
        self.assertEqual(document["runs"][7]["observed"]["reason_text"], FULL_TEXT)
        self.assertEqual(self.claims(document), [statement] * 8)
        self.fits(document)

    def test_pick_size_of_two_equal_texts_of_one_run_the_claim_goes_first(self):
        largest, smaller = claim(16000), claim(15000)
        padding = len('{"summary": "", "evidence": [], "remaining_work": []}') - len('""')
        text = EMOJI * 16000 + "z" * padding
        self.assertEqual(len(json.dumps(text, ensure_ascii=False).encode()), len(json.dumps(largest, ensure_ascii=False).encode()))
        document = many_steps([smaller] * 7 + [largest], stop={"reason_text": text})
        self.assertEqual(self.claims(document), [smaller] * 7 + [FULL_CLAIM])
        self.assertEqual(document["runs"][7]["observed"]["reason_text"], text)
        self.fits(document)

    def test_pick_size_the_judges_reasons_go_last_even_when_they_are_the_largest(self):
        statement, reasons = claim(15000), [EMOJI * 16000] * 3
        judge = core.judge_result("pass")
        judge.statement = {"verdict": "pass", "reasons": reasons}
        document = many_steps([statement] * 6, judge=judge)
        self.assertEqual(self.claims(document)[:6], [FULL_CLAIM] + [statement] * 5)
        self.assertEqual(document["judge"]["reasons"], reasons)
        self.fits(document)

    def test_pick_size_the_judges_claim_goes_before_every_other_text(self):
        statement, reason = claim(16200), EMOJI * 16000
        judge = core.judge_result("pass")
        judge.statement = {"verdict": "pass", "reasons": [reason]}
        document = many_steps([statement] * 6, judge=judge)
        self.assertEqual(self.claims(document), [statement] * 6 + [FULL_CLAIM])
        self.assertEqual(document["judge"]["reasons"], [reason])
        self.fits(document)

    def test_pick_size_an_outcome_that_cannot_fit_is_returned_with_every_replacement(self):
        statement = claim(16200)
        document = many_steps([statement] + [None] * 399)
        self.assertEqual(document["runs"][0]["claimed"], FULL_CLAIM)
        self.assertTrue(self.too_big(document))

    def test_pick_size_a_text_the_rule_does_not_touch_leaves_the_budget_unapplied(self):
        """The ledger refuses a surrogate in the routing entry's text whatever is replaced: the per-text step is
        applied, and no text is replaced for size."""
        statement = claim(16200)
        sent = pick.Sent(routed_to=pick.RoutedTo("vendor", "bad \ud800", "low"))
        judge = core.judge_result("pass")
        judge.statement = {"verdict": "pass", "reasons": ["y" * 17000]}
        document = many_steps([statement] * 9, judge=judge, sent=sent)
        self.assertEqual(document["judge"]["reasons"], ["not_copied: 17000 characters" + HELD])
        self.assertEqual(self.claims(document)[:9], [statement] * 9)


if __name__ == "__main__":
    unittest.main()
