"""What the pick command decides around its loop, as plain functions on values.

Nothing here touches the disk, a process, the clock or a signal. The shell (`treadle.shell.pick_command`) gathers the
facts of each call, hands them to these functions and carries out the answers. The calls themselves are chosen by
`treadle.core.pick.next_action`, and the outcome is made by `pick.assemble_outcome`; this module holds what is left:

- `command_call`, `command_plan`, `plan_for`: the Shuttle call of a fact, a step or a check, and which reach plan serves
  a call;
- `place_from` and `reference_file`: the two values `pick.RunFacts` and `pick.SentReference` leave to the shell;
- `expected_stdout`, `bulk_names` and `place_changed`: what a call is compared with, where its files go and whether
  its place changed;
- `judge_checks` and `role_sent`: what the judge's instruction is told of the checks, and what is recorded as sent
  with a role step's or the judge's call;
- `handles_signal`: which stop signals the command takes over;
- `first_refusal` and `run_refusal`: which of the refusals one run produced goes on to `next_action`;
- `keeps_evidence`: whether there is a call to keep a closing commit and an inventory of;
- `returned` and `unreturned_continues`: whether Shuttle's record proves the run's box was seen empty, and the local
  failure for a verdict that would go on without that proof;
- `exit_for`: the exit of the command for each way it ends, the table below;
- `abandoned_line`, `left_line`, `fix_item_line`, `no_fix_item_line` and `path_line`: the exact text the command prints.

The exit table, first matching way wins. A way marked "its producer" takes the exit the module that found it assigns,
and `exit_for` refuses any other:

    USAGE                    its producer (`pick_command.Refusal`), 2
    ADMISSION                its producer (`pick_command.Refusal`), 3
    START                    its producer (`pick_session.exit_for_start_error`), 3 for a line that is open or held, else 4
    LOCAL                    4: the ledger failing at open, five occupied draws, a bad draw, bulk folders, a place that
                             cannot be prepared, a Shuttle checkout, reference or reach recheck, a local failure of the
                             Shuttle seam, an inventory that cannot be kept, a refused settled line, a refused or
                             oversized outcome, an unexpected error, a stop signal, a continuing verdict with no proof
                             of return
    COMMITTED                its producer (`pick.End.pick_exit`), 0 for a judged pass and 1 for any other ending
    UNPUBLISHED              4: the outcome is committed and its path could not be printed; this beats the ending's own exit

The text lines each end in a newline and are exact.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from treadle.core import ledger, pick, pick_inventory, pick_places, pick_reach, pick_routing, place, shuttle, state_folder

USAGE, ADMISSION, START, LOCAL, COMMITTED, UNPUBLISHED = "usage", "admission", "start", "local", "committed", "unpublished"

EXIT_PASS, EXIT_ENDED, EXIT_USAGE, EXIT_REFUSED, EXIT_LOCAL = 0, 1, 2, 3, 4

# For each way, the exits its producer may assign; None means the way fixes its own exit (the one in WAY_EXIT).
PRODUCED = {
    USAGE: (EXIT_USAGE,),
    ADMISSION: (EXIT_REFUSED,),
    START: (EXIT_REFUSED, EXIT_LOCAL),
    COMMITTED: (EXIT_PASS, EXIT_ENDED),
}
FIXED = {LOCAL: EXIT_LOCAL, UNPUBLISHED: EXIT_LOCAL}

# What the phases of the pick are called in the reach policy (`pick_reach.CHANGES_TO_PLACE`).
POLICY_WORD = {pick.FACT: "facts", pick.STEP: "command_step", pick.CHECK: "check"}

PICK_EXISTS = "pick_exists"  # `WriteRefused.code` of a start whose pick id is already used

PREVIOUS_RUN, FIXTURE, REPOSITORY, OUTCOME = "previous_run", "fixture", "repository", "outcome"  # the words of `RunFacts.place_from`


@dataclass(frozen=True)
class Failure:
    """A local failure the loop itself finds before or after a call: exit 4, no outcome, the prior committed state stays."""

    kind: str
    message: str  # one line


def fail(kind: str, message: str) -> Failure:
    return Failure(kind, ledger.one_line(message))


# The call


def command_plan(plans: Sequence[pick_reach.Plan]) -> pick_reach.Plan | Failure:
    """The reach plan a command call uses: the first one. All plans of an item share its declarations, so any
    serves; with no plan at all there is nothing to check a command against."""
    if len(plans) == 0:
        return fail("no_reach_plan", "no reach plan was made for the item, so a command cannot be checked")
    return plans[0]


def plan_for(plans: Sequence[pick_reach.Plan], script: str | None) -> pick_reach.Plan | Failure:
    """The reach plan made for `script` (a role's script name, or None for a codex role), or a failure when none was made for it."""
    for plan in plans:
        if plan.script_name == script:
            return plan
    return fail("no_reach_plan_for_script", f"no reach plan was made for the script {script!r}")


def command_call(
    entry: Mapping,
    phase: str,
    thread: str,
    round: int,
    run_id: str,
    place_path: str,
    records_path: str,
    plan: pick_reach.Plan,
) -> shuttle.Call:
    """The Shuttle call of a fact, a step or a check of the item.

    `entry` is the item's entry (`command`, `time_limit_seconds`); the phase says which policy word applies
    (`facts`, `command_step` or `check`), and so whether the run may change the place. The request id is the run id.
    The command is the entry's, with `{support}` replaced by the plan's checked support folder; the folders it may
    see are the plan's. Raises ValueError for the judge's phase, a role step (no command) or an unknown phase."""
    word = POLICY_WORD.get(phase)
    if word is None:
        raise ValueError(f"a command call is for a fact, a step or a check, not {phase!r}")
    command = entry.get("command")
    if command is None:
        raise ValueError("a role step has no command to call")
    return shuttle.Call(
        request_id=run_id,
        purpose="command",
        thread=thread,
        round=round,
        place=place_path,
        argv=pick_reach.substitute_support(command, plan),
        time_limit_seconds=entry["time_limit_seconds"],
        changes_to_place=pick_reach.changes_to_place(word),
        records=records_path,
        visible=tuple(plan.visible),
    )


def expected_stdout(phase: str, entry: Mapping | None) -> str | None:
    """The standard output a call must give: a starting fact's own expectation, None for any other call."""
    return entry["expect"]["stdout"] if phase == pick.FACT else None


@dataclass(frozen=True)
class BulkNames:
    """The names of one run's files below the pick's bulk folder: its documents and records folders, as paths, and the
    name of a role step's or the judge's statement file in the documents folder."""

    documents_at: str
    records_at: str
    statement: str


def bulk_names(run_id: str) -> BulkNames:
    return BulkNames(f"{run_id}/{shuttle.DOCUMENTS}", f"{run_id}/{shuttle.RECORDS}", f"{run_id}.statement.json")


# The judge


def judge_checks(checks: Sequence[pick.CheckRecord], tails: Mapping[str, str]) -> list[dict]:
    """The checks as `pick_judge.judge_instruction` takes them, in order: each with the output tail of its own run,
    from `tails` by request id."""
    return [{"name": check.name, "exit_code": check.exit_code, "output_tail": tails[check.request_id]} for check in checks]


def role_sent(
    route: pick_routing.RoleRoute, instruction: str, references: Sequence[shuttle.Reference], cabinet: str
) -> pick.Sent | Failure:
    """What is recorded as sent with a role step's or the judge's call: the instruction's hash, each reference with its file relative to
    the cabinet, and the routing entry with what it routed to. The failure of `reference_file` passes through."""
    sent = []
    for reference in references:
        relative = reference_file(reference.path, cabinet)
        if isinstance(relative, Failure):
            return relative
        sent.append(pick.SentReference(reference.name, relative, reference.sha256, reference.size))
    entry = route.entry
    routed_to = pick.RoutedTo(entry.vendor, entry.model, entry.effort)
    return pick.Sent(shuttle.sha256_text(instruction), tuple(sent), entry.sha256, routed_to)


# What the shell keeps for the outcome


def place_from(previous_commit: str | None, item_place: Mapping) -> str:
    """Where a run's place was made from, as the outcome's word: `previous_run` when an earlier run's closing commit is
    the start, else the kind of the item's own place (`fixture`, `repository` or `outcome`)."""
    if previous_commit is not None:
        return PREVIOUS_RUN
    named = [word for word in (FIXTURE, REPOSITORY, OUTCOME) if item_place.get(word) is not None]
    if len(named) != 1:
        raise ValueError(f"an item's place names exactly one of a fixture, a repository and an outcome: {named}")
    return named[0]


def reference_file(path: str, cabinet: str) -> str | Failure:
    """A reference's file relative to the cabinet folder, judged as whole path segments, or a failure when the path
    is not strictly inside the cabinet or has an empty, `.` or `..` part."""
    relative = state_folder.relative_to(cabinet, path)
    if isinstance(relative, state_folder.Refusal):
        return fail("reference_outside_cabinet", f"the reference {path!r} is not a file of the cabinet {cabinet!r}")
    return relative


def place_changed(opening: str, closing: str | None) -> bool:
    """Whether a run changed its place: a closing commit is there and is not the opening one."""
    return closing is not None and closing != opening


# One run, two refusals


def refusal_exit(refusal: object) -> int:
    """The exit a refusal of a run carries: its producer's."""
    if isinstance(refusal, place.Refusal):
        return pick_places.exit_for(refusal)
    if isinstance(refusal, (pick_reach.Refusal, pick_routing.Refusal)):
        return refusal.exit_code
    if isinstance(refusal, pick_inventory.Refusal):
        return EXIT_LOCAL
    raise ValueError(f"not a refusal of a run: {refusal!r}")


def first_refusal(first: object | None, second: object | None) -> object | None:
    """Which of the two refusals one run produced goes on to `next_action`, unchanged.

    One is the closing claim refused (exit 1) and the other an inventory that could not be kept (exit 4): the
    inventory wins, since the evidence is not on disk and no outcome is committed over it. Of two local failures the
    first one is reported; of two refusals of exit 1 also the first. None when there is none."""
    if first is None or second is None:
        return first if second is None else second
    return second if refusal_exit(first) != EXIT_LOCAL and refusal_exit(second) == EXIT_LOCAL else first


def run_refusal(recheck: object | None, closing: object | None, kept: object | None) -> object | None:
    """The one refusal of a run that goes on to `next_action`: the recheck's, which means no call was made, else
    `first_refusal` of the closing claim's and the inventory's. `kept` is what keeping the inventory gave: its pointer,
    its refusal, or None when none was tried."""
    if recheck is not None:
        return recheck
    return first_refusal(closing, kept if isinstance(kept, pick_inventory.Refusal) else None)


def keeps_evidence(verdict: shuttle.PickVerdict | None) -> bool:
    """Whether there is a call to keep evidence of: a verdict, and not the seam's local failure."""
    return verdict is not None and verdict.decision != shuttle.LOCAL_FAILURE


# The run's return


def returned(verdict: shuttle.PickVerdict | None) -> bool:
    """Whether Shuttle's own record proves the run ended and its box was seen empty: an accepted verdict whose result
    carries `everything_stopped` true. Any other verdict, and a record with no such value, prove nothing."""
    if verdict is None or verdict.decision != shuttle.ACCEPTED or verdict.result is None:
        return False
    return verdict.result.everything_stopped is True


def unreturned_continues(action: object, proved: bool) -> Failure | None:
    """A local failure when the next action is another run but return is not proved: the next running line would be
    refused anyway, because the previous checkpoint is not settled. None otherwise."""
    if isinstance(action, pick.Run) and not proved:
        return fail("return_not_proved", "the run's record does not show that everything stopped, so no later run is started")
    return None


# The stop signals


def handles_signal(name: str, ignored: bool) -> bool:
    """Whether the command installs its stop handler for this signal. `ignored` is whether the signal was already
    ignored when the command started. SIGHUP ignored then (as under `nohup`) stays ignored; every other stop signal
    is taken over."""
    return not (name == "SIGHUP" and ignored)


# The exit


def exit_for(way: str, produced: int | None = None) -> int:
    """The exit of the command for `way`, the table in the module's text. `produced` is the exit of the module that
    found it, for a way that has one; it must be one that producer can give, else ValueError."""
    if way in FIXED:
        if produced is not None and produced != FIXED[way]:
            raise ValueError(f"the way {way!r} always exits {FIXED[way]}, not {produced!r}")
        return FIXED[way]
    allowed = PRODUCED.get(way)
    if allowed is None:
        raise ValueError(f"not a way the command ends: {way!r}")
    if produced not in allowed:
        raise ValueError(f"the way {way!r} exits {' or '.join(str(code) for code in allowed)}, not {produced!r}")
    return produced


def admission_way(exit_code: int) -> str:
    """The way the command ends for an admission refusal of this exit: the usage refusal is 2, any other is 3."""
    return USAGE if exit_code == EXIT_USAGE else ADMISSION


def draw_again(code: object, drawn: int, limit: int) -> bool:
    """Whether a start refused with this `WriteRefused` code is tried again with a new draw: only for a pick id
    already used, and only while fewer than `limit` have been drawn."""
    return code == PICK_EXISTS and drawn < limit


# The text


def abandoned_line(pick_id: str) -> str:
    return f"Abandoned pick: {pick_id}\n"


def left_line(place_id: str, reason: str) -> str:
    return f"Place left: {place_id} {reason}\n"


def abandoned_lines(pick_ids: Sequence[str]) -> list[str]:
    """One line per abandoned pick, in id order."""
    return [abandoned_line(pick_id) for pick_id in sorted(pick_ids)]


def left_lines(left: Sequence[tuple[str, str]]) -> list[str]:
    """One line per place left, in id order."""
    return [left_line(place_id, reason) for place_id, reason in sorted(left)]


def outcome_path(pick_id: str) -> str:
    """The outcome file of a pick, relative to the ledger."""
    return ledger.pick_path(pick_id, ledger.OUTCOME_FILE)


def fix_item_line(pick_id: str) -> str:
    return f"Fix item: {ledger.pick_path(pick_id, ledger.FIX_ITEM_FILE)}\n"


def no_fix_item_line(reason: str) -> str:
    return f"No fix item: {ledger.one_line(reason)}\n"


def path_line(path: str) -> str:
    return f"{path}\n"
