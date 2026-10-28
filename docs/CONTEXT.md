# CacheLens: context and requirements

Based on Diego Sanchez and Marc Bernardino's supplied
[project proposal](sources/project-proposal.pdf) and
[technical spec](spec.md), imported Oct 27, 2026. The original PDFs are
preserved in `docs/sources/`; this brief summarizes their requirements.

CacheLens helps developers understand why LLM prompts lose reusable prefixes.
Dynamic values near the start, early retrieved content, reordered tool schemas,
and drifting templates can prevent an inference engine from reusing cached KV
state. The intended user has request logs and wants an explanation and an
actionable prompt-structure change, rather than another serving platform.

## Required behavior

- Read normalized JSONL requests without changing message, tool, or key order.
- Render with the serving model's tokenizer/chat template; simulate full-block
  prefix reuse and optional LRU eviction.
- Group related requests, locate divergence, and explain miss causes with
  evidence. Report cached-token share alongside hit rate: a tiny cached prefix
  can produce a high hit rate with little useful reuse.
- Recommend transformations as plans/diffs; never overwrite user templates.
- Eventually verify recommendations with optional CPU replay and behavior
  agreement. Structural preservation alone does not prove output equivalence.
- Label simulated, measured, and pricing-estimated numbers honestly. Make no
  model calls by default; keep unit tests offline and use no paid APIs or GPUs.

## Project and delivery

This is Diego Sanchez and Marc Bernardino's CS146S Autumn 2026 final project.
Observe/Diagnose on synthetic and real logs supports the Nov 5 alpha; the final
demo and report are due Dec 10. Recommend, optional Verify, HTML reporting, and
release work extend that baseline. See [the backlog](backlog.md) for ticket
acceptance, [the source spec](spec.md) for architecture, [roles](ROLES.md) for
ownership, and [reflections](REFLECTION.md) for course evidence.

The proposal's MVP rungs are Observe, Diagnose, Recommend, and Verify, followed
by PyPI/GitHub Action release. Supplied Jinja/prompt files should get a reviewable
template diff, with simulated before/after results. Stretch work includes hosted
API cache rules, OpenTelemetry ingestion, an LLM agreement judge, an interactive
dashboard, agent-driven source rewriting, and GPU validation. Those stretch
items do not change the default offline/no-source-rewriting MVP constraints.

## Original success targets

For the Dec 10 demo, use three workloads: a RAG chatbot, tool-calling agent,
and batch summarizer. Target a **25 percentage-point** cache-hit-rate improvement
on **2 of 3**, **20% lower TTFT**, **95% behavior agreement**, and **90%** of
injected misses classified correctly. Also report cached-token share and cost
estimates from published pricing. These are goals, not achieved measurements.
Adoption means GitHub stars, external PRs, and projects reporting savings.

## AI-assisted development plan

The proposal calls for human specifications and cross-review, agent-written
tests before implementation, golden simulator fixtures, per-PR coverage,
versioned prompts, report prototyping, and automated CI/releases. It originally
named CodeRabbit plus a repo-tuned Claude review; current repository policy
uses Greptile. The original remains archived; current conventions and approvals
come from CLAUDE.md, the roles doc, and the contract documents.
