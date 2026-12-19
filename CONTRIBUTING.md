# Contributing

## Run and check

The tests run against a real engine, which they start in Docker with SeaweedFS for its S3:

```sh
python -m venv .venv
.venv/bin/pip install -e '.[numpy,pandas]' pytest
.venv/bin/pytest
```

They use the engine image `ghcr.io/oak-db/oakdb:0.1.2`. To use another, set `OAKDB_IMAGE`.

## The API

`src/oakdb/_proto` has a copy of the engine's `engine.proto` and the Python code generated from it. To update both from an OakDB release:

```sh
pip install grpcio-tools
./sync-proto v0.1.1
```

The generated code needs `grpcio` and `protobuf` at least as new as the ones that generated it: raise them in `pyproject.toml` if they changed.

## Release

Bump `version` in `pyproject.toml`, then push a tag of it, such as `v0.1.0`. CI builds the package and publishes it to PyPI as `oakdb-client`.

## Commits

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org), and so do pull request titles:

```
<type>(<scope>): <description>
```

The scope is optional.

| Type | For |
|---|---|
| `feat` | A new feature |
| `fix` | A bug fix |
| `perf` | A speedup |
| `refactor` | A change that neither adds a feature nor fixes a bug |
| `docs` | Documentation only |
| `test` | Tests only |
| `build` | The build or dependencies |
| `ci` | The CI workflows |
| `chore` | Anything else |
| `revert` | Undoing an earlier commit |

CI checks every commit message, and each pull request's title. To check them before each commit too, run:

```sh
git config core.hooksPath .githooks
```

A commit message needs only its subject line: the explanation goes in the pull request's description. Don't add `Co-Authored-By` trailers for AI tools.

## Pull requests

Open pull requests against `master`, and keep each one to a single change. The description explains it: what changes and why, how, what it may break, and how it was verified.

Pull requests are squash-merged once CI passes. The branch becomes one commit on `master`, with the pull request's title as its subject and its description as its body, so the history has one commit per change, with its explanation.
