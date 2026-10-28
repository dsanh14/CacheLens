# CacheLens: context and requirements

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
acceptance, [the working spec](spec.md) for architecture, [roles](ROLES.md) for
ownership, and [reflections](REFLECTION.md) for course evidence.

This brief reflects checked-in requirements as of Oct 27, 2026; it does not
claim to reproduce the missing Oct 15 submission.
