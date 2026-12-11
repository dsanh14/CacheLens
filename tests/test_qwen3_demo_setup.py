import json

from transformers import AutoTokenizer

from scripts.prepare_qwen3_tokenizer import prepare_tokenizer


def test_prepared_tokenizer_matches_explicit_nonthinking_rendering(tmp_path):
    # Saving the configured template preserves the official enable_thinking=False behavior.
    from conftest import TINY_TOKENIZER

    original = AutoTokenizer.from_pretrained(TINY_TOKENIZER)
    original.chat_template = (
        "{% for m in messages %}{{ m.role }}: {{ m.content }}\n{% endfor %}"
        "{% if add_generation_prompt %}assistant: "
        "{% if enable_thinking is defined and enable_thinking is false %}"
        "<think>\n\n</think>\n\n{% endif %}{% endif %}"
    )
    source = tmp_path / "source"
    original.save_pretrained(source)
    target = tmp_path / "prepared"
    prepare_tokenizer(str(source), "fixture-revision", target)
    saved = AutoTokenizer.from_pretrained(target)
    messages = [{"role": "user", "content": "Return one fact."}]
    expected = original.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
    )
    assert (
        saved.apply_chat_template(messages, tokenize=False, add_generation_prompt=True) == expected
    )
    assert saved.encode(expected) == original.encode(expected)
    metadata = json.loads((target / "cachelens-rendering.json").read_text())
    assert metadata["enable_thinking"] is False
    assert metadata["revision"] == "fixture-revision"
    assert metadata["original_chat_template_sha256"] != metadata["configured_chat_template_sha256"]


def test_preparation_does_not_replace_an_existing_directory(tmp_path):
    # A setup command cannot overwrite an unrelated or already configured tokenizer.
    target = tmp_path / "existing"
    target.mkdir()
    marker = target / "keep.txt"
    marker.write_text("keep")
    try:
        prepare_tokenizer("unused", "unused", target)
    except FileExistsError:
        pass
    else:
        raise AssertionError("expected refusal of existing output directory")
    assert marker.read_text() == "keep"
