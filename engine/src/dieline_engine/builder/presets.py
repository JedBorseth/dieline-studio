"""Builder presets: a named parametric function that turns a few inputs (L, W, D, a board)
into a builder structure. A preset is how a shop standard, or a common pattern, becomes a
builder part without anyone writing the structure by hand. The structure it makes is an
ordinary one: the part records it, and the record reopens by running the preset again
with today's rules.

Adding a preset: write its `make` (inputs → structure, with the formulas as expressions so
the record shows them), list its inputs, register it. Each preset also says what its inputs
mean as measured sizes (`targets`), so the fold model can compare a score-size preset (a
shop standard's formulas) with what the folded part really measures.

Presets here:

- `pad`: a flat pad, layer pad or slip sheet of a given size (pattern 5.1).
- `layer_pad`: a pad for a box's inside, less a drop-in clearance (provisional 1/8 per axis).
- `five_panel_wrap`: a five-panel wrap from inside L x W x D, with the builder's generic,
  provisional allowance rules (pattern 5.2).
- `5pw`: R&L's 5PW standard (five-panel wrap) with the standard's own formulas, as score sizes.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .kinds import KINDS
from .model import BuilderRefused


@dataclass(frozen=True, slots=True)
class PresetInput:
    id: str
    description: str
    kind: str = "length"  # length | choice
    default: Any = None  # None: required
    choices: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "kind": self.kind, "description": self.description}
        if self.default is not None:
            out["default"] = self.default
        else:
            out["required"] = True
        if self.choices:
            out["choices"] = list(self.choices)
        return out


@dataclass(frozen=True, slots=True)
class Preset:
    id: str
    name: str
    description: str
    pattern: str  # pad | wrap | ...
    inputs: tuple[PresetInput, ...]
    make: Callable[[dict[str, Any], str], dict[str, Any]]  # (inputs, units) -> structure
    # (inputs) -> [(panel, dim, expression in the structure's names, what it is)]: the sizes the inputs
    # stand for, measured inside the folded part.
    targets: Callable[[dict[str, Any]], list[tuple[str, str, str, str]]] = lambda v: []
    # (inputs as resolved values in inches, keyed by input id) -> a failed check's message, or None.
    rule: Callable[[dict[str, float]], str | None] = lambda v: None
    standard: str | None = None  # the shop standard it replicates
    calibrated: bool = False
    notes: tuple[str, ...] = field(default=())
    requires_kinds: tuple[str, ...] = field(default=())

    def missing_kinds(self) -> list[str]:
        return [k for k in self.requires_kinds if k not in KINDS]

    def build_structure(self, params: dict[str, Any], units: str, board: Any = None) -> dict[str, Any]:
        sig = inspect.signature(self.make)
        if len(sig.parameters) >= 3:
            return self.make(params, units, board)  # type: ignore[call-arg]
        return self.make(params, units)

    def check_ready(self) -> None:
        missing = self.missing_kinds()
        if missing:
            raise BuilderRefused(
                f"preset {self.id!r} ({self.standard or self.name}) is waiting for "
                f"{'/'.join(missing)}, which {'is' if len(missing) == 1 else 'are'} not yet supported"
            )

    def resolve(self, given: Any) -> dict[str, Any]:
        if given is None:
            given = {}
        if not isinstance(given, dict):
            raise BuilderRefused(f"preset {self.id}'s params must be an object: {self.usage()}")
        known = {i.id: i for i in self.inputs}
        unknown = sorted(set(given) - set(known))
        if unknown:
            raise BuilderRefused(f"preset {self.id} has no input(s) {', '.join(unknown)}; {self.usage()}")
        out: dict[str, Any] = {}
        for i in self.inputs:
            v = given.get(i.id, i.default)
            if v is None:
                raise BuilderRefused(f"preset {self.id} needs {i.id} ({i.description}); {self.usage()}")
            if i.kind == "choice" and v not in i.choices:
                raise BuilderRefused(f"preset {self.id}: {i.id} must be one of {', '.join(i.choices)}")
            if i.kind == "length" and (isinstance(v, bool) or not isinstance(v, (int, float, str))):
                raise BuilderRefused(f"preset {self.id}: {i.id} must be a length (a number, fraction or expression)")
            out[i.id] = v
        return out

    def usage(self) -> str:
        return "inputs: " + ", ".join(f"{i.id} ({i.description})" for i in self.inputs)

    def structure(self, given: Any, units: str, board: Any = None) -> dict[str, Any]:
        return self.build_structure(self.resolve(given), units, board)

    def to_dict(self) -> dict[str, Any]:
        out = {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "pattern": self.pattern,
            "inputs": [i.to_dict() for i in self.inputs],
            "calibrated": self.calibrated,
        }
        if self.standard:
            out["standard"] = self.standard
        if self.notes:
            out["notes"] = list(self.notes)
        missing = self.missing_kinds()
        if missing:
            out["waiting_for"] = missing
        return out


PRESETS: dict[str, Preset] = {}


def register(p: Preset) -> Preset:
    PRESETS[p.id] = p
    return p


def get_preset(pid: Any) -> Preset:
    if isinstance(pid, str) and pid in PRESETS:
        return PRESETS[pid]
    raise BuilderRefused(f"no builder preset {pid!r}; presets: {', '.join(PRESETS)}")


def _flute(v: dict[str, Any], default: str) -> str:
    return v.get("flute") or default


FLUTE = PresetInput(
    "flute", "the flat blank's flute axis: x (along the length) or y (across it)", "choice", "y", ("x", "y")
)

# ------------------------------------------------------------------ pads (5.1)


def _pad(v: dict[str, Any], units: str) -> dict[str, Any]:
    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"]},
        "root": {"name": "pad", "w": "L", "h": "W", "dims": "score"},
    }


register(
    Preset(
        "pad",
        "Pad, layer pad or slip sheet",
        "A flat pad cut to L x W: no folds. Add holes, vents, windows or notches with features.",
        "pad",
        (PresetInput("L", "pad length (left-right)"), PresetInput("W", "pad width (front-back)"), FLUTE),
        _pad,
    )
)


def _layer_pad(v: dict[str, Any], units: str) -> dict[str, Any]:
    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"]},
        "params": {"C": v["clearance"]},
        "root": {"name": "pad", "w": "L - C", "h": "W - C", "dims": "score"},
    }


register(
    Preset(
        "layer_pad",
        "Layer pad for a box",
        "A pad that drops into a box of inside L x W: each size less the drop-in clearance (default 1/8 in total "
        "per axis, provisional, as for partitions).",
        "pad",
        (
            PresetInput("L", "the box's inside length"),
            PresetInput("W", "the box's inside width"),
            PresetInput("clearance", "total drop-in clearance per axis", "length", "1/8in"),
            FLUTE,
        ),
        _layer_pad,
        notes=("the 1/8 in clearance is an industry default, not calibrated",),
    )
)

# ------------------------------------------------------------------ wraps (5.2)

WRAP = ("side_front", "top", "side_back", "closure")


def _end_flaps(panels: list[str], depth: str) -> list[dict[str, Any]]:
    out = []
    for p in panels:
        for edge in ("left", "right"):
            out.append({"to": p, "edge": edge, "name": f"{p}_flap_{edge}", "depth": depth})
    return out


def _five_panel(v: dict[str, Any], units: str) -> dict[str, Any]:
    """Bottom (root), the front side on its front edge, and a chain round the back: back side, top,
    closure (lapping over the front side, outside it). End flaps on every panel."""
    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "root": {"name": "bottom", "w": "L", "h": "W", "dims": "inside"},
        "attach": [
            {"to": "bottom", "edge": "front", "name": "side_front", "depth": "D"},
            *_end_flaps(["bottom", "side_front", "side_back", "top", "closure"], "D"),
        ],
        "chains": [
            {
                "name": "wrap",
                "to": "bottom",
                "edge": "back",
                "panels": [
                    {"name": "side_back", "depth": "D"},
                    {"name": "top", "depth": "W"},
                    {"name": "closure", "depth": "D"},
                ],
            }
        ],
        "sequence": ["side_front", "side_back", "top", "closure"],
    }


def _wrap_targets(v: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    return [
        ("bottom", "w", "L", "inside length"),
        ("bottom", "h", "W", "inside width (across the bottom)"),
        ("side_front", "depth", "D", "inside depth at the front"),
        ("side_back", "depth", "D", "inside depth at the back"),
        ("top", "depth", "W", "inside width under the top"),
    ]


register(
    Preset(
        "five_panel_wrap",
        "Five-panel wrap (generic rules)",
        "A five-panel wrap round an inside L x W x D product: bottom, front side, back side, top and a closure "
        "panel lapping outside the front side, with end flaps D deep on every panel and 3/8 in slots between "
        "them. Sizes come from the builder's generic, provisional allowance rules.",
        "wrap",
        (
            PresetInput("L", "inside length (along the wrap's spine)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth"),
            FLUTE,
        ),
        _five_panel,
        _wrap_targets,
    )
)


def _5pw(v: dict[str, Any], units: str) -> dict[str, Any]:
    """R&L's 5PW, re-expressed as a builder structure. The standard draws (inches):

    - five panels across the blank: D+IL, W+CAL, D+CAL, W+CAL, D+IL (the first and last lap on one wall)
    - body length (L+4*CAL-2*IL+0.125), the panels' end flaps D deep beyond it at both ends
    - 3/8 slots centred on each panel score between the end flaps
    - "W/O Corner Cut" (the default): the first panel has end flaps too; "W/ Corner Cut" cuts them away.

    All as score sizes: the formulas are the standard's, not the builder's allowance rules.
    """
    corner_cut = v["corner_cut"] == "yes"
    s: dict[str, Any] = {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "root": {"name": "bottom", "w": "L + 4*CAL - 2*IL + 1/8in", "h": "W + CAL", "dims": "score"},
        "attach": [{"to": "bottom", "edge": "front", "name": "side_front", "depth": "D + IL"}],
        "chains": [
            {
                "name": "wrap",
                "to": "bottom",
                "edge": "back",
                "panels": [
                    {"name": "side_back", "depth": "D + CAL"},
                    {"name": "top", "depth": "W + CAL"},
                    {"name": "closure", "depth": "D + IL"},
                ],
            }
        ],
        "sequence": ["side_front", "side_back", "top", "closure"],
    }
    flapped = ["bottom", "side_back", "top", "closure"] + ([] if corner_cut else ["side_front"])
    s["attach"] += _end_flaps(flapped, "D")
    return s


register(
    Preset(
        "5pw",
        "Five-panel wrap, R&L 5PW",
        "R&L's 5PW standard: a five-panel wrap with end flaps, drawn with the standard's own formulas "
        "(score sizes). The fold model compares what it measures folded with the inside L x W x D.",
        "wrap",
        (
            PresetInput("L", "inside length; the standard needs L > W and L > D"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth"),
            PresetInput(
                "corner_cut",
                "yes: the standard's 'W/ Corner Cut' (no end flaps on the first side panel)",
                "choice",
                "no",
                ("no", "yes"),
            ),
            FLUTE,
        ),
        _5pw,
        _wrap_targets,
        rule=lambda v: (
            None
            if v["L"] > v["W"] and v["L"] > v["D"]
            else "Length must be greater than width & depth (the 5PW standard's own check)"
        ),
        standard="5PW",
        notes=(
            "formulas copied from the 5PW standard's construction script; not yet verified by an ArtiosCAD rebuild",
            "the standard's own check: length must be greater than width and depth",
        ),
    )
)


def catalog() -> list[dict[str, Any]]:
    return [p.to_dict() for p in PRESETS.values()]


# The shop's tray, mailer, and glued-carton standards register themselves.
from . import mailer_presets as _mailer_presets  # noqa: E402, F401
from . import tray_presets as _tray_presets  # noqa: E402, F401
