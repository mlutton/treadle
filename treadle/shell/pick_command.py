"""The pick command's boundary: argument list in, exit code out. Every decision is `treadle.core.pick_loop`.

`main(argv, environ, draw_suffix=None)` admits the pick (`pick_admission.admit_pick`), starts it under a drawn pick id,
runs it (`run_started_pick`) and prints the ledger-relative path of its outcome. It returns the exit code and exits
nothing: the process's own exit belongs to `treadle.__main__`. The exit of each way it ends is `pick_loop.exit_for`.

The one injectable argument is `draw_suffix`, a function with no argument that gives the eight-character suffix of a
pick id; by default it is `secrets.token_hex(4)`. A suffix is drawn again only when the start refuses it as already
used (`WriteRefused` with code `pick_exists`); five used suffixes in a row end the command.

Standard error is written only through `to_stderr`, which does nothing when the stream is missing or cannot be
written, so the exit already decided stands. A standard output that is missing or cannot be written when the outcome's
path is due is exit 4.

SIGINT, SIGTERM and SIGHUP, while `main` runs, raise `PickStopped` (a `BaseException`, so no `except Exception` swallows it);
a SIGHUP that was already ignored when `main` started (as under `nohup`) is left ignored
(`pick_loop.handles_signal`);
the handlers that were installed before are put back when `main` returns, however it returns; a previous handler of
`None` is put back as `SIG_DFL`, and a signal that lands between the two restores can leave `on_stop` installed after
`main` returns. The boundary reports a stop, an unexpected error and `KeyboardInterrupt` as one line on standard error,
and exits 4. A pick that is already committed keeps its outcome; the lock the session held is released as the stack
unwinds.

`run_started_pick` is the loop. For each call `pick.next_action` names it commits the running line, makes the run's
bulk folders and place, checks Shuttle's checkout, the references and the reach again, calls Shuttle, keeps the closing commit and the
inventory, commits the settled line and removes the place; at the end it commits the outcome. A local failure the loop
finds as a value is raised as `LoopFailed`; what an effect raises by itself goes on as it is. The boundary reports
either with exit 4, and what was committed stays: the next pick on the line reports the places left.
"""

import secrets
import signal
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

from treadle.core import ledger as ledger_core
from treadle.core import pick, pick_builder, pick_checkpoint, pick_fix, pick_ids, pick_judge, shuttle
from treadle.core import pick_command as admission
from treadle.core import pick_inventory as inventory
from treadle.core import pick_loop as core
from treadle.core import pick_routing as routing
from treadle.core import schema as schema_core
from treadle.core.state_folder import BULK
from treadle.shell import pick_admission, pick_inventory, pick_places, pick_reach, pick_recovery, pick_routing, schema, state_folder
from treadle.shell.checkout_facts import look_at_checkout
from treadle.shell.ledger import WriteRefused
from treadle.shell.pick_session import PickSession, append_running, exit_for_start_error, finish_pick
from treadle.shell.shuttle import run_pick_call

MAX_DRAWS = 5

# The values that say a call cannot go on, each with a `kind` and a `message`.
REFUSALS = (core.Failure, ledger_core.Refusal, routing.Refusal, pick.OutcomeRefusal, pick.LocalFailure)


class PickStopped(BaseException):
    """SIGINT, SIGTERM or SIGHUP arrived. `name` is the signal's name."""

    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


class StartRefused(Exception):
    """The start was not made for a reason of the command's own: a bad draw, or five used ones."""


class LoopFailed(Exception):
    """A local failure the loop found as a value: exit 4, no outcome, what was committed stays."""

    def __init__(self, kind: str, message: str):
        super().__init__(f"{kind}: {message}")


def or_fail(value):
    """`value`, or `LoopFailed` when it is one of `REFUSALS`."""
    if isinstance(value, REFUSALS):
        raise LoopFailed(value.kind, value.message)
    return value


SIGNAL_NAMES = {signal.SIGINT: "SIGINT", signal.SIGTERM: "SIGTERM", signal.SIGHUP: "SIGHUP"}


def on_stop(signum: int, frame: object) -> None:
    """The handler of the stop signals: stop the command by raising `PickStopped`."""
    raise PickStopped(SIGNAL_NAMES.get(signum, f"signal {signum}"))


@contextmanager
def stop_handlers() -> Iterator[None]:
    """Install `on_stop` for each stop signal the core says to take over, and put back what was there, even when a later
    install fails."""
    before: list[tuple[int, object]] = []
    try:
        for number, name in SIGNAL_NAMES.items():
            if core.handles_signal(name, signal.getsignal(number) == signal.SIG_IGN):
                before.append((number, signal.signal(number, on_stop)))
        yield
    finally:
        for number, handler in reversed(before):
            signal.signal(number, signal.SIG_DFL if handler is None else handler)


def random_suffix() -> str:
    return secrets.token_hex(4)


def start_with_draws(admitted: pick_admission.Admitted, draw_suffix: Callable[[], str] | None) -> PickSession:
    """Start the pick under a drawn pick id; draw again only when the id is already used, five draws at most.

    Raises `StartRefused` for a draw that is not a suffix or five used ones; anything else the start raises goes on unchanged."""
    draw = random_suffix if draw_suffix is None else draw_suffix
    item_id = admitted.values.item.item_id
    drawn = 0
    while drawn < MAX_DRAWS:
        drawn += 1
        made = pick_ids.make_pick_id(item_id, draw())
        if isinstance(made, pick_ids.Refusal):
            raise StartRefused(made.message)
        try:
            return pick_admission.start_admitted_pick(admitted, made)
        except WriteRefused as error:
            if error.code != core.PICK_EXISTS:
                raise
            if not core.draw_again(error.code, drawn, MAX_DRAWS):
                break
    raise StartRefused(f"{MAX_DRAWS} pick ids drawn in a row were already used")


@dataclass(frozen=True)
class Made:
    """What one call left for the loop: what comes next, the facts the outcome keeps of it, the closing commit that was
    kept (the next place is made from it) and the tail of its output."""

    action: pick.Run | pick.End
    facts: pick.RunFacts
    closing: str | None
    output_tail: str | None


def run_call(
    admitted: pick_admission.Admitted, session: PickSession, run: pick.Run, previous: str | None, tails: Mapping[str, str]
) -> Made:
    """Make the one call `run` names, from its running line to the removal of its place."""
    values, book, state = admitted.values, admitted.ledger, admitted.state
    pick_id = session.pick.pick
    append_running(session, or_fail(pick_checkpoint.running_line(book.lines(pick_id), run.phase, run.run_id)))
    names = core.bulk_names(run.run_id)
    with state_folder.open_state(state) as top, top.descend(BULK, pick_id) as bulk:
        bulk.make(run.run_id)  # exclusive: a run's folder is never used twice
        with bulk.descend(run.run_id, make=False) as folder:
            folder.make(shuttle.RECORDS)
            folder.make(shuttle.DOCUMENTS)
            with folder.descend(shuttle.RECORDS, make=False) as records, folder.descend(shuttle.DOCUMENTS, make=False) as documents:
                place, opening = pick_places.prepare_place(
                    book, pick_id, run.run_id, state, values.item.source.repository, values.run_document["place"],
                    values.item_root, previous, remote=values.local_source,
                )  # fmt: skip
                entry = pick.entry_at(values.run_document, run.progress.position)
                if run.kind == pick.ROLE:
                    role = entry["role"]
                    references = values.cabinet.references[role]
                    route = or_fail(routing.route_role(values.cabinet.routing, role, references))
                    plan = or_fail(core.plan_for(values.plans, route.entry.script))
                    instruction = pick_builder.builder_instruction(values.run_document)
                    call = pick_builder.builder_call(
                        instruction, references, routing.executor_for(route.entry, sys.executable, plan.script_path), plan.visible,
                        str(place), records.path, f"{documents.path}/{names.statement}", run.run_id, values.item.thread, values.item.round,
                        entry["time_limit_seconds"],
                    )  # fmt: skip
                    sent = or_fail(core.role_sent(route, instruction, references, values.cabinet.path))
                elif run.kind == pick.JUDGE:
                    references = values.cabinet.references[routing.JUDGE_ROLE]
                    route = or_fail(routing.route_role(values.cabinet.routing, routing.JUDGE_ROLE, references))
                    plan = or_fail(core.plan_for(values.plans, route.entry.script))
                    instruction = pick_judge.judge_instruction(values.run_document, core.judge_checks(run.progress.checks, tails))
                    call = pick_judge.judge_call(
                        route, instruction, references, routing.executor_for(route.entry, sys.executable, plan.script_path), plan.visible,
                        str(place), records.path, f"{documents.path}/{names.statement}", run.run_id, values.item.thread, values.item.round,
                    )  # fmt: skip
                    sent = or_fail(core.role_sent(route, instruction, references, values.cabinet.path))
                else:
                    plan = or_fail(core.command_plan(values.plans))
                    call = core.command_call(entry, run.phase, values.item.thread, values.item.round, run.run_id, str(place), records.path, plan)
                    sent = pick.Sent()
                expected = core.expected_stdout(run.phase, entry)
                moved = admission.recheck_shuttle(look_at_checkout(values.shuttle_root, True), values.shuttle_commit)
                if moved is not None:
                    raise LoopFailed(moved.code, moved.message)
                # The two rechecks and the call, with nothing between them.
                recheck = pick_routing.recheck_references(call.references) or pick_reach.recheck_reach(plan)
                verdict = None if recheck else run_pick_call(call, values.shuttle_root, records, documents, expected_stdout=expected)
            closing, closing_refusal, kept, equal = None, None, None, None
            if core.keeps_evidence(verdict):
                if core.returned(verdict):
                    try:
                        closing = pick_places.preserve_closing(state, values.item.source.repository, run.run_id, opening, verdict.result)
                    except pick_places.PickPlacesError as error:
                        closing_refusal = error.refusal
                entries = inventory.entries_of(verdict.verified, names.documents_at, names.records_at)
                kept = entries if isinstance(entries, inventory.Refusal) else pick_inventory.write_inventory(folder, run.run_id, entries)
                output_state = verdict.result.standard_output_state if verdict.result is not None else None
                equal = inventory.compare_stdout(inventory.expected_stdout_bytes(expected), output_state, verdict.stdout)
    refusal = core.run_refusal(recheck, closing_refusal, kept)
    action = or_fail(pick.next_action(values.run_document, run.progress, pick.Event(run.phase, run.progress.position, refusal, verdict, equal)))
    returned = core.returned(verdict)
    or_fail(core.unreturned_continues(action, returned))
    line = pick_checkpoint.settled_line(
        book.lines(pick_id), run.phase, run.run_id, kept, closing, core.place_changed(opening, closing), returned
    )
    if line is not None:
        append_running(session, or_fail(line))
    left = pick_places.clean_place(book, pick_id, run.run_id, state)
    if left is not None:
        to_stderr(core.left_line(*left))
    facts = pick.RunFacts(
        run.run_id, sent, core.place_from(previous, values.run_document["place"]), opening, verdict, refusal, equal
    )
    output_tail = verdict.result.output_tail if verdict is not None and verdict.result is not None else None
    return Made(action, facts, closing, output_tail)


def run_started_pick(admitted: pick_admission.Admitted, session: PickSession) -> tuple[pick.End, str]:
    """Run the started pick and commit its ending: the ending and the ledger-relative path of its outcome."""
    values, book = admitted.values, admitted.ledger
    pick_id = session.pick.pick
    for text in core.abandoned_lines(session.abandoned):
        to_stderr(text)
    for text in core.left_lines(pick_recovery.recover_abandoned_places(book, admitted.state, session.abandoned)):
        to_stderr(text)
    action = or_fail(pick.next_action(values.run_document, pick.Progress(pick_id), None))
    runs: list[pick.RunFacts] = []
    tails: dict[str, str] = {}
    previous = None
    while isinstance(action, pick.Run):
        run = action
        made = run_call(admitted, session, run, previous, tails)
        action, previous = made.action, made.closing
        runs.append(made.facts)
        tails[run.run_id] = made.output_tail
    started = book.lines(pick_id)[0]["started_at"]
    ended = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    attempt = pick.AttemptFacts(
        values.item_sha256, values.own_commit, values.shuttle_commit, values.cabinet.routing.sha256, values.check_origins
    )
    linked = pick_fix.link_for(values.document, action.ending)
    outcome = or_fail(pick.assemble_outcome(values.run_document, attempt, run.progress, action, tuple(runs), started, ended, linked))
    fix_item, no_fix_item = None, None
    if linked is not None:  # `previous` is the closing commit of the last run, the judge's
        item_shape = schema.load_schema(admission.ITEM_VERSION)
        outcome, fix_item, no_fix_item = pick_fix.make_fix_item(values.document, outcome, pick_id, previous, tails, item_shape)
    problems = schema_core.judge(outcome, schema.load_schema(pick.OUTCOME_SCHEMA))
    if problems:
        raise LoopFailed("outcome_not_in_shape", f"no outcome was committed: it does not fit {pick.OUTCOME_SCHEMA}: {problems[0]}")
    finish_pick(session, outcome, action.ending, fix_item)
    if fix_item is not None:
        to_stderr(core.fix_item_line(pick_id))
    if no_fix_item is not None:
        to_stderr(core.no_fix_item_line(no_fix_item))
    return action, core.outcome_path(pick_id)


def to_stderr(text: str) -> None:
    """Write `text` to standard error as given. A stream that is missing or cannot be written is nothing to do."""
    if sys.stderr is None:
        return
    try:
        sys.stderr.write(text)
    except (OSError, ValueError):
        pass


def say(text: str) -> None:
    """One line on standard error."""
    to_stderr(ledger_core.one_line(text) + "\n")


def print_pick_result(path: str, ending: pick.End) -> int:
    """Write the outcome's path and a newline to standard output and flush it; return the command's exit.

    A failure to write or flush, or no standard output at all, is a local failure, exit 4, whatever the ending's own
    exit was; bytes may have been written before the flush failed."""
    problem: object = "there is no standard output"
    if sys.stdout is not None:
        try:
            sys.stdout.write(core.path_line(path))
            sys.stdout.flush()
            return core.exit_for(core.COMMITTED, ending.pick_exit)
        except (OSError, ValueError) as error:
            problem = error
    say(f"the outcome is committed at {path} but its path could not be printed: {problem}")
    return core.exit_for(core.UNPUBLISHED)


def run_command(argv: list[str], environ: Mapping[str, str], draw_suffix: Callable[[], str] | None) -> int:
    admitted = pick_admission.admit_pick(argv, environ)
    if isinstance(admitted, admission.Refusal):
        say(admitted.message)
        return core.exit_for(core.admission_way(admitted.exit_code), admitted.exit_code)
    try:
        session = start_with_draws(admitted, draw_suffix)
    except Exception as error:
        say(f"the pick was not started: {error}")
        return core.exit_for(core.START, exit_for_start_error(error))
    with session:
        ending, path = run_started_pick(admitted, session)
    return print_pick_result(path, ending)


def main(argv: list[str], environ: Mapping[str, str], *, draw_suffix: Callable[[], str] | None = None) -> int:
    """Run `pick <item file>` under the settings in `environ` and return the exit code."""
    try:
        with stop_handlers():
            return run_command(argv, environ, draw_suffix)
    except PickStopped as stopped:
        say(f"the pick was stopped by {stopped.name}; what was committed stays")
    except KeyboardInterrupt:
        say("the pick was stopped by SIGINT; what was committed stays")
    except Exception as error:
        say(f"the pick failed: {type(error).__name__}: {error}")
    return core.exit_for(core.LOCAL)
