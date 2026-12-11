"""Prepare a pinned local tokenizer with explicit non-thinking rendering for CPU demos."""

import argparse
import hashlib
import json
from pathlib import Path

from transformers import AutoTokenizer

MODEL = "Qwen/Qwen3-0.6B"
REVISION = "c1899de289a04d12100db370d81485cdf75e47ca"


def prepare_tokenizer(model: str, revision: str, output: Path) -> None:
    if output.exists():
        raise FileExistsError(f"{output} already exists; use a new tokenizer directory")
    tokenizer = AutoTokenizer.from_pretrained(model, revision=revision)
    original = tokenizer.chat_template
    if not isinstance(original, str) or not original:
        raise ValueError("model must provide one text chat template")
    probe = [{"role": "user", "content": "Return one short answer."}]
    expected = tokenizer.apply_chat_template(
        probe, tokenize=False, add_generation_prompt=True, enable_thinking=False
    )
    tokenizer.chat_template = "{%- set enable_thinking = false -%}\n" + original
    if tokenizer.apply_chat_template(probe, tokenize=False, add_generation_prompt=True) != expected:
        raise ValueError("configured template does not reproduce non-thinking rendering")
    output.mkdir(parents=True)
    tokenizer.save_pretrained(output)
    metadata = {
        "model": model,
        "revision": revision,
        "enable_thinking": False,
        "original_chat_template_sha256": hashlib.sha256(original.encode()).hexdigest(),
        "configured_chat_template_sha256": hashlib.sha256(
            tokenizer.chat_template.encode()
        ).hexdigest(),
    }
    (output / "cachelens-rendering.json").write_text(json.dumps(metadata, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--revision", default=REVISION)
    args = parser.parse_args()
    prepare_tokenizer(args.model, args.revision, args.output)
    print(f"Prepared {args.model} non-thinking tokenizer at {args.output.resolve()}")


if __name__ == "__main__":
    main()
