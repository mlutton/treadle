"""Every module under the repository's core folder is free of effects: a check of its source, read with `ast`.

This file is copied from one source and is not edited in place; a change goes to the source and is
copied out again, so every repository holds identical bytes. What differs between repositories is
the data file beside it, `core_check_data.json`. Wire it into the repository's check command as a
stage that runs this file's tests (`python -m unittest discover -s <its folder> -p
test_the_core_has_no_effects.py`).

Where a module sits is its classification: the core is the folder named in the data file and its
sub-folders. The data says what a core module may use; anything not on it fails, so a new import or
a new name fails until someone adds it to the data file, on purpose. No module is excused: there is
no baseline of exceptions, and a core module that cannot pass is changed, or its effect moves to the
shell.

The data file is JSON, a single object with exactly these keys (a missing, extra or malformed key
refuses the whole run; `core_folder` is what a reviewer checks names the whole core):

- `root`: the repository root, as a path relative to the folder that holds the data file, with `/`
  (`../..` for a check in `tests/by_value/`). It is fixed, never searched for: the check resolves it
  once and looks nowhere else, so a folder of the same name elsewhere (a fixture under `tests/`, a
  copy above the repository) cannot stand in for the real core. It must be a folder that exists and holds the data file's folder, and
  no part of the path may be a symbolic link.
- `core_folder`: the core's folder from the root, with `/`, and at least two parts, such as
  `pkg/core`. It must be a folder under the root (no symbolic link in it). The core's
  package is the same path with dots (`pkg.core`), and the root package is its first part (`pkg`).
- `core_modules`: the list of core modules the walk must find, each a path relative to the core
  folder, such as `ledger.py` or `sub/x.py`. The run is refused when any is missing from the walk
  (a core module moved out of the folder must not make the check weaker without a change here); the
  walk may find more.

- `allowed_names`: an object from each standard library module a core module may import to the list
  of names of it that may be used.
- `builtins_allowed`: the list of built-in names a core module may use.
- `dunder_exceptions`: an object from each dunder name a core module may use to its reason.
- `private_exceptions`: an object from each other use of a name that starts with `_` to its reason
  (documentation only; the check's own rule for these is fixed).

The run is also refused when the data file is a symbolic link, and when anything under the core folder
is not on the walk's allow list. Let through: regular `.py` files named as Python names; folders that
are not links, named as Python names; `__pycache__` folders that hold only regular cache files
`<stem>.<tag>.pyc` (such as `a.cpython-312.pyc`, or with `.opt-1` or `.opt-2`) and no folder. Everything
else is refused, one line naming it: a link at any depth (the walk does not enter a linked folder, yet
Python imports its modules as core modules), an extension module (`.so`, `.pyd`), a `.pyc` anywhere
else or named as a module (Python imports it, and the check cannot read it), any other file. An import
whose module path has a part that starts with `_` (`from .__pycache__ import x`) is refused too, unless
the module is a key of `allowed_names`.

Add a name to `allowed_names` only after asking: does it read the disk, the clock, the environment
or a process, return a module or an object that does, or read an attribute, a frame or a module's
namespace, or evaluate a name, from text? Add a built-in only the same way.

A core module may:

- import a standard library module only if it is a key of `allowed_names`, and use only the names
  listed for it: `from m import n` passes when `n` is listed for `m`, and `import m` passes when
  every use is `m.n` with `n` listed and nothing after it in the chain (so `json.codecs.open`,
  `dataclasses.sys` and `typing.get_type_hints` fail, though each module is allowed);
- import other modules of the core package, and use what they define, but not the standard library
  modules they import themselves (`alpha.json.codecs` fails: a module name read off a core module,
  and so does `from pkg.core.alpha import json`);
- not use any `pkg.` chain or import that leaves the core package (the shell, or a flat module);
- not use a core module as a value (assigned, passed, put in a container, returned): only
  `module.name` passes, as for the standard library;
- not use a frame or generator attribute (`FRAME_ATTRIBUTES`), as an attribute or as a keyword of a
  `match` class pattern;
- not use an attribute or name that starts with `_`, with these exceptions: a single underscore
  on `self` or `cls` (a class's own private state), a bare name with one leading underscore (a
  module's own private helper, which is its own binding), and the dunders in `dunder_exceptions`;
- use a built-in name only if it is in `builtins_allowed` (`type` with one argument only), whether
  used, assigned or taken as a parameter;
- import only at the top of the module, as plain statements (not in a function, a class, `if`,
  `try` or `with`), and never with `as`;
- import a name from a core module only if that module defines it: a name it imported itself is
  refused, so import it from where it is defined.

What the check does not claim. It judges what a core module imports and names, never what its code
does with an object it is handed. A core function given a `Path` that calls `path.read_text()`, or
given a callable that runs a command, or a hook for `json.loads` or a `default_factory`, passes: no
import or name of the effect appears in the core. What a reviewer looks for is exactly that: a core
function that calls a method on a handed-in object whose result depends on the world (the disk, a
process, the clock, the environment, a lock), or that hands such an object on. The shell hands the
core values and plans, never an object that reaches the world. Also not claimed, because none of it
reaches outside the process: text built from attributes by `str.format`, and changing an allowed
module's own attributes (`json.loads = ...`). `type` is allowed only as a one-argument call by name;
a call that returns `type` (`type(object)(...)`) can still make a class, which reaches nothing
outside the process. What is closed, and tested by planted sources: the reach through an allowed
module, a core module's own imports (a name it imported itself cannot be imported from it, and no
import is renamed or made below the top of a module), a built-in not on `builtins_allowed`, dunder
and underscore attributes, frame and generator attributes, class-pattern keywords, and chains from
the root package that leave the core. The first gap, an effect made through an object handed in, is
a known gap: imports and names cannot see it.
Also not claimed: a `.pyc` made on purpose for a real module (an unchecked-hash file, or a forged
header, in `__pycache__`) runs in place of that module's source and is not read; it needs bytecode
compiled from other source, which an ordinary run does not produce.

Every core file is read as bytes and judged as Python will run it, so a reviewer can read the core as it
is written: a file is refused when it declares a source encoding (PEP 263, a `coding:` or `coding=`
comment on its first line, or its second when the first holds only a comment or nothing) other than
UTF-8 or a name Python treats as UTF-8 (`utf-8`, `utf8`, `UTF-8`), and when its bytes are not valid
UTF-8. A file that opens with a UTF-8 byte order mark is let through, as Python lets it through. Text
under another encoding could hide an import from the check that Python still runs (`# coding: utf-7`
turns `+AAo-` into a line break). One line names the file and the fix.

`check_source` is the checking logic: source text, a module's dotted name and the rules in, a list
of problems out. The tests of the check feed it planted modules judged by a fixed table inside this
file (`TEST_RULES`), never the repository's data file; the last tests read the data file and walk
the real core. These tests read source text and start no process.
"""

import ast
import builtins
import codecs
import json
import os
import re
import stat
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path

DATA_FILE_NAME = "core_check_data.json"
DATA_KEYS = frozenset({"root", "core_folder", "core_modules", "allowed_names", "builtins_allowed", "dunder_exceptions", "private_exceptions"})

# Attributes that reach a frame, and through it every local and global of the call stack.
FRAME_ATTRIBUTES = frozenset(
    {
        "gi_frame", "cr_frame", "ag_frame", "tb_frame", "tb_next", "f_back", "f_locals", "f_globals",
        "f_builtins", "f_code", "gi_code", "cr_code", "ag_code", "gi_yieldfrom", "cr_await", "ag_await",
    }
)

# `license`, `credits`, `copyright`, `help`, `exit` and `quit` are added by the `site` module, so they are
# absent from `dir(builtins)` under `python3 -S`; they are listed here so the check holds either way.
BUILTIN_NAMES = frozenset(dir(builtins)) | {"license", "credits", "copyright", "help", "exit", "quit"}


@dataclass(frozen=True)
class Rules:
    """What the check judges by: one repository's data, or the fixed table the self-tests use."""

    core_package: str  # dotted, such as "pkg.core"
    allowed_names: dict  # standard library module -> frozenset of the names of it that may be used
    builtins_allowed: frozenset
    dunder_exceptions: dict  # dunder name -> reason
    private_exceptions: dict  # use -> reason
    core_module_names: frozenset  # the stems of the core's modules

    @property
    def root_package(self) -> str:
        return self.core_package.split(".")[0]

    @property
    def core_tail(self) -> list[str]:
        """The parts of the core package after the root package."""
        return self.core_package.split(".")[1:]

    @property
    def world_modules(self) -> frozenset:
        """Module names that may not be read off a core module, or imported as a name from one (the
        table of what each core module imported is the exact rule; this is the backstop for a module
        not in the table). It holds every standard library module name, so an ordinary name that
        shares one (`copy`, `types`) is refused by it: the refusal says what to do, and a name that
        is no door to a module is renamed."""
        return frozenset(sys.stdlib_module_names) | {self.root_package} | self.core_module_names


def read_object(text: str) -> dict:
    """The data file's object; ValueError, naming the fault and the fix, when it is not exactly the keys."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"{DATA_FILE_NAME} is not JSON ({error}); fix the file") from error
    if not isinstance(data, dict) or set(data) != DATA_KEYS:
        raise ValueError(f"{DATA_FILE_NAME} must be an object with exactly the keys {sorted(DATA_KEYS)}; add or remove keys")
    return data


def is_relative_path(text: object, allow_up: bool) -> bool:
    """Whether `text` is a non-empty `/` path with no empty part, not absolute; `..` parts only if `allow_up`."""
    if not isinstance(text, str) or not text or "\\" in text:
        return False
    parts = text.split("/")
    return all(part and (allow_up or part != "..") for part in parts)


def parse_layout(data: dict) -> tuple[str, tuple[str, ...]]:
    """The root and the listed core modules from the data's object; ValueError for a malformed value."""
    if not is_relative_path(data["root"], allow_up=True):
        raise ValueError("root must be a relative path with /, such as ../.. (from the data file's folder to the repository root)")
    listed = data["core_modules"]
    if (
        not isinstance(listed, list)
        or not listed
        or not all(is_relative_path(m, allow_up=False) and m.endswith(".py") for m in listed)
    ):
        raise ValueError("core_modules must be a non-empty list of paths ending in .py, relative to the core folder, such as ledger.py")
    return data["root"], tuple(listed)


def parse_data(text: str, core_module_names: frozenset) -> Rules:
    """The rules a data file's text says; ValueError, naming the fault, for anything else."""
    data = read_object(text)
    parse_layout(data)
    folder = data["core_folder"]
    parts = folder.split("/") if isinstance(folder, str) else []
    if len(parts) < 2 or not all(part.isidentifier() for part in parts):
        raise ValueError("core_folder must be a path of at least two parts, each a Python name, such as pkg/core")
    allowed = data["allowed_names"]
    if not isinstance(allowed, dict) or not all(
        isinstance(names, list) and all(isinstance(n, str) for n in names) for names in allowed.values()
    ):
        raise ValueError("allowed_names must be an object from a module to a list of names")
    builtin_list = data["builtins_allowed"]
    if not isinstance(builtin_list, list) or not all(isinstance(n, str) for n in builtin_list):
        raise ValueError("builtins_allowed must be a list of names")
    for key in ("dunder_exceptions", "private_exceptions"):
        table = data[key]
        if not isinstance(table, dict) or not all(isinstance(r, str) and r for r in table.values()):
            raise ValueError(f"{key} must be an object from a use to its reason, no reason empty")
    return Rules(
        core_package=".".join(parts),
        allowed_names={module: frozenset(names) for module, names in allowed.items()},
        builtins_allowed=frozenset(builtin_list),
        dunder_exceptions=dict(data["dunder_exceptions"]),
        private_exceptions=dict(data["private_exceptions"]),
        core_module_names=core_module_names,
    )


def lies_under(root: Path, path: Path) -> bool:
    """Whether `path` is strictly below `root`, both already resolved."""
    return path != root and root in path.parents


def holds(root: Path, here: Path) -> bool:
    """Whether the root is the folder of the check or a folder above it, both already resolved."""
    return root == here or root in here.parents


@dataclass(frozen=True)
class Entry:
    """One file or folder under the core, as the shell found it: a path relative to the core (with `/`),
    whether it is a symbolic link, and its kind (`file`, `dir`, `other`, or `unlistable` for a folder or
    entry that could not be listed or read), read without following a link."""

    path: str
    link: bool
    kind: str


CACHE_FILE = re.compile(r"[A-Za-z0-9_]+\.[a-z]+-[0-9]+(\.opt-[12])?\.pyc")


def _entry_problem(entry: Entry) -> tuple[str, str]:
    """Why the entry is refused and what to do, or two empty strings when it is let through."""
    parts = entry.path.split("/")
    name, parents = parts[-1], parts[:-1]
    if entry.kind == "unlistable":
        return "cannot be listed (Python can still import from it)", "make it readable"
    if entry.link:
        return "is a symbolic link", "remove the link"
    if "__pycache__" in parents:
        # Only a cache file directly in a __pycache__ folder; Python never imports one named <stem>.<tag>.pyc.
        if entry.kind == "file" and parents[-1] == "__pycache__" and CACHE_FILE.fullmatch(name) and name.split(".")[0].isidentifier():
            return "", ""
        return "is not a cache file (<stem>.<tag>.pyc) directly in a __pycache__ folder", "remove it"
    if entry.kind == "dir":
        return ("", "") if name.isidentifier() else ("is a folder whose name is not a Python name", "remove it")
    if entry.kind == "file" and name.endswith(".py") and name[:-3].isidentifier():
        return "", ""
    return "is not a Python module (a regular .py file named as a Python name)", "remove it"


def core_refusals(entries: list[Entry]) -> list[str]:
    """What under the core the check refuses, one line each, from the walk's entries. The walk lets
    through only what Python imports and the check reads: regular `.py` files named as Python names;
    folders that are not links, named as Python names; `__pycache__` folders holding only regular cache
    files `<stem>.<tag>.pyc`. Every other entry is refused (a link, which the walk does not enter yet
    Python imports through; an extension module; a `.pyc` Python would import as a module; any other
    file; a folder that cannot be listed). Names are shown with `!r`, so a name cannot split the line."""
    lines = []
    for entry in sorted(entries, key=lambda e: (e.path, e.kind)):
        why, fix = _entry_problem(entry)
        if why:
            lines.append(f"{entry.path!r} {why} in the core folder; {fix}")
    return lines


def list_entries(core: Path) -> list[Entry]:
    """Every file and folder under the core with its facts; links are not followed. What cannot be
    listed or read is an entry of kind `unlistable`, never skipped."""
    entries = []

    def unlistable(error: OSError) -> None:
        where = Path(error.filename) if error.filename else core
        entries.append(Entry(where.relative_to(core).as_posix() if where != core else ".", False, "unlistable"))

    for folder, names, files in os.walk(core, followlinks=False, onerror=unlistable):
        for name in [*names, *files]:
            path = Path(folder) / name
            relative = path.relative_to(core).as_posix()
            try:
                mode = path.lstat().st_mode
            except OSError:
                entries.append(Entry(relative, False, "unlistable"))
                continue
            kind = "dir" if stat.S_ISDIR(mode) else "file" if stat.S_ISREG(mode) else "other"
            entries.append(Entry(relative, stat.S_ISLNK(mode), kind))
    return entries


def is_linked(lexical: Path, resolved: Path) -> bool:
    """Whether resolving a path went anywhere other than where it is written (a symbolic link on it)."""
    return lexical != resolved


def missing_modules(listed: tuple[str, ...], found: frozenset) -> list[str]:
    """The listed core modules the walk did not find, sorted."""
    return sorted(set(listed) - found)


def core_modules(core: Path) -> list[Path]:
    return sorted(core.rglob("*.py"))


def core_names(modules: list[Path]) -> frozenset:
    return frozenset(path.stem for path in modules if path.stem != "__init__")


def folder_of(base: Path, relative: str, what: str) -> Path:
    """The existing folder `relative` from `base`, with no symbolic link on the way; ValueError otherwise."""
    lexical = Path(os.path.normpath(base / relative))
    resolved = lexical.resolve()
    if not resolved.is_dir():
        raise ValueError(f"{what} {relative} is not a folder (looked at {lexical}); fix the {what} key in {DATA_FILE_NAME}")
    if is_linked(lexical, resolved):
        raise ValueError(f"{what} {relative} passes through a symbolic link ({lexical} is {resolved}); name the real folder")
    return resolved


def load_real(here: Path) -> tuple[Rules, Path, list[Path]]:
    """The real rules, the repository root and the core's files, read from the data file in `here`.
    The root is `here` plus the data's `root` key, resolved once; nothing is searched for."""
    here = here.resolve()
    if (here / DATA_FILE_NAME).is_symlink():
        raise ValueError(f"{DATA_FILE_NAME} in {here} is a symbolic link; put the file itself beside the check")
    try:
        text = (here / DATA_FILE_NAME).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"{DATA_FILE_NAME} cannot be read in {here} ({error}); put the data file beside the check") from error
    data = read_object(text)
    root_key, listed = parse_layout(data)
    parse_data(text, frozenset())  # refuses a bad file with the fault named, before any folder is read
    root = folder_of(here, root_key, "root")
    if not holds(root, here):
        raise ValueError(f"root {root_key} is not a folder that holds this check ({here}); fix the root key")
    core = folder_of(root, data["core_folder"], "core_folder")
    refused = core_refusals(list_entries(core))
    if refused:
        raise ValueError(refused[0])
    modules = core_modules(core)
    found = frozenset(m.relative_to(core).as_posix() for m in modules)
    lost = missing_modules(listed, found)
    if lost:
        raise ValueError(f"core_modules lists {', '.join(lost)}, not found under {core}; restore the module or fix core_modules")
    return parse_data(text, core_names(modules)), root, modules


def dotted_of(path: Path, root: Path) -> tuple[str, bool]:
    """The module a file under the root is, and whether it is a package: pkg/core/m.py is pkg.core.m."""
    parts = list(path.relative_to(root).with_suffix("").parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts = parts[:-1]
    return ".".join(parts), is_package


def _from_base(node: ast.ImportFrom, module: str, is_package: bool) -> str:
    """The module a `from ... import` names, relative imports resolved against `module`."""
    base = node.module or ""
    if node.level:
        # level 1 is the package the module sits in; each more goes one up.
        here = module.split(".")
        keep = len(here) - node.level + (1 if is_package else 0)
        if keep < 1:
            raise ValueError(f"{module} imports above the package")
        base = ".".join(here[:keep] + ([node.module] if node.module else []))
    return base


def _in_core(rules: Rules, name: str) -> bool:
    return name == rules.core_package or name.startswith(rules.core_package + ".")


def _in_root(rules: Rules, name: str) -> bool:
    return name == rules.root_package or name.startswith(rules.root_package + ".")


# PEP 263: the first line, or the second when the first is blank or only a comment.
_BLANK_OR_COMMENT = re.compile(rb"[ \t\f]*(#.*)?")
_ENCODING_LINE = re.compile(rb"[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


def declared_encoding(raw: bytes) -> str | None:
    """The source encoding the bytes declare in the way Python reads it, or None when they declare none."""
    lines = raw.removeprefix(codecs.BOM_UTF8).splitlines()[:2]
    for number, line in enumerate(lines):
        found = _ENCODING_LINE.match(line)
        if found:
            return found.group(1).decode("ascii")
        if number == 0 and not _BLANK_OR_COMMENT.fullmatch(line):
            break
    return None


def is_utf8_name(name: str) -> bool:
    """Whether `name` is a name for UTF-8 (`utf-8`, `utf8`, `UTF-8`); an unknown name is not."""
    try:
        return codecs.lookup(name).name == "utf-8"
    except LookupError:
        return False


def source_text(raw: bytes) -> tuple[str, str, str]:
    """A core file's text, and why it is refused with what to do; the reason and fix are empty when it is let
    through. The file is judged by what Python will run: a declared encoding other than UTF-8, and bytes that
    are not valid UTF-8, are refused (the text is then empty). A leading byte order mark is let through and
    not part of the text. A name Python treats as UTF-8 only by a prefix rule (`utf-8-sig`, `utf-8-foo`) is
    refused too, on purpose: it errs toward refusing, and the fix is to write `utf-8`."""
    name = declared_encoding(raw)
    if name is not None and not is_utf8_name(name):
        return "", f"declares the source encoding {name!r}", "remove the coding line or change it to utf-8, and save the file as UTF-8"
    try:
        return raw.decode("utf-8-sig"), "", ""
    except UnicodeDecodeError as error:
        return "", f"is not valid UTF-8 ({error.reason} at byte {error.start})", "save the file as UTF-8"


def source_refusals(files: dict[str, bytes]) -> list[str]:
    """What the check refuses in the bytes of the core's files (name to bytes), one line each, sorted by name."""
    lines = []
    for name in sorted(files):
        _, why, fix = source_text(files[name])
        if why:
            lines.append(f"{name!r} {why}; {fix}")
    return lines


def imported_names(source: str) -> set[str]:
    """Every name a module binds by an import, at any depth."""
    return {
        (alias.asname or alias.name).split(".")[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }


def import_table(root: Path, texts: dict[Path, str]) -> dict[str, set[str]]:
    """For each real core module (dotted name), the names it binds by an import, from its text."""
    return {dotted_of(path, root)[0]: imported_names(text) for path, text in texts.items()}


def read_files(modules: list[Path]) -> dict[Path, bytes]:
    """The bytes of each core file. The shell reads; what they mean is decided by `source_text`."""
    return {path: path.read_bytes() for path in modules}


def _judge_imports(
    tree: ast.Module, module: str, is_package: bool, rules: Rules, table: dict[str, set[str]], problems: list[str]
) -> tuple[dict[str, str], dict[str, str]]:
    """Judge each import; return the names bound to a standard library module (name -> module) and
    the names bound to a core module (name -> its dotted name)."""
    core = rules.core_package
    world = rules.world_modules
    bound: dict[str, str] = {}
    from_core: dict[str, str] = {}
    top = {id(node) for node in tree.body}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if id(node) not in top:
            problems.append(f"line {node.lineno}: imports below the top of the module; import at the top, as a plain statement")
        if isinstance(node, ast.ImportFrom):
            written = [node.module] if node.module else []
        else:
            written = [alias.name for alias in node.names]
        for text in written:
            if any(part.startswith("_") for part in text.split(".")) and text not in rules.allowed_names:
                problems.append(f"line {node.lineno}: imports {text!r}, a module path with a part that starts with _; import from a public path")
        for alias in node.names:
            if alias.asname:
                problems.append(f"line {node.lineno}: imports {alias.name} as {alias.asname}; an import keeps its own name")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _in_core(rules, alias.name):
                    continue
                if alias.name in rules.allowed_names and "." not in alias.name:
                    bound[alias.name] = alias.name
                elif _in_root(rules, alias.name):
                    problems.append(f"line {node.lineno}: imports {alias.name}, which is outside {core}")
                else:
                    problems.append(f"line {node.lineno}: imports {alias.name}, which is not on the allow-list")
            continue
        base = _from_base(node, module, is_package)
        for alias in node.names:
            full = f"{base}.{alias.name}"
            if alias.name in world and _in_core(rules, base) and base != core:
                problems.append(f"line {node.lineno}: imports the module {full} as a name; import the module itself")
            elif alias.name.startswith("_"):
                problems.append(f"line {node.lineno}: imports {full}; a name that starts with _ is private to its module")
            elif alias.name == "*":
                problems.append(f"line {node.lineno}: imports * from {base}; name what is used")
            elif base in rules.allowed_names:
                if alias.name not in rules.allowed_names[base]:
                    problems.append(f"line {node.lineno}: imports {full}, which is not on the allow-list")
            elif base == core:
                if alias.name not in rules.core_module_names:
                    problems.append(f"line {node.lineno}: imports {full}, which is not a module of the core")
                from_core[alias.name] = full  # a core module
            elif _in_core(rules, base):
                if alias.name in table.get(base, set()):
                    problems.append(f"line {node.lineno}: imports {full}, which {base} imported itself; import it from where it is defined")
            elif _in_root(rules, base):
                problems.append(f"line {node.lineno}: imports {full}, which is outside {core}")
            else:
                problems.append(f"line {node.lineno}: imports {full}, which is not on the allow-list")
    return bound, from_core


def _dotted(node: ast.expr) -> str:
    """`a.b.c` for an attribute chain written on a plain name; empty when it starts on anything else."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else ""


def _judge_attribute(rules: Rules, attr: str, own: bool, line: str, problems: list[str]) -> None:
    """The rules for an attribute read, or a keyword of a class pattern, which reads one."""
    if attr in FRAME_ATTRIBUTES:
        problems.append(f"{line} uses .{attr}; a frame or generator attribute is refused")
    elif attr.startswith("__") and attr not in rules.dunder_exceptions:
        problems.append(f"{line} uses .{attr}; an attribute that starts with __ is refused")
    elif attr.startswith("_") and not attr.startswith("__") and not own:
        problems.append(f"{line} uses .{attr}; a private attribute is read only on self or cls")


def _judge_uses(
    tree: ast.AST, bound: dict[str, str], from_core: dict[str, str], rules: Rules, table: dict[str, set[str]], problems: list[str]
) -> None:
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    world = rules.world_modules
    for node in ast.walk(tree):
        line = f"line {getattr(node, 'lineno', 0)}:"
        if isinstance(node, ast.Name):
            if node.id in BUILTIN_NAMES and node.id not in rules.builtins_allowed:
                problems.append(f"{line} mentions {node.id}, a built-in that is not on the allow-list")
            elif node.id == "type":
                parent = parents.get(node)
                called = isinstance(parent, ast.Call) and parent.func is node
                if not (called and len(parent.args) == 1 and not parent.keywords and not isinstance(parent.args[0], ast.Starred)):
                    problems.append(f"{line} uses type other than as type(x) with one argument")
            elif node.id.startswith("__") and node.id not in rules.dunder_exceptions:
                problems.append(f"{line} mentions {node.id}; a name that starts with __ is refused")
            elif node.id in bound or node.id == rules.root_package:
                _judge_chain(node, parents, bound.get(node.id), rules, table, problems, line)
            elif node.id in from_core:
                parent = parents.get(node)
                if not (isinstance(parent, ast.Attribute) and parent.value is node):
                    problems.append(f"{line} uses the core module {node.id} as a value; use only {node.id}.name")
                elif parent.attr in world or parent.attr in table.get(from_core[node.id], set()):
                    problems.append(f"{line} reads {parent.attr}, which the core module {node.id} imported itself")
        elif isinstance(node, ast.arg) and node.arg in BUILTIN_NAMES and node.arg not in rules.builtins_allowed:
            problems.append(f"{line} mentions {node.arg}, a built-in that is not on the allow-list")
        elif isinstance(node, ast.Attribute):
            own = isinstance(node.value, ast.Name) and node.value.id in ("self", "cls")
            _judge_attribute(rules, node.attr, own, line, problems)
        elif isinstance(node, ast.MatchClass):
            for attr in node.kwd_attrs:
                _judge_attribute(rules, attr, False, line, problems)


def _judge_chain(
    name: ast.Name, parents: dict, module: str | None, rules: Rules, table: dict[str, set[str]], problems: list[str], line: str
) -> None:
    """A use of a name bound to a standard library module, or of the root package: judge the chain after it."""
    parent = parents.get(name)
    onward = isinstance(parent, ast.Attribute) and parent.value is name
    if module is None:  # the root package: the chain must go on into the core
        chain: list[str] = []
        node: ast.AST = name
        while isinstance(parents.get(node), ast.Attribute) and parents[node].value is node:
            node = parents[node]
            chain.append(node.attr)
        tail = rules.core_tail
        if chain[: len(tail)] != tail:
            problems.append(f"{line} reaches {_dotted(parent) if onward else name.id}, which is outside {rules.core_package}")
            return
        chain = chain[len(tail):]  # now: <module>.<name>...
        if len(chain) < 2:
            problems.append(f"{line} uses a core module as a value; use only module.name")
        elif chain[1] in rules.world_modules or chain[1] in table.get(f"{rules.core_package}.{chain[0]}", set()):
            problems.append(f"{line} reads {chain[1]}, which the core module {chain[0]} imported itself")
        return
    if not onward:
        problems.append(f"{line} uses the module {module} itself; use only its listed names")
    elif parent.attr not in rules.allowed_names[module]:
        problems.append(f"{line} uses {module}.{parent.attr}, which is not on the allow-list")
    elif isinstance(parents.get(parent), ast.Attribute) and parents[parent].value is parent:
        problems.append(f"{line} goes on past {module}.{parent.attr}; use only the listed name")


def check_source(
    source: str, module: str, rules: Rules, is_package: bool = False, table: dict[str, set[str]] | None = None
) -> list[str]:
    """Every way `source`, the module named `module`, is not free of effects; empty when it is.

    `table` says, for each core module, the names it binds by an import; the self-tests pass their
    own and the real run passes the real core's.
    """
    tree = ast.parse(source)
    problems: list[str] = []
    table = {} if table is None else table
    bound, from_core = _judge_imports(tree, module, is_package, rules, table, problems)
    _judge_uses(tree, bound, from_core, rules, table, problems)
    return problems


# The fixed table the self-tests judge planted sources by. It is not any repository's data: the
# names are made up, so a planted source means the same thing in every repository.
TEST_RULES = Rules(
    core_package="pkg.core",
    allowed_names={
        "collections.abc": frozenset({"Collection", "Iterable", "Mapping", "Sequence"}),
        "dataclasses": frozenset({"dataclass", "field"}),
        "hashlib": frozenset({"sha256"}),
        "json": frozenset({"JSONDecodeError", "dumps", "loads"}),
        "re": frozenset({"compile", "fullmatch"}),
        "typing": frozenset({"Any"}),
    },
    builtins_allowed=frozenset(
        {
            "Exception", "RecursionError", "TypeError", "ValueError",
            "all", "any", "bool", "bytes", "dict", "enumerate", "float", "frozenset", "int", "isinstance",
            "len", "list", "max", "object", "ord", "property", "round", "set", "sorted", "str", "super",
            "tuple", "type",
        }
    ),  # fmt: skip
    dunder_exceptions={"__init__": "an error class calls super().__init__", "__name__": "the name of a type"},
    private_exceptions={"self._x, cls._x": "a class reads its own private state"},
    core_module_names=frozenset({"alpha", "beta", "gamma"}),
)


class TheCheckFails(unittest.TestCase):
    """Tests of the check itself: a module with one planted fault fails, a clean one passes."""

    def problems(self, source: str, module: str = "pkg.core.planted") -> list[str]:
        return check_source(source, module, TEST_RULES)

    def fails(self, source: str, said: str | None = None) -> None:
        found = self.problems(source + "\n")
        self.assertTrue(found, f"passed: {source!r}")
        if said is not None:
            self.assertTrue(any(said in line for line in found), found)

    def test_a_clean_module_passes(self):
        source = (
            "import json\nimport re\nimport hashlib\nimport typing\nimport dataclasses\n"
            "from collections.abc import Mapping, Sequence\n"
            "from dataclasses import dataclass, field\nfrom typing import Any\n"
            "from pkg.core import beta\nfrom pkg.core.alpha import x\nimport pkg.core.gamma\n"
            "from . import alpha\nfrom .alpha import y\n"
            "class E(Exception):\n    def __init__(self, m):\n        super().__init__(m)\n        self._m = m\n"
            "    def __post_init__(self): pass\n"
            "def _helper(a): return a\n"
            "def f(a, e: typing.Any): return (re.compile(a).pattern, json.dumps(a), hashlib.sha256(b'').hexdigest(),"
            " type(e).__name__, _helper(a), pkg.core.gamma.judge, dataclasses.field(), json.JSONDecodeError)\n"
        )
        self.assertEqual(self.problems(source), [])

    def test_a_planted_import_fails(self):
        for statement in (
            "import os",
            "import subprocess",
            "import fcntl",
            "import os.path",
            "import time",
            "import datetime",
            "import random",
            "import sys",
            "import tempfile",
            "import shutil",
            "import socket",
            "from pathlib import Path",
            "from os import environ",
            "from datetime import datetime",
            "import importlib",
            "import contextlib",
            "from os import *",
            "import collections.abc",
        ):
            with self.subTest(statement=statement):
                self.assertEqual(len(self.problems(statement + "\n")), 1)

    def test_an_import_nobody_listed_fails_until_it_is_added(self):
        found = self.problems("import secrets\n")
        self.assertEqual(len(found), 1)
        self.assertIn("allow-list", found[0])

    def test_a_name_nobody_listed_fails_from_an_allowed_module(self):
        for statement in (
            "from typing import get_type_hints",
            "from __future__ import annotations",
            "from json import codecs",
            "from re import enum",
            "from dataclasses import sys",
            "from collections import deque",
            "from hashlib import file_digest",
        ):
            with self.subTest(statement=statement):
                self.fails(statement, "allow-list")

    def test_an_allowed_module_does_not_hand_out_the_world(self):
        for source in (
            "import json\ndef f(p): return json.codecs.open(p).read()",
            "import dataclasses\ndef f(p): return dataclasses.builtins.open(p).read()",
            "import dataclasses\ndef f(): return dataclasses.sys.modules['os'].system('true')",
            "import typing\ndef f(): return typing.sys.modules['subprocess']",
            "import collections\ndef f(): return collections._sys.modules['os'].environ",
            "import re\ndef f(): return re.enum.sys.argv",
            "import dataclasses\ndef f(x): return dataclasses.inspect.getsource(x)",
            "import hashlib\ndef f(fp): return hashlib.file_digest(fp, 'sha256')",
            "import typing\ndef f(): return typing.operator.attrgetter('system')",
            "import re\ndef f(): return re.functools",
            "import json\ndef f(): return json.decoder.re",
            "import dataclasses as d\nf = d.sys.exit",
            "import typing\ndef f(x: \"__import__('os').getpid()\"): pass\ndef g(): return typing.get_type_hints(f)",
            "import json\nx = json.dumps.__globals__",
        ):
            with self.subTest(source=source):
                self.fails(source)

    def test_a_chain_past_a_listed_name_fails(self):
        self.fails("import json\nx = json.JSONDecodeError.args", "past json.JSONDecodeError")
        self.fails("import json\nx = json", "the module json itself")
        self.fails("import json\nf(json)", "the module json itself")

    def test_dunders_and_private_attributes_fail(self):
        for source in (
            "def f():\n    for c in ().__class__.__base__.__subclasses__():\n        return c.__init__.__globals__['system']('true')",
            "def g(): pass\ndef f(p): return g.__globals__['__builtins__']['open'](p)",
            "def f(p): return __loader__.get_data(p)",
            "def f(p): return __spec__.loader.get_data(p)",
            "def f(m, n): return type(m).__dict__[n]",
            "def f(m): return object.__getattribute__(m, 'system')",
            "def f(): return f.__builtins__['open']",
            "def f(): return f.__globals__['__builtins__'].__import__('os')",
            "def f():\n    try:\n        1/0\n    except Exception as e:\n        return e.__traceback__.tb_frame.f_back.f_globals",
            "def f(x=().__class__.__base__.__subclasses__()): return x",
            "__path__.append('/x')",
            "x = __file__",
            "import pkg.core\ndef f(): return pkg.__dict__['shell']",
            "import pkg.core as c\ndef f(): return c.__package__",
            "def f(m): return m._private",
            "def f(): return other._hidden",
            "import re\ndef f(): return re._compile",
        ):
            with self.subTest(source=source):
                self.fails(source)

    def test_a_module_read_off_a_core_module_fails(self):
        for source in (
            "from pkg.core import alpha\ndef f(p): return alpha.json.codecs.open(p)",
            "from pkg.core import alpha as core\ndef f(): return core.sys.modules",
            "from . import alpha\ndef f(): return alpha.os",
            "from .alpha import json\ndef f(): return json.codecs",
            "import pkg.core.alpha as c\ndef f(): return c.subprocess",
            "import pkg.core.alpha\ndef f(): return pkg.core.alpha.sys",
        ):
            with self.subTest(source=source):
                self.fails(source)
        self.assertEqual(self.problems("from pkg.core import alpha\nx = alpha.check_form\n"), [])
        self.assertEqual(self.problems("import pkg.core.alpha\nx = pkg.core.alpha.check_form\n"), [])

    def test_an_import_with_a_private_part_in_its_module_path_fails(self):
        for source in (
            "from .__pycache__ import evil\ndef f(): return evil.subprocess",
            "from . import __pycache__\n",
            "from .__pycache__.sub import evil\n",
            "import pkg.core.__pycache__.evil\n",
            "from pkg.core.__pycache__ import evil\n",
            "from pkg.core._hidden import x\n",
            "from ._hidden import x\n",
            "import _thread\n",
        ):
            with self.subTest(source=source):
                self.fails(source)

    def test_an_import_is_judged_wherever_it_sits(self):
        for source in (
            "def f():\n    import os\n    return os.getcwd()",
            "if True:\n    import os",
            "try:\n    import os\nexcept ImportError:\n    os = None",
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pathlib import Path",
        ):
            with self.subTest(source=source):
                self.fails(source)

    def test_a_private_name_cannot_be_imported_from_another_module(self):
        self.fails("from pkg.core.alpha import _private", "private to its module")
        self.fails("from json import _default_decoder", "private to its module")

    def test_a_write_through_a_handed_object_is_the_same_known_gap(self):
        self.assertEqual(self.problems("def f(path, s): path.write_text(s)\n"), [])

    def test_the_private_exceptions_are_explained(self):
        self.assertTrue(TEST_RULES.private_exceptions and all(TEST_RULES.private_exceptions.values()))

    def test_frame_and_generator_attributes_fail(self):
        for source in (
            "def f(p):\n    g = (x for x in [0])\n    return g.gi_frame.f_builtins['open'](p).read()",
            "def f():\n    g = (x for x in [0])\n    return g.gi_frame.f_builtins['__import__']('os').getcwd()",
            "def f(p):\n    g = (x for x in [0])\n    return g.gi_frame.f_globals['json'].codecs.open(p)",
            "async def a():\n    yield 1\ndef f(): return a().ag_frame.f_builtins",
            "async def a(): pass\ndef f(): return a().cr_frame.f_builtins",
            "def f(e): return e.tb_next",
            "def f(g): return g.gi_code",
            "def f(fr): return fr.f_back",
        ):
            with self.subTest(source=source):
                self.fails(source, "refused")

    def test_every_frame_attribute_is_refused_by_itself(self):
        for attr in sorted(FRAME_ATTRIBUTES):
            with self.subTest(attr=attr):
                self.fails(f"def f(x): return x.{attr}", "refused")

    def test_a_standard_library_module_keeps_its_own_name(self):
        for source in (
            "import json as j\ndef f(): return j.dumps",
            "import json as j\ndef f(): return j.codecs",
            "import re as open",
            "import json as print\nprint.dumps(1)",
        ):
            with self.subTest(source=source):
                self.fails(source)

    def test_a_module_imported_in_one_core_module_is_no_door_from_another(self):
        # Two modules: `a` imports (here, under names the check refuses to alias) what `b` then reaches.
        text = "import json\nfrom pkg.core import alpha\nx = alpha.check_form\n"
        table = {"pkg.core.beta": imported_names(text)}
        self.assertEqual(table["pkg.core.beta"], {"json", "alpha"})
        for source in (
            "from pkg.core.beta import json\n",
            "from pkg.core.beta import alpha\ndef f(): return alpha.json\n",
            "from pkg.core import beta\ndef f(p): return beta.json.codecs.open(p)\n",
            "from pkg.core import beta\ndef f(): return beta.alpha.json\n",
            "import pkg.core.beta\ndef f(): return pkg.core.beta.alpha.json.codecs\n",
        ):
            with self.subTest(source=source):
                self.assertTrue(check_source(source, "pkg.core.b", TEST_RULES, table=table), source)
        self.assertEqual(check_source("from pkg.core.beta import x\n", "pkg.core.b", TEST_RULES, table=table), [])

    def test_a_name_that_is_not_a_core_module_fails(self):
        self.fails("from pkg.core import os\nos.getcwd()", "not a module of the core")
        self.fails("from . import os", "not a module of the core")
        self.fails("def f(a): return type(*a)", "type other than as type(x)")

    def test_an_import_in_a_class_or_any_scope_fails(self):
        for source in (
            "class A:\n    import json\ndef f(p): return A.json.codecs.open(p)",
            "class A:\n    from pkg.core import alpha\ndef f(p): return A.alpha.json.codecs.open(p)",
            "class A:\n    import json\n    def f(self, p): return self.json.codecs.open(p)",
            "def f():\n    import json",
            "if True:\n    import json",
            "try:\n    import json\nexcept ImportError:\n    pass",
            "with x:\n    import json",
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import json",
        ):
            with self.subTest(source=source):
                self.fails(source, "below the top")

    def test_no_import_is_renamed(self):
        for source in (
            "import json as j",
            "from json import loads as l",
            "from pkg.core import alpha as L",
            "import pkg.core.alpha as c",
            "from pkg.core.alpha import check_form as cf",
        ):
            with self.subTest(source=source):
                self.fails(source, "keeps its own name")

    def test_a_built_in_not_on_the_list_fails(self):
        for name in ("license", "credits", "copyright", "help", "open", "print", "input", "getattr", "hasattr", "dir",
                     "memoryview", "iter", "next", "repr", "zip", "range", "min", "sum", "map", "filter", "id"):
            with self.subTest(name=name):
                self.fails(f"def f(): return {name}", "built-in")
        self.fails("def f(license): pass", "built-in")
        for source in ("X = type('X', (), {})", "t = type", "type(type)(1)", "def f(a): return type(*a)", "f(type)", "type(x=1)"):
            with self.subTest(source=source):
                self.fails(source, "type other than as type(x)")
        self.assertEqual(self.problems("def f(x): return type(x).__name__, len(x), isinstance(x, str)\n"), [])

    def test_the_allowed_built_ins_are_built_ins(self):
        self.assertLessEqual(TEST_RULES.builtins_allowed, BUILTIN_NAMES)

    def test_a_class_pattern_keyword_is_an_attribute_read(self):
        for source in (
            "def f():\n    match ():\n        case object(__class__=t):\n            return t",
            "def f():\n    match ():\n        case object(__base__=b):\n            return b",
            "def f(p):\n    match (x for x in [0]):\n        case object(gi_frame=fr):\n            return fr.f_builtins['open'](p)",
            "def f(x):\n    match x:\n        case object(_hidden=h):\n            return h",
        ):
            with self.subTest(source=source):
                self.fails(source)
        self.assertEqual(self.problems("def f(x):\n    match x:\n        case object(name=n):\n            return n\n"), [])

    def test_a_core_module_is_never_a_value_nor_a_door_to_what_it_imported(self):
        for source in (
            "from pkg.core.alpha import json\ndef f(): return json.decoder.re.enum.sys.modules['os']",
            "from pkg.core.alpha import json\ndef f(p): return json.codecs.open(p)",
            "from pkg.core.alpha import re\ndef f(): return re.enum",
            "from pkg.core.alpha import beta\ndef f(): return beta",
            "from pkg.core import alpha\nm = alpha\ndef f(p): return m.json.codecs.open(p)",
            "from pkg.core import alpha\ndef g(self): return self.json.codecs\nx = g(alpha)",
            "from pkg.core import alpha\ndef f(p): return [alpha][0].json.codecs.open(p)",
            "from pkg.core import alpha\ndef f(): return alpha",
            "from . import alpha\nx = {'k': alpha}",
            "import pkg.core.alpha as c\ndef f(): return (c,)",
            "import pkg.core.alpha\nm = pkg.core.alpha",
            "import pkg.core\nx = pkg.core",
            "import pkg.core.alpha\ndef f(): return pkg.core.alpha.json.decoder",
        ):
            with self.subTest(source=source):
                self.fails(source)

    def test_a_private_attribute_of_self_or_cls_passes(self):
        self.assertEqual(self.problems("class A:\n    def f(self): return self._x\n    def g(cls): return cls._y\n"), [])

    def test_an_exception_dunder_passes_and_is_explained(self):
        self.assertEqual(self.problems("def f(e): return type(e).__name__\n"), [])
        for name, reason in TEST_RULES.dunder_exceptions.items():
            self.assertTrue(name.startswith("__") and reason, name)

    def test_a_root_package_chain_that_leaves_the_core_fails(self):
        for source in (
            "import pkg.core.gamma\ndef f(): return pkg.place",
            "import pkg.core.gamma\ndef f(): return pkg.shell.alpha.Thing",
            "import pkg.core\npkg.shell.alpha.Thing",
            "def f(): return pkg.place.make_place",
            "import pkg.core\ndef f(): return pkg",
            "from pkg import gamma",
            "from pkg import place",
            "import pkg.place",
            "import pkg",
            "from pkg import *",
            "from pkg.core import *",
        ):
            with self.subTest(source=source):
                self.fails(source)

    def test_an_import_from_the_shell_fails(self):
        for statement in (
            "from pkg.shell import alpha",
            "from pkg.shell.alpha import Thing",
            "import pkg.shell.alpha",
            "from pkg import shell",
            "from ..shell import alpha",
            "from ..shell.alpha import Thing",
        ):
            with self.subTest(statement=statement):
                found = self.problems(statement + "\n")
                self.assertEqual(len(found), 1)
                self.assertIn("outside pkg.core", found[0])

    def test_a_planted_open_print_or_input_fails(self):
        for source in (
            "open('x')",
            "def f():\n    return open('x').read()",
            "print('x')",
            "input()",
            "reader = open",
            "def f(g=print): pass",
            "exec('1')",
            "eval('1')",
            "__import__('os')",
            "compile('1', 'x', 'eval')",
            "breakpoint()",
            "__builtins__",
            "getattr(json, 'x')",
            "setattr(a, 'b', 1)",
            "globals()",
            "locals()",
            "vars(a)",
            "exit()",
            "def f(print): pass",
        ):
            with self.subTest(source=source):
                found = self.problems(source + "\n")
                self.assertTrue(found and all("mentions" in line for line in found), found)

    def test_a_method_that_shares_a_forbidden_name_is_not_the_builtin(self):
        self.assertEqual(self.problems("import re\nre.compile('a')\nx.open\n"), [])

    def test_known_gap_an_effect_through_an_object_the_core_is_handed_passes(self):
        # Pinned so the gap is stated, not hidden: see "What the check does not claim" above.
        for source in ("def f(path): return path.read_text()", "def f(run): return run(['git', 'status'])"):
            self.assertEqual(self.problems(source + "\n"), [])

    def test_a_problem_names_its_line(self):
        self.assertTrue(self.problems("import json\nimport os\n")[0].startswith("line 2:"))

    def test_an_import_above_the_package_is_an_error(self):
        with self.assertRaises(ValueError):
            check_source("from ... import x\n", "pkg.core.m", TEST_RULES)

    def test_a_relative_import_is_judged_by_where_it_lands(self):
        self.assertEqual(check_source("from . import alpha\n", "pkg.core", TEST_RULES, True), [])
        self.assertEqual(check_source("from .. import alpha\n", "pkg.core.sub.m", TEST_RULES), [])
        self.assertEqual(len(check_source("from .. import shell\n", "pkg.core.m", TEST_RULES)), 1)
        self.assertEqual(len(check_source("from .. import place\n", "pkg.core.m", TEST_RULES)), 1)

    def test_a_module_that_is_not_python_fails_loudly(self):
        with self.assertRaises(SyntaxError):
            self.problems("def (:\n")


class TheSourceIsRead(unittest.TestCase):
    """Tests of the pure decision on a core file's bytes: what Python will run is what the check judges."""

    def refused(self, raw: bytes, said: str) -> None:
        text, why, fix = source_text(raw)
        self.assertEqual(text, "")
        self.assertIn(said, why)
        self.assertTrue(fix)
        self.assertEqual(len(source_refusals({"m.py": raw})), 1)

    def test_a_file_declaring_utf_7_is_refused(self):
        self.refused(b"# coding: utf-7\nx = 1 #+AAo-import subprocess\n", "'utf-7'")  # finding D2

    def test_other_encodings_are_refused(self):
        for name in ("latin-1", "ascii", "cp1252", "utf-16", "utf-8-sig", "nonsense-codec"):
            with self.subTest(name=name):
                self.refused(f"# -*- coding: {name} -*-\nx = 1\n".encode(), repr(name))

    def test_the_declaration_on_the_second_line_counts(self):
        self.refused(b"#!/usr/bin/env python\n# coding=latin-1\nx = 1\n", "'latin-1'")
        self.refused(b"\n# coding: latin-1\n", "'latin-1'")

    def test_a_declaration_after_code_or_on_the_third_line_is_not_one(self):
        # Python reads neither as a declaration, so the file is UTF-8.
        for raw in (b"x = 1\n# coding: latin-1\n", b"# a\n# b\n# coding: latin-1\n", b"x = '# coding: latin-1'\n"):
            with self.subTest(raw=raw):
                self.assertEqual(source_text(raw)[1], "")

    def test_the_names_for_utf_8_are_let_through(self):
        for name in ("utf-8", "utf8", "UTF-8", "Utf_8", "u8"):
            with self.subTest(name=name):
                self.assertEqual(source_text(f"# coding: {name}\nx = 1\n".encode()), (f"# coding: {name}\nx = 1\n", "", ""))

    def test_a_file_with_no_declaration_is_let_through(self):
        self.assertEqual(source_text("x = 'é'\n".encode()), ("x = 'é'\n", "", ""))
        self.assertEqual(source_text(b""), ("", "", ""))

    def test_bytes_that_are_not_utf_8_are_refused(self):
        self.refused(b"x = '\xe9'\n", "not valid UTF-8")
        self.refused(b"# \xff\n", "not valid UTF-8")

    def test_a_byte_order_mark_before_utf_8_is_let_through(self):
        # Python imports such a file; the mark is not part of the text, so `ast` parses it.
        self.assertEqual(source_text(b"\xef\xbb\xbfimport json\n"), ("import json\n", "", ""))
        self.assertEqual(source_text(b"\xef\xbb\xbf# coding: utf-8\n")[1], "")
        self.assertEqual(check_source(source_text(b"\xef\xbb\xbfimport json\n")[0], "pkg.core.m", TEST_RULES), [])

    def test_a_byte_order_mark_before_another_encoding_is_refused(self):
        self.refused(b"\xef\xbb\xbf# coding: latin-1\n", "'latin-1'")

    def test_each_refusal_is_one_line_naming_the_file(self):
        lines = source_refusals({"b.py": b"# coding: latin-1\n", "a.py": b"\xff", "ok.py": b"x = 1\n"})
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("'a.py' "))
        self.assertTrue(all("\n" not in line for line in lines))


class TheDataFileIsRead(unittest.TestCase):
    """Tests of the data file's reading and of the pure decisions about the layout, over made-up values."""

    GOOD = (
        '{"root": "../..", "core_folder": "pkg/core", "core_modules": ["a.py"], "allowed_names": {"json": ["dumps"]},'
        ' "builtins_allowed": ["len"], "dunder_exceptions": {"__init__": "why"}, "private_exceptions": {"self._x": "why"}}'
    )

    def test_a_good_file_gives_the_rules(self):
        rules = parse_data(self.GOOD, frozenset({"a"}))
        self.assertEqual((rules.core_package, rules.root_package, rules.core_tail), ("pkg.core", "pkg", ["core"]))
        self.assertEqual(rules.allowed_names, {"json": frozenset({"dumps"})})
        self.assertEqual(parse_layout(read_object(self.GOOD)), ("../..", ("a.py",)))

    def test_a_bad_file_is_refused(self):
        for text in (
            "not json",
            "[]",
            self.GOOD.replace('"core_folder": "pkg/core", ', ""),
            self.GOOD.replace('"root": "../..", ', ""),
            self.GOOD.replace('"core_modules": ["a.py"], ', ""),
            self.GOOD[:-1] + ', "extra": 1}',
            self.GOOD.replace("pkg/core", "core"),
            self.GOOD.replace("pkg/core", "pkg/co-re"),
            self.GOOD.replace('["dumps"]', '"dumps"'),
            self.GOOD.replace('["len"]', "[1]"),
            self.GOOD.replace('"why"}}', '""}}'),
            self.GOOD.replace('"../.."', "1"),
            self.GOOD.replace('"../.."', '""'),
            self.GOOD.replace('"../.."', '"/abs"'),
            self.GOOD.replace('"../.."', '"a//b"'),
            self.GOOD.replace('["a.py"]', '"a.py"'),
            self.GOOD.replace('["a.py"]', "[]"),
            self.GOOD.replace('["a.py"]', "[1]"),
            self.GOOD.replace('["a.py"]', '["a"]'),
            self.GOOD.replace('["a.py"]', '["../a.py"]'),
            self.GOOD.replace('["a.py"]', '["/a.py"]'),
        ):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_data(text, frozenset())

    def test_a_refusal_is_one_line_with_the_fix(self):
        with self.assertRaises(ValueError) as caught:
            parse_data(self.GOOD.replace('"../.."', '"/abs"'), frozenset())
        self.assertNotIn("\n", str(caught.exception))
        self.assertIn("relative", str(caught.exception))

    def test_the_core_lies_under_the_root_only_when_strictly_below(self):
        top = Path("/r")
        self.assertTrue(lies_under(top, Path("/r/pkg/core")))
        self.assertFalse(lies_under(top, top))
        self.assertFalse(lies_under(top, Path("/elsewhere/core")))
        self.assertFalse(lies_under(top, Path("/")))

    def test_the_root_holds_the_check_when_it_is_that_folder_or_above(self):
        here = Path("/r/tests/by_value")
        self.assertTrue(holds(Path("/r"), here))
        self.assertTrue(holds(here, here))
        self.assertTrue(holds(Path("/"), here))
        self.assertFalse(holds(Path("/elsewhere"), here))
        self.assertFalse(holds(Path("/r/tests/by_value/sub"), here))

    def test_the_walk_lets_through_only_what_python_imports_and_the_check_reads(self):
        ok = [
            Entry("a.py", False, "file"),
            Entry("__init__.py", False, "file"),
            Entry("sub", False, "dir"),
            Entry("sub/b.py", False, "file"),
            Entry("sub/deeper", False, "dir"),
            Entry("__pycache__", False, "dir"),
            Entry("__pycache__/a.cpython-312.pyc", False, "file"),
            Entry("__pycache__/a.cpython-312.opt-1.pyc", False, "file"),
            Entry("__pycache__/a.cpython-312.opt-2.pyc", False, "file"),
            Entry("sub/__pycache__", False, "dir"),
            Entry("sub/__pycache__/b.pypy-311.pyc", False, "file"),
        ]
        self.assertEqual(core_refusals(ok), [])

    def test_the_walk_refuses_every_other_entry_with_one_line_naming_it(self):
        refused = [
            Entry("helpers", True, "dir"),  # a link to a folder, at the top
            Entry("a/b/c/helpers", True, "dir"),  # at any depth
            Entry("a.py", True, "file"),  # a link to a file
            Entry("dangling.py", True, "other"),
            Entry("__pycache__", True, "dir"),  # a link named __pycache__
            Entry("x.so", False, "file"),
            Entry("x.cpython-312-x86_64-linux-gnu.so", False, "file"),
            Entry("x.abi3.so", False, "file"),
            Entry("x.pyd", False, "file"),
            Entry("notes.txt", False, "file"),
            Entry("x.pyw", False, "file"),
            Entry("README", False, "file"),
            Entry("evil.pyc", False, "file"),  # a .pyc outside __pycache__
            Entry("sub/evil.pyc", False, "file"),
            Entry("__pycache__/evil.pyc", False, "file"),  # D2: named as a module in __pycache__
            Entry("__pycache__/sub", False, "dir"),  # a folder in __pycache__
            Entry("__pycache__/sub/deep.pyc", False, "file"),
            Entry("__pycache__/__pycache__", False, "dir"),
            Entry("__pycache__/notes.txt", False, "file"),
            Entry("__pycache__/a.py", False, "file"),
            Entry("__pycache__/a.cpython-312.opt-3.pyc", False, "file"),
            Entry("__pycache__/1a.cpython-312.pyc", False, "file"),  # a stem that is not a name
            Entry("__pycache__/a.b.cpython-312.pyc", False, "file"),
            Entry("co-re", False, "dir"),  # a folder not named as a Python name
            Entry("1x", False, "dir"),
            Entry("my-mod.py", False, "file"),
            Entry("1x.py", False, "file"),
            Entry(".py", False, "file"),
            Entry("fifo", False, "other"),
            Entry("x__pycache__/a.cpython-312.pyc", False, "file"),
        ]
        for entry in refused:
            with self.subTest(entry=entry):
                lines = core_refusals([entry])
                self.assertEqual(len(lines), 1)
                self.assertIn(entry.path, lines[0])
                self.assertNotIn("\n", lines[0])
        self.assertIn("remove the link", core_refusals([Entry("helpers", True, "dir")])[0])
        line = core_refusals([Entry("nr", False, "unlistable")])
        self.assertEqual(len(line), 1)
        self.assertIn("make it readable", line[0])
        self.assertEqual(len(core_refusals([Entry("a\nb.txt", False, "file")])[0].splitlines()), 1)  # a name cannot split the line
        self.assertEqual(len(core_refusals([Entry("a.so", False, "file"), Entry("b.py", False, "file"), Entry("c", True, "dir")])), 2)

    def test_a_path_is_linked_when_resolving_moved_it(self):
        self.assertTrue(is_linked(Path("/r/a"), Path("/elsewhere/a")))
        self.assertFalse(is_linked(Path("/r/a"), Path("/r/a")))

    def test_the_missing_modules_are_the_listed_ones_not_found(self):
        self.assertEqual(missing_modules(("a.py", "b.py", "s/c.py"), frozenset({"a.py", "z.py"})), ["b.py", "s/c.py"])
        self.assertEqual(missing_modules(("a.py",), frozenset({"a.py", "more.py"})), [])


class TheCoreIsFreeOfEffects(unittest.TestCase):
    """The real run: the data file beside this file, and the core it names."""

    @classmethod
    def setUpClass(cls):
        cls.rules, cls.root, cls.modules = load_real(Path(__file__).resolve().parent)
        cls.files = read_files(cls.modules)
        cls.texts = {path: source_text(raw)[0] for path, raw in cls.files.items()}
        cls.table = import_table(cls.root, cls.texts)

    def test_the_walk_finds_the_core(self):
        self.assertTrue(self.modules, "the core folder holds no module")  # every listed module was found, or the load refused

    def test_every_core_file_is_utf_8_as_python_reads_it(self):
        self.assertEqual(source_refusals({path.relative_to(self.root).as_posix(): raw for path, raw in self.files.items()}), [])

    def test_the_data_is_explained_and_real(self):
        self.assertLessEqual(self.rules.builtins_allowed, BUILTIN_NAMES)
        self.assertTrue(self.rules.private_exceptions)

    def test_every_core_module_passes_with_no_exception(self):
        for path, source in self.texts.items():
            module, is_package = dotted_of(path, self.root)
            with self.subTest(module=module):
                self.assertEqual(check_source(source, module, self.rules, is_package, self.table), [])


if __name__ == "__main__":
    unittest.main()
