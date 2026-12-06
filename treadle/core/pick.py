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
"""

from dataclasses import dataclass

from treadle.core import pick_checkpoint, pick_ids, pick_inventory, pick_judge, pick_places, pick_reach, pick_routing, place, shuttle

FACT, STEP, CHECK, JUDGE = pick_checkpoint.PHASES
COMMAND, ROLE = "command", "role"  # the kind of a call; the judge's own is JUDGE
STEP_FAILED = "step_failed"
EXIT_ENDED = 1
EXIT_LOCAL = 4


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
