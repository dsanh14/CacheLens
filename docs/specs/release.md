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
2. On GitHub, create the `pypi` environment (Settings, Environments). Adding a
   required reviewer there is recommended; it gates every upload.

No API token is stored. The job exchanges a short-lived OIDC token with PyPI.

## Releasing

1. Bump the version with `uv version --bump patch` (or `minor`) and merge to `main`.
2. Tag the merge commit on `main` and push the tag:
   `tag="v$(uv version --short)" && git tag "$tag" && git push origin "$tag"`.
3. The `Release` workflow fails if the tag is not `v` plus the project version,
   then builds the sdist and wheel with `uv build` and uploads both. Only tags
   on `main` publish.

PyPI never accepts the same version twice; fix a bad release with a new version.
