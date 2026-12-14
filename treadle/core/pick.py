"""Which call a pick makes next, and how it ends: the pick's transitions, as one function on values.

`next_action(item, progress, event)` is the whole decision. The calls of a pick come in a fixed order: the
item's starting facts, its steps, its checks, then the judge, once. A call's `position` is its index in that
order. The shell makes a call, keeps the evidence, writes the checkpoint lines and hands back an `Event`;
this module reads the event and says what comes next. It writes nothing and knows no file.

The result is one of three values:

- `Run`: the next call. It carries the phase word (one of `pick_checkpoint.PHASES`), the kind of call
  (`command`, `role` or `judge`), the run id (also the request id and the place id) and the `Progress` the
  shell hands back with that call's event.
- `End`: the pick ends. It carries the ending word, the pick's exit, `stopped_at` (the run id of the call that
  stopped it, or None for the judge's own endings), `ejected_because` (set only when ejected) and, for a judge
  call that was read, the judge's `Reading`.
- `LocalFailure`: nothing is ended and no outcome is written; the pick's prior committed state stays. It
  carries the kind and message of the refusal, exit 4.

Rows of the event, first match wins (the pick's exit is 1 for every end but the judge's pass, which is 0):

1. any local refusal (exit 4), or the seam's `local_failure` verdict: local failure
2. the verdict `record_refused`: end `record_refused`
3. a refusal of exit 1 (the closing claim of the place): end `record_refused`
4. accepted, ended normally, exit code None: end `record_refused`
5. the verdict `stopped` (cap reached, no record): end `stopped`
6. accepted with `stopped_by_cap`, whatever the ending: end `stopped`
7. accepted, the run could not be started: end `refused`
8. the verdict `refused` (no record, no cap): end `refused`
9. accepted, any other ending that is not a normal end: end `stopped`
10. fact: exit differs from the expected exit: end `facts_not_met`
11. fact: the standard output comparison is false: end `facts_not_met`
12. step: exit is not zero: end `step_failed`
13. check: any integer exit: record it, met when zero, and go on
14. fact met, or step exit zero: go on
15. judge: `pick_judge.read_judge` gives the ending and the exit

The standard output answer is read for a fact that ended normally and nowhere else; a fact that expects output and comes with no answer is the caller's mistake. A value that fits no
row (an unknown decision, an accepted verdict with no result, a position past the item's calls, an event for
another call than the next one) is the caller's mistake and raises `ValueError`.

`assemble_outcome` is the other half: from the item, the facts the shell gathered for each call and where the pick
ended, it makes the outcome document, or says why the facts do not fit together. It is below `next_action`.
"""

import json
from dataclasses import dataclass

from treadle.core import ledger, pick_checkpoint, pick_ids, pick_inventory, pick_judge, pick_places, pick_reach, pick_routing, place, shuttle

FACT, STEP, CHECK, JUDGE = pick_checkpoint.PHASES
COMMAND, ROLE = "command", "role"  # the kind of a call; the judge's own is JUDGE
STEP_FAILED = "step_failed"
EXIT_ENDED = 1
EXIT_LOCAL = 4

# The outcome document: its shape's name, the words it writes and the bounds of the text this module composes.
OUTCOME_SCHEMA = "outcome/1"
NO_RECORD_ENDING = "no_record"  # the ending of a run that left no record
JUDGE_NAME = JUDGE  # the judge's run is named for its phase
JUDGE_ENDINGS = (pick_judge.PASS, pick_judge.FIX, pick_judge.RESHAPE, pick_judge.EJECTED)  # the endings the judge's reading gives
FACT_ONLY_ENDING, STEP_ONLY_ENDING = pick_inventory.FACTS_NOT_MET, STEP_FAILED
ENDINGS = (*JUDGE_ENDINGS, FACT_ONLY_ENDING, STEP_ONLY_ENDING, shuttle.STOPPED, shuttle.REFUSED, shuttle.RECORD_REFUSED)
REASON_TEXT_CAP = 4000  # characters kept of a reason text this module composes; well under `ledger.MAX_TEXT_CHARS`
EXPECTED_EXIT = "exit code {}"  # a fact's reading, `{}` its expected exit code
EXPECTED_OUTPUT_ADDED = ", standard output as given"  # added when the fact expects standard output
EXPECTED_CHECK = "exit code 0"

# The `not_copied` markers: what the outcome writes in place of a text the ledger would refuse, or one left out for size.
NOT_COPIED = "not_copied"
STATEMENT_HOLDS_IT = "; the statement file holds it"
NOT_UTF_8 = "text that cannot be written as UTF-8"
BLANK_TEXT = "blank text"
OUTCOME_FULL = "the outcome is full"
RECORD_TEXTS = ("reason", "reason_text")  # the free text of a run's `observed`, in the order the size rule replaces equals


@dataclass(frozen=True)
class CheckRecord:
    """A check that was reached: its name, the request id of its run, its exit code and whether it was met."""

    name: str
    request_id: str
    exit_code: int
    met: bool


@dataclass(frozen=True)
class Progress:
    """Where a pick stands, as the transitions need it. `position` is the index of the next call, `ordinal` the
    ordinal (from 1) of the next run, `checks` the checks reached so far, in order."""

    pick_id: str
    position: int = 0
    ordinal: int = pick_ids.FIRST_ORDINAL
    checks: tuple[CheckRecord, ...] = ()


@dataclass(frozen=True)
class Event:
    """What the shell learned from one call, the one at `position` (the progress's own). `phase` is its phase word.
    `refusal` is the one local refusal, before or after the call: a place, reach, routing or inventory refusal.
    `verdict` is the seam's verdict, None when a refusal came before any call. `stdout_equal` is the answer of
    `pick_inventory.compare_stdout`: True, False or None."""

    phase: str
    position: int
    refusal: place.Refusal | pick_reach.Refusal | pick_routing.Refusal | pick_inventory.Refusal | None = None
    verdict: shuttle.PickVerdict | None = None
    stdout_equal: bool | None = None


@dataclass(frozen=True)
class Run:
    """The next call. `progress` is what the shell hands back, with the event of this call."""

    phase: str
    kind: str
    run_id: str
    progress: Progress


@dataclass(frozen=True)
class End:
    """The pick ends. `judge` is the judge's reading when the judge's call was read, else None."""

    ending: str
    pick_exit: int
    stopped_at: str | None
    ejected_because: str | None
    judge: pick_judge.Reading | None = None


@dataclass(frozen=True)
class LocalFailure:
    """A local failure: exit 4, no outcome, the prior committed state stays."""

    kind: str
    message: str
    pick_exit: int = EXIT_LOCAL


def _call_at(item: dict, position: int) -> tuple[str, str, dict | None]:
    """The phase word, the kind of call and the item's entry (None for the judge) at a position."""
    if not isinstance(position, int) or isinstance(position, bool) or position < 0:
        raise ValueError(f"a position is a whole number from 0: {position!r}")
    facts, steps, checks = item["starting_facts"], item["steps"], item["checks"]
    if position < len(facts):
        return FACT, COMMAND, facts[position]
    position -= len(facts)
    if position < len(steps):
        step = steps[position]
        return STEP, (ROLE if step.get("role") is not None else COMMAND), step
    position -= len(steps)
    if position < len(checks):
        return CHECK, COMMAND, checks[position]
    if position == len(checks):
        return JUDGE, JUDGE, None
    raise ValueError("the position is past the item's calls")


def entry_at(item: dict, position: int) -> dict | None:
    """The item's entry at a position of the pick's calls, None for the judge's. Raises ValueError past the calls."""
    return _call_at(item, position)[2]


def _run_id(progress: Progress) -> str | LocalFailure:
    made = pick_ids.make_run_id(progress.pick_id, progress.ordinal)
    if isinstance(made, pick_ids.Refusal):
        return LocalFailure(made.code, made.message)
    return made


def _next(item: dict, progress: Progress) -> Run | LocalFailure:
    phase, kind, _ = _call_at(item, progress.position)
    run_id = _run_id(progress)
    if isinstance(run_id, LocalFailure):
        return run_id
    return Run(phase, kind, run_id, progress)


def _refusal_exit(refusal: object) -> int:
    if isinstance(refusal, place.Refusal):
        return pick_places.exit_for(refusal)
    if isinstance(refusal, (pick_reach.Refusal, pick_routing.Refusal)):
        return refusal.exit_code
    if isinstance(refusal, pick_inventory.Refusal):
        return EXIT_LOCAL
    raise ValueError(f"not a refusal an event can carry: {refusal!r}")


def _refusal_kind(refusal: object) -> str:
    return refusal.kind if isinstance(refusal, pick_inventory.Refusal) else refusal.code


def _end(ending: str, stopped_at: str) -> End:
    return End(ending, EXIT_ENDED, stopped_at, None)


def _early_end(verdict: shuttle.PickVerdict | None, refusal_exit: int | None, run_id: str) -> End | None:
    """Rows 2 to 9: the ends that come before the call's own content is read. None when the call was accepted
    and ran to its own end with an exit code."""
    decision = verdict.decision if verdict is not None else None
    if decision not in (None, shuttle.REFUSED, shuttle.STOPPED, shuttle.RECORD_REFUSED, shuttle.ACCEPTED):
        raise ValueError(f"unknown verdict decision {decision!r}")
    if decision == shuttle.RECORD_REFUSED or refusal_exit == pick_places.EXIT_RECORD_REFUSED:
        return _end(shuttle.RECORD_REFUSED, run_id)
    if decision is None:
        raise ValueError("an event with neither a refusal nor a verdict")
    if decision == shuttle.STOPPED:
        return _end(shuttle.STOPPED, run_id)
    if decision == shuttle.REFUSED:
        return _end(shuttle.REFUSED, run_id)
    result = verdict.result
    if result is None:
        raise ValueError("an accepted verdict with no result")
    if shuttle.ended_normally(result) and result.exit_code is None:
        return _end(shuttle.RECORD_REFUSED, run_id)
    if result.stopped_by_cap:
        return _end(shuttle.STOPPED, run_id)
    if shuttle.never_started(result):
        return _end(shuttle.REFUSED, run_id)
    if not shuttle.ended_normally(result):
        return _end(shuttle.STOPPED, run_id)
    return None


def _as_mappings(checks: tuple[CheckRecord, ...]) -> list[dict]:
    return [{"name": check.name, "exit_code": check.exit_code} for check in checks]


def next_action(item: dict, progress: Progress, event: Event | None) -> Run | End | LocalFailure:
    """The next call, the end of the pick, or a local failure. `event` None means "start": the first call.
    Otherwise `event` reports on the call at `progress.position` (the one the last `Run` named)."""
    if event is None:
        if progress.position != 0:
            raise ValueError("a pick that has started has an event for its last call")
        return _next(item, progress)
    phase, _, entry = _call_at(item, progress.position)
    if event.position != progress.position or event.phase != phase:
        raise ValueError(f"the event is for {event.phase} {event.position}, the next call is {phase} {progress.position}")
    verdict = event.verdict
    refusal_exit = None if event.refusal is None else _refusal_exit(event.refusal)
    if refusal_exit not in (None, pick_places.EXIT_RECORD_REFUSED, EXIT_LOCAL):
        raise ValueError(f"a refusal of exit {refusal_exit} fits no row")
    if refusal_exit == EXIT_LOCAL:
        return LocalFailure(_refusal_kind(event.refusal), event.refusal.message)
    if verdict is not None and verdict.decision == shuttle.LOCAL_FAILURE:
        return LocalFailure(verdict.kind or shuttle.LOCAL_FAILURE, verdict.message)
    run_id = _run_id(progress)
    if isinstance(run_id, LocalFailure):
        return run_id
    ended = _early_end(verdict, refusal_exit, run_id)
    if ended is not None:
        return ended
    result = verdict.result
    if phase == JUDGE:
        reading = pick_judge.read_judge(result, _as_mappings(progress.checks))
        return End(reading.ending, reading.pick_exit, None, reading.ejected_because, reading)
    checks = progress.checks
    if phase == FACT:
        if result.exit_code != entry["expect"]["exit_code"]:
            return _end(pick_inventory.FACTS_NOT_MET, run_id)
        if entry["expect"]["stdout"] is not None and event.stdout_equal is None:
            raise ValueError("a fact that expects standard output needs the comparison's answer")
        if event.stdout_equal is False:
            return _end(pick_inventory.FACTS_NOT_MET, run_id)
    elif phase == STEP:
        if result.exit_code != 0:
            return _end(STEP_FAILED, run_id)
    else:
        checks = checks + (CheckRecord(entry["name"], run_id, result.exit_code, result.exit_code == 0),)
    return _next(item, Progress(progress.pick_id, progress.position + 1, progress.ordinal + 1, checks))


# The outcome


@dataclass(frozen=True)
class AttemptFacts:
    """What the shell knows of the attempt as a whole: the item file's hash, the two commits it ran from and the
    routing file's hash (all as the outcome's `attempt` and `item_sha256` hold them)."""

    item_sha256: str
    treadle_commit: str
    shuttle_commit: str
    routing_sha256: str
    check_origins: tuple[tuple[str, str], ...] = ()  # (item id, item sha256) per check of the item; empty: all the item's own


@dataclass(frozen=True)
class SentReference:
    """A reference sent with a call: its name, its file relative to the cabinet folder, its hash and size."""

    name: str
    file: str
    sha256: str
    size: int


@dataclass(frozen=True)
class RoutedTo:
    """What a role's routing entry said: vendor, model and effort."""

    vendor: str
    model: str
    effort: str


@dataclass(frozen=True)
class Sent:
    """What Treadle sent with one call. Hashes are None when nothing was sent (a command has no instruction, no routing entry)."""

    instruction_sha256: str | None = None
    references: tuple[SentReference, ...] = ()
    routing_entry_sha256: str | None = None
    routed_to: RoutedTo | None = None


@dataclass(frozen=True)
class RunFacts:
    """What the shell gathered for one call made, in call order, the ending call included. `place_from` is a word of the
    outcome's shape (`fixture`, `repository`, `outcome` or `previous_run`) and `place_made_from` the commit the place was
    made from; both are the shell's, as whether a place continued the previous run is its state. `verdict`, `refusal`
    and `stdout_equal` are the call's `Event` fields, as handed to `next_action`. The core does not recompute what was sent."""

    run_id: str
    sent: Sent
    place_from: str
    place_made_from: str
    verdict: shuttle.PickVerdict | None = None
    refusal: place.Refusal | pick_reach.Refusal | pick_routing.Refusal | pick_inventory.Refusal | None = None
    stdout_equal: bool | None = None


@dataclass(frozen=True)
class OutcomeRefusal:
    """The facts handed to `assemble_outcome` do not fit together. `kind` is one of the `OUTCOME_*` words and `message` says what."""

    kind: str
    message: str


OUTCOME_NO_RUNS = "no_runs"
OUTCOME_RUN_COUNT = "run_count_differs"
OUTCOME_RUN_IDS = "run_ids_differ"
OUTCOME_POSITION = "position_past_the_calls"
OUTCOME_RUN_NOT_ACCEPTED = "run_not_accepted"
OUTCOME_ENDING = "ending_does_not_fit"
OUTCOME_EJECTED_BECAUSE = "ejected_because_differs"
OUTCOME_STOPPED_AT = "stopped_at_differs"
OUTCOME_CHECKS = "checks_differ"
OUTCOME_CHECK_MET = "check_met_without_exit_zero"


def _unfit(kind: str, message: str) -> OutcomeRefusal:
    return OutcomeRefusal(kind, message)


def _kept_file(facts: RunFacts, name: str) -> dict | None:
    """The file of the call's records folder with this name, shown to be the record's, as the outcome writes it; else None."""
    if facts.verdict is None:
        return None
    for kept in facts.verdict.verified:
        if kept.where == shuttle.RECORDS and kept.name == name:
            return {"path": f"{facts.run_id}/{shuttle.RECORDS}/{kept.name}", "sha256": kept.sha256}
    return None


def _refusal_text(facts: RunFacts) -> str | None:
    """`<kind>: <message>` of what refused or ended the call: the event's refusal, else the verdict's own."""
    if facts.refusal is not None:
        return f"{_refusal_kind(facts.refusal)}: {facts.refusal.message}"
    verdict = facts.verdict
    if verdict is not None and verdict.decision in (shuttle.REFUSED, shuttle.STOPPED, shuttle.RECORD_REFUSED):
        return f"{verdict.kind}: {verdict.message}"
    return None


def _reason_text(facts: RunFacts, result: shuttle.Result | None) -> str | None:
    """The refusal first, then `; ` and the result's own text when it adds to the refusal's; the refusal is what ended the pick.
    The text this module composes is cut to `REASON_TEXT_CAP`; the result's own text alone is as Shuttle gave it. What the
    outcome writes of either is then `_bounded`'s to say."""
    own = result.reason_text if result is not None else None
    refusal = _refusal_text(facts)
    if refusal is None:
        return own
    composed = f"{refusal}; {own}" if own and own not in refusal else refusal
    return composed[:REASON_TEXT_CAP]


def _observed(index: int, facts: RunFacts, previous_after: str | None) -> dict:
    result = facts.verdict.result if facts.verdict is not None else None
    seen = result if result is not None else shuttle.Result(ending=NO_RECORD_ENDING)
    known = result is not None
    continues = None if index == 0 or previous_after is None or seen.commit_before is None else seen.commit_before == previous_after
    sent_hashes = {reference.name: reference.sha256 for reference in facts.sent.references}
    return {
        "place": facts.run_id,
        "place_from": facts.place_from,
        "place_made_from": facts.place_made_from,
        "ending": seen.ending,
        "reason": seen.reason,
        "reason_text": _reason_text(facts, result),
        "exit_code": seen.exit_code,
        "commit_before": seen.commit_before,
        "commit_after": seen.commit_after,
        "continues_previous_run": continues,
        "reference_hashes_match": pick_routing.reference_hashes_match(sent_hashes, seen.reference_hashes) if known else None,
        "files_added": seen.files_added,
        "files_changed": seen.files_changed,
        "files_deleted": seen.files_deleted,
        "record": _kept_file(facts, shuttle.record_name(facts.run_id)) if known else None,
        "statement_file": _kept_file(facts, shuttle.kept_name(facts.run_id, "statement")) if known else None,
        "standard_output": _kept_file(facts, shuttle.kept_name(facts.run_id, "standard output")) if known else None,
        "standard_error": _kept_file(facts, shuttle.kept_name(facts.run_id, "standard error")) if known else None,
        "statement_state": seen.statement_state,
        "tokens_in": seen.tokens_in,
        "tokens_out": seen.tokens_out,
        "tokens_cached": seen.tokens_cached,
    }


def _sent(sent: Sent) -> dict:
    return {
        "instruction_sha256": sent.instruction_sha256,
        "references": [{"name": ref.name, "file": ref.file, "sha256": ref.sha256, "size": ref.size} for ref in sent.references],
        "routing_entry_sha256": sent.routing_entry_sha256,
        "routed_to": None if sent.routed_to is None else {"vendor": sent.routed_to.vendor, "model": sent.routed_to.model, "effort": sent.routed_to.effort},
    }


def _fact_reading(entry: dict, facts: RunFacts) -> dict:
    expect = entry["expect"]
    result = facts.verdict.result if facts.verdict is not None else None
    expected = EXPECTED_EXIT.format(expect["exit_code"]) + (EXPECTED_OUTPUT_ADDED if expect["stdout"] is not None else "")
    met = result is not None and shuttle.ended_normally(result) and result.exit_code == expect["exit_code"]
    if met and expect["stdout"] is not None:
        met = facts.stdout_equal is True
    return {"expected": expected, "met": met}


def _identity(phase: str, kind: str, entry: dict | None) -> tuple[str, str, str | None]:
    """The run's `name`, `by` and `role`."""
    if phase == JUDGE:
        return JUDGE_NAME, ROLE, pick_routing.JUDGE_ROLE
    return entry["name"], kind, entry["role"] if kind == ROLE else None


def _check_entry(item: dict, attempt: AttemptFacts, number: int, name: str, run_id: str, exit_code: int | None, met: bool) -> dict:
    """`number` is the check's place among the item's checks."""
    from_item, digest = attempt.check_origins[number] if attempt.check_origins else (item["id"], attempt.item_sha256)
    return {"name": name, "from_item": from_item, "from_item_sha256": digest, "request_id": run_id, "exit_code": exit_code, "met": met}


def _refuse_checks(item: dict, progress: Progress, runs: tuple[RunFacts, ...], last_phase: str) -> OutcomeRefusal | None:
    """The checks reached must be the item's first checks, each with the run of its place, and met only on exit 0."""
    offset = len(item["starting_facts"]) + len(item["steps"])
    reached = {FACT: 0, STEP: 0, CHECK: len(runs) - 1 - offset, JUDGE: len(item["checks"])}[last_phase]
    if len(progress.checks) != reached:
        return _unfit(OUTCOME_CHECKS, f"{len(progress.checks)} checks were reached; the calls made say {reached}")
    for number, check in enumerate(progress.checks):
        if check.name != item["checks"][number]["name"] or check.request_id != runs[offset + number].run_id:
            return _unfit(OUTCOME_CHECKS, f"the check {check.name} at {number} is not the item's check of that place, or its run is not that call's")
        if check.met and check.exit_code != 0:
            return _unfit(OUTCOME_CHECK_MET, f"the check {check.name} is met with exit code {check.exit_code!r}; only exit code 0 meets a check")
    return None


def _refuse_ending(end: End, last: RunFacts, last_phase: str) -> OutcomeRefusal | None:
    if end.ending not in ENDINGS:
        return _unfit(OUTCOME_ENDING, f"the ending {end.ending!r} is not one of the outcome's")
    judged = end.ending in JUDGE_ENDINGS
    if judged != (end.judge is not None) or (judged and (last_phase != JUDGE or end.judge.ending != end.ending)):
        return _unfit(OUTCOME_ENDING, f"the ending {end.ending} does not fit the judge's reading, or a call that is not the judge's")
    if (end.ending == FACT_ONLY_ENDING and last_phase != FACT) or (end.ending == STEP_ONLY_ENDING and last_phase != STEP):
        return _unfit(OUTCOME_ENDING, f"the ending {end.ending} does not fit a {last_phase} call")
    if (end.ending == pick_judge.EJECTED) != bool(end.ejected_because):
        return _unfit(OUTCOME_EJECTED_BECAUSE, "ejected_because is set exactly when the ending is ejected")
    if end.stopped_at != (None if judged else last.run_id):
        return _unfit(OUTCOME_STOPPED_AT, f"stopped_at is the last run's id ({last.run_id}) unless the judge ended the pick, and then None; it is {end.stopped_at!r}")
    return None


def _refuse_runs(item: dict, progress: Progress, runs: tuple[RunFacts, ...]) -> OutcomeRefusal | None:
    if not runs:
        return _unfit(OUTCOME_NO_RUNS, "an outcome has at least one run")
    if len(runs) != progress.position + 1:
        return _unfit(OUTCOME_RUN_COUNT, f"{len(runs)} runs were handed in, the progress says the ending call is number {progress.position + 1}")
    for number, facts in enumerate(runs, pick_ids.FIRST_ORDINAL):
        if facts.run_id != pick_ids.make_run_id(progress.pick_id, number):
            return _unfit(OUTCOME_RUN_IDS, f"the run {number} has the id {facts.run_id!r}, not the pick's id for it")
    for facts in runs[:-1]:
        if facts.verdict is None or facts.verdict.decision != shuttle.ACCEPTED or facts.verdict.result is None:
            return _unfit(OUTCOME_RUN_NOT_ACCEPTED, f"the run {facts.run_id} was not accepted, yet the pick went on")
    return None


def _judge_block(end: End, last: RunFacts, last_phase: str) -> dict | None:
    if last_phase != JUDGE:
        return None
    reading = end.judge
    if reading is None:  # the judge was issued and ended early, or was refused
        return {"request_id": last.run_id, "verdict": pick_judge.NONE, "verdict_line": "", "reasons": []}
    return {"request_id": last.run_id, "verdict": reading.verdict, "verdict_line": reading.verdict_line, "reasons": list(reading.reasons)}


# The size of the outcome: so that text a run or the judge left does not cost a pick its outcome. `_bounded` says what is outside this.


def _writable(text: str) -> bool:
    """Whether the text can be written as UTF-8; a lone surrogate cannot."""
    try:
        text.encode("utf-8")
    except ValueError:
        return False
    return True


def copied_claim(statement: dict | None) -> dict | None:
    """What a run writes as `claimed`, the judge's run included: the statement as it is, unless the ledger could refuse
    it: as JSON text it is longer than the ledger takes in one text (`ledger.MAX_TEXT_CHARS`), or it holds text that
    cannot be written as UTF-8. Then it is a marker that says which; the kept statement file, named in `observed`, holds
    the statement. The whole claim is judged as one text, so a judge's claim of many short reasons can become a marker
    while `judge.reasons` holds every one of them."""
    if statement is None:
        return None
    text = json.dumps(statement, ensure_ascii=False)
    if len(text) > ledger.MAX_TEXT_CHARS:
        return {NOT_COPIED: f"{len(text)} characters{STATEMENT_HOLDS_IT}"}
    if not _writable(text):
        return {NOT_COPIED: NOT_UTF_8 + STATEMENT_HOLDS_IT}
    return statement


def _copied_text(text: str, suffix: str) -> str:
    """A text as it is, unless the ledger would refuse it; then a marker that says why, ending in `suffix`. Length is judged first."""
    if len(text) > ledger.MAX_TEXT_CHARS:
        return f"{NOT_COPIED}: {len(text)} characters{suffix}"
    if not _writable(text):
        return f"{NOT_COPIED}: {NOT_UTF_8}{suffix}"
    return text


def _copied_record_text(text: str | None) -> str | None:
    """`reason` or `reason_text` as the outcome writes it: None stays, and blank text, which the shape refuses, is marked too.
    A marker here names no file: a refused record is not kept in `observed`."""
    if text is None:
        return None
    copied = _copied_text(text, "")
    return copied if copied.strip() else f"{NOT_COPIED}: {BLANK_TEXT}"


def _copied_texts(document: dict) -> dict:
    """The document with each free text of a run or the judge as the ledger takes it, one by one. A new value."""
    runs = []
    for run in document["runs"]:
        observed = dict(run["observed"])
        for name in RECORD_TEXTS:
            observed[name] = _copied_record_text(observed[name])
        runs.append({**run, "observed": observed, "claimed": copied_claim(run["claimed"])})
    judge = document["judge"]
    if judge is not None:
        judge = {**judge, "reasons": [_copied_text(reason, STATEMENT_HOLDS_IT) for reason in judge["reasons"]]}
    return {**document, "runs": runs, "judge": judge}


def _size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _replacements(document: dict) -> list[tuple[int | None, str, object]]:
    """What may be replaced for size, in the order it is: `(run, field, marker)`, the run None for `judge.reasons`.

    The judge run's `claimed` (a second copy of the verdict and reasons); then every other `claimed`, `reason` and
    `reason_text`, largest first, equals in run order and then `claimed`, `reason`, `reason_text`; then the reasons as
    one list. Only a value its marker is shorter than is listed, so each replacement makes the document smaller."""
    first, others, last = [], [], []
    for index, run in enumerate(document["runs"]):
        claim = (index, "claimed", run["claimed"], {NOT_COPIED: OUTCOME_FULL + STATEMENT_HOLDS_IT})
        (first if run["phase"] == JUDGE else others).append(claim)
        others += [(index, name, run["observed"][name], f"{NOT_COPIED}: {OUTCOME_FULL}") for name in RECORD_TEXTS]
    judge = document["judge"]
    if judge is not None:
        reasons = judge["reasons"]
        last = [(None, "reasons", reasons, [f"{NOT_COPIED}: {OUTCOME_FULL}; {len(reasons)} reasons; the statement file holds them"])]
    ordered = first + sorted(others, key=lambda found: _size(found[2]), reverse=True) + last  # a stable sort: equals keep their order
    return [(index, name, marker) for index, name, value, marker in ordered if _size(marker) < _size(value)]


def _replaced(document: dict, replacements: list[tuple[int | None, str, object]]) -> dict:
    """The document with these replacements made. A new value."""
    runs, judge = list(document["runs"]), document["judge"]
    for index, name, marker in replacements:
        if index is None:
            judge = {**judge, name: marker}
        elif name == "claimed":
            runs[index] = {**runs[index], name: marker}
        else:
            runs[index] = {**runs[index], "observed": {**runs[index]["observed"], name: marker}}
    return {**document, "runs": runs, "judge": judge}


def _too_big(document: dict) -> bool:
    written = ledger.document_text(document)
    return isinstance(written, ledger.Refusal) and written.code == "document_too_big"


def _bounded(document: dict) -> dict:
    """The outcome document with no text of a run or the judge that makes the ledger refuse it.

    First each text by itself (`_copied_texts`). Then, only when the ledger still calls the document too big, as few of
    `_replacements` as make it fit, found by binary search; all of them when none is enough. It never refuses: what it
    does not touch (an item's names, the routing and cabinet text, a record value of another shape) the ledger judges at
    the write, and when such a field makes the ledger unable to judge the size, nothing is replaced for size."""
    copied = _copied_texts(document)
    try:
        if not _too_big(copied):
            return copied
        replacements = _replacements(copied)
        fewest, most = 1, len(replacements)
        while fewest < most:
            middle = (fewest + most) // 2
            if _too_big(_replaced(copied, replacements[:middle])):
                fewest = middle + 1
            else:
                most = middle
        return _replaced(copied, replacements[:fewest])
    except ValueError:  # a text the ledger cannot write, in a field this rule does not touch
        return copied


def assemble_outcome(
    item: dict,
    attempt: AttemptFacts,
    progress: Progress,
    end: End,
    runs: tuple[RunFacts, ...],
    started: str,
    ended: str,
    linked_item: dict | None = None,
) -> dict | OutcomeRefusal:
    """The outcome document (a dict of the shape `outcome/1`) of a pick that ended, or the `OutcomeRefusal` that says why the
    facts do not fit. A value, built from its arguments alone: no file, clock or process.

    `item` is the item (version 1), `progress` the one handed back with the ending call's `Run`, `end` what `next_action`
    gave, `runs` the facts of every call made in call order, the ending call's last. `started` and `ended` are text in the shape's
    form; the core does not compare them: they are two readings of the clock taken by different callers. The shape checks their form.
    `finish_pick` samples its own time for the ended line of the ledger, so `ended` here and that line differ slightly; accepted.

    What this decides, on top of what the shape says: the ending against `ejected_because` and `stopped_at`; the run count and
    run ids against `progress`; a reading on every fact and check and none on a step or the judge; a check met only on exit code
    0; the role null when a call is a command. The last step is `_bounded`: a `claimed`, `reason`, `reason_text` or judge's
    reason the ledger would refuse, or one that makes the document too big, becomes a `not_copied` marker. The verdict, the
    ending, `stopped_at`, `ejected_because`, the attempt and the checks are never changed, and the kept files hold the full text.

    A check that ends the pick early is not in `progress.checks`; it is taken from the last run, with `met` false and the exit
    code observed, or None. `linked_item` is the caller's (`pick_fix.link_for`) and is in the document before `_bounded`
    runs, so a document filled to the ledger's limit counts it. A path in `observed` is `<run id>/records/<name>`,
    found by the kept file's name in the verified files, never taken from the absolute paths of the result."""
    refusal = _refuse_runs(item, progress, runs)
    if refusal is not None:
        return refusal
    try:
        last_phase = _call_at(item, progress.position)[0]
    except ValueError as error:
        return _unfit(OUTCOME_POSITION, str(error))
    last = runs[-1]
    refusal = _refuse_ending(end, last, last_phase) or _refuse_checks(item, progress, runs, last_phase)
    if refusal is not None:
        return refusal
    offset = len(item["starting_facts"]) + len(item["steps"])
    entries = []
    checks = [_check_entry(item, attempt, number, check.name, check.request_id, check.exit_code, check.met) for number, check in enumerate(progress.checks)]
    for index, facts in enumerate(runs):
        phase, kind, entry = _call_at(item, index)
        name, by, role = _identity(phase, kind, entry)
        result = facts.verdict.result if facts.verdict is not None else None
        reading = None
        if phase == FACT:
            reading = _fact_reading(entry, facts)
        elif phase == CHECK:
            reached = index - offset < len(progress.checks)  # a check not reached is the one that ended the pick: not met
            reading = {"expected": EXPECTED_CHECK, "met": reached and progress.checks[index - offset].met}
            if not reached:
                checks.append(_check_entry(item, attempt, index - offset, name, facts.run_id, result.exit_code if result is not None else None, False))
        previous = runs[index - 1].verdict.result.commit_after if index > 0 else None
        entries.append(
            {
                "name": name,
                "phase": phase,
                "by": by,
                "role": role,
                "request_id": facts.run_id,
                "sent": _sent(facts.sent),
                "observed": _observed(index, facts, previous),
                "claimed": result.statement if result is not None else None,
                "reading": reading,
            }
        )
    document = {
        "schema": OUTCOME_SCHEMA,
        "item_id": item["id"],
        "item_sha256": attempt.item_sha256,
        "ending": end.ending,
        "ejected_because": end.ejected_because,
        "stopped_at": end.stopped_at,
        "attempt": {
            "started": started,
            "ended": ended,
            "treadle_commit": attempt.treadle_commit,
            "shuttle_commit": attempt.shuttle_commit,
            shuttle.OUTCOME_ACCEPTED_VERSION_KEY: shuttle.ACCEPTED_RECORD_VERSION,
            "routing_sha256": attempt.routing_sha256,
        },
        "runs": entries,
        "checks": checks,
        "judge": _judge_block(end, last, last_phase),
        "linked_item": linked_item,
    }
    return _bounded(document)
