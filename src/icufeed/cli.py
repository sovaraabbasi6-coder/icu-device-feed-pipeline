"""icufeed command line."""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from . import db, extract, monitor, pipeline, simulate


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="icufeed")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    s = sub.add_parser("simulate")
    s.add_argument("--out", type=Path, default=Path("data"))
    s.add_argument("--seed", type=int, default=11)
    ld = sub.add_parser("load")
    ld.add_argument("--inbound", type=Path, default=Path("data/inbound"))
    fr = sub.add_parser("freshness")
    fr.add_argument("--as-of", type=datetime.fromisoformat)
    rl = sub.add_parser("release")
    rl.add_argument("file_id", type=int)
    rl.add_argument("--reviewer", required=True)
    rl.add_argument("--note", required=True)
    ex = sub.add_parser("extract")
    ex.add_argument("--encounters", required=True, help="comma separated")
    ex.add_argument("--start", type=datetime.fromisoformat, required=True)
    ex.add_argument("--end", type=datetime.fromisoformat, required=True)
    ex.add_argument("--signals", default="heart_rate,spo2,resp_rate,nibp_systolic,nibp_diastolic,temperature")
    ex.add_argument("--out", type=Path, default=Path("data/extract"))
    rp = sub.add_parser("reproduce")
    rp.add_argument("manifest", type=Path)
    sv = sub.add_parser("serve")
    sv.add_argument("--port", type=int, default=8740)
    a = p.parse_args(argv)

    if a.cmd == "simulate":
        print(json.dumps(simulate.generate(a.out, a.seed), indent=2))
        return
    if a.cmd == "serve":
        import uvicorn

        uvicorn.run("icufeed.api:app", host="0.0.0.0", port=a.port)
        return
    with db.connect() as conn:
        if a.cmd == "migrate":
            print("\n".join(db.migrate(conn)))
        elif a.cmd == "load":
            for r in pipeline.load_dir(conn, a.inbound):
                print(f"{r['file_name']:<40} {r['status']:<9} readings={r['readings']:<5} quarantined={r['quarantined']:<3} "
                      f"duplicates={r['duplicates']:<4} shifts={r['shifts'] or ''} {'; '.join((r['review'] or {}).get('problems', []))}")
        elif a.cmd == "freshness":
            print(json.dumps(monitor.freshness(conn, a.as_of or datetime.now().astimezone()), indent=2, default=str))
        elif a.cmd == "release":
            print(json.dumps(pipeline.release(conn, a.file_id, a.reviewer, a.note), indent=2, default=str))
        elif a.cmd == "extract":
            rows, manifest = extract.extract(conn, a.encounters.split(","), a.start, a.end, a.signals.split(","))
            a.out.mkdir(parents=True, exist_ok=True)
            (a.out / "rows.json").write_text(json.dumps(rows, default=str, indent=1))
            (a.out / "manifest.json").write_text(json.dumps(manifest, indent=2))
            print(json.dumps(manifest, indent=2))
        elif a.cmd == "reproduce":
            _, same = extract.reproduce(conn, json.loads(a.manifest.read_text()))
            print("identical" if same else "DIFFERENT")
            raise SystemExit(0 if same else 1)


if __name__ == "__main__":
    main()
