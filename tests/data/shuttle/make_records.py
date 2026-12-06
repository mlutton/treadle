"""Make the saved Shuttle records under tests/data/shuttle again, with a real Shuttle.

Usage, in a shell with the test limits set (`ulimit -f 200000; ulimit -v 4000000`), from the
repository root, on a Linux machine where Shuttle's run form works:

    SHUTTLE_CHECKOUT=<a clean Shuttle checkout> python3 tests/data/shuttle/make_records.py

Each set is one call made by `treadle.shell.shuttle.run_pick_call` through Shuttle's command driver, on a
stand-in program written here into a temporary folder: no vendor tool and no model is started. The
sets are replaced; a call that does not end as its set is meant to stops the script before that
set is touched. A record is saved as Shuttle wrote it but for three substitutions: the records
folder is `{records}`, the host name `example-host`, and the stand-in's missing program `{program}`.
Kept files are copied byte for byte, so every hash in a record holds. Read the new files before
committing them.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DATA = Path(__file__).resolve().parent
ROOT = DATA.parents[2]
sys.path.insert(0, str(ROOT))

from treadle.shell import shuttle, state_folder  # noqa: E402

SHAPES = DATA.parent / "shuttle-contract/samples/shapes"
REFERENCES = ("roles-builder-how-to-hand-back", "roles-builder-what-a-builder-does", "models-stand-in-wording")
MISSING = "treadle-no-such-program"
# How each set's call must end: Shuttle's ending, exit code and statement state.
EXPECTED = {
    "plain-exit-0": ("ended_by_itself", 0, None),
    "plain-exit-3": ("ended_by_itself", 3, None),
    "role-done": ("ended_by_itself", 0, "right_shape"),
    "role-could-not-start": ("could_not_start", None, None),
    "judge-done": ("ended_by_itself", 0, "right_shape"),
}

# The stand-in: it finds where the notice says to write, and writes the statement given to it.
STAND_IN = '''import re, sys
text = sys.stdin.read()
found = re.search(r"at this exact path: (\\S+)", text)
if found is None:
    sys.exit(3)
if sys.argv[1] == "role":
    open("slug.py", "w").write("SLUG = 2\\n")
open(found.group(1), "w").write(sys.argv[2])
'''

HAND_OFF = {
    "claim": "done",
    "summary": "Changed slug.py.",
    "asked_for": "Change slug.py.",
    "evidence": [],
    "failures": [],
    "not_done_as_asked": [],
    "not_tested": ["Nothing was run."],
    "feedback": "None.",
}
VERDICT = {"verdict": "pass", "reasons": "The change does what was asked."}


def shape(name: str) -> dict:
    return json.loads((SHAPES / f"{name}.json").read_text(encoding="utf-8"))["shape"]


def place_in(folder: Path) -> Path:
    place = folder / "place"
    place.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@invalid")
    (place / "slug.py").write_text("SLUG = 1\n")
    for args in (["init", "-q", "."], ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run(["git", *args], cwd=place, env=env, check=True)
    return place


def make(name: str, request_id: str, purpose: str, work: Path, checkout: Path) -> None:
    folder = work / name
    records, kept = folder / "records", folder / "kept"
    for made in (records, kept, folder / "bin", folder / "ref"):
        made.mkdir(parents=True)
    stand_in = folder / "bin/stand_in.py"
    stand_in.write_text(STAND_IN)
    more = {}
    if name == "plain-exit-0":
        argv = ["/usr/bin/true"]
    elif name == "plain-exit-3":
        argv = ["/usr/bin/sh", "-c", "echo out-text; echo err-text >&2; exit 3"]
    else:
        answer, shape_name = (VERDICT, "verdict") if purpose == "judge" else (HAND_OFF, "hand-off")
        argv = ["/usr/bin/python3", str(stand_in), purpose, json.dumps(answer)]
        if name == "role-could-not-start":
            argv = [MISSING]
        references = []
        for reference in REFERENCES:
            file = folder / "ref" / f"{reference}.md"
            file.write_text(f"{reference}\n")
            references.append(shuttle.make_reference(reference, file))
        more = dict(
            instruction="Do the work.",
            statement_path=folder / "documents" / "statement.json",
            statement_shape=shape(shape_name),
            references=tuple(references),
            visible=(folder / "bin",),
        )
    call = shuttle.Call(
        request_id=request_id,
        purpose=purpose,
        thread="slugify",
        round=1,
        place=place_in(folder),
        argv=argv,
        time_limit_seconds=60,
        changes_to_place=purpose == "role",
        records=records,
        **more,
    )
    (folder / "documents").mkdir(exist_ok=True)
    with state_folder.open_state(records) as records_folder, state_folder.open_state(folder / "documents") as documents:
        verdict = shuttle.run_pick_call(call, checkout, records_folder, documents)
    if verdict.result is None:
        sys.exit(f"{name}: the call was not accepted: {verdict.kind}: {verdict.message}")
    result = verdict.result
    print(name, result.ending, result.reason, result.exit_code, result.statement_state)
    seen = (result.ending, result.exit_code, result.statement_state)
    if seen != EXPECTED[name]:
        sys.exit(f"{name}: expected {EXPECTED[name]}, got {seen}: {result.reason_text}; the set is left as it was")

    target = DATA / name
    if target.exists():
        for old in target.iterdir():
            old.unlink()
    target.mkdir(exist_ok=True)
    for source in sorted(records.iterdir()):
        if source.name.endswith(".outcome.json"):
            text = source.read_text(encoding="utf-8")
            host = json.loads(text)["receipt"]["execution"]["host"]["value"]
            text = text.replace(str(records), "{records}").replace(json.dumps(host), '"example-host"')
            if name == "role-could-not-start":
                text = text.replace(MISSING, "{program}")
            (target / source.name).write_text(text, encoding="utf-8")
        elif source.name.endswith((".statement.kept", ".standard-output.kept", ".standard-error.kept")):
            shutil.copyfile(source, target / source.name)


def main() -> None:
    checkout = Path(os.environ["SHUTTLE_CHECKOUT"]).resolve()
    with tempfile.TemporaryDirectory() as work:
        for name, request_id, purpose in (
            ("plain-exit-0", "slugify-r02", "command"),
            ("plain-exit-3", "plain-r01", "command"),
            ("role-done", "slugify-r04", "role"),
            ("role-could-not-start", "slugify-r04", "role"),
            ("judge-done", "slugify-r07", "judge"),
        ):
            make(name, request_id, purpose, Path(work), checkout)


if __name__ == "__main__":
    main()
