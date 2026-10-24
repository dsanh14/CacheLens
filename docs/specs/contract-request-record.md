# Contract 1: `RequestRecord` (draft)

**Status:** strawman from `prompts/analysis-core-v1.md`, **awaiting Marc's review**. Marc's ingestion will produce these; until it lands, the analysis core reads Contract-1 JSONL directly (`cachelens/records.py`).

## JSONL format

One JSON object per line; blank lines are skipped.

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `request_id` | string | yes | Unique within the file. |
| `timestamp` | ISO 8601 string or null | no | Requests are processed in timestamp order when every record has one, otherwise in file order. |
| `provider` | string | yes | `openai`, `anthropic`, `vllm`, ... |
| `model` | string | yes | Part of the simulated cache key. |
| `messages` | list of `{role, content, ...}` | yes | Exactly as sent. |
| `tools` | list of objects or null | no | Raw JSON as sent. **Order and key order matter**; never sort or normalize. |
| `params` | object | no | Defaults to `{}`. |
| `response_text` | string or null | no | Baseline output, used by behavior agreement. |
| `reported_cached_tokens` | int or null | no | What the provider reported, if anything. |
| `template_id` | string or null | no | When null, the analysis infers a template group. |

Unknown fields are rejected, so a typo or a new field fails loudly instead of being ignored.

Values must have the types in the table; null is allowed for optional fields (a null `params` becomes `{}`). A wrong type, or a line that isn't a JSON object, is rejected, and `read_jsonl` names the file and line. An empty or unparseable `timestamp` is rejected too; use null when a request has no timestamp. A repeated `request_id` is rejected, naming both lines.
