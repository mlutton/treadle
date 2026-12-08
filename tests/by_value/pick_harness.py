"""The offline fixture for tests of Treadle's pick command: a clean Treadle checkout, a stand-in Shuttle and a scenario.

Not a test file. `make_pick_fixture` makes, under a folder the caller made, everything the command
needs and nothing of the real world: the item, the cabinet and support files the caller supplies,
a Treadle checkout (a copy of `treadle/` in a new Git repository, committed) and a Shuttle checkout
(the stand-in under `tests/data/pick-stand-ins/shuttle/` and the pinned outcome samples, in a
second repository, committed). The stand-in starts no box, no program and no model; its scenario
(see its docstring) says what each run it is asked for returns.

`run_pick_command` (and `start_pick_command`, which does not wait) starts `python -m treadle <argv>` from the Treadle
checkout with the fixture's environment, so the command finds the stand-in through `TREADLE_SHUTTLE`. Every environment is
built with `treadle.core.ledger.git_environment`.

Decisions are values (`check_relative_name`, `check_scenario`); the rest makes folders and starts processes.
"""

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import ledger  # noqa: E402

STAND_IN = ROOT / "tests/data/pick-stand-ins/shuttle/__main__.py"
SAMPLES = ROOT / "tests/data/shuttle-contract/samples/outcomes"
SCENARIO_FILE = "shuttle-scenario.json"
SCENARIO_SETTING = "PICK_TEST_SHUTTLE_SCENARIO"
COMMAND_TIMEOUT_SECONDS = 120


class HarnessError(Exception):
    """The fixture could not be made as asked; the message says what was wrong."""


@dataclass(frozen=True)
class PickFixture:
    root: Path
    item: Path
    ledger: Path  # named by TREADLE_LEDGER; not made, the command makes it
    state: Path
    cabinet: Path
    support: Path
    treadle: Path  # the Treadle checkout root
    shuttle: Path  # the stand-in Shuttle checkout root
    scenario: Path
    environ: dict


@dataclass(frozen=True)
class CommandResult:
    exit: int
    stdout: str
    stderr: str


def _stand_in():
    """The stand-in module, loaded from its file by path (it is stdlib only), so the harness and the stand-in share one validator."""
    spec = importlib.util.spec_from_file_location("pick_stand_in_shuttle", STAND_IN)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("pick_stand_in_shuttle", module)
    spec.loader.exec_module(module)
    return module


def check_relative_name(name: object) -> str | None:
    """Why a file name given to the fixture is refused, or None: it must be a relative path of plain parts."""
    if not isinstance(name, str) or not name:
        return "a file name is not text, or is empty"
    parts = name.split("/")
    if name.startswith("/") or any(part in ("", ".", "..") for part in parts):
        return f"file name {name!r} is not a relative path of plain parts"
    return None


def check_scenario(scenario: object, samples: "frozenset[str]") -> str | None:
    """Why a scenario is refused, or None (the stand-in's own rule)."""
    return _stand_in().validate_scenario(scenario, samples)


def sample_names() -> frozenset[str]:
    return frozenset(path.stem for path in SAMPLES.glob("*.json"))


def _git(folder: Path, environ: dict, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=folder, env=environ, capture_output=True, text=True)
    if result.returncode != 0:
        raise HarnessError(f"git {args[0]} failed in {folder.name}: {result.stderr.strip()}")
    return result.stdout.strip()


def _write_files(base: Path, files: dict) -> None:
    for name, data in files.items():
        problem = check_relative_name(name)
        if problem:
            raise HarnessError(problem)
        if not isinstance(data, bytes):
            raise HarnessError(f"the content of {name!r} is not bytes")
        target = base / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _commit_checkout(folder: Path, environ: dict) -> None:
    """Make a repository of a folder, commit everything, and check the tree is clean with a readable HEAD."""
    _git(folder, environ, "init", "-q", "-b", "main")
    _git(folder, environ, "add", "-A")
    _git(folder, environ, "commit", "-q", "-m", "fixture")
    if _git(folder, environ, "status", "--porcelain"):
        raise HarnessError(f"the checkout {folder.name} did not start clean")
    _git(folder, environ, "rev-parse", "HEAD")


def make_pick_fixture(root, item_bytes: bytes, cabinet_files: dict, support_files: dict, scenario: list, environ: dict) -> PickFixture:
    """Make the fixture under `root` (an existing empty folder) and return its paths and environment.

    `cabinet_files` and `support_files` map relative names to bytes; they are written under the
    cabinet folder and the `support` folder, and the fixture reads none of them. `scenario` is
    checked (`check_scenario`) before anything is made and written to the state folder."""
    root = Path(root).resolve()
    problem = check_scenario(scenario, sample_names())
    if problem:
        raise HarnessError(problem)
    if not isinstance(item_bytes, bytes):
        raise HarnessError("item_bytes is not bytes")
    git = ledger.git_environment(environ, os.devnull)
    fixture = PickFixture(
        root=root, item=root / "item.json", ledger=root / "ledger", state=root / "state", cabinet=root / "cabinet",
        support=root / "support", treadle=root / "treadle-checkout", shuttle=root / "shuttle-checkout",
        scenario=root / "state" / SCENARIO_FILE, environ={},
    )
    for folder in (fixture.state, fixture.cabinet, fixture.support):
        folder.mkdir()
    fixture.item.write_bytes(item_bytes)
    _write_files(fixture.cabinet, cabinet_files)
    _write_files(fixture.support, support_files)
    fixture.scenario.write_text(json.dumps(scenario) + "\n", encoding="utf-8")

    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(ROOT / "treadle", fixture.treadle / "treadle", ignore=ignore)
    _commit_checkout(fixture.treadle, git)
    (fixture.shuttle / "shuttle").mkdir(parents=True)
    shutil.copyfile(STAND_IN, fixture.shuttle / "shuttle/__main__.py")
    shutil.copytree(SAMPLES, fixture.shuttle / "samples")
    _commit_checkout(fixture.shuttle, git)

    settings = {
        "TREADLE_LEDGER": str(fixture.ledger),
        "TREADLE_STATE": str(fixture.state),
        "TREADLE_CABINET": str(fixture.cabinet),
        "TREADLE_SHUTTLE": str(fixture.shuttle),
        SCENARIO_SETTING: str(fixture.scenario),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    return PickFixture(**{**fixture.__dict__, "environ": {**git, **settings}})


def run_pick_command(fixture: PickFixture, argv: list[str]) -> CommandResult:
    """Run `python -m treadle <argv>` from the Treadle checkout in the fixture's environment, and wait for it."""
    result = subprocess.run(
        [sys.executable, "-B", "-m", "treadle", *argv], cwd=fixture.treadle, env=fixture.environ,
        capture_output=True, text=True, timeout=COMMAND_TIMEOUT_SECONDS,
    )
    return CommandResult(result.returncode, result.stdout, result.stderr)


def start_pick_command(fixture: PickFixture, argv: list[str], *, sighup=None) -> subprocess.Popen:
    """Start what `run_pick_command` runs (same program, folder and environment) without waiting for it.

    Its own session, so a test can signal the whole group. The caller waits for it and closes its pipes. With `sighup`
    (`signal.SIG_DFL` or `signal.SIG_IGN`) the command starts with SIGHUP so, whatever the test's own process has."""
    preexec = None if sighup is None else lambda: signal.signal(signal.SIGHUP, sighup)
    return subprocess.Popen(
        [sys.executable, "-B", "-m", "treadle", *argv], cwd=fixture.treadle, env=fixture.environ,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True, preexec_fn=preexec,
    )


def start_stand_in(fixture: PickFixture, document: Path) -> subprocess.Popen:
    """Start the stand-in as Treadle does (`python -m shuttle run <document>` from the Shuttle checkout), without waiting.

    Its own session, so a test can stop the whole group. The caller waits for it and closes its pipes."""
    return subprocess.Popen(
        [sys.executable, "-B", "-m", "shuttle", "run", str(document)], cwd=fixture.shuttle, env=fixture.environ,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
    )


def release_wait(document: Path) -> None:
    """Let a stand-in run in `wait` mode go on: make the empty `continue` file beside its request document."""
    (Path(document).parent / "continue").write_bytes(b"")
