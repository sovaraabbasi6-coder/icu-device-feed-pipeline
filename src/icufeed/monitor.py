"""Feed freshness per interface and missing measurements per signal."""
from __future__ import annotations

from datetime import datetime, timedelta

import psycopg

from .config import Config, load


def freshness(conn: psycopg.Connection, as_of: datetime, cfg: Config | None = None) -> list[dict]:
    """Status of every configured interface at ``as_of``.

    ``ok``: a file arrived within the expected interval (with 50% slack).
    ``late``: overdue but not yet stale. ``stale``: nothing for longer than
    the interface's stale threshold, or never. Signals the interface should
    send but has not sent in the last two hours are listed as missing.
    """
    cfg = cfg or load()
    out = []
    for name, iface in sorted(cfg.interfaces.items()):
        last = conn.execute(
            "select max(received_at) r from icu.source_file where interface = %s and received_at <= %s", (name, as_of)
        ).fetchone()["r"]
        seen = {
            r["signal"]
            for r in conn.execute(
                """select distinct o.signal from icu.v_observation_current o join icu.source_file f using (file_id)
                   where f.interface = %s and o.observed_at > %s and o.observed_at <= %s""",
                (name, as_of - timedelta(hours=2), as_of),
            )
        }
        lag = (as_of - last).total_seconds() if last else None
        if lag is None or lag > iface.stale_after_s:
            status = "stale"
        elif lag > iface.expected_every_s * 1.5:
            status = "late"
        else:
            status = "ok"
        out.append({
            "interface": name,
            "last_file_at": last,
            "lag_s": lag,
            "status": status,
            "missing_signals": sorted(set(iface.signals) - seen),
        })
    return out


def coverage(conn: psycopg.Connection, encounter_id: str, cfg: Config | None = None) -> list[dict]:
    """Per signal: readings in force versus expected over the encounter's span."""
    cfg = cfg or load()
    rows = conn.execute(
        """select signal, count(*) n, min(observed_at) first, max(observed_at) last
           from icu.v_observation_current where encounter_id = %s group by signal order by signal""",
        (encounter_id,),
    ).fetchall()
    out = []
    for r in rows:
        sig = cfg.signal_by_name(r["signal"])
        expected = int((r["last"] - r["first"]).total_seconds() // sig.interval_s) + 1
        out.append({"signal": r["signal"], "readings": r["n"], "expected": expected, "coverage": round(min(r["n"] / expected, 1.0), 4)})
    return out
