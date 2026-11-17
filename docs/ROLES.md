# Ownership and shared contracts

Current working split, Oct 27, 2026, based on [CLAUDE.md](../CLAUDE.md) and the
[versioned analysis prompt](../prompts/analysis-core-v1.md).

| Owner | Responsibilities |
| --- | --- |
| Diego Sanchez | Rendering/tokenization, synthetic traces, cache simulation, grouping, divergence, miss classification/evaluation, restructuring, cost projection, agreement, and `AnalysisResult` |
| Marc Bernardino | Ingestion/parsers, CPU replay harness, HTML reporting, GitHub Actions, release/packaging, and the GitHub Action integration |
| Shared | Contract approval, cross-review, weekly reflections, prompt evidence, course reports, and final demo |

The backlog labels Marc's original allocations as proposed. This document
records the current implementation boundary; a changed allocation should be
agreed and reflected here. Do not edit the other person's owned modules to
work around an interface mismatch: record a request under `docs/requests/`
with the needed change, rationale, and proposed interface.

## Handoffs

- **Contract 1:** Marc's ingestion emits `RequestRecord`s; Diego's analysis
  consumes them. [Format and acceptance](specs/contract-request-record.md).
- **Contract 2:** Marc's replay receives original/recommended requests and
  returns engine identity, ordered per-request measurements, and metric deltas.
  The `replay(..., trials=3)` boundary is CAC-11, signed off as Contract 2
  v0.1.0; real serving is CAC-31.
- **Contract 3:** Diego produces `AnalysisResult`; Marc's report renders it.
  [Output schema and acceptance](specs/contract-analysis-result.md).

Changing or freezing any contract requires **both Diego and Marc's sign-off**
in the matching contract doc. An agent can prepare code and act for its user;
it cannot record the other teammate's approval without that approval.

## Review and course evidence

Use one coherent ticket branch/PR, conventional commits with the CAC ID, and
the repository PR template. Report tests and coverage changes. The teammate
who did not author the PR approves; do not merge your own work. Keep required
CI and AI review visible. New project dependencies require approval.

Record actual session lessons under the relevant author in
[REFLECTION.md](REFLECTION.md), and version reused prompts in
[prompts/](../prompts/) with a reason in its changelog. Do not invent the other
author's experiences or mark ongoing weekly work finished for future cycles.
