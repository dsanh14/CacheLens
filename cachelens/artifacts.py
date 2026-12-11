"""Publish verification artifacts without replacing inputs or another process's files."""

import json
import math
import os
import tempfile
from pathlib import Path


def preflight_destinations(destinations: dict[str, Path], inputs: list[Path]) -> None:
    resolved = {}
    sources = {p.resolve() for p in inputs}
    for label, path in destinations.items():
        target = path.resolve()
        if target in sources:
            raise ValueError(f"{label}: refusing to overwrite an input file")
        if target in resolved:
            raise ValueError(f"{label}: must differ from {resolved[target]}")
        resolved[target] = label
        if path.exists() or path.is_symlink():
            raise ValueError(f"{label}: {path} already exists; choose a new output path")
        if not path.parent.is_dir() or not os.access(path.parent, os.W_OK):
            raise ValueError(f"{label}: {path.parent} must be an existing writable directory")


def publish_new(path: Path, data: bytes) -> Path | None:
    """Publish exclusively; return a staging path if post-publication cleanup fails."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
    staged = Path(name)
    leftover = None
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(staged, path)
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            # The link commits publication. Cleanup must neither reverse that success
            # nor replace the original error if writing/linking failed.
            leftover = staged
    return leftover


def write_diagnostics(output: Path, payload: dict) -> Path:
    """Use a unique attempt path; never make a failed replay look like verified JSON."""

    def diagnostic_value(value):
        if isinstance(value, float) and not math.isfinite(value):
            return repr(value)
        if isinstance(value, dict):
            return {key: diagnostic_value(item) for key, item in value.items()}
        if isinstance(value, list | tuple):
            return [diagnostic_value(item) for item in value]
        return value

    data = (
        json.dumps(diagnostic_value(payload), indent=2, ensure_ascii=True, allow_nan=False) + "\n"
    ).encode()
    fd, name = tempfile.mkstemp(dir=output.parent, prefix=f"{output.stem}.failed-", suffix=".json")
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return path
