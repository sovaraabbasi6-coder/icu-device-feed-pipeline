import os

import pytest

from icufeed import db, pipeline, simulate

DSN = os.environ.get("ICU_TEST_DSN")


@pytest.fixture
def conn():
    if not DSN:
        pytest.skip("set ICU_TEST_DSN to a disposable Postgres database")
    c = db.connect(DSN)
    c.execute("drop schema if exists icu cascade")
    c.commit()
    db.migrate(c)
    yield c
    c.rollback()
    c.close()


@pytest.fixture(scope="session")
def sim(tmp_path_factory):
    out = tmp_path_factory.mktemp("sim")
    return out, simulate.generate(out)


@pytest.fixture
def loaded(conn, sim):
    out, truth = sim
    results = {r["file_name"]: r for r in pipeline.load_dir(conn, out / "inbound")}
    conn.commit()
    return conn, results, truth
