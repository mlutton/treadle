"""A pick in flight: which line of work is free, open or held, and what a new pick must do first.

Nothing here touches the disk, a lock, the clock or a process. The shell takes the
line's lock and reads the ledger, then hands this module values: whether the lock
was taken, the state lines of every pick it found, the pid and the time as plain
data. This module returns a Refusal, or a plan: the abandoned lines to append and
the started line to write.

The lock decides whether a pick is alive. The pid and the start time on a started
line are written for people to read; no function here looks at them to decide
anything.

A line of work is `free` (no lock taken, nothing awaiting a ruling), `open` (the
lock is taken, so a pick is alive) or `held` (an ejection or a reshape, or as
many fix endings since the last pass or ruling as the limit, awaits a ruling).
Open and held both refuse a pick. The limit is the setting `TREADLE_MAX_FIXES`.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from treadle.core.ledger import Refusal, check_form, one_line

FREE, OPEN, HELD = "free", "open", "held"

# A refusal's kind. The shell has one error class for each.
LINE_OPEN, LINE_HELD, BAD_FACT = "line_open", "line_held", "bad_fact"

LOCKS = "locks"
LOCK_SUFFIX = ".lock"

# The state words of a pick's lines; "ended" carries an "ending".
STARTED, RUNNING, ENDED, ABANDONED, RULED = "started", "running", "ended", "abandoned", "ruled"
IN_FLIGHT_STATES = frozenset({STARTED, RUNNING})
ENDINGS_THAT_HOLD = frozenset({"ejected", "reshape"})
FIX = "fix"
PASS = "pass"  # the one ending that starts the count of fix endings again

# After this many fix endings on one line since its last pass or ruling, the line is held.
MAX_FIXES_SETTING = "TREADLE_MAX_FIXES"
DEFAULT_MAX_FIXES = 2
_DIGITS = frozenset("0123456789")

_SAFE = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.")


def _refuse(kind: str, code: str, message: str) -> Refusal:
    return Refusal(kind, code, one_line(message))


def lock_file_name(line: object) -> str | Refusal:
    """A safe, unique file name for a line of work's lock.

    A line is repo:<owner>/<name>#<number>, which holds ':', '/' and '#'. Every
    character outside letters, digits, '-', '_' and '.' is written as %XX (its code in
    hex), so no name is a path and two lines never share one. The result is under
    255 bytes for every line the form allows.
    """
    if (refusal := check_form("line", line)) is not None:
        return refusal
    assert isinstance(line, str)
    return "".join(c if c in _SAFE else f"%{ord(c):02X}" for c in line) + LOCK_SUFFIX


def read_max_fixes(environ: Mapping[str, str]) -> int | Refusal:
    """The fix limit: the default when the setting is unset, else a number from 1 to 99 written plainly."""
    value = environ.get(MAX_FIXES_SETTING)
    if value is None:
        return DEFAULT_MAX_FIXES
    if len(value) not in (1, 2) or not set(value) <= _DIGITS or value[0] == "0":
        return _refuse(BAD_FACT, "bad_max_fixes_setting", f"the setting {MAX_FIXES_SETTING} must be a number from 1 to 99, or unset: {value!r}")
    return int(value)


@dataclass(frozen=True)
class PickView:
    """One pick: where the ledger started it in its commit order (0 is the oldest), its state lines
    (oldest first), and how many ruling files it has."""

    pick: str
    order: int
    lines: tuple[Mapping, ...]
    rulings: int = 0


def _first(view: PickView) -> Mapping:
    return view.lines[0] if view.lines else {}


def _last_state(view: PickView) -> str | None:
    return view.lines[-1].get("state") if view.lines else None


def picks_on_line(line: str, views: Sequence[PickView]) -> list[PickView]:
    """The picks of one line of work, oldest first: in the order the ledger started them.

    No clock and no pick id decides this; a time has seconds and an id is free text."""
    mine = [v for v in views if _first(v).get("line") == line]
    return sorted(mine, key=lambda v: v.order)


def abandoned_picks(line: str, views: Sequence[PickView], lock_held: bool) -> list[PickView]:
    """The picks a free lock shows to be dead: started, never ended. With the lock taken none is judged."""
    if lock_held:
        return []
    return [v for v in picks_on_line(line, views) if _last_state(v) in IN_FLIGHT_STATES]


def is_held(line: str, views: Sequence[PickView], max_fixes: int = DEFAULT_MAX_FIXES) -> bool:
    """Does the line await a ruling?

    Walk the picks oldest first. An ejection or a reshape holds the line; so do
    max_fixes fix endings since the last pass or ruling. Only a pass or a ruling
    frees it and starts the count again: any other ending, and a pick abandoned
    or still in flight, changes nothing.
    """
    held, fixes = False, 0
    for view in picks_on_line(line, views):
        state = _last_state(view)
        ending = view.lines[-1].get("ending") if view.lines else None
        if state == RULED or view.rulings:  # a ruling is a file in the ledger; a ruled line is also read
            held, fixes = False, 0
        elif state == ENDED:
            if ending in ENDINGS_THAT_HOLD:
                held = True
            elif ending == FIX:
                fixes += 1
                held = held or fixes >= max_fixes
            elif ending == PASS:
                held, fixes = False, 0
    return held


def holding_pick(line: str, views: Sequence[PickView], max_fixes: int = DEFAULT_MAX_FIXES) -> PickView | None:
    """The pick that holds a held line, or None when the line is not held: the newest pick on the line that ended
    `ejected`, `reshape` or `fix`. A ruling is made on that pick and no other."""
    if not is_held(line, views, max_fixes):
        return None
    holding = [
        view
        for view in picks_on_line(line, views)
        if _last_state(view) == ENDED and view.lines[-1].get("ending") in ENDINGS_THAT_HOLD | {FIX}
    ]
    return holding[-1] if holding else None


def line_status(
    line: str, lock_held: bool, views: Sequence[PickView], max_fixes: int = DEFAULT_MAX_FIXES
) -> str:
    """free, open or held. A taken lock means open whatever the ledger says; the ledger never shows a pick alive."""
    if lock_held:
        return OPEN
    return HELD if is_held(line, views, max_fixes) else FREE


@dataclass(frozen=True)
class AbandonLine:
    """The line to append to an abandoned pick."""

    pick: str
    state: dict


@dataclass(frozen=True)
class PickPlan:
    abandon: tuple[AbandonLine, ...]  # append these first, in one ledger write with the start
    start: dict  # the state line of the new pick


def plan_pick(
    line: object,
    lock_taken: bool,
    views: Sequence[PickView],
    pid: object,
    now: object,
    max_fixes: int = DEFAULT_MAX_FIXES,
) -> PickPlan | Refusal:
    """May a pick start on this line, and what must be written when it does.

    lock_taken says whether the shell took the line's lock. If not, a pick is
    open and alive: refused. If it was, the line must not be held. Every pick on
    the line that was started and never ended is then abandoned by the new one.
    pid and now are stored for people to read; they are not looked at here.
    """
    if (refusal := check_form("line", line)) is not None:
        return refusal
    assert isinstance(line, str)
    if not isinstance(max_fixes, int) or isinstance(max_fixes, bool) or max_fixes < 1:
        return _refuse(BAD_FACT, "bad_max_fixes", f"the fix limit is a whole number of 1 or more: {max_fixes!r}")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid < 1:
        return _refuse(BAD_FACT, "bad_pid", f"the pid is a positive whole number: {pid!r}")
    if not isinstance(now, str) or not now or "\n" in now:
        return _refuse(BAD_FACT, "bad_time", "the time is a one-line text")
    if not lock_taken:
        return _refuse(LINE_OPEN, "line_open", f"a pick is open on {line}: its lock is held")
    if is_held(line, views, max_fixes):
        return _refuse(LINE_HELD, "line_held", f"{line} is held and awaits a ruling")
    abandon = tuple(
        AbandonLine(v.pick, {"state": ABANDONED, "was": _last_state(v), "at": now, "by": "treadle"})
        for v in abandoned_picks(line, views, lock_held=False)
    )
    return PickPlan(abandon, {"state": STARTED, "started_at": now, "pid": pid})


def same_file(held: tuple[int, int], at_path: tuple[int, int] | None) -> bool:
    """Is the file at the lock's path the one the lock was taken on? Each is (device, inode); None is no file."""
    return at_path is not None and held == at_path
