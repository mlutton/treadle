"""Which item may start a pick, and which pick, run and place ids it gets, as plain functions on values.

Nothing here touches the disk, git, a lock, the clock, a process or randomness. The shell hands this
module the item as read, the item/1 shape as read and, later, a suffix it
drew; this module says whether the item is admitted and what each id is.

A pick id is the item id, a dash and an eight-character lowercase hexadecimal suffix. A run id is
`<pick id>-r<n>` with n from 1. The place id equals the run id. Both are checked by
`pick_session.check_pick_id`: 1 to 64 characters of a-z, 0-9 and -, the first not -. An item id is at most
40 characters under item/1, so a pick id is at most 49 and a run id with a 13-digit ordinal at most 64.
The checks stay defensive about the final length.

A refusal at admission (exit 3) stops a pick before anything is written. A refusal of a generated id (exit
4) is a local failure after admission: no start comes from that draw. Where two rows of the ticket's table
could both apply, the one listed first wins, which is the order of the checks in `check_item`.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from treadle.core import commands, place, schema
from treadle.core.pick_routing import JUDGE_ROLE
from treadle.core.ledger import one_line
from treadle.core.pick_session import check_pick_id

ADMISSION_EXIT = 3  # an item refused before the pick starts
LOCAL_EXIT = 4  # a generated id refused after admission; nothing starts from this draw
ADMISSION, LOCAL = "admission", "local"

SUFFIX = re.compile(r"[0-9a-f]{8}")  # the eight lowercase hexadecimal characters 07c draws
FIRST_ORDINAL = 1
PLANNED_SUFFIX = "00000000"  # stands in for the drawn suffix when admission checks that ids fit


@dataclass(frozen=True)
class Refusal:
    kind: str  # ADMISSION or LOCAL
    code: str
    message: str  # one line
    exit_code: int


@dataclass(frozen=True)
class Admitted:
    """What an admitted item gives the pick: its id and Shuttle's thread and round."""

    item_id: str
    line_of_work: str  # the item's request: a fix chain shares it
    thread: str  # sent to Shuttle: the request
    round: int  # sent to Shuttle: the sequence
    source: place.Source | None  # None for a fix item: its repository is on the parent pick's line in the ledger


def _refuse(kind: str, code: str, message: str) -> Refusal:
    return Refusal(kind, code, one_line(message), ADMISSION_EXIT if kind == ADMISSION else LOCAL_EXIT)


def _admission(code: str, message: str) -> Refusal:
    return _refuse(ADMISSION, code, message)


def _has_items(value: Any) -> bool:
    return isinstance(value, list) and len(value) > 0


def _asks_for_support(item: Mapping[str, Any]) -> bool:
    """Whether a command of the item (a starting fact, a step or a check) cannot be made without a support folder, by
    the rule that replaces the placeholder. Asked at admission, so that no run is made before such a command fails."""
    for entry in (*item["starting_facts"], *item["steps"], *item["checks"]):
        if entry.get("command") is not None:
            try:
                commands.substitute_support(entry["command"], None)
            except ValueError:
                return True
    return False


def check_item(item: object, item_schema: Mapping[str, Any]) -> Admitted | Refusal:
    """Admit the item by itself, as a first, reshaped or fix item, or refuse it (exit 3). The first failing row wins.

    A reshaped item (a parent of link `reshape`) is admitted by the rows of a first item. A fix item has a parent of link `fix` and an earlier outcome as its place; it may inherit checks and carry
    earlier observations, and what it must match in the ledger is `pick_fix`'s to say. Its `source` is None.

    The rows, in order: the item fails item/1; its id starts with a dash; it names a parent of another link; it is
    a fix item with no earlier outcome as its place; another item's place is an earlier outcome; an item that is
    not a fix item names inherited checks, or earlier observations; a step names the role `judge`,
    which only the pick's last call plays; a command asks for `{support}` and the place names no support folder;
    a planned run id cannot fit. A place of another shape that `place.source_of`
    refuses is refused with its own code.
    """
    problems = schema.judge(item, item_schema)
    if problems:
        return _admission("bad_item", f"the item does not fit item/1: {problems[0]}")
    item_id = item["id"]
    if item_id.startswith("-"):
        return _admission("item_id_leading_dash", f"an item id may not start with a dash: {item_id!r}")
    parent = item.get("parent")
    fix = parent is not None and parent["link"] == "fix"
    if parent is not None and parent["link"] not in ("fix", "reshape"):
        return _admission("parent_given", f"a pick starts from a first, reshaped or fix item, not one linked by {parent['link']!r}")
    outcome = (item["place"] or {}).get("outcome")
    if fix and outcome is None:
        return _admission("fix_without_outcome", "a fix item's place is an earlier outcome: run the fix-item.json a pick wrote")
    if not fix and outcome is not None:
        return _admission("outcome_given", "only a fix item's place is an earlier outcome")
    if not fix and _has_items(item.get("inherits_checks_from")):
        return _admission("inherited_checks_given", "only a fix item inherits checks")
    if not fix and _has_items(item.get("earlier_observed")):
        return _admission("earlier_observations_given", "only a fix item has earlier observations")
    if any(step.get("role") == JUDGE_ROLE for step in item["steps"]):
        return _admission("judge_role_named", f"a step may not name the role {JUDGE_ROLE}: the judge is the pick's own last call")
    if item["place"]["support"] is None and _asks_for_support(item):
        return _admission("support_missing", "a command uses {support} but the item names no support folder: name one in place.support")
    planned_pick = make_pick_id(item_id, PLANNED_SUFFIX)
    planned_run = planned_pick if isinstance(planned_pick, Refusal) else make_run_id(planned_pick, FIRST_ORDINAL)
    if isinstance(planned_run, Refusal):
        return _admission("run_id_does_not_fit", f"the planned run id cannot fit: {planned_run.message}")
    source = None
    if not fix:
        source = place.source_of(item["place"])
        if not isinstance(source, place.Source):
            return _admission(source.code, source.message)
    return Admitted(item_id, item["request"], item["request"], item["sequence"], source)


def make_pick_id(item_id: object, suffix: object) -> str | Refusal:
    """The pick id: the item id, a dash and the suffix. A bad suffix or an id that fails check_pick_id is exit 4."""
    if not isinstance(suffix, str) or not SUFFIX.fullmatch(suffix):
        return _refuse(LOCAL, "invalid_suffix", f"a suffix is eight lowercase hexadecimal characters: {suffix!r}")
    if not isinstance(item_id, str):
        return _refuse(LOCAL, "invalid_pick_id", f"an item id is text: {item_id!r}")
    made = f"{item_id}-{suffix}"
    refusal = check_pick_id(made)
    return made if refusal is None else _refuse(LOCAL, refusal.code, refusal.message)


def make_run_id(pick_id: object, ordinal: object) -> str | Refusal:
    """The run id `<pick id>-r<n>`, which is also the place id. An ordinal below 1, or an id that fails check_pick_id, is exit 4."""
    if not isinstance(pick_id, str):
        return _refuse(LOCAL, "invalid_pick_id", f"a pick id is text: {pick_id!r}")
    if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal < FIRST_ORDINAL:
        return _refuse(LOCAL, "invalid_ordinal", f"a run ordinal is a whole number from {FIRST_ORDINAL}: {ordinal!r}")
    made = f"{pick_id}-r{ordinal}"
    refusal = check_pick_id(made)
    return made if refusal is None else _refuse(LOCAL, refusal.code, refusal.message)
