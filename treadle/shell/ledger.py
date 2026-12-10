"""The ledger: the one way anything in Treadle writes or reads Treadle's record of picks.

The ledger is a private git repository. Nothing outside this module knows that;
nothing outside it runs git on the ledger. Every decision (the fixed forms, the
caps, the refused locations, what a write may contain, the text of every entry,
what a restore may touch) is made by plain functions in treadle.core.ledger. This
module resolves paths, takes the lock, reads what those functions need, carries
out the plan they return, commits, and turns a refusal or a failure into the loud
error. It holds no rule about what an entry may contain.

Layout, one folder per pick:

    picks/<pick id>/item.json        the item as released, written once
    picks/<pick id>/lines.jsonl      append-only state lines; the last is current
    picks/<pick id>/outcome.json     the outcome, written once
    picks/<pick id>/fix-item.json    the item a `fix` ending wrote, written once
    picks/<pick id>/ruling-<n>.json  one per ruling, each written once

Every write is one git commit, made here while the ledger lock is taken (an
exclusive flock on the ledger folder itself, so it makes no file). A failed write
raises and puts picks/ back to the last commit. Readers read the last commit,
never the folder on disk, so a half-finished write is not seen as current. There
is no retry, no background committer, and nothing here pushes.
"""

import fcntl
import os
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from treadle.core import ledger as core
from treadle.shell import state_folder
from treadle.core.ledger import (  # noqa: F401  (part of what this module offers)
    FORMS,
    LEDGER_SETTING,
    MARKER_FILE,
    MARKER_TEXT,
    MAX_DOCUMENT_BYTES,
    MAX_LINE_BYTES,
    MAX_TEXT_CHARS,
    STATE_SETTING,
)


class LedgerError(Exception):
    """Base of every error this module raises.

    code is the refusal's code when the error comes from one, else None. The message is unchanged by it.
    """

    def __init__(self, *args, code: str | None = None):
        super().__init__(*args)
        self.code = code


class SettingsRefused(LedgerError):
    """A setting is missing, or names a refused location."""


class FormRefused(LedgerError):
    """A write was in a bad form."""


class WriteRefused(LedgerError):
    """A write would break a rule of the ledger (a second write of a document, for one)."""


class WriteFailed(LedgerError):
    """A write could not be committed. The ledger is back at its last commit."""


class LedgerDamaged(LedgerError):
    """The ledger holds something this module would not have written."""


_ERRORS = {
    core.SETTINGS: SettingsRefused,
    core.FORM: FormRefused,
    core.WRITE: WriteRefused,
    core.DAMAGED: LedgerDamaged,
    core.FAILED: WriteFailed,
}


def _ok(result):
    """Return a result, or raise the error its refusal names."""
    if isinstance(result, core.Refusal):
        raise _ERRORS[result.kind](result.message, code=result.code)
    return result


raise_if_refused = _ok  # for the modules that carry out a ledger decision


def check_form(kind: str, value: object) -> str:
    """Return value if it has the named fixed form; raise FormRefused if not."""
    _ok(core.check_form(kind, value))
    return value  # type: ignore[return-value]


def check_line_of_work(ticket: str, line: str) -> None:
    _ok(core.check_line_of_work(ticket, line))


@dataclass(frozen=True)
class Settings:
    ledger: Path
    state: Path

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        read = _ok(core.read_settings(os.environ if environ is None else environ))
        return cls(ledger=Path(read.ledger), state=Path(read.state))


def check_locations(
    settings: Settings,
    worked_on: Iterable[Path] = (),
    checkout: Path | None = None,
    git_ceiling: Path | None = None,
) -> tuple[Path, Path]:
    """Return the real paths of the ledger and state folder, or raise SettingsRefused.

    A git working folder is one git itself recognises (a .git it can resolve), not any entry named .git.
    git_ceiling, like git's own ceiling, stops the search for one above that folder.
    """
    if checkout is None:
        checkout = state_folder.real_path(__file__).parents[2]
    ledger_real = str(state_folder.real_path(settings.ledger))
    state_real = str(state_folder.real_path(settings.state))
    ceiling = None if git_ceiling is None else str(state_folder.real_path(git_ceiling))
    forbidden = [("Treadle's checkout", str(state_folder.real_path(checkout)))]
    forbidden += [("the worked-on repository", str(state_folder.real_path(p))) for p in worked_on]
    facts = core.LocationFacts(
        ledger=str(settings.ledger),
        state=str(settings.state),
        ledger_real=ledger_real,
        state_real=state_real,
        state_is_folder=state_folder.is_folder(state_real),
        ledger_parent_is_folder=state_folder.is_folder(os.path.dirname(ledger_real)),
        forbidden=tuple(forbidden),
        git_holders=frozenset(
            c
            for c in core.git_candidates(ledger_real, state_real)
            if (ceiling is None or c == ceiling or core.is_inside(c, ceiling)) and _is_git_folder(c)
        ),
    )
    _ok(core.check_locations(facts))
    return Path(ledger_real), Path(state_real)


def _is_git_folder(folder: str) -> bool:
    """Does git itself recognise folder/.git (a repository folder or a link to one)?"""
    dot_git = os.path.join(folder, ".git")
    try:
        present = state_folder.kind_of(dot_git) != "missing"
    except state_folder.StateFolderError as error:
        raise SettingsRefused(error.refusal.message) from error
    return present and _run_git(folder, "rev-parse", "--resolve-git-dir", dot_git).returncode == 0


def _read_marker(folder: Path) -> str | None:
    marker = folder / core.MARKER_FILE
    try:
        return marker.read_text(encoding="utf-8") if marker.is_file() and not marker.is_symlink() else None
    except (OSError, UnicodeDecodeError):
        return None


def _run_git(cwd: str | Path, *args: str) -> subprocess.CompletedProcess:
    """The one place git is run. Its environment and options are the core's; the caller's own are dropped."""
    try:
        return subprocess.run(
            ["git", *core.GIT_OPTIONS, *args],
            cwd=cwd,
            env=core.git_environment(os.environ, os.devnull),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as error:  # git is not there, or cwd is
        raise WriteFailed(core.git_failure(args[0], str(error)).message) from error


class Ledger:
    """An open ledger. Make one with Ledger.open."""

    def __init__(self, path: Path):
        self.path = path

    @classmethod
    def open(
        cls,
        settings: Settings,
        worked_on: Iterable[Path] = (),
        checkout: Path | None = None,
        git_ceiling: Path | None = None,
    ) -> "Ledger":
        """Check the settings and open the ledger, making it if its folder is new or empty.

        An existing folder is accepted only if this module made it (core.check_marker).
        """
        path, _state = check_locations(settings, worked_on, checkout, git_ceiling)
        try:
            return cls._open_at(path, settings)
        except (OSError, state_folder.StateFolderError) as error:
            raise SettingsRefused(core.one_line(f"the ledger folder cannot be opened: {error}")) from error

    @classmethod
    def open_existing(
        cls,
        settings: Settings,
        worked_on: Iterable[Path] = (),
        checkout: Path | None = None,
        git_ceiling: Path | None = None,
    ) -> "Ledger":
        """Check the settings and open a ledger that is there already. Nothing is made or written.

        git is asked only where the folder has its own .git, so it never finds a repository above it.
        """
        path, _state = check_locations(settings, worked_on, checkout, git_ceiling)
        ledger = cls(path)
        try:
            marker = ledger.committed_marker()
        except (OSError, state_folder.StateFolderError) as error:
            raise SettingsRefused(core.one_line(f"the ledger folder cannot be opened: {error}")) from error
        _ok(core.check_existing(marker, settings.ledger))
        return ledger

    def committed_marker(self) -> str | None:
        """The marker file's text at the last commit, or None where the folder has no repository of its own, no
        commit or no marker. A read: nothing is made."""
        if state_folder.kind_of(self.path / ".git") != "folder" or not self._succeeds("rev-parse", "--verify", "--quiet", "HEAD"):
            return None
        return self._show(core.MARKER_FILE)

    @classmethod
    def _open_at(cls, path: Path, settings: Settings) -> "Ledger":
        ledger = cls(path)
        path.mkdir(exist_ok=True)
        with ledger._locked():  # a lock on the folder itself: it makes no file in a folder we may refuse
            git_kind = state_folder.kind_of(path / ".git")
            entries = [p.name for p in path.iterdir()]
            has_head = git_kind == "folder" and ledger._succeeds("rev-parse", "--verify", "--quiet", "HEAD")
            plan = _ok(core.plan_open(git_kind, entries, _read_marker(path), has_head, settings.ledger))
            if plan.write_marker:  # before git init: the sign only this module leaves
                fd = os.open(path / core.MARKER_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(core.MARKER_TEXT)
            if plan.init:
                ledger._git("init", "--quiet", "--template=", "--object-format=sha1", "--initial-branch=main")
            if plan.commit:
                ledger._git("add", "--", core.MARKER_FILE)
                ledger._git("commit", "--quiet", "--allow-empty", "-m", core.FIRST_COMMIT_MESSAGE, "--", core.MARKER_FILE)
            _ok(core.check_marker(ledger._show(core.MARKER_FILE), settings.ledger))
        return ledger

    # Git. The only place this module, and so Treadle, runs git on the ledger.

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        return _run_git(self.path, *args)

    def _git(self, *args: str) -> str:
        completed = self._run(*args)
        if completed.returncode != 0:
            raise WriteFailed(core.git_failure(args[0], completed.stderr).message)
        return completed.stdout

    def _succeeds(self, *args: str) -> bool:
        return self._run(*args).returncode == 0

    def _commit(self, message: str) -> None:
        self._git("add", "--all", "--", core.PICKS)
        self._git("commit", "--quiet", "--allow-empty", "-m", message)

    def _restore(self) -> None:
        """Put picks/ back to the last commit. Which of picks/ may be touched is decided in core."""
        picks = self.path / core.PICKS
        committed = self._git("ls-tree", "HEAD", "--", core.PICKS)
        restore_tree = _ok(core.check_picks(state_folder.kind_of(picks), committed))
        real_picks = str(state_folder.real_path(picks))
        self._git("reset", "--quiet")  # the index only; the folder's files are not touched
        if restore_tree:
            self._git("restore", "--source=HEAD", "--worktree", "--", core.PICKS)
        untracked = [
            (name, str(state_folder.real_path((self.path / name).parent)))
            for name in self._git("ls-files", "--others", "-z", "--", core.PICKS).split("\0")
            if name
        ]
        for name in _ok(core.plan_removals(real_picks, untracked)):
            (self.path / name).unlink()
        if picks.is_dir():
            for folder, _dirs, _files in os.walk(picks, topdown=False, followlinks=False):
                if Path(folder) != picks:
                    try:
                        os.rmdir(folder)
                    except OSError:
                        pass
        picks.mkdir(exist_ok=True)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        fd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    # Reads: always from the last commit.

    def _show(self, relative: str) -> str | None:
        """The text of a file at the last commit; None only if the commit has no such file."""
        if not self._git("ls-tree", "--name-only", "-z", "HEAD", "--", relative):
            return None
        return self._git("show", f"HEAD:{relative}")

    def _names(self, prefix: str) -> list[str]:
        return core.names_in_listing(self._git("ls-tree", "--name-only", "-z", "HEAD", "--", f"{prefix}/"))

    def picks(self) -> list[str]:
        return sorted(self._names(core.PICKS))

    def pick_order(self) -> list[str]:
        """The picks in the order of the ledger commits that started them, oldest first.

        Picks started in one commit are listed by path within it; begin_pick starts one pick per commit, so
        two picks of one line are never tied.
        """
        listing = self._git(
            "log", "--reverse", "--no-renames", "--diff-filter=A", "--name-only", "--format=", "-z", "HEAD", "--",
            f"{core.PICKS}/*/{core.ITEM_FILE}",
        )
        present = set(self.picks())
        ordered = [pick for pick in core.started_order(listing) if pick in present]
        # A pick the log does not show as added (moved in by hand, say) goes last: the newest, never lost.
        return ordered + sorted(present - set(ordered))

    def _document(self, pick: str, name: str) -> dict | None:
        check_form("pick", pick)
        return _ok(core.parse_document(pick, name, self._show(core.pick_path(pick, name))))

    def item(self, pick: str) -> dict | None:
        return self._document(pick, core.ITEM_FILE)

    def outcome(self, pick: str) -> dict | None:
        return self._document(pick, core.OUTCOME_FILE)

    def outcome_text(self, pick: str) -> str | None:
        """The committed outcome file as text, for its hash."""
        check_form("pick", pick)
        return self._show(core.pick_path(pick, core.OUTCOME_FILE))

    def fix_item(self, pick: str) -> dict | None:
        return self._document(pick, core.FIX_ITEM_FILE)

    def fix_item_text(self, pick: str) -> str | None:
        """The committed fix item as text, for its hash."""
        check_form("pick", pick)
        return self._show(core.pick_path(pick, core.FIX_ITEM_FILE))

    def rulings(self, pick: str) -> list[dict]:
        check_form("pick", pick)
        numbers = core.ruling_numbers(self._names(core.pick_path(pick)))
        return [self._document(pick, core.ruling_name(n)) for n in numbers]

    def lines(self, pick: str) -> list[dict]:
        check_form("pick", pick)
        return _ok(core.parse_lines(pick, self._show(core.pick_path(pick, core.LINES_FILE))))

    def state(self, pick: str) -> dict | None:
        """The pick's current state: its last line, or None if it has none."""
        lines = self.lines(pick)
        return lines[-1] if lines else None

    def pick_for_commit(self, commit: str) -> str | None:
        """The pick that produced a commit: the one whose state lines list it under commits."""
        _ok(core.check_form("commit", commit))
        return _ok(core.commit_owner(commit, {pick: self.lines(pick) for pick in self.picks()}))

    # Writes: one commit each.

    @contextmanager
    def write(self, message: str) -> Iterator["Write"]:
        """Open one write. What is staged inside is committed together when the block ends.

        An error inside the block, or a failed commit, puts picks/ back to its
        last commit and raises.
        """
        _ok(core.check_message(message))
        with self._locked():
            try:
                self._restore()  # leftovers of a process that died mid-write
            except state_folder.StateFolderError as error:
                raise WriteFailed(core.failure_message(error).message) from error
            try:
                tx = Write(self)
                try:
                    yield tx
                finally:
                    tx._open = False
                if tx._broken:
                    raise WriteFailed(core.failure_message("a step of the write failed half-way").message)
                self._commit(message)
            except BaseException as error:
                try:
                    self._restore()
                except Exception as restore_error:
                    # Readers read the last commit, so the files left on disk are not
                    # current; the next write clears them.
                    raise WriteFailed(core.failure_message(error, restore_error).message) from error
                if isinstance(error, LedgerError) or not isinstance(error, Exception):
                    raise
                raise WriteFailed(core.failure_message(error).message) from error


class Write:
    """The changes of one write. Use only inside Ledger.write."""

    def __init__(self, ledger: Ledger):
        self._ledger = ledger
        self._open = True
        self._broken = False

    def _facts(self, pick: str) -> core.PickFacts:
        _ok(core.check_write_open(self._open))
        check_form("pick", pick)  # before the pick names a path
        folder = self._ledger.path / core.pick_path(pick)
        kind = state_folder.kind_of(folder)
        if kind != "folder":
            return core.PickFacts(kind, frozenset(), False, "")
        lines = folder / core.LINES_FILE
        is_link = lines.is_symlink()
        text = lines.read_text(encoding="utf-8") if not is_link and lines.is_file() else ""
        return core.PickFacts("folder", frozenset(os.listdir(folder)), is_link, text)

    def _carry_out(self, steps: Iterable[core.Step]) -> None:
        try:
            self._do(steps)
        except BaseException:
            self._broken = True  # a step failed half-way: the write may not be committed
            raise

    def _do(self, steps: Iterable[core.Step]) -> None:
        for step in steps:
            target = self._ledger.path / step.path
            if isinstance(step, core.MakeFolder):
                target.mkdir(parents=True, exist_ok=True)
            elif isinstance(step, core.CreateFile):
                with open(target, "x", encoding="utf-8") as handle:
                    handle.write(step.text)
            else:
                with open(target, "a", encoding="utf-8") as handle:
                    handle.write(step.text)

    def start_pick(
        self,
        pick: str,
        *,
        item_id: str,
        repository: str,
        ticket: str,
        line: str,
        item: dict,
        state: dict,
    ) -> None:
        """Make a pick's folder with its item and its first state line (see core.plan_start_pick)."""
        self._carry_out(
            _ok(core.plan_start_pick(pick, item_id, repository, ticket, line, item, state, self._facts(pick)))
        )

    def append_state(self, pick: str, state: dict) -> None:
        """Append one line to the pick's state lines. The last line is the current state."""
        self._carry_out(_ok(core.plan_append_state(pick, state, self._facts(pick))))

    def write_outcome(self, pick: str, outcome: dict) -> None:
        """Write the pick's outcome. It can be written once."""
        self._carry_out(_ok(core.plan_outcome(pick, outcome, self._facts(pick))))

    def write_fix_item(self, pick: str, item: dict) -> None:
        """Write the fix item the pick's `fix` ending names. It can be written once."""
        self._carry_out(_ok(core.plan_fix_item(pick, item, self._facts(pick))))

    def write_ruling(self, pick: str, ruling: dict) -> int:
        """Write the pick's next ruling file and return its number."""
        steps, number = _ok(core.plan_ruling(pick, ruling, self._facts(pick)))
        self._carry_out(steps)
        return number
