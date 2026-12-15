"""Device timestamps: parse, localise, resolve DST ambiguity, correct drift.

Device clocks are the least reliable thing on the network. Two problems are
handled here:

* **Local time without an offset.** It is localised with the interface's
  device time zone. In the hour the clocks fall back, a local time happens
  twice; the gateway's own timestamp (NTP-synced, always with an offset) picks
  which one. A local time that never happened (spring forward) is rejected.
* **Clock drift.** Per device and file, the median gap between the gateway
  time and the device time is compared with the other devices on the same
  gateway. A device more than the threshold away is shifted by the difference.
"""
from __future__ import annotations

import statistics
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo


class TimeError(ValueError):
    pass


def parse_dtm(s: str) -> tuple[datetime, bool]:
    """HL7 DTM ``YYYYMMDDHHMM[SS][+/-ZZZZ]``. Returns (datetime, has_offset)."""
    s = s.strip()
    if not s:
        raise TimeError("empty timestamp")
    offset = None
    for sign in "+-":
        if sign in s[8:]:
            i = s.index(sign, 8)
            s, offset = s[:i], s[i:]
            break
    fmt = {12: "%Y%m%d%H%M", 14: "%Y%m%d%H%M%S"}.get(len(s))
    if not fmt:
        raise TimeError(f"unsupported timestamp {s!r}")
    try:
        dt = datetime.strptime(s, fmt)
    except ValueError as exc:
        raise TimeError(str(exc)) from exc
    if offset is None:
        return dt, False
    if len(offset) != 5 or not offset[1:].isdigit():
        raise TimeError(f"bad offset {offset!r}")
    sign = 1 if offset[0] == "+" else -1
    delta = timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5])) * sign
    return dt.replace(tzinfo=UTC) - delta, True


def localise(naive: datetime, tz: str, hint: datetime | None = None) -> tuple[datetime, str | None]:
    """Attach a zone to a naive local time. Returns (UTC datetime, flag)."""
    zone = ZoneInfo(tz)
    candidates = []
    for fold in (0, 1):
        u = naive.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if u.astimezone(zone).replace(tzinfo=None) == naive and u not in candidates:
            candidates.append(u)
    if not candidates:  # spring forward: this wall time never happened
        raise TimeError(f"{naive} does not exist in {tz}")
    if len(candidates) == 1:
        return candidates[0], None
    if hint is None:
        return candidates[0], "ambiguous_unresolved"
    return min(candidates, key=lambda u: abs((hint - u).total_seconds())), "ambiguous_resolved"


def to_utc(s: str, tz: str, hint: datetime | None = None) -> tuple[datetime, str | None]:
    dt, has_offset = parse_dtm(s)
    if has_offset:
        return dt, None
    return localise(dt, tz, hint)


def drift_shifts(lags_by_device: dict[str, list[float]], threshold_s: float) -> dict[str, int]:
    """Seconds to add to each device's timestamps.

    ``lags_by_device`` holds gateway-time minus device-time for each reading.
    The reference is the median lag over all devices, which is transmission
    delay when most clocks are right. A device whose median lag differs from
    it by more than ``threshold_s`` is shifted by the difference.
    """
    if not lags_by_device:
        return {}
    medians = {d: statistics.median(v) for d, v in lags_by_device.items() if v}
    reference = statistics.median(medians.values())
    return {d: round(m - reference) for d, m in medians.items() if abs(m - reference) > threshold_s}
