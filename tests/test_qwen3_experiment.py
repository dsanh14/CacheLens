import json
import urllib.request
from contextlib import contextmanager

import pytest

from scripts.qwen3_cpu_experiment import checked_opener


def _frames(reason):
    return [
        b'data: {"choices":[{"text":"OK","finish_reason":null}]}\n',
        (
            "data: " + json.dumps({"choices": [{"text": "", "finish_reason": reason}]}) + "\n"
        ).encode(),
        b'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":2}}\n',
        b"data: [DONE]\n",
    ]


@pytest.mark.parametrize(
    ("reason", "warmup", "error"),
    [
        ("stop", False, None),
        ("length", False, "length"),
        (None, False, "finish reason"),
        ("length", True, None),
    ],
)
def test_completion_status_is_checked_before_agreement(monkeypatch, reason, warmup, error):
    # Only complete evaluated answers may enter agreement; warmup output is never graded.
    frames = _frames(reason)

    @contextmanager
    def fake_urlopen(request, **kwargs):
        yield iter(frames)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    observations = []
    opener = checked_opener(observations, block_size=32)
    request = urllib.request.Request(
        "http://localhost:8000/v1/completions",
        json.dumps({"prompt": [0] * 16 if warmup else [42] * 64, "max_tokens": 32}).encode(),
    )

    def consume():
        with opener(request, timeout=300) as stream:
            return list(stream)

    if error:
        with pytest.raises(RuntimeError, match=error):
            consume()
    else:
        assert consume() == frames
        assert observations[0]["usage"]["completion_tokens"] == 2
    assert observations[0]["warmup"] is warmup
