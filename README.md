<p align="center">
  <img src="assets/logo.svg#gh-light-mode-only" alt="OakDB" width="140" />
  <img src="assets/logo-dark.svg#gh-dark-mode-only" alt="OakDB" width="140" />
</p>

<h1 align="center">OakDB for Python</h1>

<p align="center">
  <strong>A Python client for OakDB.</strong><br />
  Run statements, read their results as rows, numpy arrays or a DataFrame, and insert rows fast.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/status-experimental-orange" alt="Status: experimental" />
  <a href="https://www.python.org"><img src="https://img.shields.io/badge/python-3.10%2B-blue?logo=python" alt="Python 3.10+" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT" /></a>
</p>

<p align="center">
  <a href="#install">Install</a> |
  <a href="#use-it">Use it</a> |
  <a href="#results">Results</a> |
  <a href="#inserting-rows">Inserting rows</a> |
  <a href="#errors">Errors</a> |
  <a href="#versions">Versions</a>
</p>

---

The client talks to an [OakDB](https://github.com/oak-db/oakdb) engine over its gRPC API.

## Install

```sh
pip install oakdb-client             # rows only
pip install 'oakdb-client[numpy]'    # and numpy arrays
pip install 'oakdb-client[pandas]'   # and pandas DataFrames
```

## Use it

```python
import oakdb

with oakdb.connect("localhost:7878") as db:
    db.execute("""
        CREATE TABLE readings (device TEXT(8) INLINE, ts TIME(ms), temperature f64)
        KEY (device, ts)
    """)
    db.insert("readings", {
        "device": ["a", "a", "b"],
        "ts": [1767225600000, 1767229200000, 1767225600000],
        "temperature": [20.5, 21.0, 19.5],
    })
    for device, ts, temperature in db.query("SELECT * FROM readings").rows():
        print(device, ts, temperature)
```

`execute` and `query` are the same: each runs one statement, with or without its `;`, and returns its result. A connection can be shared between threads.

## Results

A result has `rows_affected` (rows inserted or deleted), `rows_returned`, `elapsed` (the engine's time, in seconds), the column `names`, and an `EXPLAIN`'s plan in `text`. Its rows come in four shapes:

| Method | Gives | Needs |
|---|---|---|
| `rows()` | a list of tuples | |
| `columns()` | a dict of each column's name and its values | |
| `numpy()` | a dict of each column's name and a numpy array | `oakdb-client[numpy]` |
| `pandas()` | a pandas DataFrame | `oakdb-client[pandas]` |

`TIME` values are `datetime`s in UTC in `rows()` and `columns()`, and `datetime64`s of the column's unit in numpy and pandas. A `NULL` is `None`, and a numpy column with any is a masked array.

## Inserting rows

`insert` takes each column's name and its values, as lists or numpy arrays. A `TIME` column takes `datetime`s (a naive one is taken as UTC), `datetime64`s, or integers in its unit.

The rows go in requests of `batch_rows` rows, 50,000 by default. Each request is added whole or not at all, but if one fails, the ones before it stay in.

## Errors

A failed request raises `oakdb.Error`, with a `code` from `oakdb.ErrorCode` and the engine's `message`:

```python
try:
    db.query("SELECT * FROM nowhere")
except oakdb.Error as e:
    if e.code == oakdb.ErrorCode.TABLE_NOT_FOUND:
        ...
```

Besides the engine's own codes, `UNAVAILABLE` means the engine couldn't be reached, and `UNSUPPORTED` that it's older than the client and lacks the request.

## Versions

The client works with any OakDB engine that speaks the API `engine.v1`, which only grows: a newer client works with an older engine, and the other way round, except for what one of them lacks. The client has its own versions, apart from the engine's.

See [CONTRIBUTING.md](CONTRIBUTING.md) to work on it.
