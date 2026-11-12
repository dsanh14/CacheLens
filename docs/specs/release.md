# PyPI release (CAC-36)

CacheLens publishes to PyPI as `cachelens-cli`; the name `cachelens` belongs to
an unrelated project. The import package and the command keep the `cachelens`
name:

```sh
pip install cachelens-cli
cachelens --help
```

## One-time setup

1. On PyPI, add a pending trusted publisher (Account settings, Publishing):
   project `cachelens-cli`, owner `dsanh14`, repository `CacheLens`, workflow
   `release.yml`, environment `pypi`.
2. On GitHub, create the `pypi` environment (Settings, Environments). Requiring
   a reviewer there gates every upload.

No API token is stored. The job exchanges a short-lived OIDC token with PyPI.

## Releasing

1. Bump `version` in `pyproject.toml`, run `uv lock`, and merge to `main`.
2. Tag the merge commit and push the tag: `git tag v0.1.0 && git push origin v0.1.0`.
3. The `Release` workflow fails if the tag is not `v` plus the project version,
   then builds the sdist and wheel with `uv build` and uploads both.

PyPI never accepts the same version twice; fix a bad release with a new version.

## Local check

```sh
uv build
unzip -l dist/*.whl | grep pricing.toml   # package data ships in the wheel
```
