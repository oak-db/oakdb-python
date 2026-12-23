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
  <a href="#errors">Errors</a>
</p>

---

The client connects to an [OakDB](https://github.com/oak-db/oakdb) engine, runs statements and inserts rows. Results come back as Python rows, numpy arrays or a pandas DataFrame, and it works with any engine release.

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
        KEY (device, ts);
    """)
    db.insert("readings", {
        "device": ["a", "a", "b"],
        "ts": [1767225600000, 1767229200000, 1767225600000],
        "temperature": [20.5, 21.0, 19.5],
    })

    result = db.query("SELECT * FROM readings;")
    result.rows()     # a list of tuples
    result.columns()  # a dict of each column's values
    result.numpy()    # a dict of numpy arrays
    result.pandas()   # a DataFrame
```

`insert` takes lists or numpy arrays, and sends them 50,000 rows at a time: if one batch fails, the ones before it stay in. `TIME` takes `datetime`s, `datetime64`s, or integers in its unit, and comes back as `datetime`s in UTC. `None` is `NULL`, both ways.

## Errors

A failed request raises `oakdb.Error`, with a `code` from `oakdb.ErrorCode` and a `message`:

```python
try:
    db.query("SELECT * FROM nowhere;")
except oakdb.Error as e:
    if e.code == oakdb.ErrorCode.TABLE_NOT_FOUND:
        ...
```
