"""Signal and interface configuration."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml

CONFIG_DIR = Path(os.environ.get("ICU_CONFIG_DIR", Path(__file__).resolve().parents[2] / "config"))


@dataclass(frozen=True)
class Signal:
    code: str
    name: str
    canonical: str
    units: dict[str, tuple[float, float]]
    interval_s: int
    plausible: tuple[float, float]

    def to_canonical(self, value: float, unit: str) -> float | None:
        if unit not in self.units:
            return None
        scale, offset = self.units[unit]
        return round(value * scale + offset, 3)

    def is_plausible(self, value: float) -> bool:
        lo, hi = self.plausible
        return lo <= value <= hi


@dataclass(frozen=True)
class Interface:
    name: str
    device_tz: str
    expected_every_s: int
    stale_after_s: int
    signals: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    signals: dict[str, Signal]
    interfaces: dict[str, Interface]
    drift_threshold_s: int
    gap_tolerance: float
    replay_count_tolerance: float

    def signal_by_name(self, name: str) -> Signal:
        return next(s for s in self.signals.values() if s.name == name)


@cache
def load(config_dir: Path = CONFIG_DIR) -> Config:
    sig = yaml.safe_load((config_dir / "signals.yaml").read_text())["signals"]
    raw = yaml.safe_load((config_dir / "interfaces.yaml").read_text())
    signals = {
        code: Signal(code, s["name"], s["canonical"], {u: tuple(v) for u, v in s["units"].items()}, s["interval_s"], tuple(s["plausible"]))
        for code, s in sig.items()
    }
    interfaces = {
        n: Interface(n, i["device_tz"], i["expected_every_s"], i["stale_after_s"], tuple(i["signals"])) for n, i in raw["interfaces"].items()
    }
    q = raw["quality"]
    return Config(signals, interfaces, q["drift_threshold_s"], q["gap_tolerance"], q["replay_count_tolerance"])
