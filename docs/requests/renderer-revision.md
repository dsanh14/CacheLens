# Request: pin the Renderer's tokenizer revision

**From:** Marc (CAC-31) · **To:** Diego (owner of `cachelens/render.py`)

**What:** let `Renderer` take an optional `revision` and pass it to
`AutoTokenizer.from_pretrained(tokenizer_id, revision=revision)`.

**Why:** the CAC-31 replay reports `engine_info.revision` as the vLLM server's
pinned model revision, but `Renderer(MODEL)` loads the tokenizer's default
branch. If the default branch changes, the replay could render token ids with a
different tokenizer or chat template than the one the server uses, while still
reporting the pinned revision. Until this lands, `replay-result.json` records
`tokenizer_revision` as unpinned.

**Proposed interface:**

```python
Renderer(tokenizer_id: str = DEFAULT_TOKENIZER_ID, revision: str | None = None)
```

`scripts/vllm_replay.py` would then call `Renderer(MODEL, revision=REVISION)`
and drop the `tokenizer_revision` note.
