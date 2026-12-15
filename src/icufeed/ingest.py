"""Decode device files into readings, quarantine what cannot be trusted, persist the rest.

Decoding is pure (no database) so that a corrected file can be decoded and
compared with what is loaded before anything changes.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import psycopg

from . import hl7, timefix
from .config import Config, load

COLUMNS = ("encounter_id", "signal", "value", "unit", "observed_at", "device_time", "device_id", "file_id", "control_id",
           "clock_shift_s", "time_flag", "quality")


def mrn_token(mrn: str) -> str:
    key = os.environ.get("ICU_TOKEN_KEY", "dev-only-token-key").encode()
    return hmac.new(key, mrn.encode(), hashlib.sha256).hexdigest()[:20]


@dataclass
class Reading:
    encounter_id: str
    signal: str
    value: float
    unit: str
    observed_at: datetime
    device_time: str
    device_id: str
    control_id: str
    clock_shift_s: int = 0
    time_flag: str | None = None
    quality: str = "ok"

    def key(self) -> tuple:
        return (self.encounter_id, self.signal, self.device_id, self.observed_at)


@dataclass
class Decoded:
    messages: int = 0
    readings: list[Reading] = field(default_factory=list)
    quarantine: list[tuple[str | None, int | None, str, str]] = field(default_factory=list)  # control id, segment, reason, raw
    conflicts: list[tuple[Reading, float]] = field(default_factory=list)
    in_file_duplicates: int = 0
    encounters: dict[str, dict] = field(default_factory=dict)
    shifts: dict[str, int] = field(default_factory=dict)

    def counts_by_encounter(self) -> Counter:
        return Counter(r.encounter_id for r in self.readings)


def decode(text: str, interface: str, cfg: Config | None = None) -> Decoded:
    cfg = cfg or load()
    iface = cfg.interfaces[interface]
    out = Decoded()
    pending: list[tuple[Reading, float]] = []  # reading with its gateway-minus-device lag
    for raw in hl7.split_messages(text):
        out.messages += 1
        try:
            msg = hl7.parse(raw)
            gateway_at, has_offset = timefix.parse_dtm(msg.sent_at)
        except (hl7.MessageError, timefix.TimeError) as exc:
            out.quarantine.append((None, None, f"message: {exc}", raw))
            continue
        if not has_offset:
            out.quarantine.append((msg.control_id, 0, "message: gateway time has no UTC offset", raw))
            continue
        enc = out.encounters.setdefault(
            msg.encounter, {"mrn_token": mrn_token(msg.mrn), "bed": msg.bed, "first": gateway_at, "last": gateway_at}
        )
        enc["first"], enc["last"] = min(enc["first"], gateway_at), max(enc["last"], gateway_at)
        for o in msg.obx:
            reason = None
            sig = cfg.signals.get(o.code)
            if sig is None:
                reason = f"unknown signal code {o.code!r}"
            elif o.status not in ("F", "C"):
                reason = f"result status {o.status!r} is not final"
            elif o.value_type != "NM":
                reason = f"value type {o.value_type!r} is not numeric"
            elif not o.device:
                reason = "missing OBX-18 device id"
            if reason is None:
                try:
                    value = float(o.value)
                except ValueError:
                    reason = f"non-numeric value {o.value!r}"
            if reason is None:
                canonical = sig.to_canonical(value, o.unit)
                if canonical is None:
                    reason = f"unit {o.unit!r} not accepted for {sig.name}"
            if reason is None:
                try:
                    at, flag = timefix.to_utc(o.time or msg.sent_at, iface.device_tz, hint=gateway_at)
                except timefix.TimeError as exc:
                    reason = f"time: {exc}"
            if reason:
                out.quarantine.append((msg.control_id, o.index, reason, o.raw))
                continue
            r = Reading(msg.encounter, sig.name, canonical, sig.canonical, at, o.time, o.device, msg.control_id, time_flag=flag,
                        quality="ok" if sig.is_plausible(canonical) else "implausible")
            pending.append((r, (gateway_at - at).total_seconds()))

    lags: dict[str, list[float]] = defaultdict(list)
    for r, lag in pending:
        lags[r.device_id].append(lag)
    out.shifts = timefix.drift_shifts(lags, cfg.drift_threshold_s)

    seen: dict[tuple, Reading] = {}
    for r, _ in pending:
        shift = out.shifts.get(r.device_id, 0)
        if shift:
            r.observed_at += timedelta(seconds=shift)
            r.clock_shift_s = shift
            r.time_flag = ",".join(f for f in (r.time_flag, "clock_shifted") if f)
        prior = seen.get(r.key())
        if prior is None:
            seen[r.key()] = r
            out.readings.append(r)
        elif prior.value == r.value:
            out.in_file_duplicates += 1
        else:
            out.conflicts.append((prior, r.value))
    return out


def ensure_partitions(conn: psycopg.Connection, readings: list[Reading]) -> None:
    months = {r.observed_at.strftime("%Y-%m-01T00:00:00+00:00") for r in readings}
    for m in sorted(months):
        conn.execute("select icu.ensure_month_partition(%s::timestamptz)", (m,))


def persist(conn: psycopg.Connection, file_id: int, interface: str, d: Decoded) -> None:
    """Write a decoded file's readings, quarantine rows and encounters."""
    ensure_partitions(conn, d.readings)
    for enc_id, e in d.encounters.items():
        conn.execute(
            """insert into icu.encounter values (%s, %s, %s, %s, %s, %s)
               on conflict (encounter_id) do update set
                 first_seen = least(icu.encounter.first_seen, excluded.first_seen),
                 last_seen = greatest(icu.encounter.last_seen, excluded.last_seen),
                 bed = excluded.bed""",
            (enc_id, e["mrn_token"], e["bed"], interface, e["first"], e["last"]),
        )
    with conn.cursor() as cur, cur.copy(f"copy icu.observation ({', '.join(COLUMNS)}) from stdin") as cp:
        for r in d.readings:
            cp.write_row((r.encounter_id, r.signal, r.value, r.unit, r.observed_at, r.device_time, r.device_id, file_id, r.control_id,
                          r.clock_shift_s, r.time_flag, r.quality))
    # Fresh statistics so the duplicate check plans index lookups, not scans.
    conn.execute("analyze icu.observation")
    with conn.cursor() as cur:
        cur.executemany(
            "insert into icu.quarantine (file_id, control_id, segment, reason, raw) values (%s, %s, %s, %s, %s)",
            [(file_id, c, s, reason, raw) for c, s, reason, raw in d.quarantine],
        )
        cur.executemany(
            "insert into icu.reading_conflict (encounter_id, signal, device_id, observed_at, kept_value, other_value, file_id) "
            "values (%s, %s, %s, %s, %s, %s, %s)",
            [(r.encounter_id, r.signal, r.device_id, r.observed_at, r.value, v, file_id) for r, v in d.conflicts],
        )


# The range predicate lets the primary key (encounter, signal, device, observed_at) drive the join.
SAME = """c.observed_at > n.observed_at - interval '30 minutes' and c.observed_at < n.observed_at + interval '30 minutes'
            and (c.observed_at = n.observed_at or c.device_time = n.device_time)"""


def dedupe_against_current(conn: psycopg.Connection, file_id: int) -> int:
    """Drop this file's readings that another file in force already holds.

    Two readings are the same when encounter, signal and device match and
    either the corrected times are equal, or the raw device timestamps are
    equal and the corrected times are within 30 minutes. The second rule
    absorbs small differences in the drift estimate between files, while the
    two real instants behind one ambiguous local time (an hour apart on the
    night clocks fall back) stay distinct.

    The earlier file wins. A reading with the same identity but a different
    value is kept out too, and recorded as a conflict for review.
    """
    conn.execute(
        f"""insert into icu.reading_conflict (encounter_id, signal, device_id, observed_at, kept_value, other_value, file_id)
           select c.encounter_id, c.signal, c.device_id, c.observed_at, c.value, n.value, n.file_id
           from icu.observation n
           join icu.v_observation_current c
             on (c.encounter_id, c.signal, c.device_id) = (n.encounter_id, n.signal, n.device_id)
            and c.file_id <> n.file_id and {SAME}
           where n.file_id = %s and c.value <> n.value""",
        (file_id,),
    )
    deleted = conn.execute(
        f"""delete from icu.observation n
           using icu.v_observation_current c
           where n.file_id = %s and c.file_id <> n.file_id
             and (c.encounter_id, c.signal, c.device_id) = (n.encounter_id, n.signal, n.device_id)
             and {SAME}""",
        (file_id,),
    )
    return deleted.rowcount


def register_file(conn: psycopg.Connection, interface: str, name: str, sha: str, received_at: datetime, status: str,
                  replaces: int | None = None) -> int:
    return conn.execute(
        """insert into icu.source_file (interface, file_name, sha256, received_at, status, replaces_file_id)
           values (%s, %s, %s, %s, %s, %s) returning file_id""",
        (interface, name, sha, received_at, status, replaces),
    ).fetchone()["file_id"]


def record_counts(conn: psycopg.Connection, file_id: int, d: Decoded, duplicates: int) -> None:
    conn.execute(
        "update icu.source_file set messages = %s, readings = %s, quarantined = %s, duplicates = %s where file_id = %s",
        (d.messages, len(d.readings) - duplicates, len(d.quarantine), duplicates + d.in_file_duplicates, file_id),
    )
