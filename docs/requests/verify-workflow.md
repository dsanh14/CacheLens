# Request: a dispatchable workflow that runs `cachelens verify`

**From:** Diego (CAC-52) · **To:** Marc (owner of GitHub Actions and the replay harness)

**What:** a `workflow_dispatch` job that starts the pinned vLLM CPU container, runs `cachelens verify` on a small trace, and uploads the result. It can be a new workflow or a manually triggered job next to the gate in `.github/workflows/verify-gate.yml`.

**Why:** Diego's Mac has no Docker runtime, so `cachelens verify` has only run against a scripted engine. This workflow is the first real run of the command and the only way to produce measured numbers for the final evaluation (CAC-39) and the Dec 10 demo. The demo will show this run's artifact, not a live replay.

**Proposed step** (after the existing "Start pinned CPU engine" step):

```sh
uv run --no-sync cachelens verify "$TRACE" \
  -o gate-artifacts/verified.json --evidence gate-artifacts/verify-evidence.json \
  --vllm-url http://127.0.0.1:8000 \
  --tokenizer Qwen/Qwen2.5-0.5B-Instruct \
  --revision 7ae557604adf67be50417f59c2c2f167def9a775 \
  --block-size 32 --trials 2 \
  --restart-command "docker restart cachelens-gate"
```

**Proposed inputs:** `trace` (path in the repo, default `tests/fixtures/verify-trace.jsonl`) and `trials` (default 2).

**Things to know:**

- The command restarts the container before every trial and waits for `/health`, as `scripts/vllm_replay.py` does. It runs 2 variants × `trials` restarts.
- It exits 1 and writes nothing when no recommendation applies a step, when the engine differs from the analysis, or when the replay fails. The job should fail in those cases.
- Keep the trace tiny. The gate's cold long request took 60–80 s on this runner, and the max model length is 1024 tokens.
- `tests/fixtures/verify-trace.jsonl` (CAC-53) is made for this run: six support-bot requests whose system prompt starts with a timestamp, so the one fix is to move that line late. With the Qwen tokenizer at block size 32 the prompts are 158–163 tokens. Simulated cached tokens are 0 of 959 for the original prompts and 640 of 959 (66.7%) for the recommended ones. Those two numbers are simulated; the run is what measures them.
- At 2 trials that is 24 completions of up to 32 generated tokens, and 4 restarts.
- `tests/fixtures/replay-trace.jsonl` has nothing to restructure, so it can't be the input.
- A report step (`cachelens report gate-artifacts/verified.json`) can follow once the [report section](report-verify-section.md) exists.

**Not requested:** a nightly schedule (CAC-34 is yours to plan) or any change to the gate's pass criteria.
