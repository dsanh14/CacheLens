"""Synthetic request logs for a fake app, with ground-truth labels for injected faults.

Each template (a fake prompt with its own system message and tools) gets exactly
one fault type, and every request records what was injected and where:

- ``dynamic_field``: a timestamp, UUID, counter, or epoch near the top of the
  system prompt. Formats vary per template, so a classifier can't pass by
  matching a single regex.
- ``retrieval_placement``: retrieved documents placed before static instructions.
- ``schema_ordering``: tools serialized in shuffled order and/or with shuffled keys.
- ``template_variant``: two or three versions of the system prompt in rotation.
- ``clean``: none of these; only the final user turn varies.

All randomness flows from ``SynthConfig.seed``; nothing reads the wall clock.
"""

from __future__ import annotations

import json
import math
import random
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cachelens.records import RequestRecord, write_jsonl

FAULTS = ("clean", "dynamic_field", "retrieval_placement", "schema_ordering", "template_variant")
DYNAMIC_FORMATS = ("iso", "human", "uuid", "session", "epoch")

_WORDS = """
account address answer balance billing booking calendar cancel careful change check
clear confirm contact context correct customer data date default delivery detail direct
document draft email error estimate explain fact fee field file flight follow format
friendly helpful history hotel invoice issue item language limit list local message
method note number offer order outline payment person plan policy polite price priority
process product profile question quick record refund reply report request require
resource result return review rule schedule search secure service session ship short
shipment simple source status step summary support table task team ticket time tone
topic total track travel update user verify warranty window
""".split()  # noqa: SIM905
_NAMES = """
Atlas Beacon Cedar Delta Ember Fable Garnet Harbor Indigo Juniper Kestrel Lumen Meridian
Nimbus Onyx Pioneer Quill Ridge Summit Tidal Umber Vertex Willow Zephyr
""".split()  # noqa: SIM905
_DOMAINS = (
    "travel booking", "online retail", "billing support", "IT helpdesk", "insurance claims",
    "food delivery", "banking", "telecom support", "recruiting", "home repair",
)  # fmt: skip
_TOOL_NAMES = (
    "search_orders", "get_invoice", "refund_payment", "lookup_customer", "create_ticket",
    "check_status", "update_address", "list_flights", "book_hotel", "send_email",
)  # fmt: skip
_QUESTIONS = (
    "Where is my order", "Can I get a refund for", "Please update the address on",
    "What is the status of", "I need help with", "Why was I charged twice for",
)  # fmt: skip
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")  # fmt: skip
_START = datetime(2026, 10, 1, tzinfo=UTC)


@dataclass(frozen=True)
class SynthConfig:
    n_requests: int = 500
    n_templates: int = 10
    fault_mix: dict[str, float] = field(default_factory=lambda: dict.fromkeys(FAULTS, 1.0))
    # Inclusive bounds on each template's instruction body, in words. The one-line
    # sign-off ("Always sign off as <name>.") comes on top of it.
    instruction_words: tuple[int, int] = (150, 400)
    seed: int = 0
    include_template_id: bool = True
    model: str = "Qwen/Qwen2.5-0.5B-Instruct"

    def __post_init__(self) -> None:
        if self.n_requests < 0:
            raise ValueError(f"n_requests must be >= 0, got {self.n_requests}")
        if self.n_templates < 1:
            raise ValueError(f"n_templates must be >= 1, got {self.n_templates}")
        low, high = self.instruction_words
        if not 1 <= low <= high:
            raise ValueError(f"instruction_words must satisfy 1 <= min <= max, got {low}, {high}")
        _check_mix(self.fault_mix)


@dataclass(frozen=True)
class FaultLabel:
    request_id: str
    template_id: str  # ground truth, even when withheld from the record
    fault: str
    variant: int | None = None
    injected: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class SynthTrace:
    records: tuple[RequestRecord, ...]
    labels: tuple[FaultLabel, ...]


@dataclass
class _Template:
    template_id: str
    fault: str
    header: str
    instructions: list[str]  # one entry per variant (just one unless template_variant)
    tools: list[dict[str, Any]]
    dynamic_format: str
    documents: list[str]


def _check_mix(mix: dict[str, float]) -> None:
    """Fault weights must name known faults, be finite and >= 0, and not sum to 0."""
    for name, weight in mix.items():
        if name not in FAULTS:
            raise ValueError(f"fault_mix: unknown fault {name!r}; expected one of {FAULTS}")
        if not math.isfinite(weight) or weight < 0:
            raise ValueError(
                f"fault_mix: weight for {name!r} must be finite and >= 0, got {weight}"
            )
    if not sum(mix.values()) > 0:
        raise ValueError(f"fault_mix: weights must add up to more than 0, got {mix}")


def parse_mix(text: str) -> dict[str, float]:
    """Parse ``"clean=1,dynamic_field=3"`` into normalized weights."""
    weights = {}
    for part in text.split(","):
        name, _, value = part.partition("=")
        try:
            weights[name.strip()] = float(value)
        except ValueError:
            raise ValueError(
                f"fault_mix: weight for {name.strip()!r} isn't a number: {value!r}"
            ) from None
    _check_mix(weights)
    total = sum(weights.values())
    return {name: w / total for name, w in weights.items()}


def _allocate(mix: dict[str, float], n: int, rng: random.Random) -> list[str]:
    """Assign faults to ``n`` templates in proportion to ``mix`` (largest remainder)."""
    total = sum(mix.values())
    quotas = {f: n * w / total for f, w in mix.items() if w > 0}
    counts = {f: int(q) for f, q in quotas.items()}
    by_remainder = sorted(quotas, key=lambda f: quotas[f] - counts[f], reverse=True)
    for f in by_remainder[: n - sum(counts.values())]:
        counts[f] += 1
    faults = [f for f in quotas for _ in range(counts[f])]
    rng.shuffle(faults)
    return faults


def _sentence(rng: random.Random) -> str:
    words = rng.choices(_WORDS, k=rng.randint(8, 16))
    return " ".join(words).capitalize() + "."


def _paragraphs(rng: random.Random, n_words: int) -> list[str]:
    """Sentences totalling exactly ``n_words`` words; the last one is trimmed to fit."""
    sentences, count = [], 0
    while count < n_words:
        words = _sentence(rng).removesuffix(".").split()[: n_words - count]
        sentences.append(" ".join(words) + ".")
        count += len(words)
    return sentences


def _replacement(rng: random.Random, sentence: str) -> str:
    """A different sentence with the same word count, so variants keep their length."""
    n = len(sentence.split())
    while (new := " ".join(rng.choices(_WORDS, k=n)).capitalize() + ".") == sentence:
        pass
    return new


def _template_names(n: int, rng: random.Random) -> list[str]:
    """Distinct assistant names; past the base list, numbered repeats ("Atlas 2")."""
    if n <= len(_NAMES):
        return rng.sample(_NAMES, k=n)
    base = rng.sample(_NAMES, k=len(_NAMES))
    return [base[i % len(base)] + (f" {i // len(base) + 1}" if i >= len(base) else "")
            for i in range(n)]  # fmt: skip


def _tool(name: str, rng: random.Random) -> dict[str, Any]:
    params = rng.sample(["order_id", "customer_id", "email", "amount", "date", "reason"], k=2)
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": _sentence(rng),
            "parameters": {
                "type": "object",
                "properties": {
                    p: {"type": "string", "description": _sentence(rng)} for p in params
                },
                "required": params[:1],
            },
        },
    }


def _make_template(index: int, fault: str, name: str, config: SynthConfig, rng: random.Random):
    sentences = _paragraphs(rng, rng.randint(*config.instruction_words))
    instructions = [" ".join(sentences) + f"\nAlways sign off as {name}."]
    if fault == "template_variant":
        for _ in range(rng.choice([1, 2])):
            while True:  # every variant label must point at a different prompt
                variant = list(sentences)
                k = rng.randrange(max(1, len(sentences) // 2))
                variant[k] = _replacement(rng, sentences[k])
                prompt = " ".join(variant) + f"\nAlways sign off as {name}."
                if prompt not in instructions:
                    break
            instructions.append(prompt)
    documents = []
    if fault == "retrieval_placement":
        for d in range(30):
            body = " ".join(_sentence(rng) for _ in range(rng.randint(4, 9)))
            if rng.random() < 0.3:
                body += f" Updated {_START + timedelta(days=rng.randint(0, 300)):%Y-%m-%d}."
            documents.append(f"[Doc {d}] {body}")
    return _Template(
        template_id=f"tmpl-{index:02d}",
        fault=fault,
        header=f"You are {name}, an assistant for {rng.choice(_DOMAINS)}.",
        instructions=instructions,
        tools=[_tool(n, rng) for n in rng.sample(_TOOL_NAMES, k=rng.randint(2, 4))],
        dynamic_format=rng.choice(DYNAMIC_FORMATS),
        documents=documents,
    )


def _dynamic_line(fmt: str, ts: datetime, rng: random.Random) -> str:
    if fmt == "iso":
        return f"Current time: {ts.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    if fmt == "human":
        weekday, month = _WEEKDAYS[ts.weekday()], _MONTHS[ts.month - 1]
        return f"Today is {weekday}, {month} {ts.day}, {ts.year} {ts:%H:%M:%S}"
    if fmt == "uuid":
        return f"Request ID: {uuid.UUID(int=rng.getrandbits(128))}"
    if fmt == "session":
        return f"Session #{rng.randint(10000, 99999)}"
    return f"ts={int(ts.timestamp())}"


def _shuffle_keys(obj: Any, rng: random.Random) -> Any:
    if isinstance(obj, dict):
        items = list(obj.items())
        rng.shuffle(items)
        return {k: _shuffle_keys(v, rng) for k, v in items}
    if isinstance(obj, list):
        return [_shuffle_keys(v, rng) for v in obj]
    return obj


def _request(i: int, t: _Template, ts: datetime, rng: random.Random, config: SynthConfig):
    request_id = f"req-{i:06d}"
    tools = t.tools
    variant = None
    injected: list[dict[str, Any]] = []
    instructions = t.instructions[0]
    system = f"{t.header}\n\n{instructions}"
    if t.fault == "dynamic_field":
        line = _dynamic_line(t.dynamic_format, ts, rng)
        start = len(t.header) + 1
        system = f"{t.header}\n{line}\n\n{instructions}"
        injected.append({"message_index": 0, "char_start": start, "char_end": start + len(line),
                         "kind": t.dynamic_format})  # fmt: skip
    elif t.fault == "retrieval_placement":
        docs = "\n\n".join(rng.sample(t.documents, k=rng.choice([2, 3])))
        prefix = f"{t.header}\n\nRelevant documents:\n"
        system = f"{prefix}{docs}\n\n{instructions}"
        injected.append({"message_index": 0, "char_start": len(prefix),
                         "char_end": len(prefix) + len(docs), "kind": "documents"})  # fmt: skip
    elif t.fault == "schema_ordering":
        mode = rng.choice(["order", "keys", "both"])
        tools = list(tools)
        if mode in ("order", "both"):
            rng.shuffle(tools)
        if mode in ("keys", "both"):
            tools = _shuffle_keys(tools, rng)
        injected.append({"kind": mode, "tool_order": [x["function"]["name"] for x in tools]})
    elif t.fault == "template_variant":
        variant = rng.randrange(len(t.instructions))
        system = f"{t.header}\n\n{t.instructions[variant]}"
    question = f"{rng.choice(_QUESTIONS)} order {rng.randint(100000, 999999)}?"
    record = RequestRecord(
        request_id=request_id,
        timestamp=ts,
        provider="vllm",
        model=config.model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": question}],
        tools=tools,
        params={"temperature": 0},
        template_id=t.template_id if config.include_template_id else None,
    )
    return record, FaultLabel(request_id, t.template_id, t.fault, variant, injected)


def generate(config: SynthConfig) -> SynthTrace:
    rng = random.Random(config.seed)
    faults = _allocate(config.fault_mix, config.n_templates, rng)
    names = _template_names(config.n_templates, rng)
    templates = [_make_template(i, f, names[i], config, rng) for i, f in enumerate(faults)]
    records, labels = [], []
    ts = _START
    for i in range(config.n_requests):
        ts += timedelta(seconds=rng.randint(1, 30))
        template = templates[i] if i < len(templates) else rng.choice(templates)
        record, label = _request(i, template, ts, rng, config)
        records.append(record)
        labels.append(label)
    return SynthTrace(tuple(records), tuple(labels))


def labels_path_for(path: Path) -> Path:
    return path.with_name(path.name.removesuffix(".jsonl") + ".labels.jsonl")


def write_trace(trace: SynthTrace, path: str | Path) -> Path:
    """Write records as Contract-1 JSONL plus a ``.labels.jsonl`` sidecar; return its path."""
    path = Path(path)
    write_jsonl(trace.records, path)
    labels_path = labels_path_for(path)
    with labels_path.open("w", encoding="utf-8") as fh:
        for label in trace.labels:
            fh.write(json.dumps(asdict(label)) + "\n")
    return labels_path


def read_labels(path: str | Path) -> list[FaultLabel]:
    with Path(path).open(encoding="utf-8") as fh:
        return [FaultLabel(**json.loads(line)) for line in fh if line.strip()]
