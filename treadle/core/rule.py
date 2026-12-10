"""What `python3 -m treadle rule` decides, as plain functions on values.

Nothing here touches the disk, git, a lock, the clock, the environment or a terminal. The shell (`treadle.shell.rule`)
reads whether standard input is a terminal, the settings, the ledger, the reshaped item file and the typed line, and
hands them here. Which pick holds a line is `treadle.core.inflight`'s to say.

A ruling frees a held line of work. It records the item it names; it does not stop another item running on the freed
line, and nothing here can tell who typed.

Exit codes: 0 the ruling is committed; 2 wrong arguments; 3 refused, nothing written; 4 a local failure, a stop signal
included. The rows after the arguments, first failure wins: a terminal; the settings (the ledger and state folder, the
author, the fix limit); a ledger that is there already; the pick; the line's lock; the line is held; the pick is the
one that holds it; the decision fits; the pick id typed.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256

from treadle.core import inflight, ledger, pick_command

COMMITTED_EXIT, USAGE_EXIT, REFUSED_EXIT, LOCAL_EXIT = 0, 2, 3, 4

RULER_SETTING = "TREADLE_RULER"
RULER_MAX_CHARS = 200
RULING_SCHEMA = "ruling/1"

RELEASE_FIX, RELEASE_RESHAPED, ACCEPT, ABANDON = "release-fix", "release-reshaped", "accept", "abandon"
RECORDED = {RELEASE_FIX: "release_fix", RELEASE_RESHAPED: "release_reshaped", ACCEPT: "accept", ABANDON: "abandon"}
RESHAPE = "reshape"

USAGE = (
    "usage: python3 -m treadle rule <pick id> release-fix|accept|abandon --reason <text>\n"
    "       python3 -m treadle rule <pick id> release-reshaped <item file> --reason <text>"
)


@dataclass(frozen=True)
class Refusal:
    code: str
    message: str  # one line, but for the usage text
    exit_code: int = REFUSED_EXIT


def refuse(code: str, message: str) -> Refusal:
    return Refusal(code, ledger.one_line(f"no ruling was made: {message}"))


@dataclass(frozen=True)
class Request:
    pick: str
    decision: str
    item_path: str | None  # for release-reshaped only
    reason: str


def parse_argv(argv: Sequence[str]) -> Request | Refusal:
    """The request, from the whole argument list, command word first, in exactly the order of `USAGE`.

    A reason that is blank, not text (a byte that was no character) or over the ledger's text limit is a wrong
    argument too. There is no argument for the author."""
    wrong = Refusal("usage", USAGE, USAGE_EXIT)
    if len(argv) < 5 or argv[0] != "rule" or argv[2] not in RECORDED:
        return wrong
    pick, decision = argv[1], argv[2]
    files = 1 if decision == RELEASE_RESHAPED else 0
    if len(argv) != 5 + files or argv[3 + files] != "--reason":
        return wrong
    item_path = argv[3] if files else None
    if not pick or pick.startswith("-") or (item_path is not None and (not item_path or item_path.startswith("-"))):
        return wrong
    reason = argv[4 + files]
    if not reason.strip():
        return Refusal("blank_reason", "no ruling was made: --reason is blank: say why", USAGE_EXIT)
    if len(reason) > ledger.MAX_TEXT_CHARS or any("\ud800" <= c <= "\udfff" for c in reason):
        return Refusal("bad_reason", f"no ruling was made: --reason is at most {ledger.MAX_TEXT_CHARS} characters of text", USAGE_EXIT)
    return Request(pick, decision, item_path, reason)


def check_terminal(is_terminal: bool) -> Refusal | None:
    if is_terminal is not True:
        return refuse("no_terminal", "standard input is not a terminal, and a ruling is typed at a terminal")
    return None


def read_ruler(environ: Mapping[str, str]) -> str | Refusal:
    """The author of a ruling: the setting, one printable line of 1 to 200 characters. No argument gives it."""
    value = environ.get(RULER_SETTING)
    if value is None or value == "":
        return refuse("ruler_missing", f"the setting {RULER_SETTING} is not set; it names who rules")
    if len(value) > RULER_MAX_CHARS or not value.isprintable():
        return refuse("bad_ruler", f"{RULER_SETTING} must be one printable line of at most {RULER_MAX_CHARS} characters")
    return value


def check_pick(pick: str, known: Sequence[str]) -> Refusal | None:
    if pick not in known:
        return refuse("unknown_pick", f"the ledger holds no pick {pick}; give a pick id from the ledger's picks folder")
    return None


def check_lock(taken: bool, line: str) -> Refusal | None:
    """`taken` is whether this command got the line's lock."""
    if not taken:
        return refuse("line_open", f"the line {line} is open: a pick or another ruling has its lock; rule once it has ended")
    return None


@dataclass(frozen=True)
class Holding:
    """The line is held by this pick, with this ending."""

    line: str
    pick: str
    ending: str


def holding(line: str, pick: str, views: Sequence[inflight.PickView], max_fixes: int) -> Holding | Refusal:
    """The line is held, and the pick named is the one that holds it."""
    holder = inflight.holding_pick(line, views, max_fixes)
    if holder is None:
        return refuse("line_free", f"the line {line} is not held: there is nothing to rule on")
    if holder.pick != pick:
        return refuse("not_the_holding_pick", f"the line {line} is held by the pick {holder.pick}, not by {pick}")
    return Holding(line, pick, holder.lines[-1]["ending"])


def why_held(ending: str, max_fixes: int) -> str:
    if ending == inflight.FIX:
        return f"it ended fix, and the fix endings since the last pass or ruling have reached the limit of {max_fixes}"
    return f"it ended {ending}"


def reshaped_item(judged: pick_command.Judged | pick_command.Refusal, ruled_item_id: str, line: str) -> dict | Refusal:
    """What a ruling names for a reshaped item file, judged by the item rows only (`pick_command.judge_item`): its
    parent's link is `reshape`, its parent is the ruled pick's item and its request is the held line."""
    if isinstance(judged, pick_command.Refusal):
        return refuse(judged.code, f"the reshaped item is refused: {judged.message}")
    parent = judged.document["parent"]
    if parent is None or parent["link"] != RESHAPE:
        return refuse("not_reshaped", f"the reshaped item's parent.link must be {RESHAPE!r}")
    if parent["item"] != ruled_item_id:
        return refuse("other_parent", f"the reshaped item's parent.item must be the ruled pick's item {ruled_item_id!r}")
    if judged.document["request"] != line:
        return refuse("other_line", f"the reshaped item's request must be the held line {line!r}")
    return {"id": judged.admitted.item_id, "sha256": judged.sha256}


def check_decision(decision: str, ending: str) -> Refusal | None:
    """Which decision fits which ending of the holding pick."""
    if decision == RELEASE_FIX and ending != inflight.FIX:
        return refuse("not_a_fix_ending", f"{RELEASE_FIX} is for a pick that ended fix; this one ended {ending}: use {ACCEPT}, {ABANDON} or {RELEASE_RESHAPED}")
    return None


def released_fix(outcome: Mapping | None, fix_item_text: str | None) -> dict | Refusal:
    """What `release-fix` names: the outcome's linked item and the sha256 of the committed fix item's text."""
    linked = None if outcome is None else outcome.get("linked_item")
    if linked is None or fix_item_text is None:
        return refuse("no_linked_item", f"the pick has no fix item to release; {ACCEPT}, {ABANDON} or {RELEASE_RESHAPED} frees the line")
    return {"id": linked["id"], "sha256": sha256(fix_item_text.encode()).hexdigest()}


def check_typed(typed: str, pick: str) -> Refusal | None:
    """`typed` is the line read, with its newline; empty at the end of input."""
    if typed != f"{pick}\n":
        return refuse("not_confirmed", f"the line typed was not the pick id {pick}; run the command again and type it exactly")
    return None


def ruling_document(pick: str, decision: str, by: str, at: str, reason: str, item: Mapping | None) -> dict:
    return {
        "schema": RULING_SCHEMA,
        "pick": pick,
        "decision": RECORDED[decision],
        "by": by,
        "at": at,
        "reason": reason,
        "item": None if item is None else dict(item),
    }
