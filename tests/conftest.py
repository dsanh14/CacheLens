import os
from pathlib import Path

import pytest

# Tests never touch the network; the tiny local tokenizer stands in for Qwen.
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")

TINY_TOKENIZER = str(Path(__file__).parent / "fixtures" / "tiny-tokenizer")


@pytest.fixture(scope="session")
def renderer():
    from cachelens.render import Renderer

    return Renderer(TINY_TOKENIZER)
