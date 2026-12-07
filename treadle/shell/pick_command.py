"""The pick command's boundary: argument list in, exit code out. Every decision is `treadle.core.pick_loop`.

`main(argv, environ, draw_suffix=None)` admits the pick (`pick_admission.admit_pick`), starts it under a drawn pick id,
runs it (`run_started_pick`) and prints the ledger-relative path of its outcome. It returns the exit code and exits
nothing: the process's own exit belongs to `treadle.__main__`. The exit of each way it ends is `pick_loop.exit_for`.

The one injectable argument is `draw_suffix`, a function with no argument that gives the eight-character suffix of a
pick id; by default it is `secrets.token_hex(4)`. A suffix is drawn again only when the start refuses it as already
used (`WriteRefused` with code `pick_exists`); five used suffixes in a row end the command.

SIGINT and SIGTERM, while `main` runs, raise `PickStopped` (a `BaseException`, so no `except Exception` swallows it);
the handlers that were installed before are put back when `main` returns, however it returns. The boundary reports
a stop, an unexpected error and `KeyboardInterrupt` as one line on standard error, and exits 4. A pick that is
already committed keeps its outcome; the lock the session held is released as the stack unwinds.

In this first form `run_started_pick` raises `NotImplementedError`, so the command is not yet connected to the public
dispatch and a started pick ends at the boundary with exit 4.
"""

import secrets
import signal
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager

from treadle.core import ledger as ledger_core
from treadle.core import pick, pick_ids
from treadle.core import pick_command as admission
from treadle.core import pick_loop as core
from treadle.shell import pick_admission
from treadle.shell.ledger import WriteRefused
from treadle.shell.pick_session import PickSession, exit_for_start_error

MAX_DRAWS = 5


class PickStopped(BaseException):
    """SIGINT or SIGTERM arrived. `name` is the signal's name."""

    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


class StartRefused(Exception):
    """The start was not made for a reason of the command's own: a bad draw, or five used ones."""


SIGNAL_NAMES = {signal.SIGINT: "SIGINT", signal.SIGTERM: "SIGTERM"}


def on_stop(signum: int, frame: object) -> None:
    """The handler of SIGINT and SIGTERM: stop the command by raising `PickStopped`."""
    raise PickStopped(SIGNAL_NAMES.get(signum, f"signal {signum}"))


@contextmanager
def stop_handlers() -> Iterator[None]:
    """Install `on_stop` for SIGINT and SIGTERM and put back what was there, even when the second install fails."""
    before: list[tuple[int, object]] = []
    try:
        for number in SIGNAL_NAMES:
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


def run_started_pick(admitted: pick_admission.Admitted, session: PickSession) -> tuple[pick.End, str]:
    """Run the started pick and commit its ending: the ending and the ledger-relative path of its outcome."""
    raise NotImplementedError("the loop of the pick command is built in a later change")


def say(text: str) -> None:
    """One line on standard error."""
    sys.stderr.write(ledger_core.one_line(text) + "\n")


def print_pick_result(path: str, ending: pick.End) -> int:
    """Write the outcome's path and a newline to standard output and flush it; return the command's exit.

    A failure to write or flush is a local failure, exit 4, whatever the ending's own exit was; bytes may have been
    written before the flush failed."""
    try:
        sys.stdout.write(core.path_line(path))
        sys.stdout.flush()
    except (OSError, ValueError) as error:
        say(f"the outcome is committed at {path} but its path could not be printed: {error}")
        return core.exit_for(core.UNPUBLISHED)
    return core.exit_for(core.COMMITTED, ending.pick_exit)


def run_command(argv: list[str], environ: Mapping[str, str], draw_suffix: Callable[[], str] | None) -> int:
    admitted = pick_admission.admit_pick(argv, environ, allow_roles=False)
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
