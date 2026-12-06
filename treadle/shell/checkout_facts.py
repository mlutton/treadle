"""What is at a source checkout: a path's kind, git's root, HEAD and status there, and the Shuttle package.

The effects behind `treadle.shell.pick_admission`; every decision about what the facts mean is
`treadle.core.pick_command`. Git runs only here, under the environment and options of `treadle.core.place`
(the caller's `GIT_` variables dropped), and only to ask: `rev-parse`, `status` and `ls-files`, with no lock taken.
"""

import os
import subprocess

from treadle.core import pick_command as core
from treadle.core import place as place_core
from treadle.shell import pick_routing, state_folder


def path_kind(path: str) -> str:
    """What is at a path, no link followed at its end: a state-folder kind, or `unreadable`."""
    try:
        return state_folder.kind_of(path)
    except state_folder.StateFolderError:
        return core.UNREADABLE


def _git(folder: str, *args: str) -> subprocess.CompletedProcess | None:
    """The one place admission runs git: its environment and options are the place module's, the caller's are dropped."""
    try:
        return subprocess.run(
            ["git", "--no-optional-locks", *place_core.GIT_OPTIONS, *args],
            cwd=folder,
            env=place_core.git_environment(os.environ, os.devnull),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError:
        return None


def _answer(folder: str, *args: str) -> str | None:
    done = _git(folder, *args)
    return done.stdout.strip() if done is not None and done.returncode == 0 else None


def git_root_facts(path: str) -> core.GitFacts | core.Refusal:
    """The top folder, HEAD commit and cleanliness git reports at a folder, or a refusal when git cannot be run.

    Only what git said is reported; the core decides what it means (`clean` ignores ignored files; `ignored` lists them)."""
    probe = _git(path, "rev-parse", "--show-toplevel")
    if probe is None:
        return core.refuse("git_unavailable", f"git cannot be run in {path}")
    if probe.returncode != 0:
        return core.GitFacts(None, None, None)
    head = _answer(path, "rev-parse", "--verify", "--quiet", "HEAD")
    status = _git(path, "status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none")
    ignored = _git(path, "ls-files", "-z", "--others", "--ignored", "--exclude-standard")
    clean = ignored_files = None
    if status is not None and status.returncode == 0:
        clean = status.stdout.strip() == ""
    if ignored is not None and ignored.returncode == 0:
        ignored_files = tuple(name for name in ignored.stdout.split("\0") if name)
    root = probe.stdout.strip()
    odd = tuple(name for name in (ignored_files or ()) if "/" not in name and path_kind(f"{root}/{name}") != "other")
    return core.GitFacts(root, head, clean, ignored_files, odd)


def _has_shuttle_package(real: str) -> bool:
    try:
        with state_folder.open_state(real) as top, top.descend(core.SHUTTLE_FOLDER, make=False) as package:
            return pick_routing.read_regular(package, core.SHUTTLE_MAIN, core.PACKAGE_CAP) is not None
    except state_folder.StateFolderError:
        return False


def look_at_checkout(path: str | None, want_package: bool) -> core.Checkout:
    """What is at a path that should be a checkout root. A path that is not absolute is not looked at."""
    if path is None or not path.startswith("/"):
        return core.Checkout(path, None, None, None, False)
    real = str(state_folder.real_path(path))
    kind = path_kind(path)
    git = git_root_facts(path) if kind == core.FOLDER else None
    package = want_package and kind == core.FOLDER and _has_shuttle_package(real)
    return core.Checkout(path, real, kind, git, package)


def treadle_checkout() -> str:
    """The checkout the executing package is in: the folder above `treadle/`."""
    return str(state_folder.real_path(__file__).parents[2])
