"""Colours and line styles of the chart series, read from ``palette.json`` (the one definition: the page
script receives the same data in its JSON config, so no colour is written twice)."""

from __future__ import annotations

import json
from pathlib import Path

PALETTE: dict = json.loads((Path(__file__).with_name("palette.json")).read_text(encoding="utf-8"))
SERIES: dict[str, dict] = PALETTE["series"]

# the comparison's series, by the slot the services give them
SLOT_SERIES = ("strategy", "rk45", "dop853", "fixed_guarantee", "fixed_steps", "fixed_user")
COMPONENT_SERIES = ("x1", "x2", "x3", "x4")  # components of a system


def series_for_slot(slot: int) -> str:
    return SLOT_SERIES[slot]
