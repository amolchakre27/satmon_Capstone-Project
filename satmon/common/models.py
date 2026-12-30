"""Domain model, validation and normalisation of telemetry packets."""
import math
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ID = r"^[A-Za-z0-9_-]{1,64}$"

# accepted unit -> (canonical unit, conversion)
UNITS = {
    "temperature": {"C": ("C", lambda v: v), "K": ("C", lambda v: v - 273.15),
                    "F": ("C", lambda v: (v - 32) * 5 / 9)},
    "voltage": {"V": ("V", lambda v: v), "mV": ("V", lambda v: v / 1000)},
    "current": {"A": ("A", lambda v: v), "mA": ("A", lambda v: v / 1000)},
    "battery": {"%": ("%", lambda v: v)},
    "radiation": {"mSv/h": ("mSv/h", lambda v: v), "uSv/h": ("mSv/h", lambda v: v / 1000)},
    "signal": {"dBm": ("dBm", lambda v: v)},
}


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sensor_id: str = Field(pattern=ID)
    metric: str
    value: float
    unit: str

    @model_validator(mode="after")
    def normalise(self):
        self.metric = self.metric.strip().lower()
        if self.metric not in UNITS:
            raise ValueError(f"unknown metric '{self.metric}'")
        if self.unit not in UNITS[self.metric]:
            raise ValueError(f"unit '{self.unit}' is not valid for {self.metric}")
        unit, convert = UNITS[self.metric][self.unit]
        value = convert(self.value)
        if not math.isfinite(value):
            raise ValueError("value must be a finite number")
        self.value, self.unit = round(value, 6), unit
        return self


class TelemetryPacket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    packet_id: str = Field(pattern=ID)
    satellite_id: str = Field(pattern=ID)
    module_id: str = Field(pattern=ID)
    ts: datetime
    seq: int = Field(ge=0)
    readings: list[Reading] = Field(min_length=1, max_length=200)

    @field_validator("ts")
    @classmethod
    def to_utc(cls, ts: datetime) -> datetime:
        if ts.tzinfo is None:
            raise ValueError("ts must include a timezone")
        ts = ts.astimezone(timezone.utc)
        if ts > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("ts is in the future")
        # MongoDB and Cassandra keep milliseconds, so truncate once here
        return ts.replace(microsecond=ts.microsecond // 1000 * 1000)
