from datetime import UTC, datetime

import pytest

from icufeed import hl7, ingest, timefix
from icufeed.config import load


def test_dtm_with_offset_and_without():
    assert timefix.parse_dtm("20261101013000-0400") == (datetime(2026, 11, 1, 5, 30, tzinfo=UTC), True)
    assert timefix.parse_dtm("202611010130") == (datetime(2026, 11, 1, 1, 30), False)
    with pytest.raises(timefix.TimeError):
        timefix.parse_dtm("2026110101")


def test_fall_back_hour_resolved_by_gateway_time():
    local = datetime(2026, 11, 1, 1, 30)  # happens at 05:30 UTC (EDT) and 06:30 UTC (EST)
    first, flag = timefix.localise(local, "America/New_York", hint=datetime(2026, 11, 1, 5, 30, 20, tzinfo=UTC))
    second, _ = timefix.localise(local, "America/New_York", hint=datetime(2026, 11, 1, 6, 30, 20, tzinfo=UTC))
    assert (first.hour, second.hour, flag) == (5, 6, "ambiguous_resolved")


def test_spring_forward_time_does_not_exist():
    with pytest.raises(timefix.TimeError):
        timefix.localise(datetime(2026, 3, 8, 2, 30), "America/New_York")


def test_drift_only_shifts_the_outlier():
    lags = {"MON-1": [15, 16, 17], "MON-2": [14, 18, 16], "MON-3": [-404, -405, -403], "MON-4": [12, 20, 16]}
    assert timefix.drift_shifts(lags, 120) == {"MON-3": -420}


def _msg(obx, visit="V1", sent="20261101073010+0000"):
    return hl7.build("C1", "GW-ICU-B", sent, "MRN1", visit, "ICU^B1^1", obx)


def test_units_converted_and_bad_observations_quarantined_without_losing_the_message():
    t = "20261101073000+0000"
    text = _msg([
        ("150344", "MDC_TEMP", "98.6", "[degF]", t, "MON-B2", "NM"),
        ("150456", "MDC_PULS_OXIM_SAT_O2", "0.97", "1", t, "MON-B2", "NM"),
        ("150021", "MDC_PRESS_BLD_NONINV_SYS", "16.0", "kPa", t, "MON-B2", "NM"),
        ("147842", "MDC_ECG_HEART_RATE", "---", "/min", t, "MON-B2", "NM"),
        ("999999", "MDC_UNKNOWN", "1", "/min", t, "MON-B2", "NM"),
        ("147842", "MDC_ECG_HEART_RATE", "88", "bpm?", t, "MON-B2", "NM"),
    ])
    d = ingest.decode(text, "GW-ICU-B", load())
    values = {r.signal: r.value for r in d.readings}
    assert values == {"temperature": 37.0, "spo2": 97.0, "nibp_systolic": 120.01}
    assert len(d.quarantine) == 3


def test_message_without_visit_number_is_quarantined_whole():
    text = _msg([("147842", "MDC_ECG_HEART_RATE", "88", "/min", "20261101073000+0000", "MON-B1", "NM")], visit="")
    d = ingest.decode(text, "GW-ICU-B", load())
    assert d.readings == [] and "PV1-19" in d.quarantine[0][2]


def test_implausible_kept_but_flagged():
    text = _msg([("147842", "MDC_ECG_HEART_RATE", "400", "/min", "20261101073000+0000", "MON-B1", "NM")])
    (r,) = ingest.decode(text, "GW-ICU-B", load()).readings
    assert r.quality == "implausible"
