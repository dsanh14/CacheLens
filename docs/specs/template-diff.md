# Optional Jinja template diff (CAC-28)

**Status:** implemented in `cachelens/template_diff.py`; CLI flags `--template` and
`--template-out` on `cachelens analyze`. Optional rung of MVP-2 (Recommend).
**Owner:** Diego (analysis core). **Contract impact:** none; `AnalysisResult` is unchanged.

## What it does

The restructurer plans moves on logged requests. When the user also has the Jinja
template that renders one of those messages, this maps each applied `move_*` step
onto that template and proposes a reordered **copy**: the template line that renders
the varying text (plus a heading line ending in `:` directly above it, as the
restructurer does) moves to the end of the template, after the static text. The
proposal is written to `--template-out`, never over `--template`, and only when at
least one step could be mapped. The unified diff is printed.

The heading moves only when the variable's line ends its paragraph (a blank line
or the end of the template follows). When more lines follow, the heading
introduces them too, so the step falls back and the plan stands.

Within the message this is the cache-friendlier order: everything before the moved
line stays byte-identical across requests. It differs from the plan's own move,
which puts the text at the start of the final user message, so the plan's simulated
`after` numbers are **not** a projection for the reordered template. No re-simulation
of the template is done in this rung, and the CLI prints a note saying so whenever
it writes a proposal.

## How the mapping is established

Order matters: the mapping is proven against the logged message first, and sentinel
values are used only afterwards, for the structural checks.

1. Parse the template with Jinja's parser. Only literal text and simple
   `{{ variable }}` nodes are supported. Comments are fine. Anything else (`{% for %}`,
   `{% if %}`, `{% set %}`, filters, attribute access, a variable used twice, two
   variables with no text between them, a tag spanning lines) is a fallback.
2. Match the literal text, in order, against the actual message content of every
   request in the template group. The first literal is anchored at the start and the
   last at the end; every other literal must occur **exactly once** after the previous
   one. The text between two literals is then provably one variable's value. Jinja
   drops one trailing newline unless `keep_trailing_newline` is set, so both settings
   are tried.
3. The text the plan found to vary (the group span, per template and model, as the
   restructurer finds it) must lie inside exactly one variable's value in every
   request. Two variables, or text in a literal, is a fallback.
4. Structural checks, in this order: the template rendered with the extracted values
   reproduces the logged message exactly; the proposal rendered with sentinel values
   and with the real values keeps the same multiset of non-blank lines. A proposal
   equal to the source (the line is already last) is a fallback.

## Acceptance

- Works on the fixture templates `tests/fixtures/templates/support.j2` (dynamic
  field) and `rag.j2` (retrieved block with its heading): the moved lines, the
  variable, the proposed text and the diff are asserted.
- Falls back to the plan, with the reason in `StepOutcome.reason`, for: a template
  that does not produce the message, varying text across two variables, an
  ambiguous literal, control blocks, filters and attribute access, a variable used
  twice, adjacent variables, a tag spanning lines, whitespace control that joins
  lines, an unapplied step, a line already at the end, and a heading that also
  introduces the lines after the variable.
- A `--template` that cannot be read as UTF-8 text is an option error raised before
  the tokenizer loads; nothing is written.
- The input template is never modified; `--template-out` must differ from
  `--template`, the trace, `--output`, `--plan` and the pricing table.
- Deterministic; no model calls; no network.

## Limits

- One template file per run, mapped to whichever message index the plan's steps name.
- Only the simple `{{ variable }}` subset. Loops and conditionals fall back.
- The checks are structural only. Behavioral equivalence comes only from the Verify
  agreement check (CAC-32), never from this diff.
