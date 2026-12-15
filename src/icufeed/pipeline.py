"""File-level operations: load, gaps, corrected-file replay with a release gate."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime

import psycopg

from . import ingest
from .config import Config, load


@dataclass
class LoadResult:
    file_name: str
    status: str  # active | duplicate_file | held | released
    file_id: int | None = None
    readings: int = 0
    quarantined: int = 0
    duplicates: int = 0
    shifts: dict[str, int] = field(default_factory=dict)
    review: dict | None = None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def recompute_gaps(conn: psycopg.Connection, encounters: list[str], cfg: Config | None = None) -> int:
    """Rebuild gap rows for these encounters from the readings in force."""
    cfg = cfg or load()
    names = [s.name for s in cfg.signals.values()]
    intervals = [s.interval_s for s in cfg.signals.values()]
    conn.execute("delete from icu.gap where encounter_id = any(%s)", (encounters,))
    cur = conn.execute(
        """
        insert into icu.gap (encounter_id, signal, device_id, gap_start, gap_end, missing_expected)
        select encounter_id, signal, device_id, prev_at, observed_at,
               floor(extract(epoch from observed_at - prev_at) / si.interval_s)::int - 1
        from (
            select encounter_id, signal, device_id, observed_at,
                   lag(observed_at) over (partition by encounter_id, signal, device_id order by observed_at) as prev_at
            from icu.v_observation_current
            where encounter_id = any(%(enc)s)
        ) x
        join unnest(%(names)s::text[], %(intervals)s::int[]) as si(signal, interval_s) using (signal)
        where prev_at is not null
          and extract(epoch from observed_at - prev_at) > si.interval_s * %(tol)s
        """,
        {"enc": encounters, "names": names, "intervals": intervals, "tol": cfg.gap_tolerance},
    )
    return cur.rowcount


def load_file(conn: psycopg.Connection, text: str, interface: str, name: str, received_at: datetime,
              replaces: str | None = None, cfg: Config | None = None) -> LoadResult:
    cfg = cfg or load()
    sha = _sha(text)
    with conn.transaction():
        if conn.execute("select 1 from icu.source_file where sha256 = %s", (sha,)).fetchone():
            return LoadResult(name, "duplicate_file")
        d = ingest.decode(text, interface, cfg)
        if replaces:
            return _stage_correction(conn, d, interface, name, sha, received_at, replaces, cfg)
        file_id = ingest.register_file(conn, interface, name, sha, received_at, "active")
        ingest.persist(conn, file_id, interface, d)
        dups = ingest.dedupe_against_current(conn, file_id)
        ingest.record_counts(conn, file_id, d, dups)
        recompute_gaps(conn, sorted(d.encounters), cfg)
    return LoadResult(name, "active", file_id, len(d.readings) - dups, len(d.quarantine), dups + d.in_file_duplicates, d.shifts)


def review_correction(conn: psycopg.Connection, old_file_id: int, d: ingest.Decoded, cfg: Config) -> dict:
    """Compare a corrected file with the one it replaces, per encounter.

    A correction normally fixes values or units. One that loses an encounter,
    changes an encounter's reading count by more than the tolerance, or
    quarantines more than the original did is held for a person.
    """
    old = {r["encounter_id"]: r["n"] for r in conn.execute(
        "select encounter_id, count(*) n from icu.observation where file_id = %s group by 1", (old_file_id,))}
    old_q = conn.execute("select quarantined, messages from icu.source_file where file_id = %s", (old_file_id,)).fetchone()
    new = dict(d.counts_by_encounter())
    problems = []
    for enc in sorted(set(old) - set(new)):
        problems.append(f"encounter {enc} is missing from the correction ({old[enc]} readings would be lost)")
    for enc in sorted(set(new) - set(old)):
        problems.append(f"encounter {enc} is new in the correction")
    for enc in sorted(set(old) & set(new)):
        change = (new[enc] - old[enc]) / old[enc]
        if abs(change) > cfg.replay_count_tolerance:
            problems.append(f"encounter {enc} readings {old[enc]} -> {new[enc]} ({change:+.0%})")
    if len(d.quarantine) > old_q["quarantined"]:
        problems.append(f"quarantined {old_q['quarantined']} -> {len(d.quarantine)}")
    return {
        "replaces_file_id": old_file_id,
        "encounters": {e: {"before": old.get(e, 0), "after": new.get(e, 0)} for e in sorted(set(old) | set(new))},
        "problems": problems,
        "passed": not problems,
    }


def _stage_correction(conn, d, interface, name, sha, received_at, replaces, cfg) -> LoadResult:
    old = conn.execute(
        "select file_id from icu.source_file where interface = %s and file_name = %s and status = 'active'", (interface, replaces)
    ).fetchone()
    if not old:
        raise LookupError(f"no active file {replaces!r} on {interface} to replace")
    review = review_correction(conn, old["file_id"], d, cfg)
    file_id = ingest.register_file(conn, interface, name, sha, received_at, "held", replaces=old["file_id"])
    ingest.persist(conn, file_id, interface, d)
    ingest.record_counts(conn, file_id, d, 0)
    conn.execute("update icu.source_file set review = %s where file_id = %s", (json.dumps(review), file_id))
    if not review["passed"]:
        return LoadResult(name, "held", file_id, len(d.readings), len(d.quarantine), d.in_file_duplicates, d.shifts, review)
    res = _swap(conn, file_id, cfg)
    return LoadResult(name, "released", file_id, res, len(d.quarantine), d.in_file_duplicates, d.shifts, review)


def _swap(conn: psycopg.Connection, file_id: int, cfg: Config) -> int:
    row = conn.execute("select replaces_file_id from icu.source_file where file_id = %s", (file_id,)).fetchone()
    old = row["replaces_file_id"]
    conn.execute("update icu.source_file set status = 'superseded' where file_id = %s", (old,))
    conn.execute("update icu.source_file set status = 'active' where file_id = %s", (file_id,))
    ingest.dedupe_against_current(conn, file_id)
    encs = [r["encounter_id"] for r in conn.execute(
        "select distinct encounter_id from icu.observation where file_id = any(%s)", ([old, file_id],))]
    recompute_gaps(conn, encs, cfg)
    return conn.execute("select count(*) n from icu.observation where file_id = %s", (file_id,)).fetchone()["n"]


def release(conn: psycopg.Connection, file_id: int, reviewer: str, note: str, cfg: Config | None = None) -> dict:
    """Release a held correction after a person has reviewed it."""
    cfg = cfg or load()
    with conn.transaction():
        f = conn.execute("select status, review from icu.source_file where file_id = %s for update", (file_id,)).fetchone()
        if not f or f["status"] != "held":
            raise LookupError(f"file {file_id} is not held")
        review = {**(f["review"] or {}), "released_by": reviewer, "note": note}
        conn.execute("update icu.source_file set review = %s where file_id = %s", (json.dumps(review), file_id))
        n = _swap(conn, file_id, cfg)
    return {"file_id": file_id, "readings": n, "review": review}


def as_dict(r: LoadResult) -> dict:
    return asdict(r)


def load_dir(conn: psycopg.Connection, inbound, cfg: Config | None = None) -> list[dict]:
    """Load every file in manifest.csv in the order it was received."""
    import csv
    from pathlib import Path

    inbound = Path(inbound)
    with open(inbound / "manifest.csv") as fh:
        rows = sorted(csv.DictReader(fh), key=lambda r: r["received_at"])
    out = []
    for r in rows:
        res = load_file(conn, (inbound / r["file_name"]).read_text(), r["interface"], r["file_name"],
                        datetime.fromisoformat(r["received_at"]), replaces=r["replaces"] or None, cfg=cfg)
        out.append(as_dict(res))
    return out
