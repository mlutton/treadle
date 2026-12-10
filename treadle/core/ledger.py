"""The ledger's decisions, as plain functions on values.

Nothing here touches the disk, git, a lock, the environment or the clock. A
function is given values (settings, the paths already resolved, what the shell
saw on disk, what is asked) and returns either a Refusal, which names what was
refused, or a result: a plan of steps for the shell to carry out, a text to
write, or a parsed value. The shell (shell.py) gathers the facts, carries out
the plan, commits, and turns a Refusal or a failure into the loud error. It
decides nothing that is decided here.

What lives here: the fixed forms, the size caps, the refused locations, what a
write may contain, the text of every document and state line, whether a first
open may adopt a folder, what a restore may touch, and what a failed write says.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

LEDGER_SETTING = "TREADLE_LEDGER"
STATE_SETTING = "TREADLE_STATE"

MAX_DOCUMENT_BYTES = 512 * 1024
MAX_LINE_BYTES = 16 * 1024
MAX_TEXT_CHARS = 16 * 1024
MAX_MESSAGE_CHARS = 200

MARKER_FILE = "LEDGER"
MARKER_TEXT = "treadle-ledger/1\n"
FIRST_COMMIT_MESSAGE = "ledger"
PICKS = "picks"

# The fixed forms. Each is matched against the whole text.
_NAME = r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}"
_SEGMENT = r"(?!\.\.?(?:/|$))[A-Za-z0-9._-]{1,100}"
ITEM_ID = re.compile(r"[a-z0-9-]{1,40}")
PICK_ID = re.compile(r"[a-z0-9-]{1,80}")
REPOSITORY = re.compile(rf"repo:{_NAME}/{_NAME}|fixture:{_SEGMENT}(?:/{_SEGMENT}){{0,9}}")
TICKET = re.compile(rf"repo:{_NAME}/{_NAME}#[1-9][0-9]{{0,9}}")
COMMIT = re.compile(r"[0-9a-f]{40}")

FORMS = {
    "item": (ITEM_ID, "1 to 40 characters of a-z, 0-9 and -"),
    "pick": (PICK_ID, "1 to 80 characters of a-z, 0-9 and -"),
    "repository": (
        REPOSITORY,
        "repo:<owner>/<name>, or fixture:<path relative to the items>",
    ),
    "ticket": (TICKET, "repo:<owner>/<name>#<number>"),
    "line": (TICKET, "the ticket in its form: repo:<owner>/<name>#<number>"),
    "commit": (COMMIT, "40 lower-case hex characters"),
}

_RULING = re.compile(r"ruling-([1-9][0-9]{0,5})\.json")

# What a refusal's kind says. The shell has one error class for each.
SETTINGS, FORM, WRITE, DAMAGED, FAILED = "settings", "form", "write", "damaged", "failed"


@dataclass(frozen=True)
class Refusal:
    kind: str
    code: str
    message: str


def one_line(text: str) -> str:
    """Text shown safely: a newline, a control character or a line separator is written out as an escape."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in text)


def _refuse(kind: str, code: str, message: str) -> Refusal:
    """A refusal. Its message is one line whatever a path, a name or git's own text holds."""
    return Refusal(kind, code, one_line(message))


# Forms


def check_form(kind: str, value: object) -> Refusal | None:
    pattern, expects = FORMS[kind]
    if not isinstance(value, str) or not pattern.fullmatch(value):
        return _refuse(FORM, f"bad_{kind}", f"{kind} must be {expects}: {value!r}")
    return None


def check_line_of_work(ticket: object, line: object) -> Refusal | None:
    """A line of work is its item's ticket; a pair that differs is refused."""
    refusal = check_form("ticket", ticket) or check_form("line", line)
    if refusal:
        return refusal
    if ticket != line:
        return _refuse(FORM, "line_not_ticket", f"the line of work is the ticket: {line!r} is not {ticket!r}")
    return None


def check_message(message: object) -> Refusal | None:
    if not isinstance(message, str) or not message or "\n" in message or len(message) > MAX_MESSAGE_CHARS:
        return _refuse(FORM, "bad_message", f"a commit message is one line of 1 to {MAX_MESSAGE_CHARS} characters")
    return None


# Settings and locations


@dataclass(frozen=True)
class Settings:
    ledger: str
    state: str


def read_settings(environ: Mapping[str, str]) -> Settings | Refusal:
    paths = []
    for name in (LEDGER_SETTING, STATE_SETTING):
        value = environ.get(name, "")
        if not value.strip():
            return _refuse(SETTINGS, "setting_missing", f"setting {name} is not set; Treadle will not go on without it")
        paths.append(value)
    return Settings(ledger=paths[0], state=paths[1])


@dataclass(frozen=True)
class LocationFacts:
    """What the shell found out about the two places. Paths marked real are already resolved."""

    ledger: str
    state: str
    ledger_real: str
    state_real: str
    state_is_folder: bool
    ledger_parent_is_folder: bool
    forbidden: tuple[tuple[str, str], ...]  # (what it is, its real path)
    git_holders: frozenset[str]  # of git_candidates(...), those that hold a working folder git recognises


def parents(path: str) -> list[str]:
    """The folders above a path, nearest first: /a/b/c gives /a/b, /a, /. A relative path stops at its first part."""
    path = path.rstrip("/") or "/"
    result = []
    while "/" in path and path != "/":
        path = path.rsplit("/", 1)[0] or "/"
        result.append(path)
    return result


def git_candidates(ledger_real: str, state_real: str) -> frozenset[str]:
    """The folders whose .git the shell must look for."""
    return frozenset([*parents(ledger_real), *parents(state_real), state_real])


def is_inside(path: str, folder: str) -> bool:
    path, folder = path.rstrip("/") or "/", folder.rstrip("/") or "/"
    return path == folder or folder in parents(path)


def check_locations(facts: LocationFacts) -> Refusal | None:
    """Each place is refused inside a forbidden folder, inside a git working folder, or inside the other."""
    named = {"ledger": facts.ledger, "state folder": facts.state}
    real = {"ledger": facts.ledger_real, "state folder": facts.state_real}
    for what, path in named.items():
        if not path.startswith("/"):
            return _refuse(SETTINGS, "not_absolute", f"the {what} must be an absolute path: {path}")
    if not facts.state_is_folder:
        return _refuse(SETTINGS, "state_missing", f"the state folder is not a folder: {facts.state}")
    if not facts.ledger_parent_is_folder:
        return _refuse(SETTINGS, "ledger_parent_missing", f"the ledger's parent is not a folder: {facts.ledger}")
    for what, path in real.items():
        for owner, folder in facts.forbidden:
            if is_inside(path, folder):
                return _refuse(SETTINGS, "inside_forbidden", f"the {what} is inside {owner}: {named[what]}")
        # A ledger may be a git working folder of its own; the state folder may not, nor may what holds either.
        holders = set(parents(path)) | ({path} if what == "state folder" else set())
        if holders & facts.git_holders:
            return _refuse(SETTINGS, "inside_git_folder", f"the {what} is inside a git working folder: {named[what]}")
    if is_inside(real["ledger"], real["state folder"]):
        return _refuse(SETTINGS, "ledger_in_state", "the ledger is inside the state folder")
    if is_inside(real["state folder"], real["ledger"]):
        return _refuse(SETTINGS, "state_in_ledger", "the state folder is inside the ledger")
    return None


# Opening


@dataclass(frozen=True)
class OpenPlan:
    write_marker: bool  # put the marker file in the folder (before git init, so only we leave the sign)
    init: bool  # run git init
    commit: bool  # add the marker and make the first commit


def plan_open(
    git_kind: str, entries: Iterable[str], marker_on_disk: str | None, has_head: bool, named: object
) -> OpenPlan | Refusal:
    """May this folder be the ledger, and what must be done to make it one.

    git_kind is "missing", "folder", "link" or "other" for the folder's .git; entries are the names in the
    folder; marker_on_disk is the text of the marker file there, if any. A repository with no commit is
    adopted only if the marker file is there, because only this module writes it before git init: a
    repository somebody else made and has not committed to is refused.
    """
    names = set(entries)
    if git_kind not in ("missing", "folder"):
        return _refuse(SETTINGS, "git_not_folder", f"the ledger's .git is not a folder: {named}")
    ours = marker_on_disk == MARKER_TEXT
    if git_kind == "missing":
        if names - {MARKER_FILE} or (MARKER_FILE in names and not ours):
            return _refuse(SETTINGS, "not_empty", f"the ledger folder is not empty and is not a ledger: {named}")
        return OpenPlan(write_marker=not ours, init=True, commit=True)
    if has_head:
        return OpenPlan(write_marker=False, init=False, commit=False)
    # No commit yet: only a first open of this module that died may be finished.
    if names - {".git", MARKER_FILE}:
        return _refuse(
            SETTINGS,
            "unborn_with_files",
            f"the ledger folder holds a repository with no commit and other files: {named}",
        )
    if not ours:
        return _refuse(
            SETTINGS,
            "unborn_foreign",
            f"the folder is a git repository with no commit that this module did not begin: {named}",
        )
    return OpenPlan(write_marker=False, init=False, commit=True)


def check_marker(text: str | None, named: object) -> Refusal | None:
    """Only a folder this module made is a ledger: its last commit holds the marker file."""
    if text != MARKER_TEXT:
        return _refuse(SETTINGS, "foreign_repository", f"the folder is a git repository that this module did not make: {named}")
    return None


def check_existing(text: str | None, named: object) -> Refusal | None:
    """A ledger that must be there already: `text` is the marker at its last commit, None when there is no commit,
    no repository or no folder. Nothing is made."""
    if text != MARKER_TEXT:
        return _refuse(SETTINGS, "no_ledger", f"there is no ledger to read an earlier pick from: {named}; set {LEDGER_SETTING} to the ledger that holds the parent pick")
    return None


# Texts


def split_lines(text: str) -> list[str]:
    """The lines of a lines file. Only a newline ends one; str.splitlines also splits on U+2028 and others."""
    if not text:
        return []
    parts = text.split("\n")
    return parts[:-1] if text.endswith("\n") else parts


def _dump(value: object, *, indent: int | None) -> str | Refusal:
    try:
        return json.dumps(value, sort_keys=True, indent=indent, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as error:
        return _refuse(FORM, "not_json", f"not JSON: {error}")


def _check_texts(value: object) -> Refusal | None:
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if len(item) > MAX_TEXT_CHARS:
                return _refuse(
                    FORM, "text_too_long", f"a text of {len(item)} characters is over the limit of {MAX_TEXT_CHARS}"
                )
        elif isinstance(item, dict):
            for key, child in item.items():
                stack.append(key)
                stack.append(child)
        elif isinstance(item, list):
            stack.extend(item)
    return None


def document_text(document: object) -> str | Refusal:
    if not isinstance(document, dict):
        return _refuse(FORM, "not_object", "a document must be a JSON object")
    if (refusal := _check_texts(document)) is not None:
        return refusal
    text = _dump(document, indent=2)
    if isinstance(text, Refusal):
        return text
    text += "\n"
    if len(text.encode()) > MAX_DOCUMENT_BYTES:
        return _refuse(FORM, "document_too_big", f"a document is over {MAX_DOCUMENT_BYTES} bytes")
    return text


def check_state(state: object) -> Refusal | None:
    """What a state line may hold: an object, with no seq of its own and only well-formed commit ids."""
    if not isinstance(state, dict):
        return _refuse(FORM, "line_not_object", "a state line must be a JSON object")
    if "seq" in state:
        return _refuse(FORM, "seq_given", "a state line may not carry seq; the ledger numbers lines")
    commits = state.get("commits", [])
    if not isinstance(commits, list):
        return _refuse(FORM, "commits_not_list", "commits must be a list of commit ids")
    for commit in commits:
        if (refusal := check_form("commit", commit)) is not None:
            return refusal
    return _check_texts(state)


def line_text(state: object, existing_lines: int) -> str | Refusal:
    """The text of one new state line, newline included, numbered after the existing lines."""
    if (refusal := check_state(state)) is not None:
        return refusal
    assert isinstance(state, dict)
    line = _dump({**state, "seq": existing_lines + 1}, indent=None)
    if isinstance(line, Refusal):
        return line
    if "\n" in line:
        return _refuse(FORM, "line_has_newline", "a state line may not hold a raw newline")
    if len(line.encode()) > MAX_LINE_BYTES:
        return _refuse(FORM, "line_too_big", f"a state line is over {MAX_LINE_BYTES} bytes")
    return line + "\n"


# Reading what was committed


def parse_document(pick: str, name: str, text: str | None) -> dict | Refusal | None:
    if text is None:
        return None
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        return _refuse(DAMAGED, "not_json", f"picks/{pick}/{name} is not JSON")
    if not isinstance(document, dict):
        return _refuse(DAMAGED, "not_object", f"picks/{pick}/{name} is not a JSON object")
    return document


def parse_lines(pick: str, text: str | None) -> list[dict] | Refusal:
    try:
        lines = [json.loads(line) for line in split_lines(text or "")]
    except json.JSONDecodeError:
        return _refuse(DAMAGED, "line_not_json", f"picks/{pick}/lines.jsonl holds a line that is not JSON")
    if not all(isinstance(line, dict) for line in lines):
        return _refuse(DAMAGED, "line_not_object", f"picks/{pick}/lines.jsonl holds a line that is not an object")
    return lines


def names_in_listing(listing: str) -> list[str]:
    """The last path part of each name in a NUL-separated listing."""
    return [name.rsplit("/", 1)[-1] for name in listing.split("\0") if name]


def started_order(listing: str) -> list[str]:
    """The pick ids in a NUL-separated listing of picks/<id>/item.json paths, first seen first, each once."""
    seen: dict[str, None] = {}
    for path in listing.split("\0"):
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == PICKS and parts[2] == ITEM_FILE:
            seen.setdefault(parts[1], None)
    return list(seen)


def ruling_numbers(names: Iterable[str]) -> list[int]:
    return sorted(int(m.group(1)) for n in names if (m := _RULING.fullmatch(n)))


def commit_owner(commit: str, lines_by_pick: Mapping[str, Sequence[Mapping]]) -> str | None | Refusal:
    """The pick whose state lines list the commit under commits; None if none does."""
    if (refusal := check_form("commit", commit)) is not None:
        return refusal
    found = [
        pick for pick, lines in sorted(lines_by_pick.items()) if any(commit in line.get("commits", []) for line in lines)
    ]
    if len(found) > 1:
        return _refuse(DAMAGED, "commit_claimed_twice", f"commit {commit} is claimed by more than one pick: {found}")
    return found[0] if found else None


# Writes: facts, steps and plans


@dataclass(frozen=True)
class PickFacts:
    """What the shell saw of one pick's folder."""

    folder: str  # "missing", "folder", "link" or "other"
    entries: frozenset[str]  # names in the folder
    lines_is_link: bool
    lines_text: str


@dataclass(frozen=True)
class MakeFolder:
    path: str


@dataclass(frozen=True)
class CreateFile:
    """Create a file that must not exist."""

    path: str
    text: str


@dataclass(frozen=True)
class AppendLine:
    path: str
    text: str


Step = MakeFolder | CreateFile | AppendLine

ITEM_FILE = "item.json"
LINES_FILE = "lines.jsonl"
OUTCOME_FILE = "outcome.json"
FIX_ITEM_FILE = "fix-item.json"


def pick_path(pick: str, name: str | None = None) -> str:
    return f"{PICKS}/{pick}" if name is None else f"{PICKS}/{pick}/{name}"


def _existing_pick(pick: str, facts: PickFacts) -> Refusal | None:
    if facts.folder not in ("missing", "folder"):
        return _refuse(DAMAGED, "pick_not_folder", f"picks/{pick} is not a folder")
    if facts.folder == "missing":
        return _refuse(WRITE, "no_such_pick", f"no such pick: {pick}")
    return None


def _once(pick: str, name: str, document: object, facts: PickFacts) -> tuple[Step, ...] | Refusal:
    text = document_text(document)
    if isinstance(text, Refusal):
        return text
    if (refusal := _existing_pick(pick, facts)) is not None:
        return refusal
    if name in facts.entries:
        return _refuse(WRITE, "written_once", f"picks/{pick}/{name} is written once and already exists")
    return (CreateFile(pick_path(pick, name), text),)


def plan_start_pick(
    pick: object,
    item_id: object,
    repository: object,
    ticket: object,
    line: object,
    item: object,
    state: object,
    facts: PickFacts,
) -> tuple[Step, ...] | Refusal:
    """A new pick's folder, its item and its first state line, stamped with the four identifiers."""
    for kind, value in (("pick", pick), ("item", item_id), ("repository", repository)):
        if (refusal := check_form(kind, value)) is not None:
            return refusal
    if (refusal := check_line_of_work(ticket, line)) is not None:
        return refusal
    if not isinstance(state, dict):
        return _refuse(FORM, "line_not_object", "a state line must be a JSON object")
    assert isinstance(pick, str)
    stamped = {**state, "item": item_id, "repository": repository, "ticket": ticket, "line": line}
    if facts.folder != "missing":
        return _refuse(WRITE, "pick_exists", f"pick already exists: {pick}")
    item_text = document_text(item)
    if isinstance(item_text, Refusal):
        return item_text
    first = line_text(stamped, 0)
    if isinstance(first, Refusal):
        return first
    return (
        MakeFolder(pick_path(pick)),
        CreateFile(pick_path(pick, ITEM_FILE), item_text),
        AppendLine(pick_path(pick, LINES_FILE), first),
    )


def plan_append_state(pick: str, state: object, facts: PickFacts) -> tuple[Step, ...] | Refusal:
    if (refusal := check_state(state)) is not None:
        return refusal
    if (refusal := _existing_pick(pick, facts)) is not None:
        return refusal
    if facts.lines_is_link:
        return _refuse(DAMAGED, "lines_is_link", f"picks/{pick}/lines.jsonl is a link")
    text = line_text(state, len(split_lines(facts.lines_text)))
    if isinstance(text, Refusal):
        return text
    return (AppendLine(pick_path(pick, LINES_FILE), text),)


def plan_outcome(pick: str, outcome: object, facts: PickFacts) -> tuple[Step, ...] | Refusal:
    return _once(pick, OUTCOME_FILE, outcome, facts)


def plan_fix_item(pick: str, item: object, facts: PickFacts) -> tuple[Step, ...] | Refusal:
    """The fix item a pick's `fix` ending writes beside its outcome, written once."""
    return _once(pick, FIX_ITEM_FILE, item, facts)


def ruling_name(number: int) -> str:
    return f"ruling-{number}.json"


def check_write_open(is_open: bool) -> Refusal | None:
    if not is_open:
        return _refuse(WRITE, "write_over", "this write is over")
    return None


def plan_ruling(pick: str, ruling: object, facts: PickFacts) -> tuple[tuple[Step, ...], int] | Refusal:
    """The next ruling file and its number."""
    if (refusal := _existing_pick(pick, facts)) is not None:
        return refusal
    number = max(ruling_numbers(facts.entries), default=0) + 1
    steps = _once(pick, ruling_name(number), ruling, facts)
    if isinstance(steps, Refusal):
        return steps
    return steps, number


# Putting picks/ back after a failed or interrupted write


def check_picks(on_disk: str, committed: str) -> bool | Refusal:
    """Whether picks/ may be restored, and if so whether the last commit holds it.

    on_disk is "missing", "folder", "link" or "other"; committed is git's ls-tree line for picks, or "".
    A link, on disk or in the last commit, is refused before anything is removed.
    """
    if on_disk == "link":
        return _refuse(DAMAGED, "picks_is_link", "picks is a link")
    if committed and not committed.startswith("040000 tree"):
        return _refuse(DAMAGED, "picks_not_folder_committed", "picks is not a folder in the last commit")
    if on_disk == "other":
        return _refuse(DAMAGED, "picks_not_folder", "picks is not a folder")
    return bool(committed)


def plan_removals(real_picks: str, untracked: Iterable[tuple[str, str]]) -> tuple[str, ...] | Refusal:
    """The untracked files to remove: each name with the real path of its folder.

    A file reached through a link out of picks/ is refused, and nothing is removed.
    """
    names = []
    for name, parent_real in untracked:
        if not is_inside(parent_real, real_picks):
            return _refuse(DAMAGED, "reached_through_link", f"{name} is reached through a link")
        names.append(name)
    return tuple(names)


def git_failure(command: str, stderr: str) -> Refusal:
    """What a git command that failed says; git's own text is shown on one line."""
    return _refuse(FAILED, "git_failed", f"git {command} failed: {stderr.strip()}")


def failure_message(cause: object, restore_cause: object | None = None) -> Refusal:
    """What a write that could not be committed says. A restore that also failed is named."""
    if restore_cause is not None:
        return _refuse(
            FAILED,
            "write_failed_and_not_cleared",
            f"write failed ({cause}) and the folder could not be cleared: {restore_cause}",
        )
    return _refuse(FAILED, "write_failed", f"write failed: {cause}")


# What git is run with


GIT_FIXED = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_ATTR_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "treadle",
    "GIT_AUTHOR_EMAIL": "treadle@invalid",
    "GIT_COMMITTER_NAME": "treadle",
    "GIT_COMMITTER_EMAIL": "treadle@invalid",
}
GIT_OPTIONS = (
    "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c", "core.fsmonitor=false",
)


def git_environment(environ: Mapping[str, str], null_device: str) -> dict[str, str]:
    """The caller's environment with every GIT_ variable dropped and git's own config switched off."""
    env = {k: v for k, v in environ.items() if not k.startswith("GIT_")}
    env.update(GIT_FIXED)
    env["GIT_CONFIG_GLOBAL"] = null_device
    return env
