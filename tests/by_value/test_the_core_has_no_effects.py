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

- `core_folder`: the core's folder from the repository root, with `/`, and at least two parts, such
  as `pkg/core`. The repository root is the first folder above this file that holds it, looking
  no higher than the repository's top (the folder that holds `.git`); if it is not found there the
  run is refused. The core's
  package is the same path with dots (`pkg.core`), and the root package is its first part (`pkg`).
- `allowed_names`: an object from each standard library module a core module may import to the list
  of names of it that may be used.
- `builtins_allowed`: the list of built-in names a core module may use.
- `dunder_exceptions`: an object from each dunder name a core module may use to its reason.
- `private_exceptions`: an object from each other use of a name that starts with `_` to its reason
  (documentation only; the check's own rule for these is fixed).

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

`check_source` is the checking logic: source text, a module's dotted name and the rules in, a list
of problems out. The tests of the check feed it planted modules judged by a fixed table inside this
file (`TEST_RULES`), never the repository's data file; the last tests read the data file and walk
the real core. These tests read source text and start no process; one makes a temporary folder for a lookup and removes it.
"""

import ast
import builtins
import json
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path

DATA_FILE_NAME = "core_check_data.json"
DATA_KEYS = frozenset({"core_folder", "allowed_names", "builtins_allowed", "dunder_exceptions", "private_exceptions"})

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


def parse_data(text: str, core_module_names: frozenset) -> Rules:
    """The rules a data file's text says; ValueError, naming the fault, for anything else."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"{DATA_FILE_NAME} is not JSON: {error}") from error
    if not isinstance(data, dict) or set(data) != DATA_KEYS:
        raise ValueError(f"{DATA_FILE_NAME} must be an object with exactly the keys {sorted(DATA_KEYS)}")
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


def find_root(here: Path, core_folder: str) -> Path:
    """The first folder from `here` upward that holds `core_folder`, looking no higher than the
    repository (the first folder that holds `.git`, a file or a folder); ValueError when none does."""
    for folder in [here, *here.parents]:
        if (folder / core_folder).is_dir():
            return folder
        if (folder / ".git").exists():
            break
    raise ValueError(f"no folder above {here} holds {core_folder}, up to the repository's top")


def core_modules(root: Path, core_folder: str) -> list[Path]:
    return sorted((root / core_folder).rglob("*.py"))


def core_names(modules: list[Path]) -> frozenset:
    return frozenset(path.stem for path in modules if path.stem != "__init__")


def load_real(here: Path) -> tuple[Rules, Path, list[Path]]:
    """The real rules, the repository root and the core's files, read from the data file in `here`."""
    text = (here / DATA_FILE_NAME).read_text(encoding="utf-8")
    parse_data(text, frozenset())  # refuses a bad file with the fault named, before the folder is read
    folder = json.loads(text)["core_folder"]
    root = find_root(here, folder)
    modules = core_modules(root, folder)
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


def imported_names(source: str) -> set[str]:
    """Every name a module binds by an import, at any depth."""
    return {
        (alias.asname or alias.name).split(".")[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }


def import_table(root: Path, modules: list[Path]) -> dict[str, set[str]]:
    """For each real core module (dotted name), the names it binds by an import."""
    return {dotted_of(path, root)[0]: imported_names(path.read_text(encoding="utf-8")) for path in modules}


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


class TheDataFileIsRead(unittest.TestCase):
    """Tests of the data file's reading, over small made-up texts."""

    GOOD = (
        '{"core_folder": "pkg/core", "allowed_names": {"json": ["dumps"]}, "builtins_allowed": ["len"],'
        ' "dunder_exceptions": {"__init__": "why"}, "private_exceptions": {"self._x": "why"}}'
    )

    def test_a_good_file_gives_the_rules(self):
        rules = parse_data(self.GOOD, frozenset({"a"}))
        self.assertEqual((rules.core_package, rules.root_package, rules.core_tail), ("pkg.core", "pkg", ["core"]))
        self.assertEqual(rules.allowed_names, {"json": frozenset({"dumps"})})

    def test_a_bad_file_is_refused(self):
        for text in (
            "not json",
            "[]",
            self.GOOD.replace('"core_folder": "pkg/core", ', ""),
            self.GOOD[:-1] + ', "extra": 1}',
            self.GOOD.replace("pkg/core", "core"),
            self.GOOD.replace("pkg/core", "pkg/co-re"),
            self.GOOD.replace('["dumps"]', '"dumps"'),
            self.GOOD.replace('["len"]', "[1]"),
            self.GOOD.replace('"why"}}', '""}}'),
        ):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_data(text, frozenset())

    def test_the_root_is_the_first_folder_above_that_holds_the_core(self):
        import tempfile  # a test of a file-system lookup: it makes a folder and removes it

        with tempfile.TemporaryDirectory() as tmp:
            top = Path(tmp)
            (top / "pkg" / "core").mkdir(parents=True)
            (top / "tests" / "by_value").mkdir(parents=True)
            (top / ".git").mkdir()
            self.assertEqual(find_root(top / "tests" / "by_value", "pkg/core"), top)
            with self.assertRaises(ValueError):
                find_root(top / "tests", "other/core")
            (top / "pkg" / "core").rmdir()
            (top / "pkg").rmdir()
            with self.assertRaises(ValueError):  # the folder holding .git is the last one looked in
                find_root(top / "tests" / "by_value", "pkg/core")


class TheCoreIsFreeOfEffects(unittest.TestCase):
    """The real run: the data file beside this file, and the core it names."""

    @classmethod
    def setUpClass(cls):
        cls.rules, cls.root, cls.modules = load_real(Path(__file__).resolve().parent)
        cls.table = import_table(cls.root, cls.modules)

    def test_the_walk_finds_the_core(self):
        self.assertTrue(self.modules, "the core folder holds no module")

    def test_the_data_is_explained_and_real(self):
        self.assertLessEqual(self.rules.builtins_allowed, BUILTIN_NAMES)
        self.assertTrue(self.rules.private_exceptions)

    def test_every_core_module_passes_with_no_exception(self):
        for path in self.modules:
            module, is_package = dotted_of(path, self.root)
            with self.subTest(module=module):
                source = path.read_text(encoding="utf-8")
                self.assertEqual(check_source(source, module, self.rules, is_package, self.table), [])


if __name__ == "__main__":
    unittest.main()
