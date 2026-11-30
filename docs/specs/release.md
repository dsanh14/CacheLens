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

## What gets uploaded

Both files are public on PyPI for good, so they hold the package only:

- **Wheel:** `cachelens/` with its packaged `templates/report.html` and
  `pricing.toml`, plus metadata.
- **Sdist:** `cachelens/`, `pyproject.toml`, `README.md`, `LICENSE` and
  `PKG-INFO` (`only-include` in `pyproject.toml`). Course docs, prompts, the
  source PDFs, tests and CI config stay out.

After `uv build`, the workflow fails if the sdist holds any other path.

## Before the first release

Checked Nov 29, 2026: `twine check` passes on both files, and the wheel installs
on Python 3.11 and runs `--version`, `synth`, `analyze` and `report`.

- The `pypi` GitHub environment doesn't exist yet. The first release run would
  create it with no protection, so an admin should create it first, with a
  required reviewer and deployments limited to `v*` tags.
- The repository is private. The PyPI page then can't link to it, and the
  README's relative `docs/…` links don't resolve on PyPI. Decide whether the
  repository goes public before the first upload; the README links can then
  become absolute.
- The README says CacheLens isn't on PyPI yet. Change the quickstart to
  `pip install cachelens-cli` in the version-bump PR that precedes the tag.

## Releasing

1. Bump the version with `uv version --bump patch` (or `minor`) and merge to `main`.
2. Tag the merge commit on `main` and push the tag:
   `tag="v$(uv version --short)" && git tag "$tag" && git push origin "$tag"`.
3. The `Release` workflow fails if the tag is not `v` plus the project version,
   then builds the sdist and wheel with `uv build` and uploads both. Only tags
   on `main` publish.

PyPI never accepts the same version twice; fix a bad release with a new version.
