# Qwen3-0.6B CPU experiment — December 10, 2026

**Experimental, not a default-model change.** Actual CPU
[run 48675227672](https://github.com/dsanh14/CacheLens/actions/runs/48675227672)
passed generation/cache capability and the before/after verification pipeline.
Source: `dd1b838b06d44cc2c2f5fbf419b6ed9394303c1b`.

## Configuration

- Model: `Qwen/Qwen3-0.6B`, revision `c1899de289a04d12100db370d81485cdf75e47ca`.
- Existing CPU image digest: `827ef38187f9b52f2bb838695ef815ec5b65f4bf3e4c061b002b2b0a19cb0701`.
- Float32, 1,024-token context, 32-token blocks, one sequence, 1 GiB KV cache, two threads.
- Fixed six-request `tests/fixtures/verify-trace.jsonl`; no random generation seed.
- Two trials per variant, temperature 0, maximum 32 generated tokens.
- Thinking disabled in an explicit local template shared with the server.
  Its hash is `sha256:c17ff7dd4a6ba2bf1528e4d72d07cf27c846c1482d1b0bb70ed3f30fe095f6a1`.
  Original request messages were unchanged; all sample segments mapped.

## Measured results

| Metric | Original | Recommended |
| --- | --- | --- |
| Requests | 6 | 6 |
| Prompt tokens | 983 | 983 |
| Cached tokens | 0 | 640 |
| Request hits | 0/6 | 5/6 |
| Cached-token share | 0% | 65.1% |
| Median TTFT | 1.853520s | 0.524663s |

Agreement was **5/6 (83.3%)**, below 0.95; the template verdict is **No win**.
The simulator matched measured counts with no flagged gaps or token mismatches.
All 24 evaluated completions stopped normally, at most 13 output tokens; no
truncation was graded. Each variant's answers repeated across its two trials.
TTFT is the median across requests of their trial-median TTFTs on this shared
CPU runner, not a general latency benchmark or controlled cross-model comparison.

The Sunday answer changed from "Yes, the shop is open on Sundays." to
"Yes, the shop is closed on Sundays." Both variants also incorrectly allowed
returning an already-read book, despite the fixture's unread-only returns policy.
Agreement is not a ground-truth accuracy score. The earlier Qwen2.5 result was
4/6 in a separate run; these six synthetic questions do not establish broader
model quality or achievement of the real-workload proposal targets.

Artifact `qwen3-cpu-experiment` (16470411283) retains JSON, raw trial evidence,
completion statuses, HTML, template/configuration and server logs. The downloaded
`verified.json` SHA256 is
`cedc710c262de2b117c2de2d53e7959c88f15be5034fe62d080e9aa5ba3cc1d4`.
