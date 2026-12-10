"""A shell module imports only from a named list, so that work on the state folder goes through the helper.

The helper is `treadle/shell/state_folder.py`. Everything Treadle does under its state folder (open, make, list,
lock, remove) goes through it: no link followed, work relative to an open folder descriptor, removal by descriptor
with a device and mount check. This test reads, with `ast`, every other module under `treadle/shell/`.

What it lets through. A module may import the modules of `ALLOWED_IMPORTS` and Treadle's own, and nothing else.
`os`, `os.path`, `pathlib`, `shutil`, `tempfile`, `fcntl` (`GUARDED_IMPORTS`) and the built-in `open` are not on
that list: a module has one only through an entry in `MODULE_EXCEPTIONS`, with a reason. `refused_imports` is that
decision, a plain function on a module's name and what it imports. An entry must be used (`stale_exceptions`): its
module is there, imports the name, and would be refused something without it. An import only annotations need counts.

The calls themselves are judged in every module, with an exception or not: every call of a wrapped function or
method must be on `ALLOWED_CALLS` (`WRAPPED`, `BANNED_MODULES` and `BANNED_METHODS` name them), and `Path` methods
are judged by name on any receiver, since a path can arrive as an argument or a return value, which no import shows.
So ordinary code that shares a name (`Ledger.open(...)`, `text.replace(a, b)`, `d.copy()`) needs an entry too. In a
module with no exception for `pathlib`, `Path` read off a Treadle module is refused as well.

What it guards against. Plain and aliased use of the file-system calls in shell code (`os.open`, `import os as o`,
`from pathlib import Path` then `Path(p).unlink()`, a module reached through another), written by accident or by
habit. It is a guard for the people and agents who write the code, not a sandbox: it is not the boundary against a
hostile path. That boundary is the helper's own refusals at run time (no link followed, work relative to an open
descriptor, a name that is one plain entry name, the device and mount check, removal by descriptor); they hold
whatever the source looks like, and they are tested on real disk in `test_state_folder_shell.py`.

How it is built, as the core check is. For each standard-library module a shell module may import, the names of it
that may be used are an exact list (`ALLOWED_NAMES`); anything else fails, so a chain through a module to another
module (`os.path.os.remove`, `pathlib.os.remove`, `subprocess.os.link`, `os.sys.modules`), a function nobody listed
(`os.lockf`, `os.setxattr`, `os.system`) and `from pathlib import os` all fail. A name of a module that is a wrapped
call is not refused but counted, and must be on `ALLOWED_CALLS`.
A name that starts with `_` is refused when read off a Treadle module, so a shell module cannot reach the helper's
internals.

Where the entries are. `MODULE_EXCEPTIONS` and `ALLOWED_CALLS` are not written in this file: they are loaded, once
and at import, from `tests/by_value/shell_guard_data/`, one JSON file for each shell module, named for it
(`treadle.shell.ledger.json`). A new module's entries go in a new file of that name, with either section or both:
`module_exceptions` (what: why) and `allowed_calls` (function, then call, then `count` and `reason`). A module with no
file has none, and a file for a module that is not there, a name that is not `<module>.json`, a file that is not valid
JSON, a section or key not expected or an entry of the wrong shape is refused when this file is imported, naming the
file. Reasons are written out in each entry, not shared. Nothing but `parse_guard_data` and `read_guard_data` reads the
folder; no file there is imported or run. The two dicts stay plain dicts, filled once: tests plant entries in them.

What it does not claim. An exception lets a whole module in: a new call there is caught by `ALLOWED_CALLS`, not by
the import. Whether a path is under the state folder cannot be decided by reading source: the path is a
value, known only when the code runs. So the check cannot say "this call is on a state-folder path". It does this
instead: every call of a wrapped function outside the helper must be on `ALLOWED_CALLS`, by module, enclosing
function and call, with the number of such calls and a reason saying why its path is not under the state folder, or,
where nothing yet keeps it out, saying so. A new call, a call in another function, a second call where one is
listed, and an entry that no longer matches a call, all fail. The list is the review: a reviewer reads each reason.
The routes that remain unclaimed:

- A method is judged by its name, whatever its receiver, and on every chain, including one read off a name a Treadle
  module imported (`state_folder.Path.unlink`): the names in `BANNED_METHODS` are the public `pathlib.Path` methods
  that reach the disk on the supported Pythons (`checks/python-versions`; including `move`, `copy`, `move_into`, `copy_into`, `walk`,
  `is_junction`, `owner`, `group`) and `replace`. A reference counts as a call (`rep = Path.replace`). `replace` has
  no shape rule: a `str.replace` call is listed in `ALLOWED_CALLS` like any other. A method of another class that
  shares a name is flagged too (rename it, or list it with a reason). A public `Path` method a later Python adds is
  not known until it is added to `BANNED_METHODS`.
- The private methods of `pathlib.Path` that reach the disk (`PATH_PRIVATE_DISK`: `_delete`, `_copy_from` and the
  rest) are in `BANNED_METHODS` and counted on every receiver, `self` and `cls` included, so a class that inherits
  one, or a method called through its class with a `Path`, gains nothing. A test compares the two lists with every
  private name in `dir(pathlib.Path)` and `dir(pathlib.PurePath)` on the running Python, and fails on a name nobody
  judged; the fixed lists cover each supported version (each name judged against that version's standard-library source).
- Any other private attribute (`_name`) on a receiver other than `self` or `cls` is listed like a call, except the
  `typing.NamedTuple` API (`NAMEDTUPLE_API`, none of which `Path` has; a test holds that). `self` and `cls` are
  trusted only for a class's own private state that is not a banned name, and only as the first parameter of a
  function directly in a class body that is not a `@staticmethod`, never rebound.
- A class may have only a built-in exception, `object`, a class of its own module, a Treadle class or `ALLOWED_BASES`
  as a base, no class keyword, and no class written inside a class. A base is judged by its name, so a name used as a base
  in the module (or the root of a dotted base), `object` and the built-in exception names may not be bound a second
  time in any form; every other name (`type`, `id`, `input`, a field, a local) is free. The forms: assignment, parameter, `for`, `with`,
  `except`, walrus, comprehension, `import ... as`, `def`, `class`, `global`, match capture.
- Expected listings: code that touches no disk but uses a banned name needs an `ALLOWED_CALLS` entry or a rewrite
  (`text.replace(a, b)`, `moment.replace(tzinfo=...)`, `os.environ.copy()`, `dict.copy()`), and so does a class with a
  standard-library base other than `NamedTuple` or an exception, and a class pattern with keywords.
- Every keyword of a class pattern is refused, whatever its name: each reads an attribute.
- Names off an object whose type is not known from source: a method not on the list, called on a value that reaches
  the disk by another route (a callable or a `Path` handed in), is not seen. Only the attribute names in
  `DOOR_ATTRIBUTES` (a module an object hands out: `.os`, `.sys`, `.parser`) are refused on any receiver.
- A subprocess (git, Shuttle) runs with whatever the command does; the folder it runs in is made, opened and checked
  through the helper, what it does there is its own. Git runs in clones and places by their paths.
- `Folder.fd` is a raw descriptor; the check does not follow what a shell module does with a descriptor except through
  the `os` names above (`os.close` is allowed, `os.read`, `os.write`, `os.fstat` and the rest are wrapped).
- Reading a name by text (`getattr`, `eval`, `__import__`, `globals`, `vars`) and a module used as a value are refused (a name a function binds as its own, a parameter or an assignment target, is not the module).

`check_source` is the checking logic: source text and a module's dotted name in, problems and the wrapped calls found
out. The tests of the check feed it planted modules, one for each route the check closes; the last tests read the
real shell. These tests make no folder and start no process.
"""

import ast
import builtins
import json
import sys
import unittest
import unittest.mock
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "treadle" / "shell"
HELPER = SHELL / "state_folder.py"


def dotted_of(path: Path) -> str:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def shell_modules() -> list[Path]:
    return sorted(path for path in SHELL.rglob("*.py") if path != HELPER)


# The standard library modules any shell module may import, each with the reason. A module not here, and not
# excepted for the module in MODULE_EXCEPTIONS, is refused.
ALLOWED_IMPORTS = {
    "collections.abc": "annotations",
    "contextlib": "context managers",
    "dataclasses": "plain records",
    "datetime": "the clock, for the time of a ledger line",
    "errno": "error numbers",
    "json": "documents as text",
    "pwd": "the account's home folder, from the system's record",
    "secrets": "drawing the random suffix of a pick id: it depends on the system's randomness and touches no file",
    "signal": "stopping Shuttle, and the pick command's handlers for the stop signals",
    "stat": "mode tests on a value",
    "subprocess": "running git and Shuttle",
    "sys": "the interpreter's name and arguments",
    "typing": "annotations",
}

# The modules that reach the file system: a shell module imports one only through its entry in MODULE_EXCEPTIONS.
# `os.path` comes with `os`. The built-in `open` is excepted the same way.
GUARDED_IMPORTS = frozenset({"fcntl", "os", "os.path", "pathlib", "shutil", "tempfile"})

# The two lists live in data files, one JSON file for each shell module, in this folder beside the test; nothing but
# the loader below reads it, and a file is read as text, never imported or run. A module's file is named for the module
# (`treadle.shell.ledger.json`) and holds either section, or both:
#   "module_exceptions": {what (a GUARDED_IMPORTS root, or `open`): why}
#   "allowed_calls": {enclosing function (`<module>` for the top of a module): {call (a method has a leading dot):
#                     {"count": how many, "reason": why its path is not under the state folder, or what holds it today}}}
# A module with no file has no exceptions and no allowed calls. The file of a module that is not there is refused.
GUARD_DATA = Path(__file__).resolve().parent / "shell_guard_data"
GUARD_DATA_NAME = "tests/by_value/shell_guard_data"
GUARD_SECTIONS = frozenset({"module_exceptions", "allowed_calls"})
EXCEPTION_NAMES = frozenset({name.split(".")[0] for name in GUARDED_IMPORTS} | {"open"})


def data_file_of(module: str) -> str:
    """Where a shell module's entries are, as the refusals say it."""
    return f"{GUARD_DATA_NAME}/{module}.json"


class GuardDataError(ValueError):
    """The data folder is not what the loader expects; the message names the file and what to do."""


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError(f"a key is written twice: {sorted(key for key in set(keys) if keys.count(key) > 1)}")
    return dict(pairs)


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where} must be a non-empty text")
    return value


def _object(value: object, where: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object")
    return value


def _exceptions_of(section: object) -> dict[str, str]:
    entries = _object(section, "module_exceptions")
    unknown = sorted(set(entries) - EXCEPTION_NAMES)
    if unknown:
        raise ValueError(f"module_exceptions names {unknown}; the names are {sorted(EXCEPTION_NAMES)}")
    return {name: _text(why, f"module_exceptions {name}") for name, why in entries.items()}


def _calls_of(section: object) -> dict[tuple[str, str], tuple[int, str]]:
    calls: dict[tuple[str, str], tuple[int, str]] = {}
    for function, by_call in _object(section, "allowed_calls").items():
        _text(function, "an allowed_calls function name")
        for call, entry in _object(by_call, f"allowed_calls {function}").items():
            where = f"allowed_calls {function} {call}"
            _text(call, f"a call name in allowed_calls {function}")
            entry = _object(entry, where)
            if set(entry) != {"count", "reason"}:
                raise ValueError(f'{where} must have "count" and "reason" and nothing else')
            count = entry["count"]
            if not isinstance(count, int) or isinstance(count, bool) or count < 1:
                raise ValueError(f"{where}: count must be a whole number of 1 or more")
            calls[(function, call)] = (count, _text(entry["reason"], f"{where}: reason"))
    return calls


def parse_guard_data(
    files: Mapping[str, bytes | None], modules: Collection[str]
) -> tuple[dict[str, dict[str, str]], dict[tuple[str, str, str], tuple[int, str]]]:
    """The two lists, from the data folder's files (name to bytes, or None for an entry that is not a plain file) and
    the names of the shell modules there are. A file this does not expect is refused, naming it: fail closed."""
    exceptions: dict[str, dict[str, str]] = {}
    calls: dict[tuple[str, str, str], tuple[int, str]] = {}
    for name in sorted(files):
        module = name.removesuffix(".json")
        where = f"{GUARD_DATA_NAME}/{name}"
        if files[name] is None:
            raise GuardDataError(f"{where} is not a plain file; the folder holds one plain `<module>.json` for each module")
        if not name.endswith(".json") or module not in modules:
            raise GuardDataError(f"{where} is not the file of a shell module; name it `<module>.json` for a module under treadle.shell, or remove it")
        try:
            document = json.loads(files[name].decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
            document = _object(document, "the file")
            unknown = sorted(set(document) - GUARD_SECTIONS)
            if unknown:
                raise ValueError(f"unknown section {unknown}; the sections are {sorted(GUARD_SECTIONS)}")
            if "module_exceptions" in document:
                exceptions[module] = _exceptions_of(document["module_exceptions"])
            if "allowed_calls" in document:
                for (function, call), entry in _calls_of(document["allowed_calls"]).items():
                    calls[(module, function, call)] = entry
        except (ValueError, UnicodeDecodeError) as error:  # JSONDecodeError is a ValueError
            raise GuardDataError(f"{where}: {error}") from error
    return exceptions, calls


def read_guard_data(folder: Path) -> dict[str, bytes | None]:
    """The data folder's entries: a plain file's bytes, None for anything else (a link, a folder)."""
    if folder.is_symlink() or not folder.is_dir():
        raise GuardDataError(f"{GUARD_DATA_NAME} is not a folder; the shell guard's data lives there")
    return {
        entry.name: entry.read_bytes() if entry.is_file() and not entry.is_symlink() else None for entry in sorted(folder.iterdir())
    }


# The shell modules that have an exception: module -> {what: why}. Each reason names the functions that need it, so a
# reader can check whether they still do. And where a call of a wrapped function outside the helper is allowed:
# (module, enclosing function, call) -> (how many, why its path is not under the state folder, or what holds it today).
# Both are filled here, once, before anything below binds them, and never replaced: tests change them in place.
MODULE_EXCEPTIONS, ALLOWED_CALLS = parse_guard_data(read_guard_data(GUARD_DATA), {dotted_of(path) for path in shell_modules()})

# For each allowed module, the names of it a shell module may use (exact: anything else fails). A name that is a
# wrapped call is not here: it is counted and must be on ALLOWED_CALLS. Modules in BANNED_MODULES list no names.
ALLOWED_NAMES = {
    "collections.abc": frozenset({"Callable", "Collection", "Iterable", "Iterator", "Mapping", "Sequence"}),
    "contextlib": frozenset({"contextmanager"}),
    "dataclasses": frozenset({"dataclass", "field"}),
    "datetime": frozenset({"datetime", "timezone"}),
    "errno": frozenset({"errorcode"}),
    "fcntl": frozenset(),
    "json": frozenset({"JSONDecodeError", "dumps", "loads"}),
    "os": frozenset({"environ", "devnull", "getpid", "getuid", "killpg", "close", "path"}),
    "os.path": frozenset({"dirname", "join"}),
    "pathlib": frozenset({"Path"}),
    "pwd": frozenset({"getpwuid"}),
    "shutil": frozenset(),
    "secrets": frozenset({"token_hex"}),
    "signal": frozenset({"signal", "getsignal"}),
    "stat": frozenset(),
    "subprocess": frozenset({"Popen", "run", "CompletedProcess", "TimeoutExpired"}),
    "sys": frozenset({"executable", "argv", "stdin", "stdout", "stderr"}),  # stdout and stderr: the pick command writes its path and its one-line failures; stdin: a ruling is typed at a terminal
    "tempfile": frozenset(),
    "typing": frozenset({"Any", "NamedTuple"}),
}
# In these modules a name in all capitals is a constant (`os.O_RDWR`, `signal.SIGTERM`, `subprocess.PIPE`), no call.
CONSTANT_MODULES = frozenset({"os", "errno", "fcntl", "signal", "stat", "subprocess"})

# Modules whose every function is a wrapped call (a use of any name of one is a call to list).
BANNED_MODULES = frozenset({"fcntl", "shutil", "tempfile"})

# The wrapped functions: dotted names, as written after import renaming is undone.
WRAPPED = frozenset(
    {f"os.{name}" for name in (
        "open", "fdopen", "mkdir", "makedirs", "rmdir", "removedirs", "unlink", "remove", "rename", "renames",
        "replace", "listdir", "scandir", "lstat", "stat", "fstat", "chmod", "fchmod", "lchmod", "chown", "fchown",
        "lchown", "link", "symlink", "readlink", "truncate", "ftruncate", "utime", "mkfifo", "mknod", "access",
        "chdir", "fchdir", "chroot", "walk", "fwalk", "read", "write", "pread", "pwrite", "sendfile", "fsync",
        "fdatasync", "lseek", "dup", "dup2",
    )}
    | {f"os.path.{name}" for name in (
        "realpath", "exists", "lexists", "isdir", "isfile", "islink", "ismount", "getsize", "getmtime",
        "getatime", "getctime", "samefile", "sameopenfile", "samestat",
    )}
)  # fmt: skip

# The private methods of `pathlib.Path` (and what it inherits) that reach the disk, on each supported Python: banned
# on every receiver, `self` and `cls` included, so a class that inherits one or is handed a `Path` gains nothing. The
# rest of its private names compute on the path's text only; each is listed here so that a test can show the two
# lists cover everything `dir(Path)` and `dir(PurePath)` give on the running Python.
PATH_PRIVATE_DISK = frozenset(
    {"_delete", "_copy_from", "_copy_from_file", "_copy_from_symlink", "_scandir", "_from_dir_entry", "_info",
     "_glob_selector", "_globber"}
)  # fmt: skip
PATH_PRIVATE_TEXT = frozenset(
    {"_cached_cparts", "_cparts", "_drv", "_filter_trailing_slash", "_flavour", "_format_parsed_parts",
     "_from_parsed_parts", "_from_parsed_string", "_from_parts", "_hash", "_load_parts", "_make_child",
     "_make_child_relpath", "_parse_args", "_parse_path", "_parse_pattern", "_parts", "_parts_normcase",
     "_parts_normcase_cached", "_pparts", "_raw_path", "_raw_paths", "_remove_leading_dot", "_remove_trailing_slash",
     "_root", "_str", "_str_normcase", "_str_normcase_cached", "_tail", "_tail_cached", "_lines", "_accessor", "_lines_cached", "_max_symlinks", "_pattern_str",
     "_resolving", "_stack", "_unsupported_msg"}
)  # fmt: skip

# The API of a `typing.NamedTuple` (an allowed base): fine on any receiver; none is a name `Path` has.
NAMEDTUPLE_API = frozenset({"_replace", "_asdict", "_fields", "_make", "_field_defaults"})

# Methods judged by their name alone (the receiver cannot be known): every Path method that reaches the disk,
# each supported Python, and the names of the os functions that a Path-like object may share.
BANNED_METHODS = frozenset(
    {
        "mkdir", "rmdir", "unlink", "read_text", "write_text", "read_bytes", "write_bytes", "open", "iterdir",
        "is_dir", "is_file", "is_symlink", "is_mount", "is_junction", "is_socket", "is_fifo", "is_block_device",
        "is_char_device", "exists", "lstat", "stat", "chmod", "lchmod", "rename", "touch", "glob", "rglob",
        "symlink_to", "hardlink_to", "link_to", "readlink", "resolve", "samefile", "walk", "owner", "group",
        "copy", "copy_into", "move", "move_into", "replace", "listdir", "scandir", "makedirs", "rmtree",
    }
    | PATH_PRIVATE_DISK
)  # fmt: skip

# Attribute names that hand out a module from any object (`pathlib.os`, `x.parser`): refused on any receiver.
DOOR_ATTRIBUTES = frozenset(
    {"os", "sys", "shutil", "io", "builtins", "importlib", "ctypes", "posix", "subprocess", "pathlib", "tempfile",
     "fcntl", "glob", "codecs", "posixpath", "genericpath", "parser", "pathmod"}
)  # fmt: skip

# Built-ins that are a wrapped call (`open`) or read a name or run text.
BANNED_CALL_BUILTINS = frozenset({"open"})
BANNED_DYNAMIC_BUILTINS = frozenset(
    {"getattr", "setattr", "delattr", "eval", "exec", "compile", "__import__", "globals", "locals", "vars", "breakpoint"}
)
DUNDERS_ALLOWED = frozenset({"__init__", "__enter__", "__exit__", "__name__", "__file__"})

# `self` and `cls` are trusted for a class's own private state only where the structure makes them what they say:
# the first parameter of a function directly in a class body, never rebound (see `_judge_structure`).
OWN_NAMES = frozenset({"self", "cls"})

# The base classes a shell class may have, besides a built-in exception, `object` and a class of this module or of
# another Treadle module. A class whose base is anything else from the standard library, `Path` and its kin included,
# inherits what the check cannot see.
ALLOWED_BASES = {
    "typing.NamedTuple": "a plain record",
}

CHECKED_PACKAGE = "treadle.shell"
HELPER_MODULE = "treadle.shell.state_folder"
STDLIB = frozenset(sys.stdlib_module_names)
BUILTIN_NAMES = frozenset(dir(builtins)) | {"license", "credits", "copyright", "help", "exit", "quit"}
MODULES_AS_NAMES = frozenset(ALLOWED_IMPORTS) | GUARDED_IMPORTS


def _is_wrapped(module: str, attr: str) -> bool:
    """Is `module.attr` a wrapped call: on the list, or any name of a banned module that is not a constant."""
    if f"{module}.{attr}" in WRAPPED:
        return True
    return module in BANNED_MODULES and not attr.isupper()


def _is_allowed_name(module: str, attr: str) -> bool:
    return attr in ALLOWED_NAMES.get(module, ()) or (attr.isupper() and module in CONSTANT_MODULES)


def _treadle_private(parts: list[str]) -> bool:
    return any(part.startswith("_") and part not in DUNDERS_ALLOWED for part in parts)


def refused_imports(module: str, imports: Iterable[str], exceptions: Mapping[str, Mapping[str, str]]) -> list[str]:
    """Which of `imports` (module names, or `open` for the built-in) the shell module `module` may not have."""
    excepted = exceptions.get(module, {})
    refused = []
    for name in imports:
        if name == "treadle" or name.startswith("treadle.") or name in ALLOWED_IMPORTS:
            continue
        if name == "open" and "open" in excepted:
            continue
        if name in GUARDED_IMPORTS and name.split(".")[0] in excepted:
            continue
        refused.append(name)
    return refused


def _aliases(tree: ast.Module, module: str, problems: list[str], exceptions: Mapping) -> dict[str, str]:
    """The name each import binds, at any depth, to the dotted name it stands for; imports are judged here."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _judge_module_name(alias.name, module, node.lineno, problems, exceptions)
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    aliases[alias.name.split(".")[0]] = alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                here = module.split(".")
                base = ".".join(here[: len(here) - node.level] + ([node.module] if node.module else []))
            _judge_module_name(base, module, node.lineno, problems, exceptions)
            for alias in node.names:
                full = f"{base}.{alias.name}"
                line = f"line {node.lineno}:"
                if alias.name == "*":
                    problems.append(f"{line} imports * from {base}; name what is used")
                    continue
                if base.split(".")[0] == "treadle":
                    if _treadle_private(full.split(".")):
                        problems.append(f"{line} imports {full}; a name that starts with _ is private to its module")
                    if alias.name in STDLIB or alias.name == "Path":
                        problems.append(f"{line} imports {alias.name} from {base}, which is a module that {base} imported itself")
                elif base in MODULES_AS_NAMES:
                    if _is_wrapped(base, alias.name):
                        problems.append(f"{line} imports {full} by name; use it as {base}.{alias.name} so the check sees each call")
                    elif not _is_allowed_name(base, alias.name):
                        problems.append(f"{line} imports {full}, which is not on the allow-list of names of {base}")
                aliases[alias.asname or alias.name] = full
    return aliases


def _judge_module_name(name: str, module: str, line: int, problems: list[str], exceptions: Mapping) -> None:
    if refused_imports(module, [name], exceptions):
        problems.append(
            f"line {line}: imports {name}, which is not on the allow-list of {module}; use the state-folder helper, "
            f"or add an entry to MODULE_EXCEPTIONS (section module_exceptions of {data_file_of(module)}) with its reason"
        )


def _resolve(node: ast.expr, aliases: dict[str, str]) -> str | None:
    """`a.b.c` for a chain on a plain name, with the first name's import undone; None when it starts on anything else."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name) or node.id not in aliases:
        return None
    return ".".join([aliases[node.id], *reversed(parts)])


def check_source(
    source: str, module: str, exceptions: Mapping[str, Mapping[str, str]] = MODULE_EXCEPTIONS
) -> tuple[list[str], Counter]:
    """The problems in `source` (the module `module`), and the wrapped calls it makes as a count of (function, call)."""
    tree = ast.parse(source)
    problems: list[str] = []
    found: Counter = Counter()
    has_pathlib = "pathlib" in exceptions.get(module, {})
    aliases = _aliases(tree, module, problems, exceptions)
    _judge_structure(tree, aliases, problems)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}

    def enclosing(node: ast.AST) -> str:
        names = []
        while node in parents:
            node = parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.append(node.name)
        return ".".join(reversed(names)) or "<module>"

    for node in ast.walk(tree):
        line = f"line {getattr(node, 'lineno', 0)}:"
        if isinstance(node, ast.Name):
            if node.id == "open" and node.id not in aliases and refused_imports(module, ["open"], exceptions):
                problems.append(f"{line} uses the built-in open, which {module} has no exception for")
            else:
                _judge_name(node, aliases, parents, enclosing, found, problems, line)
        elif isinstance(node, ast.Attribute):
            _judge_attribute(node, aliases, parents, enclosing, found, problems, line, has_pathlib)
        elif isinstance(node, ast.MatchClass) and node.kwd_attrs:
            problems.append(f"{line} a class pattern with keywords ({', '.join(node.kwd_attrs)}) reads each as an attribute; match by position or test the value")
        elif isinstance(node, ast.arg) and node.arg in BANNED_DYNAMIC_BUILTINS | BANNED_CALL_BUILTINS:
            problems.append(f"{line} takes a parameter named {node.arg}; it hides a built-in the check judges")
    return problems, found


def _binding_names(node: ast.AST) -> list[str]:
    """The names a node binds, other than as a plain `Name` in a store context."""
    if isinstance(node, ast.ExceptHandler):
        return [node.name] if node.name else []
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, ast.alias):
        return [(node.asname or node.name).split(".")[0]]
    if isinstance(node, (ast.MatchAs, ast.MatchStar)):
        return [node.name] if node.name else []
    if isinstance(node, ast.MatchMapping):
        return [node.rest] if node.rest else []
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return list(node.names)
    return []


def _is_static(function: ast.AST) -> bool:
    """Is the function decorated `@staticmethod` (plain, or read off a module)?"""
    for decorator in getattr(function, "decorator_list", ()):
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if (isinstance(target, ast.Name) and target.id == "staticmethod") or (
            isinstance(target, ast.Attribute) and target.attr == "staticmethod"
        ):
            return True
    return False


def _base_names(tree: ast.Module) -> set[str]:
    """The names a module's classes use as bases: a plain name, or the root of a dotted one."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for base in node.bases:
                while isinstance(base, ast.Attribute):
                    base = base.value
                if isinstance(base, ast.Name):
                    found.add(base.id)
    return found


def _judge_structure(tree: ast.Module, aliases: dict[str, str], problems: list[str]) -> None:
    """What `self`, `cls` and a base class name stand for cannot change in the module.

    `self` and `cls` mean a method's first parameter (not of a static method) and nothing else. A base class is judged
    by its name, so a name used as a base in the module (or the root of a dotted base), `object` and the built-in
    exception names may not be bound a second time, in any form; any other name (`type`, `id`, `input`, a field, a
    local) is free. A class of the module may not be bound twice. A class cannot be written inside a class. (Private `Path` methods are refused on every receiver by
    `BANNED_METHODS`, so what a class inherits or is handed does not matter to them.)
    """
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    local_classes = [node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]
    base_exceptions = {"object"} | {n for n in BUILTIN_NAMES if isinstance(getattr(builtins, n, None), type) and issubclass(getattr(builtins, n), BaseException)}
    protected = _base_names(tree) | base_exceptions
    import_bindings: Counter = Counter()
    class_bindings: Counter = Counter()
    for node in ast.walk(tree):
        line = f"line {getattr(node, 'lineno', 0)}:"
        names: list[str] = []
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names = [node.id]
        elif isinstance(node, ast.arg):
            names = [node.arg]
        elif isinstance(node, ast.alias):
            names = [(node.asname or node.name).split(".")[0]]
        else:
            names = _binding_names(node)
        for name in names:
            if name in OWN_NAMES and not isinstance(node, ast.arg):
                problems.append(f"{line} binds {name} other than as a parameter")
            if isinstance(node, ast.ClassDef):
                class_bindings[name] += 1
                if name in protected and (name in base_exceptions or name in aliases):
                    problems.append(f"{line} binds the class name {name}, which a base class is judged by")
            elif isinstance(node, ast.alias):
                import_bindings[name] += 1
                if name in protected and (name in base_exceptions or name in local_classes or import_bindings[name] > 1):
                    problems.append(f"{line} imports the name {name}, which a base class is judged by")
            elif name in protected:
                if not (isinstance(node, ast.FunctionDef) and isinstance(parents.get(node), ast.ClassDef) and name not in local_classes):
                    problems.append(f"{line} binds {name}, a name that a base class is judged by")
        if isinstance(node, ast.arg) and node.arg in OWN_NAMES:
            owner = parents.get(parents.get(node))  # an `arg`'s parent is the `arguments`, whose parent is the function
            first = None
            if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                positional = [*owner.args.posonlyargs, *owner.args.args]
                first = positional[0] if positional else None
            in_class = isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(parents.get(owner), ast.ClassDef)
            if not (in_class and first is node and not _is_static(owner)):
                problems.append(f"{line} {node.arg} is a parameter other than the first of a method (a static method has none); it is refused so that self and cls mean one thing")
        if isinstance(node, ast.ClassDef):
            if isinstance(parents.get(node), ast.ClassDef):
                problems.append(f"{line} class {node.name} is written inside a class; it is refused")
            _judge_bases(node, aliases, set(local_classes), problems, line)
    for name, count in class_bindings.items():
        if count > 1:
            problems.append(f"the class name {name} is bound {count} times")


def _judge_bases(node: ast.ClassDef, aliases: dict[str, str], local_classes: set[str], problems: list[str], line: str) -> None:
    if node.keywords:
        problems.append(f"{line} class {node.name} has class keywords (a metaclass or more); they are refused")
    for base in node.bases:
        if isinstance(base, ast.Name) and base.id not in aliases:
            builtin = getattr(builtins, base.id, None)
            if base.id == "object" or (isinstance(builtin, type) and issubclass(builtin, BaseException)) or base.id in local_classes:
                continue
            problems.append(f"{line} class {node.name} has the base {base.id}, which is not a built-in exception, object or a class of this module")
            continue
        resolved = _resolve(base, aliases) if isinstance(base, (ast.Name, ast.Attribute)) else None
        if resolved is None:
            problems.append(f"{line} class {node.name} has a base the check cannot resolve; it is refused")
        elif resolved in ALLOWED_BASES:
            continue
        elif resolved.split(".")[0] == "treadle" and resolved.rsplit(".", 1)[1] != "Path" and not any(
            segment in STDLIB for segment in resolved.split(".")[1:]
        ):
            continue
        else:
            problems.append(f"{line} class {node.name} has the base {resolved}, which is not on the list of bases (ALLOWED_BASES)")


SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _local_names(function: ast.AST, parents: dict) -> set[str]:
    """The names a function binds as its own: its parameters and the plain assignment-like targets in its body.

    A comprehension's variable is not counted (it does not leave the comprehension), nor a name declared `global` or
    `nonlocal`; a walrus inside a comprehension is not counted either. A nested function's names are its own.
    """
    names: set[str] = {a.arg for a in ast.walk(function.args) if isinstance(a, ast.arg)}
    declared: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            declared.update(node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            owner = parents.get(node)
            while owner is not None and not isinstance(owner, (*SCOPES, *COMPREHENSIONS, ast.ClassDef)):
                owner = parents.get(owner)
            if owner is function:
                names.add(node.id)
    return names - declared


def _is_local(node: ast.Name, parents: dict) -> bool:
    """Is this name a local of a function around it, so that it is not the imported module of that name?"""
    scope = parents.get(node)
    while scope is not None:
        if isinstance(scope, SCOPES) and node.id in _local_names(scope, parents):
            return True
        scope = parents.get(scope)
    return False


def _judge_name(node, aliases, parents, enclosing, found, problems, line) -> None:
    name = node.id
    parent = parents.get(node)
    onward = isinstance(parent, ast.Attribute) and parent.value is node
    if name in aliases:
        target = aliases[name]
        if target in MODULES_AS_NAMES and not onward and not _is_local(node, parents):
            problems.append(f"{line} uses the module {target} as a value; use only {name}.name")
        elif name.startswith("_") and target.startswith("treadle."):
            problems.append(f"{line} uses {name}, a private name of a Treadle module")
        return
    if name in BANNED_DYNAMIC_BUILTINS:
        problems.append(f"{line} uses {name}, which reads a name or runs text")
    elif name in BANNED_CALL_BUILTINS:
        found[(enclosing(node), name)] += 1
    elif name.startswith("__") and name not in DUNDERS_ALLOWED:
        problems.append(f"{line} mentions {name}; a name that starts with __ is refused")


def _judge_method_name(attr, node, enclosing, found, problems, line, own) -> None:
    """The rules for an attribute read on any receiver, or a keyword of a class pattern, which reads one.

    `own` is a read on `self` or `cls`: a class's own private state.
    """
    if attr.startswith("__") and attr not in DUNDERS_ALLOWED:
        problems.append(f"{line} uses .{attr}; an attribute that starts with __ is refused")
    elif attr in NAMEDTUPLE_API:
        pass
    elif attr in BANNED_METHODS:  # on any receiver, `self` and `cls` included
        found[(enclosing(node), "." + attr)] += 1
    elif attr.startswith("_") and not attr.startswith("__") and not own:
        found[(enclosing(node), "." + attr)] += 1  # a private attribute of another object: listed, with a reason
    elif attr in DOOR_ATTRIBUTES:
        problems.append(f"{line} uses .{attr}, which hands out a module")


def _judge_attribute(node, aliases, parents, enclosing, found, problems, line, has_pathlib) -> None:
    attr = node.attr
    base = _resolve(node.value, aliases)
    resolved = None if base is None else f"{base}.{attr}"
    if resolved is not None:
        segments = resolved.split(".")
        if segments[0] == "treadle":
            if any(segment in STDLIB for segment in segments[1:]):
                problems.append(f"{line} reaches {resolved}, a standard library module a Treadle module imported itself")
            if not has_pathlib and attr == "Path":
                problems.append(f"{line} reaches {resolved}; {CHECKED_PACKAGE} modules get Path only by an exception for pathlib")
            if _treadle_private(segments):
                problems.append(f"{line} reaches {resolved}; a name that starts with _ is private to its module")
            # no return: a method read off a name a Treadle module imported (`state_folder.Path.unlink`) is judged too
        elif base in MODULES_AS_NAMES:  # the first name read off an allowed module
            if _is_wrapped(base, attr):
                found[(enclosing(node), resolved)] += 1
            elif not _is_allowed_name(base, attr):
                problems.append(f"{line} uses {resolved}, which is not on the allow-list of names of {base}")
            return
    own = isinstance(node.value, ast.Name) and node.value.id in OWN_NAMES  # bound only as a method's first parameter
    _judge_method_name(attr, node, enclosing, found, problems, line, own)


def _imported_or_opened(source: str) -> set[str]:
    """The roots of the modules `source` imports, and `open` if it names the built-in."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
        elif isinstance(node, ast.Name) and node.id == "open":
            found.add("open")
    return found


def stale_exceptions(exceptions: Mapping[str, Mapping[str, str]], sources: Mapping[str, str]) -> list[tuple[str, str]]:
    """The entries of `exceptions` that are not used, given each shell module's source by its dotted name.

    An entry is used when its module is there, imports that name (or names `open`), and is refused something once
    that one entry is taken away. So an import only annotations need is a use; a key that guards nothing, whose
    module is gone, or whose name the module only reaches through another Treadle module, is stale.
    """
    stale = []
    for module, excepted in exceptions.items():
        for name in excepted:
            without = {**exceptions, module: {key: why for key, why in excepted.items() if key != name}}
            if module not in sources or name not in _imported_or_opened(sources[module]) or set(check_source(sources[module], module, without)[0]) <= set(
                check_source(sources[module], module, exceptions)[0]
            ):
                stale.append((module, name))
    return stale


def allowed_for(module: str) -> Counter:
    return Counter({(function, call): count for (m, function, call), (count, _) in ALLOWED_CALLS.items() if m == module})


def judge_module(source: str, module: str) -> list[str]:
    """Everything wrong with one shell module: its problems, and each wrapped call not matching the list exactly."""
    problems, found = check_source(source, module)
    allowed = allowed_for(module)
    for key in sorted(set(found) | set(allowed)):
        if found[key] != allowed[key]:
            function, call = key
            problems.append(
                f"{module} {function}: {found[key]} call(s) of {call}, {allowed[key]} allowed; each needs an entry "
                f"in ALLOWED_CALLS (section allowed_calls of {data_file_of(module)}) with its reason, also when the receiver is not a path"
            )
    return problems


EVERY_EXCEPTION = {name: "a planted reason" for name in sorted({m.split(".")[0] for m in GUARDED_IMPORTS} | {"open"})}


def except_everything_for_the_planted_module(case: unittest.TestCase) -> None:
    """These tests are about the calls judged inside a module with every exception."""
    MODULE_EXCEPTIONS["treadle.shell.planted"] = EVERY_EXCEPTION
    case.addCleanup(MODULE_EXCEPTIONS.pop, "treadle.shell.planted", None)


class TheCheckFails(unittest.TestCase):
    def setUp(self):
        except_everything_for_the_planted_module(self)

    def problems(self, source: str, module: str = "treadle.shell.planted") -> list[str]:
        return judge_module(source, module)

    def test_a_clean_module_passes(self):
        self.assertEqual(self.problems("import os\nfrom pathlib import Path\n\ndef f(p):\n    return os.getpid(), Path(p).name\n"), [])

    def test_a_wrapped_os_call_fails(self):
        for call in ("os.open(p, 0)", "os.mkdir(p)", "os.rmdir(p)", "os.unlink(p)", "os.listdir(p)", "os.lstat(p)",
                     "os.chmod(p, 0)", "os.walk(p)", "os.path.realpath(p)", "os.path.lexists(p)"):
            with self.subTest(call):
                self.assertTrue(self.problems(f"import os\n\ndef f(p):\n    {call}\n"), call)

    def test_a_renamed_import_is_seen(self):
        self.assertTrue(self.problems("import os as o\n\ndef f(p):\n    o.open(p, 0)\n"))
        self.assertTrue(self.problems("import os.path as osp\n\ndef f(p):\n    osp.realpath(p)\n"))
        self.assertTrue(self.problems("from os import path as pth\n\ndef f(p):\n    pth.lexists(p)\n"))

    def test_a_name_imported_from_a_module_is_seen(self):
        problems = self.problems("from os import open as op\n\ndef f(p):\n    op(p, 0)\n")
        self.assertTrue(any("imports os.open by name" in p for p in problems), problems)
        self.assertTrue(self.problems("from os import mkdir\n"))
        self.assertTrue(self.problems("from os import *\n"))

    def test_a_banned_module_fails_on_any_name(self):
        for use in ("shutil.rmtree(p)", "shutil.copytree(p, p)", "tempfile.mkdtemp()", "fcntl.flock(1, 2)", "tempfile.TemporaryDirectory()"):
            module = use.split(".")[0]
            with self.subTest(use):
                self.assertTrue(self.problems(f"import {module}\n\ndef f(p):\n    {use}\n"), use)

    def test_the_built_in_open_fails(self):
        self.assertTrue(self.problems("def f(p):\n    open(p)\n"))
        self.assertTrue(self.problems("def f(p):\n    with open(p, 'w') as h:\n        h.write('x')\n"))

    def test_a_path_method_fails_whatever_it_is_called_on(self):
        for method in ("mkdir", "unlink", "rmdir", "read_text", "write_text", "read_bytes", "open", "iterdir", "is_dir",
                       "is_file", "is_symlink", "exists", "stat", "lstat", "chmod", "rename", "resolve", "glob", "touch"):
            with self.subTest(method):
                self.assertTrue(self.problems(f"def f(p):\n    p.{method}()\n"), method)
                self.assertTrue(self.problems(f"from pathlib import Path\n\ndef f(p):\n    Path(p).{method}()\n"), method)

    def test_a_module_used_as_a_value_fails(self):
        self.assertTrue(self.problems("import os\n\ndef f():\n    fs = os\n    return fs\n"))
        self.assertTrue(self.problems("import os\n\ndef f(g):\n    g(os)\n"))
        self.assertTrue(self.problems("from os import path\n\ndef f(g):\n    g(path)\n"))
        self.assertTrue(self.problems("import os\n\ndef f(p):\n    op = os.open\n    op(p, 0)\n"))

    def test_a_standard_library_module_not_listed_fails(self):
        for source in ("import io\n", "import codecs\n", "import posix\n", "import glob\n", "import importlib\n",
                       "import ctypes\n", "from io import open\n", "import builtins\n", "from importlib import import_module\n"):
            with self.subTest(source):
                self.assertTrue(any("not on the allow-list" in p for p in self.problems(source)), source)

    def test_a_name_read_by_text_fails(self):
        for use in ("getattr(os, 'open')", "eval('1')", "exec('1')", "__import__('os')", "globals()", "vars(os)", "setattr(os, 'x', 1)"):
            with self.subTest(use):
                self.assertTrue(self.problems(f"import os\n\ndef f():\n    {use}\n"), use)

    def test_a_dunder_door_fails(self):
        self.assertTrue(self.problems("def f(x):\n    return x.__class__.__subclasses__()\n"))
        self.assertTrue(self.problems("def f():\n    return __builtins__\n"))
        self.assertEqual(self.problems("class A:\n    def __init__(self):\n        self.n = __name__\n"), [])

    def test_a_standard_library_module_read_off_a_treadle_module_fails(self):
        self.assertTrue(self.problems("from treadle.shell import state_folder\n\ndef f(p):\n    state_folder.os.open(p, 0)\n"))
        self.assertTrue(self.problems("from treadle.shell.state_folder import os\n"))
        self.assertTrue(self.problems("from treadle.shell.state_folder import Path\n"))
        self.assertTrue(self.problems("import treadle.shell.place as p\n\ndef f():\n    p.shutil.rmtree('x')\n"))

    def test_a_relative_import_of_the_helper_is_judged_by_where_it_lands(self):
        self.assertEqual(self.problems("from . import state_folder\n\ndef f(p):\n    return state_folder.real_path(p)\n"), [])
        self.assertTrue(self.problems("from .state_folder import os\n"))

    def test_the_helper_itself_is_the_only_module_left_out(self):
        self.assertTrue(HELPER.exists())
        self.assertNotIn(HELPER, shell_modules())
        self.assertIn(SHELL / "place.py", shell_modules())

    def test_a_listed_call_passes_only_as_often_as_listed(self):
        key = ("treadle.shell.planted", "f", ".mkdir")
        self.addCleanup(ALLOWED_CALLS.pop, key, None)
        ALLOWED_CALLS[key] = (1, "a planted reason")
        self.assertEqual(self.problems("def f(p):\n    p.mkdir()\n"), [])
        self.assertTrue(self.problems("def f(p):\n    p.mkdir()\n    p.mkdir()\n"))  # a second call
        self.assertTrue(self.problems("def g(p):\n    p.mkdir()\n"))  # another function
        self.assertTrue(self.problems("def f(p):\n    p.rmdir()\n"))  # another call
        self.assertTrue(self.problems("def f(p):\n    return p\n"))  # an entry that matches no call is stale

    def test_a_method_in_a_class_is_named_with_its_class(self):
        self.assertTrue(any("C.m: 1 call(s) of .unlink" in p for p in self.problems("class C:\n    def m(self, p):\n        p.unlink()\n")))

    def test_a_problem_names_its_line(self):
        self.assertTrue(any(p.startswith("line 3:") for p in self.problems("import os\n\nx = os\n")))

    def test_a_module_that_is_not_python_fails_loudly(self):
        with self.assertRaises(SyntaxError):
            self.problems("def (:\n")


class TheRoutesAroundTheListsAreClosed(unittest.TestCase):
    """One planted module for each route found by review; each must fail for the reason named."""

    def setUp(self):
        except_everything_for_the_planted_module(self)

    def problems(self, source: str) -> list[str]:
        return judge_module(source, "treadle.shell.planted")

    def assertFailsWith(self, source: str, text: str) -> None:
        problems = self.problems(source)
        self.assertTrue(any(text in problem for problem in problems), (text, problems))

    def test_a_module_reached_as_an_attribute_of_an_allowed_module(self):
        for source, name in (
            ("import os\n\ndef f(p):\n    os.path.os.remove(p)\n", "os.path.os"),
            ("import os\n\ndef f(p, q):\n    os.path.os.replace(p, q)\n", "os.path.os"),
            ("import os\n\ndef f(p, q):\n    os.path.os.symlink(p, q)\n", "os.path.os"),
            ("import pathlib\n\ndef f(p):\n    pathlib.os.remove(p)\n", "pathlib.os"),
            ("import subprocess\n\ndef f(p, q):\n    subprocess.os.link(p, q)\n", "subprocess.os"),
            ("import contextlib\n\ndef f(p):\n    contextlib.os.remove(p)\n", "contextlib.os"),
            ("import os\n\ndef f(p):\n    os.sys.modules['os'].remove(p)\n", "os.sys"),
            ("import dataclasses\n\ndef f(p):\n    dataclasses.sys.modules['os'].remove(p)\n", "dataclasses.sys"),
            ("import shutil\n\ndef f(p):\n    shutil.os.remove(p)\n", "call(s) of shutil.os"),
        ):
            with self.subTest(source):
                self.assertFailsWith(source, name)

    def test_a_module_imported_by_name_from_an_allowed_module(self):
        for source, name in (
            ("from pathlib import os as o\n\ndef f(p):\n    o.remove(p)\n", "pathlib.os"),
            ("from subprocess import os\n\ndef f(p):\n    os.removedirs(p)\n", "subprocess.os"),
            ("from os import sys as s\n\ndef f(p):\n    s.modules['os'].remove(p)\n", "os.sys"),
            ("from os import system\n", "os.system"),
            ("from pathlib import PurePath\n", "pathlib.PurePath"),
        ):
            with self.subTest(source):
                self.assertFailsWith(source, name)

    def test_every_class_pattern_keyword_is_refused_whatever_its_name(self):
        for name in ("mkdir", "replace", "rename", "_delete", "os", "__class__", "anything", "x"):
            with self.subTest(name):
                source = f"from pathlib import Path\n\ndef f(p):\n    match Path(p):\n        case Path({name}=k):\n            k()\n"
                self.assertFailsWith(source, "class pattern with keywords")
        self.assertEqual(self.problems("def f(p):\n    match p:\n        case (a, b):\n            return a\n        case {'k': v}:\n            return v\n"), [])

    def test_os_functions_nobody_listed_fail(self):
        for name in ("lockf", "setxattr", "removexattr", "system", "posix_spawn", "posix_fallocate", "writev",
                     "copy_file_range", "popen", "execv", "getcwd"):
            with self.subTest(name):
                self.assertFailsWith(f"import os\n\ndef f(p):\n    os.{name}(p)\n", f"os.{name}, which is not on the allow-list")

    def test_a_path_method_added_in_newer_pythons_is_a_call(self):
        for method in ("move", "copy", "copy_into", "move_into", "is_junction", "is_socket", "is_fifo", "owner", "group", "walk"):
            with self.subTest(method):
                self.assertFailsWith(f"from pathlib import Path\n\ndef f(p, q):\n    Path(p).{method}(q)\n", f"call(s) of .{method}")

    def test_a_module_handed_out_by_an_object_fails(self):
        self.assertFailsWith("def f(p):\n    return p.parser.os\n", "hands out a module")
        self.assertFailsWith("def f(p):\n    return p.os\n", "hands out a module")

    def test_a_private_name_of_a_treadle_module_is_refused(self):
        self.assertFailsWith("from treadle.shell import state_folder\n\ndef f(fd):\n    state_folder._open_below(fd, '..', True)\n", "private")
        self.assertFailsWith("from treadle.shell.state_folder import _remove_entry\n", "starts with _")
        self.assertFailsWith("from treadle.shell.state_folder import _remove_entry as r\n\ndef f():\n    r(1, 'x', (1, 1))\n", "starts with _")
        self.assertFailsWith("import treadle.shell.place as p\n\ndef f():\n    p._git('x')\n", "private")
        self.assertEqual(self.problems("from treadle.shell import state_folder\n\ndef f(p):\n    return state_folder.real_path(p)\n"), [])

    def test_a_method_read_off_a_name_a_treadle_module_imported_is_judged(self):
        for source in ("from treadle.shell import state_folder\n\ndef f(p):\n    state_folder.Path.unlink(p)\n",
                       "from treadle.shell import shuttle\n\ndef f(p):\n    shuttle.Path.mkdir(p)\n",
                       "import treadle.shell.place as pl\n\ndef f(p):\n    pl.Path(p).unlink()\n"):
            with self.subTest(source):
                self.assertTrue(any("call(s) of ." in p for p in self.problems(source)), source)

    def test_a_private_attribute_of_another_object_is_listed_not_free(self):
        for source in ("from pathlib import Path\n\ndef f(p):\n    Path(p)._delete()\n",
                       "from pathlib import Path\n\ndef f(p, q):\n    Path(q)._copy_from(Path(p))\n",
                       ):
            with self.subTest(source):
                self.assertFailsWith(source, "call(s) of ._")
        self.assertEqual(self.problems("class C:\n    def f(self):\n        return self._x\n    @classmethod\n    def g(cls):\n        return cls._y\n"), [])

    def test_every_use_of_replace_is_counted_whatever_its_shape(self):
        for source in ("from pathlib import Path\n\ndef f(p, q):\n    Path(p).replace(target=q)\n",
                       "from pathlib import Path\n\ndef f(p, q):\n    Path(p).replace(*[q])\n",
                       "from pathlib import Path\n\ndef f(p, q):\n    rep = Path.replace\n    rep(Path(p), q)\n",
                       "from pathlib import Path\n\ndef f(p, q):\n    Path.replace(Path(p), q)\n",
                       "from treadle.shell import state_folder\n\ndef f(p, q):\n    state_folder.Path.replace(state_folder.Path(p), q)\n",
                       "def f(p, q):\n    p.replace(q)\n",
                       "def f(s):\n    return s.replace('a', 'b')\n",
                       "def f(s):\n    return s.replace('a', 'b', 1)\n"):
            with self.subTest(source):
                self.assertFailsWith(source, "call(s) of .replace")

    def test_a_listed_replace_passes_as_any_listed_call_does(self):
        key = ("treadle.shell.planted", "f", ".replace")
        self.addCleanup(ALLOWED_CALLS.pop, key, None)
        ALLOWED_CALLS[key] = (1, "a planted reason: a string, not a path")
        self.assertEqual(self.problems("def f(s):\n    return s.replace('a', 'b')\n"), [])

    def test_self_and_cls_are_trusted_only_as_the_first_parameter_of_a_method(self):
        for source in (
            "from pathlib import Path\n\nclass P(Path):\n    def gone(self):\n        self._delete()\n",
            "from pathlib import Path\n\ndef f(p):\n    self = Path(p)\n    self._delete()\n",
            "def f(self):\n    self._delete()\n",
            "from pathlib import Path\n\ndef f(p):\n    (lambda self: self._delete())(Path(p))\n",
            "from pathlib import Path\n\ndef f(p):\n    for cls in [Path(p)]:\n        cls._delete()\n",
            "from pathlib import Path\n\ndef f(p):\n    with Path(p) as self:\n        self._delete()\n",
            "from pathlib import Path\n\ndef f(p):\n    try:\n        pass\n    except Exception as self:\n        pass\n",
            "from pathlib import Path\n\ndef f(p):\n    if (self := Path(p)):\n        self._delete()\n",
            "from pathlib import Path\n\ndef f(p):\n    return [self._delete() for self in [Path(p)]]\n",
            "class C:\n    def m(x, self):\n        return self._y\n",
            "class C:\n    def m(*self):\n        return 1\n",
            "class C:\n    def m(this, *, self=None):\n        return 1\n",
            "class C:\n    def m(self):\n        def inner(self):\n            return self._y\n        return inner\n",
            "class C:\n    def m(self):\n        self = 1\n",
            "class C:\n    def m(self):\n        import os as self\n",
            "class C:\n    def m(self):\n        def self(): pass\n",
            "class C:\n    def m(self):\n        match 1:\n            case x as self:\n                pass\n",
            "def f(p):\n    global self\n",
        ):
            with self.subTest(source):
                self.assertTrue(self.problems(source), source)

    def test_a_class_with_only_its_own_state_still_passes(self):
        source = ("class E(Exception):\n    def __init__(self, m):\n        super().__init__(m)\n        self._m = m\n"
                  "    @classmethod\n    def make(cls):\n        return cls._k\n"
                  "class F(E):\n    def go(self):\n        return self._m\n")
        self.assertEqual(self.problems(source), [])

    def test_a_class_with_a_base_from_outside_is_refused(self):
        for base, imports in (
            ("Path", "from pathlib import Path\n"),
            ("pathlib.Path", "import pathlib\n"),
            ("pathlib.PurePath", "import pathlib\n"),
            ("os.PathLike", "import os\n"),
            ("io.IOBase", ""),
            ("shutil.Error", "import shutil\n"),
            ("tempfile.TemporaryDirectory", "import tempfile\n"),
            ("subprocess.Popen", "import subprocess\n"),
            ("json.JSONDecodeError", "import json\n"),
            ("state_folder.Path", "from treadle.shell import state_folder\n"),
            ("Path[str]", "from pathlib import Path\n"),
            ("make_base()", ""),
            ("dict", ""),
            ("list", ""),
            ("Unknown", ""),
        ):
            with self.subTest(base):
                source = f"{imports}\nclass P({base}):\n    def m(self):\n        return 1\n"
                self.assertTrue(any("base" in p for p in self.problems(source)), (base, self.problems(source)))

    def test_a_class_name_cannot_be_rebound_to_something_else(self):
        self.assertTrue(self.problems("from pathlib import Path\n\nclass A(Exception):\n    pass\n\nA = Path\n\nclass B(A):\n    def m(self):\n        self._delete()\n"))

    def test_a_metaclass_or_class_keyword_is_refused(self):
        self.assertTrue(self.problems("class A(metaclass=type):\n    pass\n"))

    def test_the_bases_that_are_allowed(self):
        source = ("from typing import Any\nimport typing\nfrom treadle.shell.ledger import LedgerError\n\n"
                  "class Local(Exception):\n    pass\n\nclass Child(LedgerError, Local):\n    pass\n\n"
                  "class Rec(typing.NamedTuple):\n    a: int\n\nclass Plain(object):\n    pass\n\nclass Err(ValueError):\n    pass\n")
        self.assertEqual(self.problems(source), [])

    def test_a_private_path_method_is_counted_on_every_receiver_self_and_cls_included(self):
        for name in sorted(PATH_PRIVATE_DISK):
            for source in (
                f"class C:\n    def m(self):\n        self.{name}()\n",
                f"class C:\n    @classmethod\n    def m(cls):\n        cls.{name}()\n",
                f"def f(p):\n    p.{name}()\n",
            ):
                with self.subTest(source):
                    self.assertFailsWith(source, f"call(s) of .{name}")

    def test_a_method_called_through_its_class_with_a_path_is_still_counted(self):
        source = "from pathlib import Path\n\nclass C:\n    def m(self):\n        self._delete()\n\ndef f(p):\n    C.m(Path(p))\n"
        self.assertFailsWith(source, "call(s) of ._delete")

    def test_a_static_method_has_no_self(self):
        self.assertFailsWith("class C:\n    @staticmethod\n    def m(self):\n        return self._y\n", "a static method has none")
        self.assertFailsWith("class C:\n    @staticmethod\n    def m(x, self):\n        return 1\n", "other than the first")
        self.assertFailsWith("import builtins\n\nclass C:\n    @builtins.staticmethod\n    def m(self):\n        return 1\n", "")
        self.assertEqual(self.problems("class C:\n    @staticmethod\n    def m(x):\n        return x\n"), [])

    def test_a_built_in_name_cannot_be_bound_again_in_any_form(self):
        for source in (
            "from pathlib import Path\n\nException = Path\n\nclass P(Exception):\n    pass\n",
            "from pathlib import Path\n\nobject = Path\n\nclass P(object):\n    pass\n",
            "def f(Exception, p):\n    class P(Exception):\n        pass\n",
            "from pathlib import Path\n\ndef f():\n    for ValueError in [Path]:\n        class P(ValueError):\n            pass\n",
            "from pathlib import Path\n\ndef f(p):\n    with Path(p) as Exception:\n        pass\n",
            "def f(p):\n    try:\n        pass\n    except OSError as Exception:\n        pass\n",
            "from pathlib import Path\n\ndef f(p):\n    if (Exception := Path(p)):\n        pass\n",
            "from pathlib import Path\n\ndef f(p):\n    return [Exception for Exception in [Path(p)]]\n",
            "from pathlib import Path as Exception\n",
            "import os as object\n",
            "def Exception():\n    pass\n",
            "class Exception:\n    pass\n",
            "def f(p):\n    match p:\n        case x as Exception:\n            pass\n",
            "def f():\n    global Exception\n",
            "def f(*Exception):\n    pass\n",
            "lam = lambda Exception: Exception\n",
        ):
            with self.subTest(source):
                self.assertTrue(self.problems(source), source)

    def test_a_class_name_cannot_be_shadowed_by_a_parameter_or_a_second_binding(self):
        for source in (
            "from pathlib import Path\n\nclass A(Exception):\n    pass\n\ndef f(A, p):\n    class P(A):\n        pass\n",
            "from pathlib import Path\n\nclass A(Exception):\n    pass\n\nclass B(A):\n    pass\n\ndef f(p):\n    for A in [Path]:\n        pass\n",
            "class A(Exception):\n    pass\n\nclass A(Exception):\n    pass\n",
            "class A(Exception):\n    pass\n\nclass B(A):\n    pass\n\nimport os as A\n",
            "class A(Exception):\n    class B(Exception):\n        pass\n",
        ):
            with self.subTest(source):
                self.assertTrue(self.problems(source), source)

    def test_an_imported_name_cannot_be_bound_again_in_any_form(self):
        for source in (
            "from typing import NamedTuple\nfrom pathlib import Path\n\nclass R(NamedTuple):\n    a: int\n\nNamedTuple = Path\n",
            "from typing import NamedTuple\nfrom pathlib import Path\n\ndef f(NamedTuple):\n    class R(NamedTuple):\n        pass\n",
            "import typing\nfrom pathlib import Path\n\nclass R(typing.NamedTuple):\n    a: int\n\ndef f():\n    for typing in [Path]:\n        pass\n",
        ):
            with self.subTest(source):
                self.assertTrue(self.problems(source), source)

    def test_ordinary_names_and_methods_named_like_built_ins_still_pass(self):
        source = ("class Ledger:\n    @classmethod\n    def open(cls, path):\n        return cls\n"
                  "    def write(self, message):\n        return message\n\n"
                  "def f(path, state, items):\n    result = [x for x in items]\n    return path, state, result\n")
        self.assertEqual(self.problems(source), [])

    def test_ordinary_code_that_reuses_a_built_in_or_imported_name_passes(self):
        for source in (
            "from dataclasses import dataclass\n\n@dataclass\nclass Step:\n    type: str\n    id: int\n    input: str\n    format: str\n",
            "from typing import NamedTuple\n\nclass Step(NamedTuple):\n    type: str\n    id: int\n    input: str\n    format: str\n",
            "def f(x):\n    input = x\n    return input\n",
            "def f(format):\n    return format\n",
            "def f(ids):\n    for id in ids:\n        pass\n    return [hash for hash in ids]\n",
            "def f(step):\n    type = step['type']\n    max = 3\n    filter = [type]\n    return max, filter, (lambda id: id)\n",
            "import json\n\ndef f(x):\n    json = x\n    return json\n",
            "def format(x):\n    return x\n",
        ):
            with self.subTest(source):
                self.assertEqual(self.problems(source), [])

    def test_a_module_is_still_a_value_when_the_name_is_bound_only_in_a_comprehension_or_another_function(self):
        for source in (
            "import json\n\ndef f(x):\n    y = [json for json in x]\n    return json\n",
            "import json\n\ndef f(x):\n    json = x\n\ndef g():\n    return json\n",
            "import json\n\ndef f(x):\n    global json\n    json = x\n    return json\n",
            "import json\n\ndef f(x):\n    return json\n",
        ):
            with self.subTest(source):
                self.assertFailsWith(source, "uses the module json as a value")

    def test_the_namedtuple_api_is_free_on_any_receiver(self):
        source = ("import typing\n\nclass R(typing.NamedTuple):\n    a: int\n\n"
                  "def f(r):\n    return r._replace(a=1), r._asdict(), R._fields, R._make([1]), R._field_defaults\n")
        self.assertEqual(self.problems(source), [])

    def test_the_names_that_are_allowed_are_used_and_exact(self):
        self.assertEqual(self.problems("import os\nimport os.path\n\ndef f(a):\n    return os.path.join(a, os.environ['X']), os.O_RDWR, os.getpid()\n"), [])
        self.assertEqual(self.problems("import signal\nimport subprocess\n\ndef f():\n    return signal.SIGTERM, subprocess.PIPE, subprocess.Popen\n"), [])
        self.assertFailsWith("import signal\n\ndef f(p):\n    signal.pthread_kill(p, 1)\n", "signal.pthread_kill")


class WhatAModuleMayImport(unittest.TestCase):
    def test_the_answer_for_each_module_and_import(self):
        for module, imports, refused in (
            ("treadle.shell.fresh", ["json", "subprocess", "treadle.core.ledger", "treadle"], []),
            ("treadle.shell.fresh", ["os", "os.path", "pathlib", "shutil", "tempfile", "fcntl", "open"],
             ["os", "os.path", "pathlib", "shutil", "tempfile", "fcntl", "open"]),
            ("treadle.shell.fresh", ["io", "posix", "builtins", "treadlex"], ["io", "posix", "builtins", "treadlex"]),
            ("treadle.shell.schema", ["pathlib", "json", "os"], ["pathlib", "os"]),
            ("treadle.shell.shuttle", ["os", "os.path", "pathlib", "open", "shutil"], ["open", "shutil"]),
            ("treadle.shell.ledger", ["fcntl", "open", "os", "pathlib", "tempfile"], ["tempfile"]),
        ):
            with self.subTest((module, imports)):
                self.assertEqual(refused_imports(module, imports, MODULE_EXCEPTIONS), refused)


class AModuleWithNoException(unittest.TestCase):
    def problems(self, source: str) -> list[str]:
        return judge_module(source, "treadle.shell.fresh")

    def test_each_route_the_reviews_found_is_refused(self):
        helper = "from treadle.shell import state_folder\n\n"
        for source in (
            "import os\n\ndef f(p):\n    os.path.os.remove(p)\n",
            "import pathlib\n\ndef f(p):\n    pathlib.os.remove(p)\n",
            "import subprocess\n\ndef f(p, q):\n    subprocess.os.link(p, q)\n",
            "import contextlib\n\ndef f(p):\n    contextlib.os.remove(p)\n",
            "import dataclasses\n\ndef f(p):\n    dataclasses.sys.modules['os'].remove(p)\n",
            "from subprocess import os\n",
            "from pathlib import os as o\n",
            "from os import sys\n",
            "from os import path\n",
            "import os\n\ndef f(p):\n    os.lockf(p, 0, 0)\n    os.system(p)\n",
            "import shutil\n\ndef f(p):\n    shutil.rmtree(p)\n",
            "def f(p):\n    open(p)\n",
            "def f(p):\n    o = open\n    o(p)\n",
            "from pathlib import Path\n\ndef f(p, q):\n    Path(p).move(q)\n",
            "from pathlib import Path\n\ndef f(p, q):\n    Path.replace(Path(p), q)\n",
            "from pathlib import Path\n\nclass P(Path):\n    def gone(self):\n        self._delete()\n",
            "from pathlib import Path\n\nException = Path\n\nclass P(Exception):\n    pass\n",
            "def f(p):\n    match p:\n        case object(unlink=u):\n            u()\n",
            "def f(p):\n    p._delete()\n",
            "class C:\n    def m(self):\n        self._copy_from(self)\n",
            "import shutil\n\ndef f(cb, key=lambda shutil: shutil):\n    cb(shutil)\n",
            helper + "def f(p):\n    state_folder.Path.unlink(p)\n",
            helper + "def f(p, q):\n    state_folder.Path.replace(state_folder.Path(p), q)\n",
            helper + "def f(p, q):\n    state_folder.Path(p).replace(q)\n",
            helper + "def f(p):\n    state_folder.os.open(p, 0)\n",
            helper + "def f(fd):\n    state_folder._open_below(fd, '..', True)\n",
            "from treadle.shell.state_folder import Path\n",
            "from treadle.shell.state_folder import _remove_entry\n",
            "def f(p):\n    return p.parser.os\n",
            "def f(p):\n    getattr(p, 'unlink')()\n",
        ):
            with self.subTest(source):
                self.assertTrue(self.problems(source), source)

    def test_a_plain_write_to_a_path_it_was_handed_is_refused(self):
        """Pins unchanged behaviour: these names were counted in every module before."""
        for method in sorted(BANNED_METHODS):
            with self.subTest(method):
                self.assertTrue(self.problems(f"def f(p):\n    p.{method}()\n"), method)

    def test_path_read_off_a_treadle_module_needs_the_pathlib_exception_whatever_else_is_excepted(self):
        source = "from treadle.shell import state_folder\n\ndef f(p):\n    return state_folder.Path(p)\n"
        for name in ("fcntl", "open", "os", "shutil", "tempfile"):
            with self.subTest(name), unittest.mock.patch.dict(MODULE_EXCEPTIONS, {"treadle.shell.fresh": {name: "a planted reason"}}):
                self.assertTrue(any("reaches treadle.shell.state_folder.Path" in p for p in self.problems(source)))
        with unittest.mock.patch.dict(MODULE_EXCEPTIONS, {"treadle.shell.fresh": {"pathlib": "a planted reason"}}):
            self.assertEqual(self.problems(source), [])

    def test_ordinary_code_passes(self):
        """Pins unchanged behaviour: these passed before."""
        for source in (
            "from dataclasses import dataclass\n\n@dataclass\nclass Step:\n    type: str\n    id: int\n    input: str\n",
            "import json\nimport subprocess\n\ndef f(x):\n    subprocess.run(['git'])\n    return json.dumps(x)\n",
        ):
            with self.subTest(source):
                self.assertEqual(self.problems(source), [])

    def test_an_ordinary_call_with_a_shared_name_needs_an_entry_and_the_message_says_so(self):
        """Pins unchanged behaviour: these were counted before."""
        for source, call in (
            ("from treadle.shell.ledger import Ledger\n\ndef f(a, b):\n    return Ledger.open(a, b)\n", ".open"),
            ("def f(text):\n    return text.replace('a', 'b')\n", ".replace"),
            ("def f(d):\n    return d.copy()\n", ".copy"),
        ):
            with self.subTest(call):
                problems = self.problems(source)
                self.assertTrue(any(f"call(s) of {call}" in p and "ALLOWED_CALLS" in p for p in problems), problems)
                key = ("treadle.shell.fresh", "f", call)
                with unittest.mock.patch.dict(ALLOWED_CALLS, {key: (1, "a planted reason: not a path")}):
                    self.assertEqual(self.problems(source), [])


class TheShellLeavesTheStateFolderToTheHelper(unittest.TestCase):
    def test_every_allowed_call_has_a_reason_and_a_real_module(self):
        modules = {dotted_of(path) for path in shell_modules()}
        for (module, function, call), (count, reason) in ALLOWED_CALLS.items():
            with self.subTest((module, function, call)):
                self.assertIn(module, modules)
                self.assertGreater(count, 0)
                self.assertGreater(len(reason.split()), 3, "give the reason this path is not under the state folder")

    def test_every_allowed_module_has_a_name_list_and_a_reason(self):
        self.assertEqual(set(ALLOWED_IMPORTS) | GUARDED_IMPORTS, set(ALLOWED_NAMES))
        self.assertFalse(set(ALLOWED_IMPORTS) & GUARDED_IMPORTS)

    def test_every_exception_has_a_reason_and_is_used_by_its_module(self):
        """Pins unchanged behaviour on the real table: it held no stale entry before."""
        sources = {dotted_of(path): path.read_text(encoding="utf-8") for path in shell_modules()}
        self.assertEqual(stale_exceptions(MODULE_EXCEPTIONS, sources), [])
        for module, excepted in MODULE_EXCEPTIONS.items():
            for name, reason in excepted.items():
                with self.subTest((module, name)):
                    self.assertGreater(len(reason.split()), 3)

    def test_every_private_name_of_path_on_this_python_is_banned_or_known_to_be_text_only(self):
        import pathlib

        private = {name for cls in (pathlib.Path, pathlib.PurePath) for name in dir(cls)
                   if name.startswith("_") and not name.startswith("__")}
        unknown = private - PATH_PRIVATE_DISK - PATH_PRIVATE_TEXT
        self.assertEqual(unknown, set(), "a private name of Path nobody has judged: add it to PATH_PRIVATE_DISK or PATH_PRIVATE_TEXT")
        self.assertFalse(PATH_PRIVATE_DISK & PATH_PRIVATE_TEXT)
        self.assertLessEqual(PATH_PRIVATE_DISK, BANNED_METHODS)

    def test_the_namedtuple_api_names_are_none_of_paths(self):
        import pathlib

        names = {name for cls in (pathlib.Path, pathlib.PurePath) for name in dir(cls)}
        self.assertEqual(NAMEDTUPLE_API & names, set())
        self.assertFalse(NAMEDTUPLE_API & BANNED_METHODS)

    def test_every_allowed_import_has_a_reason(self):
        for name, reason in ALLOWED_IMPORTS.items():
            with self.subTest(name):
                self.assertTrue(reason)
                self.assertIn(name.split(".")[0], STDLIB)

    def test_every_shell_module_but_the_helper_passes_with_exactly_the_listed_calls(self):
        paths = shell_modules()
        self.assertGreater(len(paths), 4)
        problems = []
        for path in paths:
            module = dotted_of(path)
            problems += [f"{path.name}: {p}" for p in judge_module(path.read_text(encoding="utf-8"), module)]
        self.assertEqual(problems, [], "\n".join(problems))


class AStaleException(unittest.TestCase):
    def stale(self, source: str, name: str) -> list[tuple[str, str]]:
        return stale_exceptions({"treadle.shell.planted": {name: "a planted reason"}}, {"treadle.shell.planted": source})

    def test_a_module_that_no_longer_needs_the_import_fails(self):
        for name in ("fcntl", "open", "os", "pathlib", "shutil", "tempfile"):
            with self.subTest(name):
                self.assertEqual(self.stale("import json\n", name), [("treadle.shell.planted", name)])

    def test_a_name_reached_only_through_a_treadle_module_is_not_a_use(self):
        helper = "from treadle.shell import state_folder\n\n"
        for use in ("def f(p):\n    return state_folder.Path(p)\n", "def f(p: state_folder.Path):\n    return p\n"):
            with self.subTest(use):
                self.assertTrue(self.stale(helper + use, "pathlib"))

    def test_a_key_that_guards_nothing_fails(self):
        for source, name in (("import re\n", "re"), ("import json\n", "json"), ("import os.path\n", "os.path")):
            with self.subTest(name):
                self.assertEqual(self.stale(source, name), [("treadle.shell.planted", name)])

    def test_an_entry_for_a_module_that_does_not_exist_fails(self):
        self.assertEqual(stale_exceptions({"treadle.shell.gone": {"os": "a planted reason"}}, {}),
                         [("treadle.shell.gone", "os")])

    def test_a_name_merely_spelled_like_the_entry_is_not_a_use(self):
        self.assertTrue(self.stale("def f(pathlib):\n    return pathlib\n", "pathlib"))
        self.assertTrue(self.stale("from treadle.shell import os\n", "os"))

    def test_an_entry_the_module_needs_is_not_stale(self):
        for source, name in (
            ("import os\n", "os"),
            ("import os.path\n", "os"),
            ("from pathlib import Path\n\ndef f(p: Path):\n    return p\n", "pathlib"),  # annotations only: still a use
            ("def f(p):\n    open(p)\n", "open"),
        ):
            with self.subTest((source, name)):
                self.assertEqual(self.stale(source, name), [])


class TheDataFolderIsRefusedWhenItIsNotWhatTheLoaderExpects(unittest.TestCase):
    MODULES = {"treadle.shell.here"}
    GOOD = b'{"module_exceptions": {"os": "a planted reason"}, "allowed_calls": {"f": {"os.open": {"count": 1, "reason": "a planted reason"}}}}'

    def refused(self, files: dict) -> str:
        with self.assertRaises(GuardDataError) as caught:
            parse_guard_data(files, self.MODULES)
        return str(caught.exception)

    def test_a_good_file_loads_into_the_shape_of_the_two_lists(self):
        """Pins the shape the rest of the test reads."""
        exceptions, calls = parse_guard_data({"treadle.shell.here.json": self.GOOD}, self.MODULES)
        self.assertEqual(exceptions, {"treadle.shell.here": {"os": "a planted reason"}})
        self.assertEqual(calls, {("treadle.shell.here", "f", "os.open"): (1, "a planted reason")})

    def test_a_section_may_be_absent_and_a_module_may_have_no_file(self):
        """Pins the shape: a module with no entry has none."""
        self.assertEqual(parse_guard_data({"treadle.shell.here.json": b'{"allowed_calls": {}}'}, self.MODULES), ({}, {}))
        self.assertEqual(parse_guard_data({}, self.MODULES), ({}, {}))

    def test_a_file_for_a_module_that_does_not_exist_is_refused_also_when_it_holds_no_entries(self):
        for content in (self.GOOD, b"{}", b'{"module_exceptions": {}, "allowed_calls": {}}'):
            with self.subTest(content):
                message = self.refused({"treadle.shell.gone.json": content})
                self.assertIn("treadle.shell.gone.json", message)
                self.assertIn("not the file of a shell module", message)

    def test_a_file_not_named_for_a_module_is_refused(self):
        for name in ("treadle.shell.here.txt", "treadle.shell.here", "notes.json", "here.json"):
            with self.subTest(name):
                self.assertIn("not the file of a shell module", self.refused({name: self.GOOD}))

    def test_an_entry_that_is_not_a_plain_file_is_refused(self):
        self.assertIn("not a plain file", self.refused({"treadle.shell.here.json": None}))

    def test_a_file_that_is_not_valid_json_is_refused_naming_the_file(self):
        for content in (b"", b"{", b"{'a': 1}", b'{"module_exceptions": {}} trailing', b"\xff\xfe", b'{"allowed_calls": NaN}'):
            with self.subTest(content):
                self.assertIn("treadle.shell.here.json", self.refused({"treadle.shell.here.json": content}))

    def test_a_key_written_twice_is_refused(self):
        twice = b'{"module_exceptions": {"os": "one reason here", "os": "another reason here"}}'
        self.assertIn("written twice", self.refused({"treadle.shell.here.json": twice}))
        self.assertIn("written twice", self.refused({"treadle.shell.here.json": b'{"allowed_calls": {}, "allowed_calls": {}}'}))

    def test_an_unknown_section_is_refused(self):
        for content in (b'{"exceptions": {}}', b'{"module_exceptions": {}, "notes": []}'):
            with self.subTest(content):
                self.assertIn("unknown section", self.refused({"treadle.shell.here.json": content}))

    def test_a_wrongly_shaped_entry_is_refused(self):
        bad = {
            "not an object": b"[]",
            "section not an object": b'{"module_exceptions": []}',
            "an exception name that guards nothing": b'{"module_exceptions": {"json": "a planted reason"}}',
            "an exception reason that is not text": b'{"module_exceptions": {"os": 3}}',
            "an exception reason that is empty": b'{"module_exceptions": {"os": " "}}',
            "a function that is not an object": b'{"allowed_calls": {"f": []}}',
            "a call that is not an object": b'{"allowed_calls": {"f": {"os.open": [1, "a planted reason"]}}}',
            "a call with a key too few": b'{"allowed_calls": {"f": {"os.open": {"count": 1}}}}',
            "a call with a key too many": b'{"allowed_calls": {"f": {"os.open": {"count": 1, "reason": "a planted reason", "n": 1}}}}',
            "a count of zero": b'{"allowed_calls": {"f": {"os.open": {"count": 0, "reason": "a planted reason"}}}}',
            "a count that is a bool": b'{"allowed_calls": {"f": {"os.open": {"count": true, "reason": "a planted reason"}}}}',
            "a count that is text": b'{"allowed_calls": {"f": {"os.open": {"count": "1", "reason": "a planted reason"}}}}',
            "a reason that is not text": b'{"allowed_calls": {"f": {"os.open": {"count": 1, "reason": null}}}}',
            "an empty function name": b'{"allowed_calls": {"": {"os.open": {"count": 1, "reason": "a planted reason"}}}}',
        }
        for what, content in bad.items():
            with self.subTest(what):
                self.assertIn("treadle.shell.here.json", self.refused({"treadle.shell.here.json": content}))

    def test_a_refusal_names_the_file_where_a_new_entry_goes(self):
        self.assertEqual(data_file_of("treadle.shell.here"), "tests/by_value/shell_guard_data/treadle.shell.here.json")
        problems = judge_module("import os\n", "treadle.shell.fresh")
        self.assertTrue(any("MODULE_EXCEPTIONS" in p and data_file_of("treadle.shell.fresh") in p for p in problems), problems)
        problems = judge_module("def f(d):\n    return d.copy()\n", "treadle.shell.fresh")
        self.assertTrue(any("ALLOWED_CALLS" in p and data_file_of("treadle.shell.fresh") in p for p in problems), problems)


class TheRealDataFolder(unittest.TestCase):
    def test_every_file_in_it_is_the_plain_file_of_a_shell_module(self):
        """Pins unchanged behaviour on the real folder: the import already refused anything else."""
        names = {path.name for path in GUARD_DATA.iterdir()}
        self.assertEqual(names, {f"{dotted_of(path)}.json" for path in shell_modules()} & names)
        self.assertTrue(names)


if __name__ == "__main__":
    unittest.main()
