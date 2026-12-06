"""Lightweight schema registry and validation (Task 8).

A heavy schema registry is unnecessary on a 16 GB laptop. Instead we keep
declarative field specs in code and validate at ingestion. Schemas are additive:
unknown fields are allowed (schema-on-read) but declared required fields and
type/range constraints are enforced before a record is promoted past Bronze.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from math import isfinite
from typing import Any, Callable


@dataclass
class FieldSpec:
    name: str
    required: bool = True
    types: tuple[type, ...] = (object,)
    validator: Callable[[Any], bool] | None = None
    description: str = ""

    def check(self, value: Any) -> str | None:
        if value is None:
            return None if not self.required else f"{self.name}: required value is null"
        if self.types and not isinstance(value, self.types):
            return f"{self.name}: expected {[t.__name__ for t in self.types]}, got {type(value).__name__}"
        if self.validator and not self.validator(value):
            return f"{self.name}: failed constraint"
        return None


@dataclass
class Schema:
    name: str
    version: int
    fields: list[FieldSpec] = field(default_factory=list)

    @property
    def required_fields(self) -> list[str]:
        return [f.name for f in self.fields if f.required]

    def validate(self, record: dict[str, Any]) -> list[str]:
        """Return a list of human-readable errors (empty == valid)."""
        errors: list[str] = []
        for spec in self.fields:
            if spec.required and spec.name not in record:
                errors.append(f"{spec.name}: missing required field")
                continue
            err = spec.check(record.get(spec.name))
            if err:
                errors.append(err)
        return errors


def _numeric_in_range(lo: float, hi: float) -> Callable[[Any], bool]:
    def check(value: Any) -> bool:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return False
        return isfinite(number) and lo <= number <= hi
    return check


def _valid_acq_date(value: Any) -> bool:
    try:
        date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return False
    return True


def _valid_event_timestamp(value: Any) -> bool:
    try:
        datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    return True


def _valid_acq_time(value: Any) -> bool:
    if value in (None, ""):
        return True
    token = str(value).strip()
    if not token.isdigit() or len(token) > 4:
        return False
    token = token.zfill(4)
    return int(token[:2]) < 24 and int(token[2:]) < 60


def fire_event_timestamp(record: dict[str, Any]) -> str | None:
    """Return FIRMS acquisition time, preferring the original envelope timestamp."""
    event_ts = record.get("_event_ts")
    if event_ts:
        return str(event_ts)
    acq_date = record.get("acq_date")
    if not acq_date:
        return None
    raw_time = str(record.get("acq_time", "0") or "0").strip()
    if not raw_time.isdigit() or len(raw_time) > 4:
        return None
    token = raw_time.zfill(4)
    if int(token[:2]) >= 24 or int(token[2:]) >= 60:
        return None
    return f"{acq_date}T{token[:2]}:{token[2:]}:00Z"


# --- Declared FIRMS fire schema --------------------------------------------

FIRMS_FIRE = Schema(
    name="firms_fire",
    version=1,
    fields=[
        FieldSpec("latitude", types=(int, float, str), validator=_numeric_in_range(-90, 90)),
        FieldSpec("longitude", types=(int, float, str), validator=_numeric_in_range(-180, 180)),
        FieldSpec("acq_date", types=(str,), validator=_valid_acq_date),
        FieldSpec("acq_time", required=False, types=(int, str), validator=_valid_acq_time),
        FieldSpec("_event_ts", required=False, types=(str,), validator=_valid_event_timestamp),
        FieldSpec("confidence", required=False, types=(int, float, str)),
        FieldSpec(
            "frp", required=False, types=(int, float, str),
            validator=lambda value: value in ("", None) or _numeric_in_range(0, float("inf"))(value),
        ),
    ],
)

REGISTRY: dict[str, Schema] = {FIRMS_FIRE.name: FIRMS_FIRE}


def get_schema(name: str) -> Schema | None:
    return REGISTRY.get(name)
