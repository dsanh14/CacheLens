# PyPI release (CAC-36)

The PyPI distribution is `cachelens-cli`; `cachelens` belongs to an unrelated
project. The Python import and CLI remain `cachelens`:

```sh
pip install cachelens-cli
cachelens --help
```

## First release: setup and remaining steps

Checked Dec 8, 2026:

- The GitHub repository is public. The protected `pypi` environment exists,
  allows `v*` tags, and requires `dsanh14`'s deployment approval.
- Marc's supplied PyPI account activity records a pending publisher added on
  Nov 29 for `cachelens-cli`, `dsanh14/CacheLens`, workflow `release.yml`.
  On [PyPI Publishing](https://pypi.org/manage/account/publishing/), confirm
  its environment is exactly `pypi`; the activity entry omits that field.
- No release tag or PyPI distribution exists yet. The first release will use
  the current unpublished version `0.0.1`. This document and the README's
  PyPI install instructions are preparation for that upload.

A [pending publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
creates the project on first upload; it does not reserve the name. If it needs
recreating, use these exact GitHub Actions fields:

| Field | Value |
| --- | --- |
| PyPI project name | `cachelens-cli` |
| Repository owner | `dsanh14` |
| Repository name | `CacheLens` |
| Workflow filename | `release.yml` |
| Environment | `pypi` |

The existing workflow uses [Trusted Publishing](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
with job-scoped `id-token: write`; no API token or linked GitHub login is needed.

## What gets uploaded

- **Wheel:** `cachelens/`, including `templates/report.html` and `pricing.toml`,
  plus package metadata.
- **Sdist:** `cachelens/`, `pyproject.toml`, `README.md`, `LICENSE` and
  `PKG-INFO` (`only-include` in `pyproject.toml`). Course docs, prompts,
  source PDFs, tests and CI configuration stay out.

The workflow builds both files and rejects unexpected sdist paths.

## Publish

1. Marc reviews and merges Diego's public README PR (#56). Then Diego
   reviews and merges Marc's first-release preparation PR (#57) to `main`.
   Retarget #57 to `main` after #56 merges if GitHub has not done so.
2. Fetch `origin`, record the full SHA of the intended release commit on
   `main`, and confirm its CI passes and its `pyproject.toml` version is
   `0.0.1`. Confirm the publisher fields above and obtain Marc's explicit
   authorization to publish that exact SHA. Replace the placeholder below
   with that approved SHA; do not substitute a moving branch name:

   ```sh
   (
     set -e
     release_commit=PASTE_APPROVED_FULL_COMMIT_SHA
     git merge-base --is-ancestor "$release_commit" origin/main
     git tag -a v0.0.1 "$release_commit" -m "CacheLens 0.0.1"
     git push origin v0.0.1
   )
   ```

   The subshell stops on any failed check or tag creation; an existing local
   tag is never pushed merely because creation of the approved tag failed.

3. The [Release workflow](https://github.com/dsanh14/CacheLens/actions/workflows/release.yml)
   starts automatically. `dsanh14` approves the `pypi` deployment in Actions.
   The job checks tag/version agreement and main ancestry, builds the wheel
   and sdist, and uploads through the pending publisher.
4. Wait for success and check [the PyPI project](https://pypi.org/project/cachelens-cli/).
   Verify the upload from a fresh directory and virtual environment using
   Python 3.11 or newer:

   ```sh
   release_check="$(mktemp -d)"
   python3 -m venv "$release_check/venv"
   cd "$release_check"
   "$release_check/venv/bin/python" -m pip install --index-url https://pypi.org/simple cachelens-cli==0.0.1
   "$release_check/venv/bin/cachelens" --version
   "$release_check/venv/bin/cachelens" --help
   "$release_check/venv/bin/cachelens" synth -o trace.jsonl -n 24 -t 3 --seed 7
   "$release_check/venv/bin/cachelens" analyze trace.jsonl -o result.json
   "$release_check/venv/bin/cachelens" report result.json -o report.html
   ```

   Expect `cachelens 0.0.1` and a readable `report.html`. Every command above
   uses the fresh install; the first analysis may download its tokenizer.
5. Record the successful workflow and clean-install result before marking
   CAC-36 Done in Linear.

For later releases, bump with `uv version --bump patch` (or `minor`), merge,
then tag the matching version. PyPI versions cannot be overwritten. If an
upload already succeeded, publish a new version for corrections.
