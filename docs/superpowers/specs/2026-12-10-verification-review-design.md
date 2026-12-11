# Complete replay outputs and report-only task review

Date: 2026-12-10
Status: approved by Marc; implementation and validation in progress
Scope: replay infrastructure, CLI, report, realistic examples, validation, and release
Design base: main b8bb230 (published CLI remains 0.0.1)

Subsequent user steering: Marc first required local-only implementation, then
explicitly authorized pushing the feature branch and requested Qwen3-0.6B using
the existing Docker/Colima CPU runtime. That overrides the earlier model-migration
exclusion for the demo configuration. Keep shared contracts and product defaults
unchanged; configure a pinned local tokenizer with explicit non-thinking mode,
mount the same template into the server, and pass the model/tokenizer explicitly.
There is still no authorization to merge main, publish PyPI, or update hosting.

## Intent and decisions

Marc wants a trustworthy local demonstration and a releasable fix for three
observed problems: 32-token completions are sometimes cut off, random synthetic
instructions are poor task-evaluation inputs, and strict output equality treats
paraphrases and substantive regressions alike.

Marc selected **report-only review**. Display strict agreement and supplied task
checks separately. If complete outputs differ but pass explicit task checks,
show **Task checks passed — human review required**. Do not record approval or
promote such a result to an automatic win.

Proposals made by the designer, not separately selected by Marc: a configurable
256-token default; a separate versioned review JSON file; the checker formats
below; fail-closed handling of incomplete completions; new verify output paths
and the publication protocol; the release sequence.

## Evidence and limits

The local six-request demonstration measured cached-token share 0% -> 79.8%
and median TTFT 1.29 s -> 0.10 s, with 0/6 strict agreement. Both trials within
each variant returned identical outputs. Some pairs differ only in wording;
others change tool names or add unsupported arguments. Some outputs end inside
a sentence or JSON object. The current harness sends max_tokens=32 but does
not retain finish reasons, so the old run cannot establish exactly which
responses hit that limit.

The rewrite moves dynamic text between system and user roles. This can change
behavior even when all original text is retained. Better evaluation must expose
those changes; it must not guarantee that every rewrite is safe.

## Goals and exclusions

Goals:

- Record completion termination, output budget, and output usage per request and trial.
- Reject incomplete evaluated outputs before they reach the existing win calculation.
- Retain partial diagnostic evidence when a replay fails.
- Supply realistic support and tool-call examples with independent expectations.
- Separate strict agreement, task-check results, and human-review requirements.
- Preserve offline analysis and report generation, the original input files,
  existing cache rules, and explicit measured/simulated labels.

Excluded: model migration, an LLM judge, paid APIs, arbitrary checker plugins,
automatic approval, approval storage, prompt-rewrite changes, a generic JSON
Schema engine, and claims about production safety or benchmark success.

## Approaches considered

1. **Report-only review, selected.** Retain strict agreement and its win rule;
   attach completion and task diagnostics for inspection. Smallest useful release
   that distinguishes a promising candidate from an approved change.
2. **Recorded approval workflow, deferred.** Store reviewer decisions against
   particular run evidence. Adds commands, state, and approval invalidation rules.
3. **Use task correctness as the automatic win gate, rejected for this release.**
   Changes the meaning of existing results and requires broader contract and
   evaluation-policy review. Passing a finite checklist is not general equivalence.

## Architecture and ownership

Build against current main in an isolated implementation worktree, not the
original CAC-42 checkout. Preserve Contracts 1, 2, and 3 and their version numbers.
In particular, do not add fields to RequestRecord, ReplayRequestResult, or
AnalysisResult and do not edit agreement.py, result.py, synth.py, rendering, or
restructuring owned by Diego.

Marc's replay backend keeps richer internal completion records and projects
only the existing fields into ReplayRequestResult. A new infrastructure module
validates explicit task expectations and produces a separate **review file v1**.
The report accepts that file as optional input. This is a report attachment,
not an extension silently inserted into a shared contract.

If implementation discovers a required change to an existing shared contract or
Diego-owned module, document the specific request in docs/requests and obtain
the repository-required agreement before that change. Normal teammate review
still applies before merge; this document does not record Diego's approval.

## Replay completion handling

Add verify --max-output-tokens INTEGER, minimum 1, default 256. Use it for both
evaluated variants and every trial. Record temperature 0, the output budget,
model/revision, tokenizer/template identity, block size, and known runtime
identity in review evidence. Do not truncate prompts or silently change the
budget to make a request fit the server context.

The internal SSE parser retains text, client TTFT, prompt_tokens,
completion_tokens, and the terminal finish_reason. Usage-only frames and [DONE]
are handled independently. A response is not valid just because [DONE] arrived.
For the current raw /v1/completions path, only an explicit stop termination is
accepted as complete. length is truncated; missing/unsupported termination,
missing usage, malformed streams, and transport errors are invalid.

Retain read_stream's existing three-value public helper behavior through a
compatibility wrapper if needed; the real backend uses the richer internal
parser and stricter completion validation. Keep public replay result types intact.

**Warmup is separate:** use a one-token warmup below one cache block. Its expected
length termination is permitted, excluded from evaluated completion checks and
task scores, and excluded from the measured counters as today. Do not apply the
evaluated-output rejection rule to this deliberate warmup.

Append per-trial diagnostic records incrementally, including the offending
request before a completion error is raised. On any incomplete evaluated output,
stop the replay, return nonzero, write diagnostic evidence/review status if
writable, and do not write a verified AnalysisResult. Never reuse an older
verified output at that destination as if the failed attempt generated it.
Require new destination paths for verify output files and preserve existing
files. This is an intentional CLI change from the old overwrite behavior;
report's existing --force behavior is unchanged.

A failed run has no normal verified HTML report in this first release. Its CLI
error identifies the request, variant, trial, finish reason, and diagnostic path.
This limited failure presentation keeps the shared measured-result contract intact.

## Explicit task checks

Add optional verify --checks checks.json. No checks means **Not evaluated**, not
0%, failure, or an inferred pass. Analysis without inference still needs no checks.

A checks file has its own version, a description, and exactly one expectation
for each request ID. Reject duplicate/unknown IDs, missing coverage, unsupported
versions/types, and malformed expectations before any restart or inference.
Expectations come from workload specifications, not from matching the model's
observed output after a run. Unknown fields are rejected using existing Pydantic
dependencies; do not add a validator dependency.

Initial checker types:

- text_one_of: output equals one of an explicitly enumerated set of approved
  answers after NFC and whitespace normalization. Case and punctuation remain
  significant. This is a bounded acceptance list, not semantic understanding.
- json_exact: output is exactly one complete JSON object or array equal to the
  expected value. No explanatory prose or code fences. Object key order is
  ignored; extra/missing keys, changed values, and boolean/number substitutions fail.
- tool_call_exact: output is exactly one complete {name, arguments} object,
  either plain JSON or enclosed in one complete <tool_call>...</tool_call> pair.
  Tool name and the complete argument object must match the expectation. Added
  arguments, missing arguments, multiple calls, incomplete wrappers, trailing
  prose, or malformed JSON fail. No tool is executed.

Use strict JSON parsing, including rejection of duplicate keys and non-finite
numbers. Keep these rules documented and independently unit-tested.

Check **every trial of both variants**. A request passes a variant only when
every trial passes; show both the request pass count (N/N) and trial pass count.
Show original and recommended scores separately. One variant passing does not
erase the other variant's failure. Record validator type, expected value or
approved answers, observed output, and an actionable failure reason for review.

## Review file and CLI surface

Proposed invocation:

```sh
cachelens verify trace.jsonl -o verified.json \
  --vllm-url http://127.0.0.1:8000 \
  --revision MODEL_REVISION --block-size 32 --trials 2 \
  --restart-command 'docker restart cachelens-vllm' \
  --max-output-tokens 256 --checks checks.json \
  --review-output review.json --evidence evidence.json

cachelens report verified.json --review review.json -o report.html
```

Every new verify run writes a review file; default is the output file name with
its suffix replaced by .review.json. --review-output overrides that path. Its
path is printed. The existing --evidence option remains the full raw replay dump.
Preflight all destinations for writability, path collisions, and input aliases.
Require all verify destination paths to be new. Successful outputs use staged
sibling files and per-file atomic publication without replacing an existing
destination, with the verified result published last. A concurrent file creation
must also fail rather than overwrite. This avoids a multi-file overwrite and
rollback transaction in the first release. A failure before verified-result
publication may leave newly created evidence/review files. A review file may
say the replay completed and retain the intended verified-result digest even
if final result publication failed or the machine crashed. That records completed
inference, not successful bundle publication: it is an orphan until a matching
verified JSON actually exists. Do not mutate already published files to rewrite
this state. report --review requires the actual matching verified result and
rejects unrelated, missing, or mismatched results. Existing files are never
changed. Print any orphaned file paths in the CLI write error. Diagnostics for
inference failures use a distinct new attempt path printed in the error; no stale
result is presented as the failed run's output.

Review file v1 records success/error state; hashes of the trace bytes, the exact
verified JSON bytes on success, and the check manifest; a copied manifest; run
configuration; all per-trial outputs and completion details; and task-check
results. An inference failure has no verified-result hash and cannot be attached
as measured verification. A later file-publication failure may leave a completed
review and intended digest as described above. No approval field is present.

report --review is explicit: do not silently discover sidecars. Validate the
version, result digest, request IDs, engine identity, trial counts, and consistency
with the corresponding verified result. Recompute task summaries from the
retained outputs and copied manifest. Reject inconsistent or mismatched files;
never show scores from a different run. File hashes bind artifacts together;
they do not authenticate the author or establish that supplied expectations are correct.

Without --review, old verified JSON files remain renderable. Say **Completion
status not recorded; task checks not evaluated** and retain their recorded strict
verdict. Never infer complete outputs or new task scores for old results.

## Report behavior

Retain measured cache statistics, simulation gaps, and the existing strict win
values. Label the existing comparison **Strict output agreement** with its JSON
and normalized-text definition, threshold, and recorded verdict. It is not an
answer-accuracy score. Do not change its denominator, threshold, or stored win flag.

Display completion status and original/recommended task-check scores separately.
Per-request expandable evidence shows each trial's original and recommended
outputs, finish reason, validator, expectation, and failure explanation. Escape
all output and manifest text. The resulting HTML remains self-contained and offline.

Report-only review states:

| Condition | Task/review presentation |
| --- | --- |
| No checks supplied | Not evaluated; no task-correctness claim |
| Any evaluated task check fails | Task check failed; identify variant/request/trial |
| All task checks pass, but any paired trial fails strict comparison | Task checks passed — human review required |
| All task checks pass and all paired trials agree strictly | Task checks passed; show the existing strict verdict separately |

Differences across repeated trials are also disclosed. Do not hide a later-trial
failure behind the representative first-trial answer used by the existing contract.
When task checks fail, make that failure prominent even if the separately recorded
strict comparison is a win. There is no new overall green Win, Approved, or Safe
badge. A task pass never upgrades an existing No win.

Replace the hardcoded shared-CPU-runner timing description with neutral wording
about the recorded CPU environment. Preserve the trial-median definition and
explain that timings are specific to the workload and machine.

## Realistic workloads

Keep synth unchanged as a cache stress generator. Add small, coherent, explicitly
synthetic examples under examples/verification, each with a trace and checks file:

1. Bookshop support: explicit shipping/return policies, relevant user questions,
   and approved short answers or structured fact outputs.
2. Address-update tools: a coherent tool schema, both order ID and a real example
   address provided by the user, and exact expected tool name/arguments.

Repeat stable instructions and vary only known per-request metadata/questions.
Keep examples short enough for CPU replay. Include independent negative test
cases for changed facts, wrong tools, invented arguments, and incomplete output.
Do not choose seeds or rewrite expectations merely to produce a win. Label these
as synthetic examples, not real customer traffic, and retain No win outcomes.

The repository examples are available through versioned source links; do not
claim they are bundled in the wheel unless packaging is deliberately extended.

## Validation and release

Offline regression tests must cover terminal SSE frames, length termination,
missing metadata, usage-only frames, expected warmup truncation, CLI budget
propagation, partial diagnostics, overwrite protection, checker false positives,
full coverage across trials/variants, sidecar/result mismatches, and HTML escaping.
Preserve existing schema snapshots and old-report rendering tests.

Run a deliberate low-budget truncation case to prove it cannot produce a verified
result, then full local CPU replays of the coherent fixtures with the higher
budget. Record all completion statuses and output differences. A demonstration
is acceptable when it diagnoses No win correctly; task passes are not a release
requirement to be obtained by relaxing expectations.

Use the existing pinned x86 CI engine and the locally tested ARM vLLM 0.31 image
as distinct recorded environments. Do not replace the CI engine merely because
the ARM 0.32 image failed. Model remains Qwen2.5 for this release; a Qwen3
comparison is separate work after evaluation controls are sound.

After design approval: create the implementation plan and linked work items,
implement/test/review, build wheel and sdist, and test a fresh installation through
analysis, complete verify, checks, and HTML rendering. Prepare the next available
patch release (proposed 0.0.2, confirm availability before tagging). Refresh the
hosted sample with newly generated evidence and document changes in labels and
the output budget. Preserve historical run artifacts rather than relabeling them.

Before publication, present the reviewed commit, test evidence, distribution
artifacts, example report, and release notes. Use the existing release workflow
and actual required repository/deployment approvals; do not invent teammate
approval or claim publication before a public-install check succeeds.

## Left to the implementer

Choose internal class/function names, pure validator organization, test fixture
layout, accessible report styling consistent with the existing template, and
practical atomic-write helpers. These choices may not change the completion,
coverage, verdict, compatibility, or approval semantics above. If preserving a
shared contract proves impossible, return with the concrete interface request
instead of silently expanding this design.
