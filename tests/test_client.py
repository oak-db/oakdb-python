"""Examples of using the client, against a real engine and SeaweedFS (for S3) started in Docker."""

import datetime
import os
import subprocess
import time
import urllib.error
import urllib.request

import numpy as np
import pytest

import oakdb

IMAGE = os.environ.get("OAKDB_IMAGE", "ghcr.io/oak-db/oakdb:0.1.2")
SEAWEEDFS = "chrislusf/seaweedfs:4.47"
NETWORK = "oakdb-python-test"
UTC = datetime.timezone.utc

SCHEMA = """
    CREATE TABLE readings (
        device TEXT(8) INLINE,
        ts TIME(ms),
        temperature f64,
        errors u32
    )
    KEY (device, ts);
"""


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout.strip()


def port(container: str, inside: int) -> str:
    return docker("port", container, str(inside)).splitlines()[0].rsplit(":", 1)[1]


def retry(call):
    """Calls call until it stops raising, for up to 60 seconds."""
    for _ in range(120):
        try:
            return call()
        except Exception:
            time.sleep(0.5)
    return call()


@pytest.fixture(scope="module")
def db():
    """An engine of its own for each test file, removed after it."""
    # A network of their own, so the engine reaches SeaweedFS by its container's name.
    subprocess.run(["docker", "network", "create", NETWORK], capture_output=True)
    # "-p 127.0.0.1::8333": Docker picks a free host port, which port() looks up.
    s3 = docker("run", "-d", "--rm", "--name", "oakdb-python-s3", "--network", NETWORK, "-p", "127.0.0.1::8333", SEAWEEDFS,
                "server", "-dir=/data", "-s3", "-s3.port=8333", "-master.volumeSizeLimitMB=1024")
    engine = None
    try:
        # The engine expects its bucket to exist: create it once SeaweedFS answers.
        bucket = f"http://127.0.0.1:{port(s3, 8333)}/test"
        retry(lambda: urllib.request.urlopen(urllib.request.Request(bucket, method="PUT"), timeout=5))
        engine = docker("run", "-d", "--rm", "--network", NETWORK, "-p", "127.0.0.1::7878",
                        # SeaweedFS doesn't check credentials, but the engine needs some.
                        "-e", "AWS_ACCESS_KEY_ID=any", "-e", "AWS_SECRET_ACCESS_KEY=any", "-e", "AWS_REGION=us-east-1",
                        IMAGE, "--s3-endpoint", "http://oakdb-python-s3:8333",
                        "--s3-bucket", "test", "--cache-size", "100MB")
        with oakdb.connect(f"127.0.0.1:{port(engine, 7878)}") as client:
            retry(lambda: client.execute("SHOW TABLES;"))  # until the engine is up
            yield client
    finally:
        docker("rm", "-f", s3, *([engine] if engine else []))
        subprocess.run(["docker", "network", "rm", NETWORK], capture_output=True)


@pytest.fixture
def readings(db):
    """An empty readings table, dropped after the test."""
    db.execute(SCHEMA)
    yield db
    db.execute("DROP TABLE readings;")


def test_lists_in_rows_out(readings):
    # TIME columns take datetimes, and give them back in UTC.
    ts = [datetime.datetime(2026, 1, 1, h, tzinfo=UTC) for h in range(3)]
    added = readings.insert("readings", {
        "device": ["a", "a", "b"],
        "ts": ts,
        "temperature": [20.5, 21.0, 19.5],
        "errors": [0, 1, 2],
    })
    assert added == 3

    # Rows come back in key order: by device, then ts.
    result = readings.query("SELECT device, ts, temperature, errors FROM readings;")
    assert result.rows_returned == 3
    assert result.names == ["device", "ts", "temperature", "errors"]
    assert result.rows() == [("a", ts[0], 20.5, 0), ("a", ts[1], 21.0, 1), ("b", ts[2], 19.5, 2)]
    assert result.columns()["device"] == ["a", "a", "b"]


def test_numpy_and_pandas(readings):
    rows = 1_000
    # One reading per millisecond, as numpy's datetime64, which TIME(ms) takes directly.
    ts = np.datetime64("2026-01-01", "ms") + np.arange(rows).astype("timedelta64[ms]")
    columns = {
        "device": np.array(["d"] * rows),
        "ts": ts,
        "temperature": np.linspace(0, 1, rows),
        "errors": np.arange(rows, dtype="uint32"),
    }
    assert readings.insert("readings", columns, batch_rows=300) == rows  # in 4 requests

    arrays = readings.query("SELECT ts, temperature, errors FROM readings;").numpy()
    assert (arrays["ts"] == ts).all()
    assert (arrays["temperature"] == columns["temperature"]).all()
    assert arrays["errors"].dtype == np.uint32  # u32 keeps its numpy type, not a plain int64

    frame = readings.query("SELECT device, temperature FROM readings;").pandas()
    assert len(frame) == rows
    assert frame["temperature"].sum() == pytest.approx(columns["temperature"].sum())


def test_errors(readings):
    with pytest.raises(oakdb.Error) as e:
        readings.execute("SELEC 1;")  # a typo
    assert e.value.code == oakdb.ErrorCode.SYNTAX

    with pytest.raises(oakdb.Error) as e:
        readings.query("SELECT * FROM nowhere;")
    assert e.value.code == oakdb.ErrorCode.TABLE_NOT_FOUND

    with pytest.raises(oakdb.Error) as e:
        # Caught by the client, before sending anything: readings has no such column.
        readings.insert("readings", {"colour": ["red"]})
    assert e.value.code == oakdb.ErrorCode.COLUMN_NOT_FOUND


def test_a_result_of_many_messages(readings):
    # Big enough that the engine streams it in many messages (about 30), which the client joins.
    rows = 300_000
    readings.insert("readings", {
        "device": ["d"] * rows,
        "ts": list(range(rows)),  # plain integers: milliseconds since 1970
        "temperature": [1.0] * rows,
        "errors": [0] * rows,
    })
    result = readings.query("SELECT * FROM readings;")
    assert result.rows_returned == rows
    assert len(result.rows()) == rows


def test_unreachable_engine():
    # Nothing listens on port 1: gRPC's failure becomes an oakdb.Error too.
    with oakdb.connect("127.0.0.1:1") as client, pytest.raises(oakdb.Error) as e:
        client.execute("SHOW TABLES;")
    assert e.value.code == oakdb.ErrorCode.UNAVAILABLE
