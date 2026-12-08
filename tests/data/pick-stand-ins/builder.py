#!/usr/bin/python3
"""Stand-in builder, run by Shuttle's command driver. Plays a model with a script, and a test steers it.

Standard input is the step's instruction followed by Shuttle's notice. The instruction is data and is never
read for a decision: the notice is the suffix after the last line that is exactly "Shuttle notice, version 3",
and the statement path is the one line of that suffix that begins "Write your statement as one JSON file at
this exact path: ", which must be there once and be an absolute path. `builder-steering.json`, beside this
script, is one UTF-8 JSON object with exactly `statement` (an object, or null), `exit_code` (an integer from
0 to 125) and `write_marker` (a boolean). When `write_marker` is true the script writes "built" and a newline
to `built.txt` in the folder it runs in (the place). It writes the statement object, as JSON, at the notice's
path when it is not null, and exits with the exit code.

Exit codes:
  the steering's exit_code  the steered run
  3                         the notice or the steering file is missing or malformed; nothing is written
"""
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

NOTICE_LINE = "Shuttle notice, version 3"
PATH_PREFIX = "Write your statement as one JSON file at this exact path: "
STEERING_FILE = "builder-steering.json"
MARKER_FILE, MARKER = "built.txt", "built\n"
REFUSED = 3


def notice_path(text):
    """The statement path of the appended notice, or None."""
    lines = text.split("\n")
    starts = [number for number, line in enumerate(lines) if line == NOTICE_LINE]
    if not starts:
        return None
    named = [line[len(PATH_PREFIX):] for line in lines[starts[-1] + 1:] if line.startswith(PATH_PREFIX)]
    if len(named) != 1 or not named[0].startswith("/"):
        return None
    return named[0]


def steering(folder):
    """The steering object, or None when the file is missing or not what it must be."""
    try:
        data = json.loads((folder / STEERING_FILE).read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or set(data) != {"statement", "exit_code", "write_marker"}:
        return None
    code = data["exit_code"]
    if isinstance(code, bool) or not isinstance(code, int) or not 0 <= code <= 125:
        return None
    if data["statement"] is not None and not isinstance(data["statement"], dict):
        return None
    if not isinstance(data["write_marker"], bool):
        return None
    return data


def main():
    path = notice_path(sys.stdin.read())
    steer = steering(Path(__file__).resolve().parent)
    if path is None or steer is None:
        print("the notice or the steering file is missing or malformed", file=sys.stderr)
        return REFUSED
    if steer["write_marker"]:
        Path(MARKER_FILE).write_text(MARKER, encoding="utf-8")
    if steer["statement"] is not None:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(steer["statement"], handle)
    return steer["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
