"""HTTP API: file intake, vitals, freshness, quarantine and held corrections."""
from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

from fastapi import Body, Depends, FastAPI, HTTPException

from . import db, monitor, pipeline

app = FastAPI(title="icu-device-feed-pipeline", version="0.1.0")


def conn() -> Iterator:
    with db.connect() as c:
        yield c


@app.post("/files")
def upload(interface: str, name: str, received_at: datetime, replaces: str | None = None,
           body: str = Body(..., media_type="text/plain"), c=Depends(conn)) -> dict:
    if received_at.tzinfo is None:
        raise HTTPException(422, "received_at must include a UTC offset")
    try:
        return pipeline.as_dict(pipeline.load_file(c, body, interface, name, received_at, replaces))
    except (KeyError, LookupError) as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/encounters/{encounter_id}/vitals")
def vitals(encounter_id: str, signal: str, start: datetime, end: datetime, c=Depends(conn)) -> list[dict]:
    return c.execute(
        """select observed_at, value, unit, quality, time_flag from icu.v_observation_current
           where encounter_id = %s and signal = %s and observed_at >= %s and observed_at < %s order by observed_at""",
        (encounter_id, signal, start, end),
    ).fetchall()


@app.get("/encounters/{encounter_id}/coverage")
def coverage(encounter_id: str, c=Depends(conn)) -> dict:
    return {
        "coverage": monitor.coverage(c, encounter_id),
        "gaps": c.execute("select * from icu.gap where encounter_id = %s order by gap_start", (encounter_id,)).fetchall(),
    }


@app.get("/freshness")
def freshness(as_of: datetime | None = None, c=Depends(conn)) -> list[dict]:
    return monitor.freshness(c, as_of or datetime.now().astimezone())


@app.get("/quarantine")
def quarantine(unreviewed: bool = True, c=Depends(conn)) -> list[dict]:
    where = "where q.reviewed_at is null" if unreviewed else ""
    return c.execute(
        f"""select q.quarantine_id, f.interface, f.file_name, q.control_id, q.segment, q.reason, q.created_at
            from icu.quarantine q join icu.source_file f using (file_id) {where} order by q.quarantine_id"""
    ).fetchall()


@app.get("/corrections/held")
def held(c=Depends(conn)) -> list[dict]:
    return c.execute(
        "select file_id, interface, file_name, received_at, review from icu.source_file where status = 'held' order by file_id"
    ).fetchall()


@app.post("/corrections/{file_id}/release")
def release(file_id: int, reviewer: str = Body(...), note: str = Body(...), c=Depends(conn)) -> dict:
    try:
        return pipeline.release(c, file_id, reviewer, note)
    except LookupError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/health")
def health() -> dict:
    return {"ok": True}
