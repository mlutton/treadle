"""`python3 -m treadle rule ...`: the effects. Every decision is `treadle.core.rule`, and which pick holds a line is
`treadle.core.inflight`.

`main(argv, environ)` asks whether standard input is a terminal, reads the settings, opens a ledger that is there
already (it makes none), takes the line's lock and keeps it until the ruling is committed, prints what is about to be
ruled on, reads one typed line and writes the ruling file in one ledger commit. It is the only code that writes one.

The terminal and the typed pick id make a ruling a deliberate act. They do not tell who typed: a program running as
the same user can open a pseudo-terminal, or write the ledger directly.
"""

import sys
from collections.abc import Mapping
from datetime import datetime, timezone

from treadle.core import inflight as inflight_core
from treadle.core import ledger as ledger_core
from treadle.core import pick_command as admission
from treadle.core import rule as core
from treadle.shell import inflight, pick_admission, schema
from treadle.shell.ledger import Ledger, Settings, SettingsRefused, check_locations
from treadle.shell.pick_command import PickStopped, say, stop_handlers, to_stderr


class Refused(Exception):
    """A row refused the ruling. Nothing was written."""

    def __init__(self, refusal: core.Refusal):
        super().__init__(refusal.message)
        self.refusal = refusal


def _ok(value):
    if isinstance(value, core.Refusal):
        raise Refused(value)
    if isinstance(value, (ledger_core.Refusal, inflight_core.Refusal)):
        raise Refused(core.refuse(value.code, value.message))
    return value


def _show(text: str) -> None:
    """A line the person must see before they type: one that cannot be written ends the command, nothing ruled."""
    print(ledger_core.one_line(text), file=sys.stderr, flush=True)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _named_item(request: core.Request, book: Ledger, held: core.Holding) -> dict | None:
    """The item the ruling names, or None for a decision that names none."""
    _ok(core.check_decision(request.decision, held.ending))
    if request.decision == core.RELEASE_FIX:
        return _ok(core.released_fix(book.outcome(held.pick), book.fix_item_text(held.pick)))
    if request.decision == core.RELEASE_RESHAPED:
        data = pick_admission.read_item(request.item_path)
        read = data if isinstance(data, admission.Refusal) else admission.ItemRead(data, schema.load_schema(admission.ITEM_VERSION))
        return _ok(core.reshaped_item(admission.judge_item(read), book.lines(held.pick)[0]["item"], held.line))
    return None


def _rule(request: core.Request, environ: Mapping[str, str]) -> None:
    _ok(core.check_terminal(sys.stdin is not None and sys.stdin.isatty()))
    _ok(ledger_core.read_settings(environ))
    author = _ok(core.read_ruler(environ))
    max_fixes = _ok(inflight_core.read_max_fixes(environ))
    try:
        settings = Settings.from_environment(environ)
        _ledger, state = check_locations(settings)
        book = Ledger.open_existing(settings)
    except SettingsRefused as error:
        raise Refused(core.refuse(error.code or "ledger_refused", str(error))) from error
    _ok(core.check_pick(request.pick, book.picks()))
    line = book.lines(request.pick)[0]["line"]
    fd = inflight.try_lock(state, line)
    _ok(core.check_lock(fd is not None, line))
    # The line's lock is kept until the ruling is committed: no pick starts or ends on the line meanwhile.
    with inflight.Pick(request.pick, line, (), fd):
        held = _ok(core.holding(line, request.pick, inflight.views_of(book), max_fixes))
        item = _named_item(request, book, held)
        _show(f"Line: {line}")
        _show(f"Pick: {held.pick}")
        _show(f"Held because {core.why_held(held.ending, max_fixes)}.")
        _show(f"Decision: {request.decision}" + ("" if item is None else f" of the item {item['id']}"))
        _show("Type the pick id to make this ruling:")
        try:
            typed = sys.stdin.readline()
        except UnicodeDecodeError:  # bytes that are no text are not the pick id: refused like any other line
            typed = ""
        _ok(core.check_typed(typed, held.pick))
        document = core.ruling_document(held.pick, request.decision, author, _now(), request.reason, item)
        with book.write(f"rule {held.pick}") as tx:
            tx.write_ruling(held.pick, document)
        say(f"Ruled: {request.decision} on {held.pick}")


def main(argv: list[str], environ: Mapping[str, str]) -> int:
    """Run `rule ...` under the settings in `environ` and return the exit code."""
    try:
        with stop_handlers():
            request = core.parse_argv(argv)
            if isinstance(request, core.Refusal):
                to_stderr(request.message + "\n")
                return request.exit_code
            _rule(request, environ)
            return core.COMMITTED_EXIT
    except Refused as refused:
        say(refused.refusal.message)
        return refused.refusal.exit_code
    except PickStopped as stopped:
        say(f"the ruling was stopped by {stopped.name}; what was committed stays")
    except KeyboardInterrupt:
        say("the ruling was stopped by SIGINT; what was committed stays")
    except Exception as error:
        say(f"the ruling failed: {type(error).__name__}: {error}")
    return core.LOCAL_EXIT
