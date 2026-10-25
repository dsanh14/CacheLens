# Miss classification

**Status:** approved by Diego, 2026-10-24. Code: `cachelens/classify.py`; tests: `tests/test_classify.py`.

## Decision: what counts as a miss

A request is a miss when

    cached_tokens < reusable_prefix_tokens

where `reusable_prefix_tokens` is the number of full-block tokens before the request's final message (`AnalyzedRequest.is_miss`). The final message is the expected per-request tail, so caching less than everything before it means some reusable prefix was lost. `tokens_lost` is the difference.

## Decision: rule priorities

Rules run in this order; the first that fires wins and records its evidence (the rule, the spans, and the facts behind it):

1. `schema_ordering`
2. `dynamic_field`
3. `retrieval_placement`
4. `template_variant`
5. `cold_start`
6. `below_block`
7. `evicted`
8. `unknown`

The tests in `tests/test_classify.py` are the source of truth for how conflicts resolve:

- **Content rules key on where the divergence lands.** Rules 1–4 look at the point where the prompt diverged from its closest earlier request in the same template. For example, if a timestamp in the system prompt diverges before a shuffled tool list does, the cause is `dynamic_field`, not `schema_ordering` (`test_schema_ordering_needs_divergence_in_tools`).
- **A volatile pattern beats `template_variant`.** Two timestamps that alternate also look like two variants; `dynamic_field` wins (`test_volatile_pattern_beats_template_variant`).
- **A long span with few repeated values is `template_variant`, not `retrieval_placement`.** Retrieval needs many distinct values (`test_large_span_with_few_repeated_values_is_variant_not_retrieval`).
- **Dates inside retrieved documents don't make the span dynamic.** A long, many-valued span stays `retrieval_placement` (`test_dates_inside_retrieved_docs_do_not_make_it_dynamic`).

Thresholds (`SHORT_SPAN_CHARS`, `MAX_VARIANTS`, ...) are fixed design constants in `classify.py`, chosen before evaluation and not tuned on evaluation seeds.
