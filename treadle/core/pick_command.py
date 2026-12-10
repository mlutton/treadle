"""What Treadle decides when it admits a pick, as plain functions on values.

Nothing here touches the disk, git, a lock, the clock, the environment or a process. The shell
(`treadle.shell.pick_admission`) reads the item file, the settings, the two source checkouts, the cabinet and
the optional repository mapping, and hands this module what it saw. This module says whether the pick is
admitted and, if it is, what the admission holds.

`python3 -m treadle pick <item file>`. The argument list given to `check_argv` and `check_admission` is the
whole list, command word first: `["pick", "<item file>"]`.

A refusal at admission is a `Refusal`: a fixed `code`, a one-line message and an exit code. Nothing has been
written to the ledger when one comes back: exit 3 for a refused input, exit 2 for wrong arguments. Exit 4,
for an unexpected error or a stop signal, is not decided here: the shell lets such an error through to the
command's boundary, which reports it (`LOCAL_EXIT`).

Where two rows could both apply, the first of this order wins, which is the order of `check_admission`:

1. wrong argument list (exit 2)
2. the item: unreadable, a version that is not the latest, or refused by `pick_ids.check_item`. A fix item is then
   held to the ledger before the rows below: the two settings and their location, a ledger that is there already,
   and `pick_fix`'s rules (`pick_admission._from_parent`)
3. a ledger or state setting that is missing
4. a ledger or state folder that is in a refused place, then a fix limit setting in a bad form
5. the cabinet
6. the reach plan
7. the Shuttle path: not set, not absolute, not there, not the root of a Shuttle checkout
8. the Treadle checkout that cannot be established
9. a source checkout whose HEAD cannot be read
10. a source checkout that is not clean
11. the optional repository mapping

A fact the shell could not look at because an earlier one refused is passed as None. `check_admission`
reaches it only when nothing before it refused, which would be a mistake in the shell, and raises
ValueError.

`recheck_shuttle` asks the Shuttle rows again during a pick, before each call: every call starts Shuttle afresh from
that checkout, and the outcome names one commit for it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from treadle.core import inflight, ledger, pick_ids, pick_reach, pick_routing, place, schema, shapes
from treadle.core.state_folder import FOLDER, MISSING

USAGE_EXIT = 2  # wrong arguments
ADMISSION_EXIT = 3  # an input refused before the pick starts
LOCAL_EXIT = 4  # an unexpected error or a stop signal: reported by the command's boundary, never decided here

COMMAND = "pick"
USAGE = "usage: python3 -m treadle pick <item file>"
SHUTTLE_SETTING = "TREADLE_SHUTTLE"
SHUTTLE_FOLDER, SHUTTLE_MAIN = "shuttle", "__main__.py"  # what makes a folder a Shuttle checkout: shuttle/__main__.py
MAPPING_FILE = "repositories.json"  # optional, in the cabinet
ITEM_CAP = ledger.MAX_DOCUMENT_BYTES  # the most of an item file that is read
MAPPING_CAP = 1_000_000
PACKAGE_CAP = 4_000_000  # the most of shuttle/__main__.py that is read to know it is a file
IMPORT_SUFFIXES = (".py", ".pyc", ".so", ".pyd", ".pth", ".zip", ".egg", ".whl", ".pyz")
TREADLE_NAME, SHUTTLE_NAME = "Treadle's checkout", "Shuttle's checkout"
ITEM_VERSION = f"item/{shapes.LATEST['item']}"  # the one version a pick starts from

UNREADABLE = "unreadable"  # a kind: the shell could not look
ABSENT, PRESENT, UNUSABLE = "absent", "present", "unusable"  # the mapping file


@dataclass(frozen=True)
class Refusal:
    code: str
    message: str  # one line
    exit_code: int = ADMISSION_EXIT


def refuse(code: str, message: str, exit_code: int = ADMISSION_EXIT) -> Refusal:
    return Refusal(code, ledger.one_line(message), exit_code)


def as_refusal(found: Any) -> Refusal:
    """A refusal of one of the modules admission composes, as this module's, always exit 3."""
    return refuse(found.code, found.message)


# The argument list


def check_argv(argv: object) -> str | Refusal:
    """The item file's path, or the usage refusal (exit 2): exactly `pick` and one path that is not an option."""
    if (
        not isinstance(argv, (list, tuple))
        or len(argv) != 2
        or argv[0] != COMMAND
        or not isinstance(argv[1], str)
        or argv[1] == ""
        or argv[1].startswith("-")
        or "\x00" in argv[1]
    ):
        return refuse("usage", USAGE, USAGE_EXIT)
    return argv[1]


# The item


@dataclass(frozen=True)
class ItemRead:
    """What the shell read: the item file's bytes and the item/1 shape."""

    data: bytes
    shape: Mapping[str, Any]


@dataclass(frozen=True)
class Judged:
    """An item that may start a pick: the document as read, 06a's admission and the roles its steps name."""

    document: Mapping[str, Any]
    admitted: pick_ids.Admitted
    roles: tuple[str, ...]
    sha256: str  # of the item file's exact bytes
    run_document: Mapping[str, Any] | None = None  # a fix item with its inherited checks; None: the document as read
    check_origins: tuple[tuple[str, str], ...] = ()  # (item id, item sha256) per check of `run_document`


def judge_item(read: ItemRead | Refusal) -> Judged | Refusal:
    """Read the item's bytes and judge it, first failing row wins: not JSON, not the latest version, then 06a's rows."""
    if isinstance(read, Refusal):
        return read
    document, problem = schema.load_document(read.data)
    if problem is not None:
        return refuse("item_unreadable", f"the item cannot be read as JSON: {problem}")
    if isinstance(document, dict) and document.get("schema") != ITEM_VERSION:
        return refuse("item_version_unsupported", f"a pick starts from {ITEM_VERSION} only; the item says {document.get('schema')!r}")
    admitted = pick_ids.check_item(document, read.shape)
    if isinstance(admitted, pick_ids.Refusal):
        return as_refusal(admitted)
    roles = tuple(sorted({step["role"] for step in document["steps"] if step.get("role") is not None}))
    return Judged(document, admitted, roles, sha256(read.data).hexdigest())


def on_chain(judged: Judged, repository: str, run_document: Mapping[str, Any], origins: tuple[tuple[str, str], ...]) -> Judged | Refusal:
    """A fix item with what the ledger gave it: its repository, so its source, and the checks it runs."""
    source = place.source_of(judged.document["place"], repository)
    if not isinstance(source, place.Source):
        return as_refusal(source)
    admitted = pick_ids.Admitted(judged.admitted.item_id, judged.admitted.line_of_work, judged.admitted.thread, judged.admitted.round, source)
    return Judged(judged.document, admitted, judged.roles, judged.sha256, run_document, origins)


# What the shell found at a checkout


@dataclass(frozen=True)
class GitFacts:
    """What git said at a folder: its top folder, the commit at HEAD and whether the tree is clean.

    Each is None when git could not say. `clean` is whether the tree has no change and no untracked file, ignored
    files apart; `ignored` the files git ignores there (None when it could not say), `not_files` those of them at the top of the
    checkout that are not plain files (a link or a folder, which a bare name does not show). A tree is accepted only
    when `clean` is True and no ignored file could be loaded as code (`ignored_code`, `_dirty_refusal`)."""

    root: str | None
    head: str | None
    clean: bool | None
    ignored: tuple[str, ...] | None = None
    not_files: tuple[str, ...] = ()


def ignored_code(git: GitFacts) -> bool | None:
    """Whether an ignored file could be loaded as code from this checkout, None when git could not say.

    An ignore rule must not hide code, and Python is started with the checkout's top folder first on its path
    (`python3 -m <name>`), so this refuses unless a file is known to be harmless. A file is harmless when it is:

    - an interpreter cache: a `.pyc` file directly in a `__pycache__` folder;
    - anything below a top folder whose name starts with a dot (`.venv`, `.idea`): such a name cannot be imported;
    - a plain file at the top (not a link, not a folder) whose name has no import suffix (`.py`, `.pyc`, `.so`, `.pyd`, `.pth`, `.zip`, `.egg`,
      `.whl`, `.pyz`).

    Interpreter caches are accepted by this rule although a forged one could replace source: Treadle's own
    launch of Python is to switch caches off or check them (a later ticket's step). Every other ignored path counts, a folder below the top included: it could be a package or a namespace one."""
    if git.ignored is None:
        return None
    for path in git.ignored:
        parts = path.split("/")
        if len(parts) >= 2 and parts[-2] == "__pycache__" and parts[-1].endswith(".pyc"):
            continue
        if len(parts) >= 2 and parts[0].startswith("."):
            continue
        if len(parts) == 1 and not parts[0].endswith(IMPORT_SUFFIXES) and path not in git.not_files:
            continue
        return True
    return False


@dataclass(frozen=True)
class Checkout:
    """What the shell found at a path that is meant to be a checkout root.

    `real` is the path with every link resolved, `kind` what is at the path itself (a state-folder kind, or
    UNREADABLE), `git` what git said there (a Refusal when git could not be run, None when the path was not a
    folder to ask in) and `package` whether it holds `shuttle/__main__.py` as a regular file."""

    path: str | None
    real: str | None
    kind: str | None
    git: GitFacts | Refusal | None
    package: bool


def is_not_established(checkout: Checkout, want_package: bool) -> str | None:
    """Why a path is not the root of a git checkout with no link in its path, or None when it is."""
    if checkout.path is None or checkout.real is None or checkout.kind != FOLDER:
        return "it is not a folder"
    if checkout.real != (checkout.path.rstrip("/") or "/"):
        return "its path has a link, a . or a .. in it"
    if not isinstance(checkout.git, GitFacts) or checkout.git.root is None:
        return "git does not find a checkout there"
    if checkout.git.root != checkout.real:
        return f"it is inside the checkout at {checkout.git.root}, not its root"
    if want_package and not checkout.package:
        return f"it holds no {SHUTTLE_FOLDER}/{SHUTTLE_MAIN}"
    return None


def _shuttle_refusal(setting: str | None, shuttle: Checkout) -> Refusal | None:
    if setting is None or setting.strip() == "":
        return refuse("shuttle_path_missing", f"the setting {SHUTTLE_SETTING} is not set; it names the Shuttle checkout's root")
    if not setting.startswith("/"):
        return refuse("shuttle_path_relative", f"{SHUTTLE_SETTING} must be an absolute path: {setting}")
    if shuttle.kind == MISSING:
        return refuse("shuttle_path_absent", f"{SHUTTLE_SETTING} names a path that does not exist: {setting}")
    problem = is_not_established(shuttle, True)
    if problem is not None:
        return refuse("shuttle_path_not_checkout", f"{SHUTTLE_SETTING} does not name the root of a Shuttle checkout ({problem}): {setting}")
    return None


def _head_refusal(label: str, checkout: Checkout) -> Refusal | None:
    git = checkout.git
    if not isinstance(git, GitFacts) or git.head is None or not ledger.COMMIT.fullmatch(git.head):
        return refuse("source_head_unreadable", f"the commit at HEAD of {label} cannot be read: {checkout.path}")
    return None


def _dirty_refusal(label: str, checkout: Checkout) -> Refusal | None:
    git = checkout.git
    if not isinstance(git, GitFacts) or git.clean is not True or ignored_code(git) is not False:
        return refuse("source_checkout_dirty", f"{label} is not clean, or could not be checked (code is read from a clean checkout only): {checkout.path}")
    return None


def recheck_shuttle(shuttle: Checkout, admitted_commit: str) -> Refusal | None:
    """None when Shuttle's checkout is still what admission took: its root, clean by admission's rules and at
    `admitted_commit`. Else the refusal, exit 4: the run is not started."""
    refusal = (
        _shuttle_refusal(shuttle.path, shuttle)
        or _head_refusal(SHUTTLE_NAME, shuttle)
        or _dirty_refusal(SHUTTLE_NAME, shuttle)
    )
    if refusal is not None:
        return refuse(refusal.code, refusal.message, LOCAL_EXIT)
    if shuttle.git.head != admitted_commit:
        message = f"{SHUTTLE_NAME} is no longer at the commit the pick was admitted with ({admitted_commit}): {shuttle.path}"
        return refuse("shuttle_moved", message, LOCAL_EXIT)
    return None


# The optional repository mapping


@dataclass(frozen=True)
class RepositoriesFile:
    """What the shell found at `repositories.json` in the cabinet: absent, present (with its bytes) or unusable."""

    state: str
    data: bytes | None


@dataclass(frozen=True)
class Repositories:
    """The mapping as read: (repository, absolute path of its local checkout), sorted by repository."""

    entries: tuple[tuple[str, str], ...]


def parse_repositories(found: RepositoriesFile) -> Repositories | Refusal:
    """The mapping's entries, or the refusal. An absent file is an empty mapping: the built-in URL is used."""
    if found.state == ABSENT:
        return Repositories(())
    if found.state != PRESENT or found.data is None:
        return refuse("repositories_unusable", f"{MAPPING_FILE} in the cabinet is a link, not a plain file, over its size cap or unreadable")
    document, problem = schema.load_document(found.data)
    if problem is not None:
        return refuse("repositories_invalid", f"{MAPPING_FILE} cannot be read as JSON: {problem}")
    if not isinstance(document, dict):
        return refuse("repositories_invalid", f"{MAPPING_FILE} must be one JSON object")
    for key, value in document.items():
        if not key.startswith("repo:") or ledger.check_form("repository", key) is not None:
            return refuse("repositories_invalid", f"{MAPPING_FILE} has a key that is not repo:<owner>/<name>: {key!r}")
        if not isinstance(value, str) or not value.startswith("/") or "\x00" in value:
            return refuse("repositories_invalid", f"{MAPPING_FILE}: the path for {key} must be an absolute path as text")
    return Repositories(tuple(sorted((key, value) for key, value in document.items())))


def check_repositories(repositories: Repositories, found: Mapping[str, Checkout]) -> Repositories | Refusal:
    """Each entry must be the root of an existing git checkout with no link in its path. A working tree with changes is fine."""
    for name, path in repositories.entries:
        problem = is_not_established(found[name], False) if name in found else "it was not looked at"
        if problem is not None:
            return refuse("repositories_invalid", f"{MAPPING_FILE}: the path for {name} is not a checkout root ({problem}): {path}")
    return repositories


def _join(root: str, relative: str) -> str:
    return f"{root.rstrip('/')}/{relative}"


FIXTURE_FORM = "fixture:"


def worked_on_candidates(source: place.Source, repositories: Repositories, item_root: str) -> tuple[str, ...]:
    """The local folder the pick works on, as text, for the shell to resolve: a fixture's folder below the
    item root (for a fix item too, whose repository names the fixture), or the mapping's checkout for the item's
    repository. Nothing for a repository fetched by URL."""
    if source.fixture is not None:
        return (_join(item_root, source.fixture),)
    if source.repository.startswith(FIXTURE_FORM):
        return (_join(item_root, source.repository[len(FIXTURE_FORM) :]),)
    return tuple(path for name, path in repositories.entries if name == source.repository)


def local_clone_source(source: place.Source, repositories: Repositories) -> str | None:
    """The local checkout place preparation is to fetch the start commit from, or None for the built-in URL."""
    if source.fixture is not None:
        return None
    for name, path in repositories.entries:
        if name == source.repository:
            return path
    return None


# Settings


@dataclass(frozen=True)
class Located:
    """The ledger and state folder as the location guard accepted them, as real paths."""

    ledger_path: str
    state_path: str


@dataclass(frozen=True)
class SettingsFacts:
    """The two settings as read, and where the location guard put them: None when it was not asked."""

    read: ledger.Settings | ledger.Refusal
    located: Located | Refusal | None
    max_fixes: int | ledger.Refusal = inflight.DEFAULT_MAX_FIXES  # as `inflight.read_max_fixes` read it


# Roots


def cabinet_forbidden(own: str | None, shuttle_setting: str | None, worked_on: Sequence[str]) -> tuple[tuple[str, str], ...]:
    """The roots the cabinet may not overlap, as (what it is, its path): each worked-on folder, Treadle's checkout, Shuttle's."""
    found = [("the worked-on repository", root) for root in worked_on]
    if own is not None:
        found.append((TREADLE_NAME, own))
    if isinstance(shuttle_setting, str) and shuttle_setting.startswith("/"):
        found.append((SHUTTLE_NAME, shuttle_setting))
    return tuple(found)


def protected_roots(located: Located, cabinet: str, own: str | None, shuttle: str | None) -> tuple[str, ...]:
    """The real paths a declared folder may not touch: the ledger, the state folder, the cabinet and the two checkouts."""
    roots = [located.ledger_path, located.state_path, cabinet]
    roots += [root for root in (own, shuttle) if root is not None]
    return tuple(roots)


def scripts_to_plan(routing: pick_routing.Routing, roles: Sequence[str]) -> tuple[str | None, ...]:
    """The script of each used role (the judge included), each once, in order: the reach plan checks each. A codex
    role has none, so None stands for it: its plan checks the declared folders and no script."""
    names = []
    for role in pick_routing.roles_to_resolve(roles):
        script = routing.entries[role].script
        if script not in names:
            names.append(script)
    return tuple(names)


def cabinet_apart(located: "Located", cabinet: str) -> Refusal | None:
    """The cabinet and the ledger and state folder may not hold or be inside one another (both ways).

    The state folder's files must never become references sent to a role, and the ledger must not be one."""
    for what, root in (("the ledger", located.ledger_path), ("the state folder", located.state_path)):
        if ledger.is_inside(root, cabinet) or ledger.is_inside(cabinet, root):
            return refuse("cabinet_overlap", f"the cabinet overlaps {what}: {cabinet}")
    return None


def reach_declarations(document: Mapping[str, Any]) -> tuple[str | None, tuple[str, ...]]:
    """The support folder and the `may_see` folders the item declares, relative to the item root."""
    return document["place"]["support"], tuple(document["may_see"])


# The admission


@dataclass(frozen=True)
class RootFacts:
    """The two source checkouts, the Shuttle setting as given, and the repository mapping as judged."""

    own: Checkout
    shuttle: Checkout
    shuttle_setting: str | None
    repositories: Repositories | Refusal | None


@dataclass(frozen=True)
class Admission:
    """An admitted pick, as values. Nothing has been written: the start transaction comes after."""

    item_path: str  # as given
    item_root: str  # the real folder that holds the item file
    document: Mapping[str, Any]
    item: pick_ids.Admitted
    roles: tuple[str, ...]
    item_sha256: str
    located: Located
    cabinet: pick_routing.Cabinet
    plans: tuple[pick_reach.Plan, ...]  # one for each entry of `scripts_to_plan`, in its order
    own_root: str
    own_commit: str
    shuttle_root: str
    shuttle_commit: str
    repositories: Repositories
    local_source: str | None
    worked_on: tuple[str, ...]  # real paths
    run_document: Mapping[str, Any]  # what the pick runs: `document`, with a fix item's inherited checks
    check_origins: tuple[tuple[str, str], ...]  # empty for a first item
    max_fixes: int  # the fix limit the pick starts under


def _reached(value: object, what: str) -> Any:
    if value is None:
        raise ValueError(f"{what} was not looked at, yet nothing before it refused")
    return value


def check_admission(
    argv: object,
    settings: SettingsFacts | None,
    item_result: Judged | Refusal | None,
    root_facts: RootFacts | None,
    cabinet_result: pick_routing.Cabinet | pick_routing.Refusal | Refusal | None,
    reach_result: tuple[pick_reach.Plan, ...] | pick_reach.Refusal | Refusal | None,
    item_root: str | None = None,
    worked_on: Sequence[str] = (),
) -> Admission | Refusal:
    """Admit the pick or refuse it; the first row of the order in the module's docstring that matches wins.

    `item_root` and `worked_on` (real paths) are what the shell resolved; they go into the admission as given.
    """
    path = check_argv(argv)
    if isinstance(path, Refusal):
        return path
    if isinstance(item_result, Refusal):
        return item_result
    judged = _reached(item_result, "the item")
    settings = _reached(settings, "the settings")
    if isinstance(settings.read, ledger.Refusal):
        return as_refusal(settings.read)
    if isinstance(settings.located, Refusal):
        return settings.located
    if isinstance(settings.max_fixes, ledger.Refusal):
        return as_refusal(settings.max_fixes)
    if isinstance(cabinet_result, (pick_routing.Refusal, Refusal)):
        return as_refusal(cabinet_result)
    if isinstance(reach_result, (pick_reach.Refusal, Refusal)):
        return as_refusal(reach_result)
    roots = _reached(root_facts, "the source checkouts")
    refusal = (
        _shuttle_refusal(roots.shuttle_setting, roots.shuttle)
        or _treadle_refusal(roots.own)
        or _head_refusal(TREADLE_NAME, roots.own)
        or _head_refusal(SHUTTLE_NAME, roots.shuttle)
        or _dirty_refusal(TREADLE_NAME, roots.own)
        or _dirty_refusal(SHUTTLE_NAME, roots.shuttle)
    )
    if refusal is not None:
        return refusal
    if isinstance(roots.repositories, Refusal):
        return roots.repositories
    repositories = _reached(roots.repositories, "the repository mapping")
    return Admission(
        item_path=path,
        item_root=_reached(item_root, "the item's folder"),
        document=judged.document,
        item=judged.admitted,
        roles=judged.roles,
        item_sha256=judged.sha256,
        located=_reached(settings.located, "the location of the ledger"),
        cabinet=_reached(cabinet_result, "the cabinet"),
        plans=_reached(reach_result, "the reach plan"),
        own_root=roots.own.real,
        own_commit=roots.own.git.head,
        shuttle_root=roots.shuttle.real,
        shuttle_commit=roots.shuttle.git.head,
        repositories=repositories,
        local_source=local_clone_source(judged.admitted.source, repositories),
        worked_on=tuple(worked_on),
        run_document=judged.document if judged.run_document is None else judged.run_document,
        check_origins=judged.check_origins,
        max_fixes=settings.max_fixes,
    )


def _treadle_refusal(own: Checkout) -> Refusal | None:
    problem = is_not_established(own, False)
    if problem is not None:
        return refuse("treadle_checkout_unknown", f"Treadle's own checkout cannot be established ({problem}): {own.path}")
    return None
