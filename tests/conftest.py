import os
import sys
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


@pytest.fixture(autouse=True)
def _no_evaluation_seeds(monkeypatch):
    """Fail a test that seeds the generator or a ``random.Random`` with a reserved seed.

    Seeds 1000-1999 belong to the classifier evaluation (``EVAL_SEED_RANGE``). This
    runs as the test does, so seeds computed in loops or parametrized count too.
    ``random.Random`` is checked only when a test file creates it, since libraries
    (Hypothesis, the SWE-smith sampler) seed their own generators.
    """
    import random

    from cachelens.eval.classifier import EVAL_SEED_RANGE
    from cachelens.synth import SynthConfig

    tests_dir = str(Path(__file__).parent)

    def check(seed):
        if isinstance(seed, int) and seed in EVAL_SEED_RANGE:
            pytest.fail(f"seed {seed} is reserved for the classifier evaluation", pytrace=False)

    synth_post_init = SynthConfig.__post_init__
    random_init = random.Random.__init__

    def checked_post_init(self):
        synth_post_init(self)
        check(self.seed)

    def checked_random_init(self, x=None):
        if sys._getframe(1).f_code.co_filename.startswith(tests_dir):
            check(x)
        random_init(self, x)

    monkeypatch.setattr(SynthConfig, "__post_init__", checked_post_init)
    monkeypatch.setattr(random.Random, "__init__", checked_random_init)
