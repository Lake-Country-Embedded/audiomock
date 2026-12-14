"""Typed views over audiomockd responses."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

__all__ = [
    "ActiveJob",
    "AudioFormat",
    "Capture",
    "DeviceInfo",
    "EchoPath",
    "LinkResult",
    "Status",
]


@dataclass(frozen=True)
class AudioFormat:
    sample_rate: int
    channels: int
    sample_format: str

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> "AudioFormat":
        return cls(
            sample_rate=int(raw["sample_rate"]),
            channels=int(raw["channels"]),
            sample_format=str(raw["sample_format"]),
        )


@dataclass(frozen=True)
class ActiveJob:
    """What a device pair is currently doing, if anything.

    ``kind`` is one of ``Tone``, ``Playback``, ``Recording``, ``Streaming`` or
    ``Loopback``; ``detail`` carries that variant's fields.
    """

    kind: str
    detail: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, raw: Any) -> Optional["ActiveJob"]:
        if raw is None:
            return None
        if isinstance(raw, str):
            return cls(kind=raw)  # unit variant, e.g. "Loopback"
        # Externally tagged: {"Tone": {...}}
        kind, detail = next(iter(raw.items()))
        return cls(kind=kind, detail=dict(detail) if isinstance(detail, dict) else {})


@dataclass(frozen=True)
class EchoPath:
    """The simulated echo path on a device, as the daemon reports it."""

    taps: List[tuple]  # (delay_ms, gain_db)
    drive_db: Optional[float]
    noise_dbfs: Optional[float]
    base_delay_ms: float
    underruns: int

    @classmethod
    def from_json(cls, raw: Any) -> Optional["EchoPath"]:
        if not raw:
            return None
        return cls(
            taps=[(float(t["delay_ms"]), float(t["gain_db"])) for t in raw.get("taps", [])],
            drive_db=raw.get("drive_db"),
            noise_dbfs=raw.get("noise_dbfs"),
            base_delay_ms=float(raw.get("base_delay_ms", 0.0)),
            underruns=int(raw.get("underruns", 0)),
        )


@dataclass(frozen=True)
class DeviceInfo:
    name: str
    source_description: str
    sink_description: str
    format: AudioFormat
    active_job: Optional[ActiveJob]
    # Per-side jobs. ``sides_known`` is False against a daemon that only
    # reports the merged ``active_job``, which hides a sink recording whenever
    # the source is busy.
    source_job: Optional[ActiveJob] = None
    sink_job: Optional[ActiveJob] = None
    sides_known: bool = False
    echo: Optional[EchoPath] = None

    @property
    def busy(self) -> bool:
        return self.active_job is not None

    @property
    def recording(self) -> bool:
        return self.sink_job is not None and self.sink_job.kind == "Recording"

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> "DeviceInfo":
        return cls(
            name=str(raw["name"]),
            source_description=str(raw.get("source_description", "")),
            sink_description=str(raw.get("sink_description", "")),
            format=AudioFormat.from_json(raw["format"]),
            active_job=ActiveJob.from_json(raw.get("active_job")),
            source_job=ActiveJob.from_json(raw.get("source_job")),
            sink_job=ActiveJob.from_json(raw.get("sink_job")),
            sides_known="source_job" in raw or "sink_job" in raw,
            echo=EchoPath.from_json(raw.get("echo")),
        )


@dataclass(frozen=True)
class Status:
    version: str
    uptime_secs: float
    devices: List[DeviceInfo]

    def device(self, name: str) -> Optional[DeviceInfo]:
        return next((d for d in self.devices if d.name == name), None)

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> "Status":
        return cls(
            version=str(raw.get("version", "")),
            uptime_secs=float(raw.get("uptime_secs", 0.0)),
            devices=[DeviceInfo.from_json(d) for d in raw.get("devices", [])],
        )


@dataclass(frozen=True)
class LinkResult:
    """Outcome of wiring a device pair into the PipeWire graph.

    ``created`` is the assertion that matters. A failed link is not an error --
    the daemon happily reports zero links made, recording still produces a
    valid all-zero WAV, and the test passes for the wrong reason. Always check
    :attr:`linked`.
    """

    device: str
    created: int
    removed: int

    @property
    def linked(self) -> bool:
        return self.created > 0

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> "LinkResult":
        return cls(
            device=str(raw.get("device", "")),
            created=int(raw.get("created", 0)),
            removed=int(raw.get("removed", 0)),
        )


@dataclass(frozen=True)
class Capture:
    """A finished recording of the DUT's emulated audio output.

    Analysis lives in the test framework (``common/audio/analysis.py``), not
    here: audiomock is a transport, and the DSP it would need already exists and
    is proven by the beep-feedback tests.
    """

    path: Path
    device: str
    requested_seconds: Optional[float]

    def exists(self) -> bool:
        return self.path.is_file() and self.path.stat().st_size > 0

    @property
    def size_bytes(self) -> int:
        return self.path.stat().st_size if self.path.is_file() else 0
