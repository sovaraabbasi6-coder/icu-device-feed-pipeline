import pytest

pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from icufeed import api  # noqa: E402


def test_api(loaded, monkeypatch):
    conn, results, truth = loaded
    monkeypatch.setenv("ICU_DSN", conn.info.dsn)
    client = TestClient(api.app)
    assert len(client.get("/quarantine").json()) == truth["missing_visit_messages"] + truth["bad_observations"]
    held = client.get("/corrections/held").json()
    assert [h["file_name"] for h in held] == [truth["held_correction"]]
    cov = client.get("/encounters/V2003/coverage").json()
    assert any(g["signal"] == "heart_rate" for g in cov["gaps"])
    fresh = client.get("/freshness", params={"as_of": "2026-11-01T11:05:00+00:00"}).json()
    assert {f["interface"]: f["status"] for f in fresh}["GW-STEPDOWN"] == "stale"
    r = client.post(f"/corrections/{held[0]['file_id']}/release", json={"reviewer": "rn", "note": "ok"})
    assert r.status_code == 200
    assert client.post(f"/corrections/{held[0]['file_id']}/release", json={"reviewer": "rn", "note": "again"}).status_code == 409
    v = client.get("/encounters/V1001/vitals", params={"signal": "heart_rate", "start": "2026-11-01T05:00:00+00:00",
                                                        "end": "2026-11-01T06:00:00+00:00"}).json()
    assert len(v) == 60
