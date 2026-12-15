from datetime import UTC, datetime

from icufeed import extract, monitor, pipeline


def test_every_injected_fault_lands_where_expected(loaded):
    conn, results, truth = loaded
    resend = results[truth["resend_file"]]
    assert resend["readings"] == 0 and resend["duplicates"] > 0
    assert results[truth["released_correction"]]["status"] == "released"
    held = results[truth["held_correction"]]
    assert held["status"] == "held"
    assert any(truth["held_missing_encounter"] in p for p in held["review"]["problems"])
    reasons = [r["reason"] for r in conn.execute("select reason from icu.quarantine")]
    assert sum("PV1-19" in r for r in reasons) == truth["missing_visit_messages"]
    assert len(reasons) - truth["missing_visit_messages"] == truth["bad_observations"]
    assert conn.execute("select count(*) n from icu.v_observation_current where quality = 'implausible'").fetchone()["n"] == truth["implausible"]


def test_drifted_device_corrected_and_others_untouched(loaded):
    conn, results, truth = loaded
    rows = conn.execute("select device_id, min(clock_shift_s) lo, max(clock_shift_s) hi from icu.v_observation_current "
                        "where clock_shift_s <> 0 group by 1").fetchall()
    assert [r["device_id"] for r in rows] == [truth["drifted_device"]]
    assert all(abs(-truth["drift_s"] - v) <= 10 for v in (rows[0]["lo"], rows[0]["hi"]))


def test_fall_back_hour_keeps_every_reading(loaded):
    conn, _, truth = loaded
    start, end = truth["ambiguous_hour_utc"]
    row = conn.execute(
        """select count(*) n, count(distinct observed_at) d from icu.v_observation_current
           where device_id = 'MON-A1' and signal = 'heart_rate' and observed_at >= %s and observed_at < %s""",
        (start, end),
    ).fetchone()
    assert row["n"] == row["d"] == 120


def test_dropout_becomes_a_gap(loaded):
    conn, _, truth = loaded
    gap = conn.execute("select * from icu.gap where device_id = %s and signal = 'heart_rate'", (truth["gap_device"],)).fetchone()
    assert gap["missing_expected"] == truth["gap_minutes"]
    assert conn.execute("select count(*) n from icu.gap where signal = 'heart_rate'").fetchone()["n"] == 1


def test_correction_replaced_the_wrong_temperatures(loaded):
    conn, _, _ = loaded
    temps = conn.execute("select value from icu.v_observation_current where device_id = 'MON-B2' and signal = 'temperature'").fetchall()
    assert temps and all(35 < float(t["value"]) < 39 for t in temps)


def test_stale_interface_and_its_missing_signals(loaded):
    conn, _, truth = loaded
    status = {f["interface"]: f for f in monitor.freshness(conn, datetime(2026, 11, 1, 11, 5, tzinfo=UTC))}
    assert status[truth["stale_interface"]]["status"] == "stale"
    assert status[truth["stale_interface"]]["missing_signals"]
    assert {status["GW-ICU-A"]["status"], status["GW-ICU-B"]["status"]} == {"ok"}


def test_release_held_correction_after_review(loaded):
    conn, results, truth = loaded
    held = results[truth["held_correction"]]
    before = conn.execute("select count(*) n from icu.v_observation_current where encounter_id = 'V1002'").fetchone()["n"]
    pipeline.release(conn, held["file_id"], "j.nurse-informatics", "bed V1002 discharged before the correction window")
    after = conn.execute("select count(*) n from icu.v_observation_current where encounter_id = 'V1002'").fetchone()["n"]
    assert after < before
    status = conn.execute("select status from icu.source_file where file_id = %s", (held["file_id"],)).fetchone()["status"]
    assert status == "active"


def test_extract_is_reproducible_after_a_later_correction(loaded):
    conn, results, truth = loaded
    start, end = datetime(2026, 11, 1, 4, tzinfo=UTC), datetime(2026, 11, 1, 11, tzinfo=UTC)
    rows, manifest = extract.extract(conn, ["V1001", "V1002"], start, end, ["heart_rate", "spo2"])
    assert rows and manifest["rows"] == len(rows)
    pipeline.release(conn, results[truth["held_correction"]]["file_id"], "reviewer", "approved")
    now_rows, _ = extract.extract(conn, ["V1001", "V1002"], start, end, ["heart_rate", "spo2"])
    assert len(now_rows) < len(rows)  # V1002 lost an hour
    again, same = extract.reproduce(conn, manifest)
    assert same and again == rows


def test_partitions_by_month_and_encounter_hash(loaded):
    conn, _, _ = loaded
    parts = {r["p"] for r in conn.execute("select tableoid::regclass::text p from icu.observation")}
    assert parts <= {f"icu.observation_202611_h{i}" for i in range(4)} and len(parts) > 1
