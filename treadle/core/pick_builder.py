"""A role step's statement shape, instruction and call, as plain functions on values.

Nothing here touches the disk, a process, the environment or the clock. The shell finds the cabinet and the paths
and hands them to this module; it hands back what the role step's call is.

The role is routed like the judge (`pick_routing.route_role`) and sees only what `pick_reach.plan_reach` admitted.
It may change the place, and its time limit is the step's, not the routing entry's. Its statement is a claim:
nothing reads it to decide whether the step passed, which is the exit code's alone (`pick.next_action`).
"""

from collections.abc import Mapping, Sequence

from treadle.core import pick_judge, pick_reach, shuttle
from treadle.core.pick_routing import Executor

SUMMARY_ABOUT = "The builder's claim: what was done, in a few sentences."
EVIDENCE_ABOUT = "The builder's claim: what shows the work is done, one item each; the list may be empty."
REMAINING_ABOUT = "The builder's claim: what is left to do, one item each; the list may be empty."


def builder_shape() -> dict:
    """The statement shape a role step is asked for, in the fields Shuttle's contract writes them: a text
    `summary` and two lists of text, `evidence` and `remaining_work`, which may be empty."""
    return {
        "fields": [
            {"name": "summary", "kind": "text", "about": SUMMARY_ABOUT},
            {"name": "evidence", "kind": "list", "about": EVIDENCE_ABOUT, "items": {"kind": "text"}},
            {"name": "remaining_work", "kind": "list", "about": REMAINING_ABOUT, "items": {"kind": "text"}},
        ]
    }


def _earlier_lines(item: Mapping) -> list[str]:
    """For a fix item, two separate parts: what the earlier attempt observed, and why it was judged to need a fix,
    marked as the claim it is. Every quoted line is behind the judge instruction's marker. Nothing for another item."""
    parent = item.get("parent")
    if parent is None or parent["link"] != "fix":
        return []
    lines = ["An earlier attempt at this work was not accepted. The checks it ran that were not met, as observed:"]
    for seen in item["earlier_observed"]:
        lines += pick_judge.check_lines(seen)
    if not item["earlier_observed"]:
        lines.append("- no check it ran was left unmet")
    lines += ["", "Why it was judged to need a fix. This is the judge's claim, not an observation:"]
    lines += [f"{pick_judge.OUTPUT_MARK}{line}" for line in parent["reason"].splitlines()]
    lines.append("")
    return lines


def builder_instruction(item: Mapping) -> str:
    """The instruction of a role step: the ask, the cases, what is outside the work, the item's additional
    context when it is not blank and, for a fix item, `_earlier_lines`. `item` is an item of version 1. Shuttle appends its own notice after this text;
    the statement is asked for there."""
    lines = [
        "Task: do the work asked for in this folder.",
        "",
        f"Ask: {item['ask']}",
        "",
        "The work is done when:",
        *pick_judge.case_lines(item),
        "",
        "Outside the work:",
        *pick_judge.outside_lines(item),
        "",
    ]
    if item["additional_context"].strip():
        lines += ["Additional context:", item["additional_context"], ""]
    lines += _earlier_lines(item)
    lines.append("The role file and the model file are provided as references. Read them first.")
    return "\n".join(lines) + "\n"


def builder_call(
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
    time_limit_seconds: float,
) -> shuttle.Call:
    """The Shuttle call of a role step: `time_limit_seconds` is the step's, the shape is `builder_shape`, and the run
    may change the place. `executor` is what the route starts (`pick_routing.executor_for`), `visible` the reach plan's
    folders, and `references` those of the step's role and its model."""
    return shuttle.Call(
        request_id=request_id,
        purpose="role",
        thread=thread,
        round=round,
        place=place,
        argv=list(executor.argv),
        time_limit_seconds=time_limit_seconds,
        changes_to_place=pick_reach.changes_to_place("role_step"),
        records=records,
        instruction=instruction,
        references=tuple(references),
        visible=tuple(visible),
        statement_path=statement_path,
        statement_shape=builder_shape(),
        codex_model=executor.codex_model,
        codex_effort=executor.codex_effort,
    )
