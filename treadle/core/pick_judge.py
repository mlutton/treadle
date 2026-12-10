"""The judge's statement and verdict, as plain functions on values.

Nothing here touches the disk, a process, the environment or the clock. The shell finds the cabinet,
the paths and what each check observed, and hands them to this module; it hands back what the judge
call is, and, for an accepted record, what the verdict is and how the pick ends.

The judge is routed like any role (`pick_routing.route_role`) and sees only what `pick_reach.plan_reach`
admitted; it changes nothing in the place. Its statement is a claim. The verdict is read from the one
field `verdict` and from nothing else: not from `reasons`, and not from any text that looks like a
verdict. Reasons stay apart from what was observed: they are written only when the statement is verified
and yields a readable verdict.

`read_judge` is given a result Treadle has already accepted (the shared guard of a pick's call, 03a, has
judged the record and the kept files). A record that guard refuses, and a run that was stopped or never
started, follow the shared transitions of the pick (06) and are not decided here.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from treadle.core import shuttle
from treadle.core.pick_routing import Executor, RoleRoute

PASS, FIX, RESHAPE, ASSUMED, CANNOT_RULE, NONE = "pass", "fix", "reshape", "assumed", "cannot_rule", "none"
VERDICT_WORDS = (PASS, FIX, RESHAPE, ASSUMED, CANNOT_RULE)

# The pick's endings that this module names (the words of the outcome's `ending`).
EJECTED, RECORD_REFUSED = "ejected", "record_refused"

# Why a pick was ejected (the words of the outcome's `ejected_because`).
PASS_OVER_FAILED_CHECK, NO_VERDICT = "pass_over_failed_check", "no_verdict"

PICK_EXIT_PASS, PICK_EXIT_OTHER = 0, 1

STATEMENT_CLAIM_ABOUT = "The verdict on the work: pass, fix, reshape, assumed or cannot_rule."
REASONS_ABOUT = "The reasons for the verdict, one short sentence each; the list may be empty."
TAIL_LINES = 40  # the most lines of a check's output tail the instruction carries
OUTPUT_MARK = "    | "  # put before each line of text an instruction quotes


def judge_shape() -> dict:
    """The statement shape the judge is asked for, in the fields Shuttle's contract writes them: a word
    `verdict` and a list of text `reasons`, which may be empty."""
    return {
        "fields": [
            {"name": "verdict", "kind": "word", "words": list(VERDICT_WORDS), "about": STATEMENT_CLAIM_ABOUT},
            {"name": "reasons", "kind": "list", "about": REASONS_ABOUT, "items": {"kind": "text"}},
        ]
    }


JUDGE_SHAPE_HASH = shuttle.shape_hash(judge_shape())


# The instruction


def case_lines(item: Mapping) -> list[str]:
    """One line per case of the item; the role step's instruction lists them the same way."""
    return [f"- {case['name']}: given {case['given']} When {case['when']} Then {case['then']} (test: {case['test']})" for case in item["cases"]]


def outside_lines(item: Mapping) -> list[str]:
    """One line per thing outside the work, or one that says nothing is named."""
    lines = [f"- {entry['what']}" + (f" (in {entry['repository']})" if entry["repository"] else "") for entry in item["outside"]]
    return lines or ["- nothing is named"]


def _exit_text(exit_code: object) -> str:
    return "exit code unknown (no exit code was observed)" if not _is_exit_code(exit_code) else f"exit code {exit_code}"


def _is_exit_code(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def check_lines(check: Mapping) -> list[str]:
    """One check as observed: its name and exit code, then the tail of its output, each line behind a
    marker so that no line of the output can pass for a line of the instruction or of Shuttle's notice. A role
    step's instruction lists a fix item's earlier observations the same way."""
    lines = [f"- {check['name']}: {_exit_text(check['exit_code'])}"]
    for line in str(check["output_tail"]).strip().splitlines()[-TAIL_LINES:]:
        lines.append(f"{OUTPUT_MARK}{line}")
    return lines


def judge_instruction(item: Mapping, checks: Sequence[Mapping]) -> str:
    """The instruction of the judge call: the ask, the cases, what is outside the work, and every check
    Treadle ran after the steps, with the exit code it observed and the verified tail of its output.

    `item` is an item of version 1 (`ask`, `cases`, `outside`). Each of `checks` has `name`, `exit_code`
    (an integer, or None when none was observed) and `output_tail` (the tail Treadle verified). Shuttle
    appends its own notice after this text; the statement is asked for there."""
    lines = [
        "Task: judge whether the work in this folder meets the ask. Change nothing.",
        "",
        f"Ask: {item['ask']}",
        "",
        "The work is done when:",
        *case_lines(item),
        "",
        "Outside the work:",
        *outside_lines(item),
        "",
        "The caller ran these checks in this folder after the work. They are observed facts, not claims:",
    ]
    for check in checks:
        lines += check_lines(check)
    if not checks:
        lines.append("- no checks were run")
    lines += [
        "",
        "Give your verdict in the `verdict` field: pass, fix, reshape, assumed or cannot_rule. Give your reasons in `reasons`.",
        "",
        "The role file and the model file are provided as references. Read them first.",
    ]
    return "\n".join(lines) + "\n"


def judge_call(
    route: RoleRoute,
    instruction: str,
    references: Sequence[shuttle.Reference],
    executor: Executor,
    visible: Sequence[str],
    place: str,
    records: str,
    statement_path: str,
    request_id: str,
    thread: str,
    round: int,
) -> shuttle.Call:
    """The Shuttle call of the judge: the routed role's time limit, the shape of `judge_shape`, and a place
    the run may not change. `executor` is what the route starts (`pick_routing.executor_for`), `visible` the reach plan's folders, and
    `references` those the route's provenance names."""
    return shuttle.Call(
        request_id=request_id,
        purpose="judge",
        thread=thread,
        round=round,
        place=place,
        argv=list(executor.argv),
        time_limit_seconds=route.entry.time_limit_seconds,
        changes_to_place=False,
        records=records,
        instruction=instruction,
        references=tuple(references),
        visible=tuple(visible),
        statement_path=statement_path,
        statement_shape=judge_shape(),
        codex_model=executor.codex_model,
        codex_effort=executor.codex_effort,
    )


# The verdict


@dataclass(frozen=True)
class Reading:
    """What an accepted judge result says: the `judge.verdict` word, the reasons to write, and how the
    pick ends. `ejected_because` is None unless `ending` is ejected. `ledger_write` is what the caller writes."""

    verdict: str
    reasons: tuple[str, ...]
    ending: str
    ejected_because: str | None
    pick_exit: int
    verdict_line: str = ""  # the outcome's required `judge.verdict_line`: always empty text, since the verdict is read from the field only
    ledger_write: str = shuttle.LEDGER_ENDING_AND_OUTCOME


def checks_all_met(checks: Sequence[Mapping]) -> bool:
    """Whether every check observed an exit code of 0. A check with no observed exit code is not met;
    an empty list is met."""
    return all(_is_exit_code(check["exit_code"]) and check["exit_code"] == 0 for check in checks)


def _reasons(statement: Mapping) -> tuple[str, ...] | None:
    reasons = statement.get("reasons")
    if not isinstance(reasons, list) or any(not isinstance(reason, str) or reason.strip() == "" for reason in reasons):
        return None
    return tuple(reasons)


def _readable(result: shuttle.Result) -> tuple[str, tuple[str, ...]] | None:
    """The verdict word and the reasons of a verified statement of the shape sent, or None. The word is
    the `verdict` field and nothing else; a value that is not one of the five words is not a verdict."""
    statement = result.statement
    if result.statement_state != "right_shape" or not isinstance(statement, dict):
        return None
    if result.statement_shape_hash != JUDGE_SHAPE_HASH:
        return None
    word = statement.get("verdict")
    reasons = _reasons(statement)
    if not isinstance(word, str) or word not in VERDICT_WORDS or reasons is None:
        return None
    return word, reasons


def _ejected(verdict: str, reasons: tuple[str, ...], because: str) -> Reading:
    return Reading(verdict, reasons, EJECTED, because, PICK_EXIT_OTHER)


def read_judge(result: shuttle.Result, checks: Sequence[Mapping]) -> Reading:
    """What the judge's accepted result means, by the first row that matches:

    1. no exit code observed (a completed judge that left none): `record_refused`, verdict none, exit 1
    2. a nonzero exit: ejected `no_verdict`, verdict none (a verified statement stays a claim; no reasons are written)
    3. exit zero, a statement that is not verified and of the shape sent, or whose `verdict` is not one of
       the five words: ejected `no_verdict`, verdict none
    4. exit zero and `pass`: `pass` (exit 0) when every check is met, else ejected `pass_over_failed_check`
    5. exit zero and `fix` or `reshape`: that ending, exit 1
    6. exit zero and `assumed` or `cannot_rule`: ejected for that reason, exit 1

    The statement's reasons play no part in the decision. Every row writes the outcome and ends the pick."""
    code = result.exit_code
    if not _is_exit_code(code):
        return Reading(NONE, (), RECORD_REFUSED, None, PICK_EXIT_OTHER)
    if code != 0:
        return _ejected(NONE, (), NO_VERDICT)
    readable = _readable(result)
    if readable is None:
        return _ejected(NONE, (), NO_VERDICT)
    verdict, reasons = readable
    if verdict == PASS:
        if checks_all_met(checks):
            return Reading(PASS, reasons, PASS, None, PICK_EXIT_PASS)
        return _ejected(PASS, reasons, PASS_OVER_FAILED_CHECK)
    if verdict in (FIX, RESHAPE):
        return Reading(verdict, reasons, verdict, None, PICK_EXIT_OTHER)
    return _ejected(verdict, reasons, verdict)
