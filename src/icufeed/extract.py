"""Repeatable cohort extracts.

An extract is hourly aggregates of plausible readings for a set of
encounters. Its manifest pins the exact source files that were in force, so
running it again later, after corrections have superseded some of those
files, returns the same rows and the same checksum.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

import psycopg

AGG = """
    select encounter_id, date_trunc('hour', observed_at) as hour, signal,
           count(*) as n, round(min(value), 3) as min, round(max(value), 3) as max,
           round(percentile_cont(0.5) within group (order by value)::numeric, 3) as median
    from icu.observation
    where file_id = any(%(files)s) and quality = 'ok'
      and encounter_id = any(%(enc)s) and observed_at >= %(start)s and observed_at < %(end)s
      and signal = any(%(signals)s)
    group by 1, 2, 3
    order by 1, 2, 3
"""


def _checksum(rows: list[dict]) -> str:
    payload = json.dumps(rows, default=str, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _rows(conn, files, enc, start, end, signals) -> list[dict]:
    return conn.execute(AGG, {"files": files, "enc": enc, "start": start, "end": end, "signals": signals}).fetchall()


def extract(conn: psycopg.Connection, encounters: list[str], start: datetime, end: datetime, signals: list[str]) -> tuple[list[dict], dict]:
    files = [
        r["file_id"]
        for r in conn.execute(
            """select distinct f.file_id from icu.source_file f join icu.observation o using (file_id)
               where f.status = 'active' and o.encounter_id = any(%s) order by 1""",
            (encounters,),
        )
    ]
    rows = _rows(conn, files, encounters, start, end, signals)
    manifest = {
        "encounters": sorted(encounters),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "signals": sorted(signals),
        "source_files": files,
        "rows": len(rows),
        "sha256": _checksum(rows),
        "extracted_at": datetime.now().astimezone().isoformat(),
    }
    return rows, manifest


def reproduce(conn: psycopg.Connection, manifest: dict) -> tuple[list[dict], bool]:
    rows = _rows(conn, manifest["source_files"], manifest["encounters"], datetime.fromisoformat(manifest["start"]),
                 datetime.fromisoformat(manifest["end"]), manifest["signals"])
    return rows, _checksum(rows) == manifest["sha256"]
