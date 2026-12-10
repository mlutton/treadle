"""The Treadle command line: `validate`, `place`, `pick` and `rule`.

Exit codes. `validate`: 0 the file has the shape, 1 it does not, 2 it cannot be read as JSON. `place`: 0 the place was
made, 1 it could not be. `pick`: those of `treadle.core.pick_loop`'s table (0 to 4). `rule`: those of
`treadle.core.rule` (0, 2, 3 or 4). Wrong arguments are 2.
"""

import os
import sys
from pathlib import Path

from treadle.shell import pick_command, place, rule, schema
from treadle.core import shapes

USAGE = (
    "usage: python3 -m treadle validate item|outcome <file>\n"
    "       python3 -m treadle place <item file> <folder>\n"
    "       python3 -m treadle pick <item file>\n"
    "       python3 -m treadle rule <pick id> <decision> --reason <text>"
)


def discard_if_unwritable(stream) -> None:
    """Point a stream that cannot be flushed at the null device, so that the interpreter's own flush at exit cannot
    replace the command's exit code with 120. A missing stream, or one with no descriptor, is left alone."""
    if stream is None:
        return
    try:
        stream.flush()
    except (OSError, ValueError):
        try:
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, stream.fileno())
        except (OSError, ValueError):
            pass


def main(argv: list[str]) -> int:
    if argv[:1] in (["pick"], ["rule"]):
        command = pick_command if argv[0] == "pick" else rule
        code = command.main(argv, os.environ)
        discard_if_unwritable(sys.stdout)
        discard_if_unwritable(sys.stderr)
        return code

    if len(argv) == 3 and argv[0] == "place":
        try:
            commit = place.make_place_from_item(Path(argv[1]), Path(argv[2]))
        except (OSError, ValueError, place.PlaceError) as error:
            print(f"cannot make place: {error}", file=sys.stderr)
            return 1
        print(commit)
        return 0

    if len(argv) != 3 or argv[0] != "validate" or argv[1] not in shapes.KINDS:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        data = open(argv[2], "rb").read()
    except OSError as error:
        print(f"cannot read {argv[2]}: {error.strerror or error}", file=sys.stderr)
        return 2
    document, problem = schema.load_document(data)
    if problem is not None:
        print(f"cannot read {argv[2]} as JSON: {problem}", file=sys.stderr)
        return 2
    problems = schema.judge(document, schema.load_schema(shapes.shape_name(argv[1], document)))
    if problems:
        for line in problems:
            print(line)
        return 1
    print("valid")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
