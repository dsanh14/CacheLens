# Coherent synthetic verification examples

These are authored example requests, not customer traffic. They exercise a
changing timestamp near otherwise shared instructions. The existing `synth`
command remains useful for cache stress tests; its random filler is not a
task-correctness benchmark.

| Workload | Input | Checks | Independent expectation |
| --- | --- | --- | --- |
| Bookshop support | `support-trace.jsonl` | `support-checks.json` | One requested policy fact as a complete JSON object |
| Address updates | `tools-trace.jsonl` | `tools-checks.json` | Exactly `update_shipping_address` with the supplied order ID and address |

Support answers come from the written shop policies: standard shipping five
business days, express two, unread-book returns thirty, refunds seven, warehouse
Portland, and non-expiring gift cards. Tool definitions require both `order_id`
and `new_address`, reject extra arguments, and use fictional example addresses.
The proposed tool calls are generated text; no order is actually changed.

Run from this source checkout with a matching local vLLM server already started.
The example command assumes container `cachelens-vllm`, model
`Qwen/Qwen3-0.6B` at revision
`c1899de289a04d12100db370d81485cdf75e47ca`, and block size 32. Configure your
Docker client for the runtime containing that container first.

The Qwen3 demo uses the documented
[non-thinking switch](https://huggingface.co/Qwen/Qwen3-0.6B#enable_thinkingfalse).
The preparation script saves a pinned tokenizer with that setting explicitly
bound in its template and records both template hashes. It preserves request
messages and token IDs relative to official `enable_thinking=False` rendering.
Pass the prepared directory to CacheLens and mount its `chat_template.jinja`
into the server. CacheLens sends those rendered token IDs directly to the model;
changing server-only chat settings would not configure the analysis renderer.

Prepare the tokenizer once, before configuring the server:

```sh
tokenizer_dir="$PWD/.superpowers/qwen3-tokenizer"
uv run python -m scripts.prepare_qwen3_tokenizer --output "$tokenizer_dir"
```

For the existing Apple Silicon Docker/Colima runtime, the tested ARM64 CPU image
can be configured as follows. This creates a
container; preserve an existing container under another name before reusing its
name. It does not install or replace Docker or Colima.

```sh
docker run -d --name cachelens-vllm --shm-size=1g \
  -p 127.0.0.1:8000:8000 \
  -v cachelens-huggingface:/root/.cache/huggingface \
  -v "$tokenizer_dir:/opt/cachelens/tokenizer:ro" \
  -e VLLM_CPU_KVCACHE_SPACE=1 -e OMP_NUM_THREADS=4 \
  -e VLLM_CPU_OMP_THREADS_BIND=0-3 \
  vllm/vllm-openai-cpu@sha256:045fb648a61cfcd32d4b9ca5d0c391013afadae0178d2e23ac292597f2f64036 \
  Qwen/Qwen3-0.6B --revision c1899de289a04d12100db370d81485cdf75e47ca \
  --chat-template /opt/cachelens/tokenizer/chat_template.jinja \
  --dtype float32 --max-model-len 4096 --max-num-seqs 1 \
  --block-size 32 --enable-prefix-caching --enforce-eager
```

Verification retains temperature 0 for repeatability; this is not a reproduction
of the model card's sampling benchmarks. The product-wide default tokenizer and
existing Linux CI baseline remain unchanged; the demo commands select Qwen3 explicitly.

```sh
workload=support  # use tools for the second workload
run_dir="$(mktemp -d /tmp/cachelens-review-XXXXXX)"

uv run python -m cachelens analyze "examples/verification/$workload-trace.jsonl" \
  -o "$run_dir/analysis.json" --block-size 32 --tokenizer "$tokenizer_dir"

uv run python -m cachelens verify "examples/verification/$workload-trace.jsonl" \
  -o "$run_dir/verified.json" --checks "examples/verification/$workload-checks.json" \
  --vllm-url http://127.0.0.1:8000 \
  --tokenizer "$tokenizer_dir" --model Qwen/Qwen3-0.6B \
  --revision c1899de289a04d12100db370d81485cdf75e47ca --block-size 32 \
  --restart-command "docker restart cachelens-vllm" --trials 2 \
  --max-output-tokens 256 --evidence "$run_dir/evidence.json"

uv run python -m cachelens report "$run_dir/verified.json" \
  --review "$run_dir/verified.review.json" -o "$run_dir/report.html"
```

Each variant/trial starts with a restarted server. The output budget is not an
instruction to generate that many tokens; complete answers may stop earlier.
A response that hits the budget is diagnosed as incomplete and cannot produce a
verified result. To test that guard deliberately, use a new output directory and
`--max-output-tokens 1`; expect a nonzero exit and a `*.failed-*.json` diagnostic.

The checks cover every trial. Extra JSON assertions, wrong policy values, wrong
tools, added arguments, and incomplete calls fail. For other workloads,
`text_one_of` can enumerate independently approved wording alternatives. Its
normalization ignores whitespace and Unicode representation, not punctuation,
case, or arbitrary semantic differences.

The expectations are finite supplied checks, not proof of general equivalence.
Keep actual No win or task-failure outcomes. Do not rewrite checks around observed
model answers merely to make a demonstration pass. These source examples are not
bundled in the wheel; use this checkout or versioned source files.
