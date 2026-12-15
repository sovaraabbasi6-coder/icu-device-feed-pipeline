"""Synthetic bedside device feeds with the faults real ICU interfaces have.

Seven hours of vitals from three gateways, starting at midnight Eastern on
the night the clocks fall back (2026-11-01), so local device times between
01:00 and 02:00 happen twice. One file per gateway per hour. Injected:

* GW-ICU-A sends local time without an offset; MON-A3's clock runs 7 minutes fast;
* GW-ICU-B sends UTC; MON-B1 sends SpO2 as a fraction, MON-B4 NIBP in kPa,
  MON-B2 temperature in Fahrenheit, MON-B3 drops out for 40 minutes;
* malformed messages and observations (missing visit number, "---" values,
  an unknown code, a non-UCUM unit) and one implausible heart rate;
* GW-ICU-A re-sends half of an hour's messages in a second file;
* GW-STEPDOWN stops sending after its fifth hour;
* a corrected GW-ICU-B file that fixes a temperature unit (should release)
  and a "corrected" GW-ICU-A file that lost an encounter (should be held).
"""
from __future__ import annotations

import csv
import json
import math
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import hl7

ET = ZoneInfo("America/New_York")
START = datetime(2026, 11, 1, 4, 0, tzinfo=UTC)  # 00:00 EDT
HOURS = 7
CODES = {
    "heart_rate": ("147842", "MDC_ECG_HEART_RATE", "/min"),
    "spo2": ("150456", "MDC_PULS_OXIM_SAT_O2", "%"),
    "resp_rate": ("151562", "MDC_RESP_RATE", "/min"),
    "nibp_systolic": ("150021", "MDC_PRESS_BLD_NONINV_SYS", "mm[Hg]"),
    "nibp_diastolic": ("150022", "MDC_PRESS_BLD_NONINV_DIA", "mm[Hg]"),
    "temperature": ("150344", "MDC_TEMP", "Cel"),
}


@dataclass
class Bed:
    gateway: str
    device: str
    bed: str
    encounter: str
    mrn: str
    signals: tuple[str, ...]
    clock_skew_s: int = 0


def _beds() -> list[Bed]:
    full = tuple(CODES)
    beds = []
    for i in range(1, 5):
        beds.append(Bed("GW-ICU-A", f"MON-A{i}", f"ICU^A{i}^1", f"V100{i}", f"MRN20{i}", full, 420 if i == 3 else 0))
        beds.append(Bed("GW-ICU-B", f"MON-B{i}", f"ICU^B{i}^1", f"V200{i}", f"MRN30{i}", full))
    for i in range(1, 4):
        beds.append(Bed("GW-STEPDOWN", f"MON-S{i}", f"SDU^S{i}^1", f"V300{i}", f"MRN40{i}",
                        ("heart_rate", "spo2", "nibp_systolic", "nibp_diastolic", "temperature")))
    return beds


def _fmt_local(t: datetime) -> str:
    return t.astimezone(ET).strftime("%Y%m%d%H%M%S")


def _fmt_offset(t: datetime, tz) -> str:
    local = t.astimezone(tz)
    off = local.utcoffset()
    mins = int(off.total_seconds() // 60)
    sign = "+" if mins >= 0 else "-"
    return local.strftime("%Y%m%d%H%M%S") + f"{sign}{abs(mins) // 60:02d}{abs(mins) % 60:02d}"


class Sim:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.beds = _beds()
        self.files: list[dict] = []
        self.truth: dict = {}
        self.ctl = 0

    def value(self, bed: Bed, signal: str, t: datetime) -> tuple[str, str]:
        phase = (t - START).total_seconds() / 3600 + sum(map(ord, bed.device)) % 7
        base = {
            "heart_rate": 82 + 10 * math.sin(phase), "spo2": 96 + 1.5 * math.sin(phase / 2), "resp_rate": 17 + 3 * math.sin(phase),
            "nibp_systolic": 124 + 12 * math.sin(phase), "nibp_diastolic": 74 + 6 * math.sin(phase), "temperature": 37.0 + 0.4 * math.sin(phase / 3),
        }[signal] + self.rng.gauss(0, 0.8)
        unit = CODES[signal][2]
        if bed.device == "MON-B1" and signal == "spo2":
            return f"{base / 100:.3f}", "1"
        if bed.device == "MON-B4" and signal in ("nibp_systolic", "nibp_diastolic"):
            return f"{base / 7.50062:.2f}", "kPa"
        if bed.device == "MON-B2" and signal == "temperature":
            return f"{base * 9 / 5 + 32:.1f}", "[degF]"
        decimals = 1 if signal == "temperature" else 0
        return f"{base:.{decimals}f}", unit

    def message(self, bed: Bed, t: datetime) -> str:
        self.ctl += 1
        device_clock = t + timedelta(seconds=bed.clock_skew_s)
        sent = t + timedelta(seconds=self.rng.randint(8, 25))
        obx = []
        minute = int((t - START).total_seconds() // 60)
        for s in bed.signals:
            if s in ("nibp_systolic", "nibp_diastolic") and minute % 15:
                continue
            if s == "temperature" and minute % 60:
                continue
            if s == "resp_rate" and bed.gateway == "GW-STEPDOWN":
                continue
            code, name, _ = CODES[s]
            v, u = self.value(bed, s, t)
            when = _fmt_local(device_clock) if bed.gateway != "GW-ICU-B" else _fmt_offset(device_clock, UTC)
            obx.append((code, name, v, u, when, bed.device, "NM"))
        gw_tz = UTC if bed.gateway == "GW-ICU-B" else ET
        return hl7.build(f"{bed.gateway[-1]}{self.ctl:08d}", bed.gateway, _fmt_offset(sent, gw_tz), bed.mrn, bed.encounter, bed.bed, obx)

    def hour(self, gateway: str, h: int) -> list[str]:
        msgs = []
        t0 = START + timedelta(hours=h)
        for m in range(60):
            t = t0 + timedelta(minutes=m)
            for bed in self.beds:
                if bed.gateway != gateway:
                    continue
                if bed.device == "MON-B3" and datetime(2026, 11, 1, 6, 10, tzinfo=UTC) <= t < datetime(2026, 11, 1, 6, 50, tzinfo=UTC):
                    continue
                msgs.append(self.message(bed, t))
        return msgs

    def add(self, gateway: str, name: str, msgs: list[str], received: datetime, replaces: str | None = None) -> None:
        self.files.append({"interface": gateway, "file_name": name, "text": "\r".join(msgs) + "\r",
                           "received_at": received, "replaces": replaces})

    def run(self) -> None:
        for h in range(HOURS):
            received = START + timedelta(hours=h + 1, minutes=2)
            for gw in ("GW-ICU-A", "GW-ICU-B", "GW-STEPDOWN"):
                if gw == "GW-STEPDOWN" and h >= 5:
                    continue
                msgs = self.hour(gw, h)
                name = f"{gw}_{START + timedelta(hours=h):%Y%m%dT%H}.hl7"
                if gw == "GW-ICU-B" and h == 2:
                    msgs = self.corrupt(msgs)
                if gw == "GW-ICU-B" and h == 4:
                    original = [m.replace("|[degF]^[degF]^UCUM|", "|Cel^Cel^UCUM|") for m in msgs]
                    self.add(gw, name, original, received)
                    self.add(gw, name.replace(".hl7", "_corrected.hl7"), msgs, received + timedelta(minutes=40), replaces=name)
                    self.truth["released_correction"] = name.replace(".hl7", "_corrected.hl7")
                    continue
                if gw == "GW-ICU-A" and h == 5:
                    self.add(gw, name, msgs, received)
                    bad = [m for m in msgs if _encounter(m) != "V1002"]
                    self.add(gw, name.replace(".hl7", "_corrected.hl7"), bad, received + timedelta(minutes=30), replaces=name)
                    self.truth["held_correction"] = name.replace(".hl7", "_corrected.hl7")
                    self.truth["held_missing_encounter"] = "V1002"
                    continue
                self.add(gw, name, msgs, received)
                if gw == "GW-ICU-A" and h == 3:
                    self.add(gw, name.replace(".hl7", "_resend.hl7"), msgs[: len(msgs) // 2], received + timedelta(minutes=9))
                    self.truth["resend_file"] = name.replace(".hl7", "_resend.hl7")
                    self.truth["resend_messages"] = len(msgs) // 2
        self.truth.update({
            "drifted_device": "MON-A3", "drift_s": 420, "gap_device": "MON-B3", "gap_minutes": 40,
            "stale_interface": "GW-STEPDOWN", "ambiguous_hour_utc": ["2026-11-01T05:00:00+00:00", "2026-11-01T07:00:00+00:00"],
        })

    def corrupt(self, msgs: list[str]) -> list[str]:
        msgs = list(msgs)
        # two messages lose their visit number
        for i in (3, 4):
            head, rest = msgs[i].split("\rPV1|", 1)
            pv1, tail = rest.split("\r", 1)
            msgs[i] = head + "\rPV1|" + pv1.rsplit("|", 1)[0] + "|\r" + tail
        # observation-level faults in four other messages
        msgs[10] = _set_obx_value(msgs[10], "147842", "---")  # sensor off
        msgs[11] = msgs[11].replace("150456^MDC_PULS_OXIM_SAT_O2", "999999^MDC_UNKNOWN", 1)
        msgs[12] = msgs[12].replace("|/min^/min^UCUM|", "|bpm?^bpm?^UCUM|", 1)
        msgs[13] = _set_obx_value(msgs[13], "147842", "400")
        self.truth.update({"missing_visit_messages": 2, "bad_observations": 3, "implausible": 1})
        return msgs

    def write(self, out: Path) -> dict:
        (out / "inbound").mkdir(parents=True, exist_ok=True)
        with open(out / "inbound" / "manifest.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["interface", "file_name", "received_at", "replaces"])
            for f in sorted(self.files, key=lambda f: f["received_at"]):
                (out / "inbound" / f["file_name"]).write_text(f["text"])
                w.writerow([f["interface"], f["file_name"], f["received_at"].isoformat(), f["replaces"] or ""])
        (out / "truth.json").write_text(json.dumps(self.truth, indent=2))
        return self.truth


def _encounter(msg: str) -> str:
    pv1 = next(s for s in msg.split("\r") if s.startswith("PV1|"))
    return pv1.split("|")[19]


def _set_obx_value(msg: str, code: str, value: str) -> str:
    segs = msg.split("\r")
    for i, s in enumerate(segs):
        f = s.split("|")
        if f[0] == "OBX" and f[3].startswith(code + "^"):
            f[5] = value
            segs[i] = "|".join(f)
            break
    return "\r".join(segs)


def generate(out: Path, seed: int = 11) -> dict:
    sim = Sim(seed)
    sim.run()
    return sim.write(out)
