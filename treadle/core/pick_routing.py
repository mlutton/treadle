"""What Treadle decides about the cabinet and the routing file, as plain functions on values.

Nothing here touches the disk, a process, the environment or the clock. The shell
(`treadle.shell.pick_routing`) reads the cabinet and hands this module what it saw; this module says
whether the cabinet is admitted and what each role is routed to.

The cabinet is a folder with `routing.json`, `roles/<role>/` and `models/<model>/`. A role's reference
files are the regular files below its two folders, one reference each, named from the cabinet-relative
path without its final suffix, the parts joined by a dash. Admission (a refusal with exit 3) stops a pick
before anything is written. A reference that changed after admission (a refusal with exit 4) stops the one
role run and leaves the ledger as it was.

An entry names an adapter. `stand-in` runs a script of the item's support folder through Shuttle's command
driver. `codex` runs Shuttle's codex driver, which starts a paid model: the entry holds no script, and
`executor_model` is the name the tool is given, while `model` stays the cabinet's folder `models/<model>/`.
`executor_for` says what a role's call starts.

A refusal is a `Refusal` with a fixed `code` and a one-line message; where two rows of the table in the
ticket could both apply, the one listed first wins, which is the order of the checks here.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from treadle.core import ledger, shuttle

ADMISSION_EXIT = 3  # a cabinet that is refused before the pick starts
ROLE_RUN_EXIT = 4  # a role run refused as a local failure; the ledger keeps its prior committed state
ADMISSION, ROLE_RUN = "admission", "role_run"

JUDGE_ROLE = "judge"  # a used role for every pick, whether or not a pick reaches it
CABINET_SETTING = "TREADLE_CABINET"
ROUTING_FILE = "routing.json"
ROLES_FOLDER, MODELS_FOLDER = "roles", "models"
ROUTING_VERSION = 1
STAND_IN_ADAPTER, CODEX_ADAPTER = "stand-in", "codex"
SUPPORTED_ADAPTERS = (STAND_IN_ADAPTER, CODEX_ADAPTER)  # what a used role may name
ENTRY_FIELDS = frozenset({"adapter", "script", "vendor", "model", "effort", "time_limit_seconds"})
CODEX_FIELDS = frozenset({"adapter", "vendor", "model", "executor_model", "effort", "time_limit_seconds"})
TOP_FIELDS = frozenset({"version", "roles"})
MIN_TIME_LIMIT, MAX_TIME_LIMIT = 0.000001, 1000000000

# The most that is read from the cabinet, in bytes and in entries. A file over a cap is unusable.
ROUTING_CAP = 1_000_000
REFERENCE_CAP = 4_000_000
MAX_REFERENCE_ENTRIES = 200  # files and folders seen below the two folders of one role
MAX_REFERENCE_DEPTH = 10

# The selectors and names. Each is matched against the whole text.
SELECTOR = re.compile(r"[a-z0-9-]{1,40}")  # a role's folder, a model's folder, a reference's name
SCRIPT = re.compile(r"[a-z0-9][a-z0-9_-]{0,59}\.py")
# The two forms Shuttle's codex driver takes for its settings.
EXECUTOR_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}")
CODEX_EFFORT = re.compile(r"[a-z]{1,16}")

# What the shell saw of a reference folder or file.
OK, UNUSABLE, LINKED, MISSING = "ok", "unusable", "linked", "missing"
FOLDER_UNUSABLE = "folder_unusable"  # a folder below a required folder that could not be listed


@dataclass(frozen=True)
class Refusal:
    kind: str  # ADMISSION or ROLE_RUN
    code: str
    message: str  # one line
    exit_code: int


def _refuse(code: str, message: str, kind: str = ADMISSION) -> Refusal:
    return Refusal(kind, code, ledger.one_line(message), ADMISSION_EXIT if kind == ADMISSION else ROLE_RUN_EXIT)


# The cabinet's place


def check_cabinet_location(
    setting: str | None, real: str, readable: bool, forbidden: Iterable[tuple[str, str]]
) -> Refusal | None:
    """May this folder be the cabinet. `real` is the setting with every link resolved, as the shell found it.

    `forbidden` is (what it is, its real path) for each root the cabinet may not be inside or hold: the worked-on
    local repositories, Treadle's checkout and Shuttle's. The ledger and state folder checks are `check_locations`'.
    """
    if setting is None or setting == "":
        return _refuse("cabinet_missing", f"the cabinet setting is not set ({CABINET_SETTING})")
    if not setting.startswith("/"):
        return _refuse("cabinet_relative", f"the cabinet must be an absolute path: {setting}")
    if not readable:
        return _refuse("cabinet_unreadable", f"the cabinet is not a folder that can be read: {setting}")
    if real != (setting.rstrip("/") or "/"):
        return _refuse("cabinet_linked", f"the cabinet path has a link, a . or a .. in it: {setting}")
    for owner, root in forbidden:
        if ledger.is_inside(real, root) or ledger.is_inside(root, real):
            return _refuse("cabinet_overlap", f"the cabinet overlaps {owner}: {setting}")
    return None


# The routing file


@dataclass(frozen=True)
class Entry:
    """One routing entry as written, and the hash of it."""

    adapter: str
    script: str | None  # None for a codex entry
    vendor: str
    model: str
    effort: str
    time_limit_seconds: int | float
    sha256: str  # of the entry serialized with sorted keys, compact separators, text as it is, as UTF-8
    executor_model: str | None = None  # the model name a codex entry's tool is given; None for a stand-in entry


@dataclass(frozen=True)
class Routing:
    """The routing file as admitted: the hash of its exact bytes and each entry."""

    sha256: str
    entries: Mapping[str, Entry]


class DuplicateKey(ValueError):
    """The routing text names a key twice in one object."""


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found: dict[str, object] = {}
    for key, value in pairs:
        if key in found:
            raise DuplicateKey(key)
        found[key] = value
    return found


def serialize_entry(entry: Mapping[str, object]) -> str:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def roles_to_resolve(step_roles: Iterable[str]) -> tuple[str, ...]:
    """Every role the item's steps name, and the judge, each once, in order."""
    return tuple(sorted({*step_roles, JUDGE_ROLE}))


def _is_text(value: object) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and MIN_TIME_LIMIT <= value <= MAX_TIME_LIMIT


def _matches(pattern, value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _entry_refusal(role: str, entry: object) -> Refusal | None:
    if not isinstance(entry, dict):
        return _refuse("entry_malformed", f"the routing entry for {role} is not an object")
    codex = entry.get("adapter") == CODEX_ADAPTER
    fields = CODEX_FIELDS if codex else ENTRY_FIELDS
    if set(entry) != fields:
        return _refuse("fields_do_not_fit", f"the routing entry for {role} must have exactly these fields: {sorted(fields)}")
    problems = []
    if not isinstance(entry["adapter"], str):
        problems.append("adapter")
    if codex:
        if not _matches(EXECUTOR_MODEL, entry["executor_model"]):
            problems.append("executor_model")
        if not _matches(CODEX_EFFORT, entry["effort"]):
            problems.append("effort")
    elif not _matches(SCRIPT, entry["script"]):
        problems.append("script")
    for field in ("vendor", "model") if codex else ("vendor", "model", "effort"):
        if not _is_text(entry[field]):
            problems.append(field)
    if not _is_number(entry["time_limit_seconds"]):
        problems.append("time_limit_seconds")
    if not problems:
        try:
            serialize_entry(entry).encode("utf-8")
        except ValueError:
            problems.append("text that cannot be written as UTF-8")
    if problems:
        return _refuse("entry_malformed", f"the routing entry for {role} has a bad value: {', '.join(problems)}")
    return None


def check_routing(data: bytes | None, used_roles: Iterable[str]) -> Routing | Refusal:
    """Judge the routing file's bytes (None when it could not be read) against the roles a pick uses.

    The file is UTF-8 JSON with exactly `version` (the integer 1) and `roles`, a nonempty object keyed by role
    names, each entry with exactly the fields of its adapter (`CODEX_FIELDS` for codex, `ENTRY_FIELDS` for any
    other). Every entry is judged, used or not. A used role
    must be there, use a supported adapter and name a model folder that has the fixed form.
    """
    if not isinstance(data, bytes):
        return _refuse("routing_unreadable", "the routing file cannot be read")
    try:
        parsed = json.loads(data.decode("utf-8"), object_pairs_hook=_no_duplicates)
    except DuplicateKey as error:
        return _refuse("routing_duplicate_key", f"the routing file names a key twice: {error}")
    except (ValueError, RecursionError):
        return _refuse("routing_unreadable", "the routing file is not UTF-8 JSON that can be read")
    if not isinstance(parsed, dict):
        return _refuse("fields_do_not_fit", "the routing file must be an object with version and roles")
    version = parsed.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != ROUTING_VERSION:
        return _refuse("routing_version", f"the routing file's version must be the integer {ROUTING_VERSION}")
    roles = parsed.get("roles")
    if set(parsed) != TOP_FIELDS or not isinstance(roles, dict) or not roles:
        return _refuse("fields_do_not_fit", "the routing file must have exactly version and roles, and roles must not be empty")
    if any(not SELECTOR.fullmatch(role) for role in roles):
        return _refuse("fields_do_not_fit", "every role in the routing file must be named in the form a-z, 0-9 and -, 1 to 40 characters")
    for role in sorted(roles):
        problem = _entry_refusal(role, roles[role])
        if problem is not None:
            return problem
    wanted = sorted(set(used_roles))
    for role in wanted:
        if role not in roles:
            return _refuse("role_missing", f"the routing file has no entry for the role {role}")
    for role in wanted:
        if roles[role]["adapter"] not in SUPPORTED_ADAPTERS:
            return _refuse("adapter_unsupported", f"the adapter of {role} must be {' or '.join(SUPPORTED_ADAPTERS)}")
    for role in wanted:
        if not SELECTOR.fullmatch(roles[role]["model"]):
            return _refuse("selector_form", f"the model of {role} must be 1 to 40 characters of a-z, 0-9 and -")
    entries = {
        role: Entry(
            roles[role]["adapter"],
            roles[role].get("script"),
            roles[role]["vendor"],
            roles[role]["model"],
            roles[role]["effort"],
            roles[role]["time_limit_seconds"],
            shuttle.sha256_text(serialize_entry(roles[role])),
            roles[role].get("executor_model"),
        )
        for role in sorted(roles)
    }
    return Routing(shuttle.sha256_bytes(data), entries)


def folders_for(routing: Routing, role: str) -> tuple[str, str]:
    """The cabinet-relative folders whose files a role run is given: the role's and its model's."""
    return f"{ROLES_FOLDER}/{role}", f"{MODELS_FOLDER}/{routing.entries[role].model}"


# The reference files


@dataclass(frozen=True)
class Seen:
    """What the shell saw at one cabinet-relative path: OK (a regular file, with its bytes), UNUSABLE, LINKED or FOLDER_UNUSABLE."""

    path: str
    state: str
    data: bytes = b""


def reference_name(relative: str) -> str:
    """The name of the reference for a cabinet-relative file path: its final suffix dropped, the parts joined by a dash."""
    parts = relative.split("/")
    last = parts[-1]
    dot = last.rfind(".")
    if dot > 0:
        parts[-1] = last[:dot]
    return "-".join(parts)


def check_references(
    cabinet: str, folders: Mapping[str, str], seen: Iterable[Seen]
) -> tuple[shuttle.Reference, ...] | Refusal:
    """The references of one role run, or the refusal.

    `folders` says, for each required folder (`roles/<role>`, `models/<model>`), what the shell found: OK, MISSING,
    UNUSABLE or LINKED. `seen` is every regular file below them and everything that was not one. The checks, in
    order: a required folder unusable; a file or a folder below one unusable; a link; a name not of the fixed form;
    two files with one name.
    """
    for path in sorted(folders):
        if folders[path] in (MISSING, UNUSABLE):
            return _refuse("folder_unusable", f"the cabinet folder {path} is missing or cannot be read")
    found = sorted(seen, key=lambda item: item.path)
    for item in found:
        if item.state in (UNUSABLE, FOLDER_UNUSABLE):
            return _refuse("file_unusable", f"the cabinet entry {item.path} cannot be read as a plain file, or is too large or too deep")
    for path in sorted(folders):
        if folders[path] == LINKED:
            return _refuse("reference_linked", f"the cabinet folder {path} is a link")
    for item in found:
        if item.state == LINKED:
            return _refuse("reference_linked", f"the cabinet entry {item.path} is a link")
    names = {}
    for item in found:
        name = reference_name(item.path)
        if not SELECTOR.fullmatch(name):
            return _refuse("reference_name_form", f"the reference name for {item.path} must be 1 to 40 characters of a-z, 0-9 and -: {name}")
        if name in names:
            return _refuse("reference_name_collides", f"{item.path} and {names[name]} have the same reference name {name}")
        names[name] = item.path
    base = cabinet.rstrip("/")
    return tuple(shuttle.make_reference(reference_name(item.path), f"{base}/{item.path}", item.data) for item in found)


@dataclass(frozen=True)
class Cabinet:
    """An admitted cabinet: where it is, its routing, and each used role's references at admission."""

    path: str  # real
    routing: Routing
    references: Mapping[str, tuple[shuttle.Reference, ...]]


@dataclass(frozen=True)
class RoleRoute:
    """What one role run is given: the routing entry and the provenance the outcome records."""

    role: str
    entry: Entry
    provenance: Mapping[str, object]


def route_role(routing: Routing, role: str, references: Sequence[shuttle.Reference]) -> RoleRoute | Refusal:
    """The route for a role, the same for the judge and a builder. `references` are those sent with the call."""
    entry = routing.entries.get(role)
    if entry is None:
        return _refuse("role_missing", f"the routing file has no entry for the role {role}")
    return RoleRoute(
        role,
        entry,
        {
            "vendor": entry.vendor,
            "model": entry.model,
            "effort": entry.effort,
            "routing_sha256": routing.sha256,
            "routing_entry_sha256": entry.sha256,
            "references_sent": {reference.name: reference.sha256 for reference in references},
        },
    )


@dataclass(frozen=True)
class Executor:
    """What a role's call starts: a command (`argv`), or Shuttle's codex driver with a model and an effort."""

    argv: tuple[str, ...]  # empty for codex
    codex_model: str | None = None
    codex_effort: str | None = None


def executor_for(entry: Entry, interpreter: str, checked_script_path: str | None) -> Executor:
    """The executor of a role's call, from its entry. A stand-in entry runs its admitted script; a codex entry has
    none. Raises ValueError for an adapter that is not supported: admission lets no used role have one."""
    if entry.adapter == CODEX_ADAPTER:
        return Executor((), entry.executor_model, entry.effort)
    if entry.adapter == STAND_IN_ADAPTER:
        return Executor(command_argv(interpreter, checked_script_path))
    raise ValueError(f"no executor for the adapter {entry.adapter!r}")


def command_argv(interpreter: str, checked_script_path: str) -> tuple[str, str]:
    """The command a role run starts: the executing interpreter, then the script 04b admitted. The interpreter is not a routing field."""
    if not isinstance(interpreter, str) or not isinstance(checked_script_path, str):
        raise TypeError("the interpreter and the script path must both be text")
    return interpreter, checked_script_path


# Reference hashes


def reference_hashes_match(sent: Mapping[str, str], observed: Mapping[str, str] | None) -> bool | None:
    """Did Shuttle observe the hashes Treadle sent. None when none were sent; False when nothing was observed."""
    if not sent:
        return None
    return isinstance(observed, dict) and dict(observed) == dict(sent)


def check_reference_hashes(admitted: Mapping[str, str], current: Mapping[str, str | None]) -> Refusal | None:
    """Refuse a role run whose references are not what was admitted. `current` has None for a file that could not be read again."""
    for name in sorted(admitted):
        if name not in current or current[name] is None:
            return _refuse("reference_unreadable", f"the reference {name} cannot be read again before the run", ROLE_RUN)
    for name in sorted(admitted):
        if current[name] != admitted[name]:
            return _refuse("reference_changed", f"the reference {name} differs from what was admitted", ROLE_RUN)
    if set(current) != set(admitted):
        return _refuse("reference_changed", "the references to send are not those that were admitted", ROLE_RUN)
    return None

