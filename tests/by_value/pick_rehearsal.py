"""The setup of the rehearsal against a real Shuttle checkout: may the live cases run, and in what environment.

Not a test file. `rehearsal_environment` and `check_rehearsal_setup` are values in, values out. `gather_facts`
looks at the host (the checkout by admission's own rule, the two contract folders, the tools and two probes that
change nothing), and never raises for a host that lacks something: it records it for the decision.
"""

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import pick_command  # noqa: E402
from treadle.shell import checkout_facts, state_folder  # noqa: E402

COPY = ROOT / "tests/data/shuttle-contract"
SAMPLE_FOLDERS = ("samples/shapes", "samples/outcomes")
SETTING = "SHUTTLE_CHECKOUT"
KEPT = ("PATH", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "TMPDIR")
HOST_TOOLS = ("systemd-run", "systemctl", "bwrap")
SCOPE_PROBE = ("systemd-run", "--user", "--scope", "-q", "--", "/usr/bin/true")
BOX_PROBE = ("bwrap", "--unshare-pid", "--die-with-parent", "--ro-bind", "/", "/", "/usr/bin/true")
PROBE_SECONDS = 30

RUN, SKIP, FAIL = "run", "skip", "fail"
MISSING = "Shuttle rehearsal prerequisite missing: "


@dataclass(frozen=True)
class Facts:
    checkout: str | None  # SHUTTLE_CHECKOUT as given
    missing: frozenset[str]  # of git and HOST_TOOLS, those not on the pick's PATH
    refusal: str | None  # why admission's rule refuses the checkout, or None
    differences: tuple[str, ...]  # contract files that differ from the pinned copy
    scope_works: bool
    box_works: bool
    interpreter: tuple[str, str]  # the test's interpreter, and its path with links resolved


def rehearsal_environment(caller) -> dict:
    """What of an environment reaches the pick and the probes: no `TREADLE_` setting of the caller's, so no real ledger.

    `XDG_RUNTIME_DIR` is what `systemd-run --user` needs; `TMPDIR` is where Shuttle then makes its run areas."""
    return {name: caller[name] for name in KEPT if name in caller}


def check_rehearsal_setup(facts: Facts) -> tuple[str, str]:
    """(RUN, ""), (SKIP, why) or (FAIL, why); the first matching row wins."""
    if not facts.checkout:
        return SKIP, f"{SETTING} is not set"
    if "git" in facts.missing:
        return FAIL, MISSING + "git"
    if facts.refusal is not None:
        return FAIL, f"Shuttle rehearsal checkout refused ({SETTING}): {facts.refusal}"
    if facts.differences:
        return FAIL, "Shuttle rehearsal contract differs: " + ", ".join(facts.differences)
    for tool in HOST_TOOLS:
        if tool in facts.missing:
            return FAIL, MISSING + tool
    if not facts.scope_works:
        return FAIL, MISSING + "systemd user scope"
    if not facts.box_works:
        return FAIL, MISSING + "box"
    # Shuttle's box shows /usr; an interpreter elsewhere cannot be started in it.
    if not all(path.startswith("/usr/") for path in facts.interpreter):
        return SKIP, "Shuttle rehearsal skipped: test interpreter cannot be made visible"
    return RUN, ""


def contract_differences(theirs: Path) -> tuple[str, ...]:
    """The files by which a `contract/` folder differs from the pinned copy; one it lacks, or cannot give, differs."""
    differing = set()
    for ours in COPY.rglob("*.json"):
        relative = ours.relative_to(COPY)
        try:
            same = ours.read_bytes() == (theirs / relative).read_bytes()
        except OSError:
            same = False
        if not same:
            differing.add(relative.as_posix())
    for folder in SAMPLE_FOLDERS:
        try:
            found = {path.name for path in (theirs / folder).iterdir()}
        except OSError:
            found = set()
        differing.update(f"{folder}/{name}" for name in found ^ {path.name for path in (COPY / folder).iterdir()})
    return tuple(sorted(differing))


def _refusal(checkout: str) -> str | None:
    """Admission's message for a checkout it would not take, or None. Admission's rule, not a second one."""
    try:
        look = checkout_facts.look_at_checkout(checkout, True)
        # With no git facts the path is refused before the commit is compared.
        head = look.git.head if isinstance(look.git, pick_command.GitFacts) else ""
        refusal = pick_command.recheck_shuttle(look, head)
    except (OSError, RuntimeError, ValueError, state_folder.StateFolderError) as error:
        return f"{checkout} could not be looked at: {error}"
    return None if refusal is None else refusal.message


def _succeeds(command: tuple[str, ...], environ: dict) -> bool:
    try:
        done = subprocess.run(command, env=environ, stdin=subprocess.DEVNULL, capture_output=True, timeout=PROBE_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def gather_facts(checkout: str | None, environ: dict) -> Facts:
    """The facts about this host for the pick's environment. With no checkout named, nothing is looked at."""
    interpreter = (sys.executable, str(Path(sys.executable).resolve()))
    if not checkout:
        return Facts(checkout, frozenset(), None, (), False, False, interpreter)
    path = environ.get("PATH", "")
    return Facts(
        checkout=checkout,
        missing=frozenset(tool for tool in ("git", *HOST_TOOLS) if shutil.which(tool, path=path) is None),
        refusal=_refusal(checkout),
        differences=contract_differences(Path(checkout) / "contract"),
        scope_works=_succeeds(SCOPE_PROBE, environ),
        box_works=_succeeds(BOX_PROBE, environ),
        interpreter=interpreter,
    )
