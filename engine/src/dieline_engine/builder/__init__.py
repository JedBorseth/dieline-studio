"""The panel builder: one-off parts described as panels and how they join
(docs/DESIGN-SYSTEM.md, "Panel builder", and "Builder as built").

A builder part's parameters (`BuilderParams`) are its structure, or a preset and
its inputs, plus the features and artwork every part can carry. The engine does
the arithmetic (allowance.py), the drawing (layout.py), the fold model (fold.py)
and the face map (facemap.py); nothing here takes coordinates.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator

from ..boards import DEFAULT_BOARD
from ..checks import CheckResult
from .kinds import catalog as kinds_catalog
from .model import MAX_PANELS, MAX_PROFILE_PARAMS, BuilderRefused
from .presets import PRESETS, get_preset

BUILDER = "builder"


class BuilderParams(BaseModel):
    """A builder part: its structure (or the preset that makes it), board and units, features and artwork."""

    model_config = ConfigDict(extra="forbid")

    style: Literal["builder"] = BUILDER
    units: Literal["in", "mm"] = "in"
    board: str = DEFAULT_BOARD
    structure: dict[str, Any] = Field(default_factory=dict)
    # {"id": preset id, "params": {...}}: when set, the structure is the preset's, made again with today's rules.
    preset: dict[str, Any] | None = None
    features: list[dict[str, Any]] = Field(default_factory=list)
    artwork: list[dict[str, Any]] = Field(default_factory=list)
    acknowledged: list[str] = Field(default_factory=list)

    @field_validator("features", mode="before")
    @classmethod
    def _features(cls, v: Any) -> list[dict[str, Any]]:
        from ..designs import check_features  # noqa: PLC0415

        return check_features(v)

    @field_validator("artwork", mode="before")
    @classmethod
    def _artwork(cls, v: Any) -> list[dict[str, Any]]:
        from ..designs import check_artwork  # noqa: PLC0415

        return check_artwork(v)

    @field_validator("acknowledged", mode="before")
    @classmethod
    def _acks(cls, v: Any) -> list[str]:
        from ..designs import check_acks  # noqa: PLC0415

        return check_acks(v)

    @model_validator(mode="after")
    def _structure(self) -> BuilderParams:
        if self.preset is not None:
            if not isinstance(self.preset, dict) or set(self.preset) - {"id", "params"}:
                raise ValueError("preset must be {id, params}")
            p = get_preset(self.preset.get("id"))
            params = p.resolve(self.preset.get("params"))
            object.__setattr__(self, "preset", {"id": p.id, "params": params})
            object.__setattr__(self, "structure", p.build_structure(params, self.units, self.board))
        if not self.structure:
            raise ValueError("a builder part needs a structure or a preset")
        if len(json.dumps(self.structure)) > 60_000:
            raise ValueError("the structure is too big")
        return self

    @model_serializer(mode="wrap")
    def _dump(self, handler: Any) -> dict[str, Any]:
        from ..designs import drop_empty  # noqa: PLC0415

        out = drop_empty(handler(self))
        if out.get("preset") is None:
            out.pop("preset", None)
        return out

    # ------------------------------------------------------------ what the rest of the engine asks a part

    def display_name(self, st: Any) -> str:
        from ..checks import fmt_in  # noqa: PLC0415

        root = st.root
        if self.preset:
            p = PRESETS[self.preset["id"]]
            v = self.preset["params"]
            dims = "x".join(str(v[k]) for k in ("L", "W", "D") if k in v)
            return f"{p.standard or p.id} {dims} {self.board}".strip()
        return f"Builder {root.name} {fmt_in(round(root.w_req, 4))}x{fmt_in(round(root.h_req, 4))} {self.board}"

    def preset_targets(self) -> list[tuple[str, str, str, str]]:
        if not self.preset:
            return []
        return PRESETS[self.preset["id"]].targets(self.preset["params"])

    def dims_in(self):
        """The folded part's inside, for fit links and a partition set's container."""
        from ..styles import Dims  # noqa: PLC0415

        meta = built(self)[0].meta
        cav = meta.get("inside_in")
        if not cav:
            raise ValueError("this builder part has no closed inside (walls on all four sides of its base)")
        return Dims(cav["length"], cav["width"], cav["depth"])


_CACHE: OrderedDict[str, Any] = OrderedDict()


def built(params: BuilderParams):
    """(dieline, BuiltPart) for a part, cached on its parameters (the drawing is copied by callers that change it)."""
    import copy  # noqa: PLC0415

    from .pipeline import draw  # noqa: PLC0415

    key = json.dumps(params.model_dump(exclude={"features", "artwork", "acknowledged"}), sort_keys=True)
    hit = _CACHE.get(key)
    if hit is None:
        hit = draw(params)
        _CACHE[key] = hit
        while len(_CACHE) > 32:
            _CACHE.popitem(last=False)
    else:
        _CACHE.move_to_end(key)
    d, part = hit
    return copy.deepcopy(d), part


def build(params: BuilderParams):
    """The part's dieline with its face map and summary (features and artwork are applied by designs.build)."""
    return built(params)[0]


def checks_for(params: BuilderParams) -> list[CheckResult]:
    from .pipeline import checks  # noqa: PLC0415

    return checks(built(params)[1])


def read_back(params: BuilderParams) -> str:
    from .pipeline import read_back as rb  # noqa: PLC0415

    return rb(built(params)[1])


def catalog() -> dict[str, Any]:
    from .layout import WRAP_SLOT  # noqa: PLC0415

    return {
        "presets": [p.to_dict() for p in PRESETS.values()],
        "kinds": kinds_catalog(),
        "edges": {"root": ["front", "back", "left", "right"], "panel": ["free", "left", "right"]},
        "spans": ["full", {"centred": "length"}, {"from": "end", "offset": "length", "length": "length"}],
        "profiles": ["square", {"tapered": "degrees or [left, right]"}, {"rounded": "radius"}],
        "corners": {
            "types": ["slot", "relief", "mitre", "none"],
            "defaults": {
                "across a hinge (a wrap spine)": f"slot {WRAP_SLOT:g} in",
                "on one edge": "none (a slit)",
                "at a panel's corner": "none (open)",
            },
        },
        "dims": ["inside", "outside", "score"],
        "limits": {"panels": MAX_PANELS, "profile_params": MAX_PROFILE_PARAMS},
        "provisional": "every builder allowance is a generic rule (IL per 90 degree fold, one CAL per wrapped "
        "layer) until its pattern is calibrated against a shop reference",
    }


__all__ = ["BUILDER", "BuilderParams", "BuilderRefused", "build", "built", "catalog", "checks_for", "read_back"]
