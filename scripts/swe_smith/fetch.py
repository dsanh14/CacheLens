"""Fetch a fixed sample of SWE-smith trajectories, with only the standard library.

Rows come from the Hugging Face datasets-server rows API, one row per request.
``sample.json`` (committed) lists the sampled row indices, trajectory ids and a
SHA-256 of each row's content, so anyone can re-fetch exactly the same data: a
fetched row whose id or content differs is refused, as is a row with truncated
cells. Output is written to a temporary file and moved into place only once every
row has passed, so a failed fetch never replaces a complete earlier download.

Usage:
  uv run python -m scripts.swe_smith.fetch                      # re-fetch sample.json
  uv run python -m scripts.swe_smith.fetch --resample 100 --seed 146   # new sample

Needs network access; the tests never call it (they inject a fake ``get``).
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import random
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

DATASET = "SWE-bench/SWE-smith-trajectories"
CONFIG = "default"
SPLIT = "tool"  # function-calling trajectories; "xml" and "ticks" use other action formats
LICENSE = "MIT"
ROWS_API = "https://datasets-server.huggingface.co/rows"
DATASET_API = f"https://huggingface.co/api/datasets/{DATASET}"
SAMPLE_PATH = Path(__file__).with_name("sample.json")
DEFAULT_OUT = Path("data/swe-smith/rows.jsonl")

Get = Callable[[str], dict[str, Any]]


def rows_url(offset: int, length: int = 1) -> str:
    query = {
        "dataset": DATASET,
        "config": CONFIG,
        "split": SPLIT,
        "offset": offset,
        "length": length,
    }
    return f"{ROWS_API}?{urllib.parse.urlencode(query)}"


def _retry_after(error: urllib.error.HTTPError) -> float | None:
    value = error.headers.get("Retry-After") if error.headers else None
    return float(value) if value and value.isdigit() else None


def http_get(
    url: str,
    *,
    retries: int = 8,
    timeout: float = 60.0,
    opener: Callable[..., Any] = urllib.request.urlopen,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """GET a JSON document, retrying rate limits, server errors and network errors.

    The rows API answers bursts with 429. A ``Retry-After`` header is honored;
    otherwise the wait doubles from 2 s, capped at 60 s. Other HTTP errors (404 and
    the like) fail at once.
    """
    for attempt in range(retries):
        try:
            with opener(url, timeout=timeout) as response:  # fixed https hosts only
                return json.load(response)
        except urllib.error.HTTPError as error:
            if (error.code != 429 and error.code < 500) or attempt == retries - 1:
                raise
            wait = _retry_after(error) or min(60, 2 ** (attempt + 1))
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead):
            # Connection problems, including ones while reading the body.
            if attempt == retries - 1:
                raise
            wait = min(60, 2 ** (attempt + 1))
        sleep(wait)
    raise AssertionError("unreachable")


def choose_rows(total: int, n: int, seed: int) -> list[int]:
    """``n`` distinct row indices in ``range(total)``, seeded and sorted."""
    return sorted(random.Random(seed).sample(range(total), n))


def row_digest(row: dict[str, Any]) -> str:
    """SHA-256 of a row's content (keys sorted, so it ignores field order only)."""
    canonical = json.dumps(row, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _write_lines_atomically(out: str | Path, lines) -> None:
    """Write ``lines`` to ``out`` via a temporary file, replacing ``out`` only on success."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=f".{out.name}.", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for line in lines:
                fh.write(line)
        os.replace(tmp, out)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def fetch_row(offset: int, get: Get = http_get) -> dict[str, Any]:
    (entry,) = get(rows_url(offset))["rows"]
    if entry.get("truncated_cells"):
        raise ValueError(f"row {offset}: truncated cells {entry['truncated_cells']}")
    return entry["row"]


def fetch_sample(
    sample: dict[str, Any], out: str | Path, get: Get = http_get, pause: float = 1.0
) -> int:
    """Fetch every row in ``sample`` into ``out`` (JSONL), checking each id and content.

    ``pause`` seconds between requests keeps the rows API from rate-limiting.
    """

    def lines():
        for entry in sample["rows"]:
            time.sleep(pause)
            row = fetch_row(entry["row_idx"], get)
            if row["traj_id"] != entry["traj_id"]:
                raise ValueError(
                    f"row {entry['row_idx']}: expected trajectory {entry['traj_id']!r}, got "
                    f"{row['traj_id']!r}; the dataset changed since the sample was taken"
                )
            if "sha256" in entry and row_digest(row) != entry["sha256"]:
                raise ValueError(
                    f"row {entry['row_idx']} ({entry['traj_id']}): content differs from the "
                    "sample (sha256 mismatch); the dataset changed since the sample was taken"
                )
            yield json.dumps(row, ensure_ascii=False) + "\n"

    _write_lines_atomically(out, lines())
    return len(sample["rows"])


def resample(
    n: int,
    seed: int,
    out: str | Path,
    get: Get = http_get,
    dataset_sha: str | None = None,
    pause: float = 1.0,
) -> dict[str, Any]:
    """Pick ``n`` rows with ``seed``, fetch them into ``out``, and describe the sample."""
    total = get(rows_url(0))["num_rows_total"]
    picked = choose_rows(total, n, seed)
    entries = []

    def lines():
        for offset in picked:
            time.sleep(pause)
            row = fetch_row(offset, get)
            entries.append(
                {"row_idx": offset, "traj_id": row["traj_id"], "sha256": row_digest(row)}
            )
            yield json.dumps(row, ensure_ascii=False) + "\n"

    _write_lines_atomically(out, lines())
    return {
        "dataset": DATASET,
        "config": CONFIG,
        "split": SPLIT,
        "license": LICENSE,
        "dataset_sha": dataset_sha,
        "num_rows_total": total,
        "seed": seed,
        "rows": entries,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_OUT, help="Where to write the rows (JSONL)."
    )
    parser.add_argument("--resample", type=int, metavar="N", help="Take a new sample of N rows.")
    parser.add_argument("--seed", type=int, default=146, help="Seed for --resample.")
    args = parser.parse_args(argv)
    if args.resample:
        sha = http_get(DATASET_API).get("sha")
        sample = resample(args.resample, args.seed, args.out, dataset_sha=sha)
        SAMPLE_PATH.write_text(json.dumps(sample, indent=2) + "\n")
        print(f"sampled {len(sample['rows'])} trajectories into {args.out}; wrote {SAMPLE_PATH}")
    else:
        n = fetch_sample(json.loads(SAMPLE_PATH.read_text()), args.out)
        print(f"fetched {n} trajectories into {args.out}")


if __name__ == "__main__":
    main()
