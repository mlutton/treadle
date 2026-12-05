"""Read a shape from its data file. The judging itself is `treadle/core/schema.py`."""

import json
from typing import Any

from treadle.core.schema import SHAPE_FILES, judge, load_document  # noqa: F401  (part of what this module offers)
from treadle.shell import state_folder

DATA = state_folder.real_path(__file__).parent.parent / "data"


def load_schema(name: str) -> dict[str, Any]:
    """The shape named `item`, `outcome` (both version 0) or `item/1`, `outcome/1`, from its data file."""
    if name not in SHAPE_FILES:
        raise ValueError(f"unknown shape {name!r}; the shapes are {sorted(SHAPE_FILES)}")
    return json.loads((DATA / SHAPE_FILES[name]).read_text(encoding="utf-8"))
