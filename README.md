# icu-device-feed-pipeline

Ingests bedside monitor vitals into Postgres, from HL7 v2 ORU^R01 messages sent by device gateways. The aim is that a cohort extract gives the same answer every time it is run, even though the feeds are unreliable.

Device feeds fail in ordinary ways, and each failure quietly changes a clinical number:

| What happens | What goes wrong if it is ignored |
|---|---|
| A monitor's clock runs 7 minutes fast | Readings land in the wrong hour; trends shift. |
| A device sends local time without an offset on the night clocks fall back | 01:30 happens twice; an hour of readings collapses or duplicates. |
| One device sends SpO2 as `0.97`, another temperature in °F, another NIBP in kPa | Aggregates mix units. |
| A gateway re-sends messages after a network blip | Readings are double-counted. |
| A message has no visit number, or an observation reads `---` | The whole file fails, or bad values are loaded. |
| A monitor is unplugged for transport | Missing data looks like stable data. |
| An interface stops sending | Nobody notices until a report is empty. |
| A vendor sends a "corrected" file | It replaces good data with worse data. |

## Pipeline

```
gateway file (HL7, CR-separated)
   │ split into messages ──► message invalid (no PV1-19, bad MSH) ──► quarantine (message)
   ▼
per OBX: known MDC code, NM type, final status, device id, accepted unit, valid time
   │                                             └─ fails ──► quarantine (observation); the rest of the message continues
   ▼
time: offset present ─► UTC
      no offset ─► device time zone; ambiguous (fall back) ─► pick the instant nearest the gateway's NTP time
                                      nonexistent (spring forward) ─► quarantine
   ▼
drift: per device, median(gateway − device) vs the gateway's other devices; > 120 s ─► shift
   ▼
units ─► canonical (UCUM); outside physiologic range ─► kept, flagged implausible
   ▼
COPY into icu.observation (range by month ▸ hash by encounter)
   ▼
duplicates vs files in force ─► dropped (different value ─► reading_conflict)
   ▼
gaps recomputed for touched encounters (lag() over readings in force)
```

### Storage
- **Partitioning.** `icu.observation` is range-partitioned by month on `observed_at`. Each month is hash-partitioned by `encounter_id` into four parts. A cohort extract for a few encounters over a few days reads only a few small partitions. New months' partitions are created on demand by `icu.ensure_month_partition`.
- **Raw time kept.** Each reading keeps the device's raw timestamp (`device_time`), the corrected instant (`observed_at`), the shift applied, and a flag (`ambiguous_resolved`, `clock_shifted`). This lets every correction be audited.
- **Identifiers.** MRNs are stored only as a keyed token. Patient names are not stored at all.

### Duplicates
A re-sent reading has the same raw device timestamp. However, its drift estimate can come out a second or two different in another file. So two readings count as the same if:
- their corrected times are equal; or
- their raw device times are equal and their corrected times are within 30 minutes of each other.

The 30-minute limit keeps apart the two different moments that share one local time on the night clocks fall back.

### Corrected files
A file that declares `replaces=<file>` is decoded and compared with the file it replaces, encounter by encounter, before anything changes.
- **Held for a person** if it:
  - drops an encounter;
  - changes an encounter's reading count by more than 20%; or
  - quarantines more than the original did.
- **Otherwise applied** in one transaction: the old file is marked `superseded`, the new one becomes `active`, and gaps are recomputed.
- **Releasing a held file** requires a reviewer and a note, which are stored with the file.

### Repeatable extracts
`extract` writes hourly aggregates and a manifest. The manifest lists the exact source files in force, the row count and a SHA-256 of the rows. Superseded readings are retained, so `reproduce` returns identical rows even after a later correction has replaced some of those files.

### Freshness
Each interface is `ok`, `late` or `stale` based on when its last file arrived. Signals the interface should be sending, but has not sent in the last two hours, are listed per interface.

## Run it

```bash
docker compose up -d db
export ICU_DSN=postgresql://postgres@localhost:5432/icu
pip install -e ".[dev,dbt]"

icufeed migrate
icufeed simulate --out data        # 7 h from 3 gateways, starting 2026-11-01 00:00 ET (clocks fall back)
icufeed load --inbound data/inbound
icufeed freshness --as-of 2026-11-01T11:05:00+00:00
icufeed extract --encounters V1001,V1002 --start 2026-11-01T04:00:00+00:00 --end 2026-11-01T11:00:00+00:00
icufeed reproduce data/extract/manifest.json
cd dbt && dbt build --profiles-dir .
icufeed serve                      # http://localhost:8740/docs
```

The simulation injects one example of each failure in the table above and records it in `data/truth.json`. On the default seed:

| File | Result |
|---|---|
| ICU-B hour 3 | 5 quarantined: 2 messages without a visit number; 3 observations (`---`, unknown code, unit `bpm?`); 1 implausible heart rate kept and flagged |
| ICU-A hour 4, re-send | 0 new readings, 380 duplicates |
| ICU-B hour 5, corrected | released: fixes a temperature unit |
| ICU-A hour 6, "corrected" | held: encounter V1002 is missing from the correction (189 readings would be lost) |

Other results:
- **MON-A3** is shifted by −420 s in every file.
- **MON-B3**'s 40-minute dropout becomes a gap of 40 missing heart-rate readings.
- **GW-STEPDOWN** is stale at 11:05 UTC.
- The repeated hour 01:00–02:00 local keeps all 120 heart-rate readings per monitor, each at a distinct instant.

## API

| Method | Path | |
|---|---|---|
| POST | `/files?interface=&name=&received_at=&replaces=` | Load a gateway file (raw HL7 body). |
| GET | `/encounters/{id}/vitals?signal=&start=&end=` | Readings in force, with quality and time flags. |
| GET | `/encounters/{id}/coverage` | Coverage per signal and the encounter's gaps. |
| GET | `/freshness?as_of=` | Interface status and missing signals. |
| GET | `/quarantine` | Unreviewed quarantined messages and observations. |
| GET | `/corrections/held` | Corrections waiting for review, with the per-encounter comparison. |
| POST | `/corrections/{file_id}/release` | Release a held correction (`reviewer`, `note`). |

## dbt

The dbt project builds the reporting layer over the same tables:

| Model | |
|---|---|
| `fct_vitals_hourly` | Hourly summary of plausible readings |
| `mart_signal_coverage` | Readings versus expected per hour |
| `mart_interface_quality` | Quarantine and duplicate rates per interface |
| `fct_gaps` | Gaps with their duration |

Singular tests check that:
- no reading is in force twice;
- a corrected file and the file it replaced are never both active.

## Tests

```bash
ICU_TEST_DSN=postgresql://postgres:postgres@localhost:5432/icu_test pytest -q
```

The tests cover:
- DTM parsing and fall-back and spring-forward handling;
- drift detection;
- unit conversion;
- observation- and message-level quarantine;
- every injected fault after a full load;
- releasing a held correction;
- extract reproducibility across a later correction;
- partition placement;
- the API;
- a check that the dbt signal catalog matches `config/signals.yaml`.

## Layout

```
src/icufeed/
  hl7.py        ORU^R01 reader/writer (MSH, PID, PV1, OBX)
  timefix.py    DTM parsing, DST-safe localisation, drift estimation
  config.py     signals (MDC codes, units, intervals, ranges) and interfaces
  ingest.py     decode, quarantine, COPY, duplicate handling
  pipeline.py   file loads, gaps, correction review and release
  monitor.py    freshness and coverage
  extract.py    hourly cohort extracts with reproducible manifests
  simulate.py   three gateways with injected faults
  sql/          partitioned schema
config/         signals.yaml, interfaces.yaml
dbt/            reporting models and tests
docs/adr/       design decisions
```

All data is synthetic. No real patient, device or hospital data is used.
