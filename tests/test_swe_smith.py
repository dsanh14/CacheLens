import email.message
import io
import json
import urllib.error

import pytest
from conftest import TINY_TOKENIZER

from cachelens.analyze import AnalysisConfig, analyze
from cachelens.records import read_jsonl, write_jsonl
from scripts.swe_smith import convert, fetch


def text(t):
    return [{"type": "text", "text": t}]


# A hand-written trajectory in the dataset's shape (SWE-agent, "tool" split):
# a system prompt, the task, then assistant tool calls and tool observations.
MESSAGES = [
    {"role": "system", "content": "You are a helpful assistant.", "agent": "main",
     "message_type": "system_prompt"},
    {"role": "user", "content": text("Fix the bug in /testbed."), "agent": "main",
     "message_type": "observation"},
    {"role": "assistant", "content": "Let me look around.", "thought": "Let me look around.",
     "action": "ls /testbed", "agent": "main", "message_type": "action",
     "tool_calls": [{"index": 1, "id": "call_1", "type": "function",
                     "function": {"name": "bash", "arguments": '{"command": "ls /testbed"}'}}]},
    {"role": "tool", "content": text("OBSERVATION:\nsetup.py\nsrc"), "agent": "main",
     "message_type": "observation", "tool_call_ids": ["call_1"]},
    {"role": "assistant", "content": "Now edit the file.", "thought": "Now edit the file.",
     "action": "sed -i ...", "agent": "main", "message_type": "action",
     "tool_calls": [{"index": 1, "id": "call_2", "type": "function",
                     "function": {"name": "bash", "arguments": '{"command": "sed -i x"}'}}]},
    {"role": "tool", "content": text("OBSERVATION:\ndone"), "agent": "main",
     "message_type": "observation", "tool_call_ids": ["call_2"],
     "cache_control": {"type": "ephemeral"}},
    {"role": "assistant", "content": "Submitting.", "thought": "Submitting.", "action": "submit",
     "agent": "main", "message_type": "action", "tool_calls": []},
]  # fmt: skip
ROW = {
    "messages": json.dumps(MESSAGES),
    "instance_id": "owner__repo.abc123.bug",
    "resolved": True,
    "model": "claude-3-7-sonnet-20250219",
    "traj_id": "owner__repo.abc123.bug.xyz",
    "patch": "",
}


def test_one_record_per_model_call_with_the_history_before_it():
    records = convert.trajectory_to_records(ROW)
    assert len(records) == 3  # one per assistant turn
    assert [len(r.messages) for r in records] == [2, 4, 6]
    assert [m["role"] for m in records[0].messages] == ["system", "user"]
    assert records[1].messages[:2] == records[0].messages  # each call extends the last
    assert [r.response_text for r in records] == [
        "Let me look around.",
        "Now edit the file.",
        "Submitting.",
    ]


def test_messages_keep_model_input_and_drop_agent_bookkeeping():
    records = convert.trajectory_to_records(ROW)
    for message in records[-1].messages:
        assert not set(message) & {"agent", "message_type", "thought", "action", "cache_control"}
    assistant = records[-1].messages[2]
    assert assistant["content"] == "Let me look around."
    assert assistant["tool_calls"][0]["function"]["name"] == "bash"
    assert records[-1].messages[3]["tool_call_ids"] == ["call_1"]


def test_text_only_block_lists_are_flattened_like_vllm_does():
    records = convert.trajectory_to_records(ROW)
    assert records[0].messages[1]["content"] == "Fix the bug in /testbed."
    assert records[1].messages[3]["content"] == "OBSERVATION:\nsetup.py\nsrc"
    two = convert.flatten_content([*text("a"), *text("b")])
    assert two == "a\nb"
    image = [{"type": "image_url", "image_url": {"url": "x"}}]
    assert convert.flatten_content(image) == image  # non-text blocks are left alone


def test_record_fields():
    records = convert.trajectory_to_records(ROW)
    assert [r.request_id for r in records] == [f"{ROW['traj_id']}#{k:03d}" for k in range(3)]
    assert all(r.model == ROW["model"] and r.provider == "anthropic" for r in records)
    assert all(r.tools is None and r.timestamp is None and r.template_id is None for r in records)


@pytest.mark.parametrize(
    "model, provider",
    [
        ("claude-3-7-sonnet-20250219", "anthropic"),
        ("gpt-4o", "openai"),
        ("SWE-agent-LM-32B", "unknown"),
    ],
)
def test_provider_follows_the_model_name(model, provider):
    assert convert.provider_for(model) == provider


def test_converted_records_round_trip_through_contract_1(tmp_path):
    rows = tmp_path / "rows.jsonl"
    other = {**ROW, "traj_id": "owner__repo.abc123.bug.other"}
    rows.write_text(json.dumps(ROW) + "\n" + json.dumps(other) + "\n")
    out = tmp_path / "trace.jsonl"
    assert convert.convert(rows, out) == (2, 6)
    records = read_jsonl(out)  # validates every record and rejects duplicate ids
    assert len(records) == 6
    again = tmp_path / "again.jsonl"
    write_jsonl(records, again)
    assert read_jsonl(again) == records


def test_converted_trajectory_runs_through_analyze(renderer):
    records = convert.trajectory_to_records(ROW)
    result = analyze(records, AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=16), renderer)
    assert result.metadata.request_count == 3
    assert len(result.templates) == 1  # one agent prompt
    assert result.overall.cached_token_share > 0  # each call reuses the previous history


def test_choose_rows_is_seeded_sorted_and_unique():
    a = fetch.choose_rows(total=24100, n=100, seed=146)
    assert a == fetch.choose_rows(total=24100, n=100, seed=146)
    assert a != fetch.choose_rows(total=24100, n=100, seed=147)
    assert a == sorted(set(a)) and len(a) == 100 and a[0] >= 0 and a[-1] < 24100


def test_rows_url():
    url = fetch.rows_url(1234)
    assert url.startswith("https://datasets-server.huggingface.co/rows?")
    assert "dataset=SWE-bench%2FSWE-smith-trajectories" in url
    assert "split=tool" in url and "offset=1234" in url and "length=1" in url


def fake_api(rows, total=24100):
    """A stand-in for the rows API: offset -> row, plus num_rows_total."""

    def get(url):
        offset = int(url.split("offset=")[1].split("&")[0])
        return {"num_rows_total": total, "rows": [{"row_idx": offset, "row": rows.get(offset, ROW),
                                                    "truncated_cells": []}]}  # fmt: skip

    return get


def test_fetch_sample_writes_rows_and_checks_trajectory_ids(tmp_path):
    rows = {7: {**ROW, "traj_id": "t7"}, 9: {**ROW, "traj_id": "t9"}}
    sample = {"rows": [{"row_idx": 7, "traj_id": "t7"}, {"row_idx": 9, "traj_id": "t9"}]}
    out = tmp_path / "rows.jsonl"
    assert fetch.fetch_sample(sample, out, get=fake_api(rows), pause=0) == 2
    assert [json.loads(line)["traj_id"] for line in out.read_text().splitlines()] == ["t7", "t9"]


def test_fetch_sample_refuses_a_different_trajectory(tmp_path):
    rows = {7: {**ROW, "traj_id": "changed"}}
    sample = {"rows": [{"row_idx": 7, "traj_id": "t7"}]}
    with pytest.raises(ValueError, match="t7"):
        fetch.fetch_sample(sample, tmp_path / "rows.jsonl", get=fake_api(rows), pause=0)


def test_fetch_row_refuses_truncated_cells():
    def get(url):
        return {"rows": [{"row_idx": 0, "row": ROW, "truncated_cells": ["messages"]}]}

    with pytest.raises(ValueError, match="truncated"):
        fetch.fetch_row(0, get=get)


def test_resample_records_indices_and_ids(tmp_path):
    picked = fetch.choose_rows(total=50, n=3, seed=1)
    rows = {i: {**ROW, "traj_id": f"t{i}"} for i in picked}
    out = tmp_path / "rows.jsonl"
    sample = fetch.resample(3, seed=1, out=out, get=fake_api(rows, total=50), pause=0)
    assert [e["row_idx"] for e in sample["rows"]] == picked
    assert [e["traj_id"] for e in sample["rows"]] == [f"t{i}" for i in picked]
    assert [e["sha256"] for e in sample["rows"]] == [fetch.row_digest(rows[i]) for i in picked]
    assert sample["dataset"] == "SWE-bench/SWE-smith-trajectories" and sample["split"] == "tool"
    assert sample["license"] == "MIT" and sample["seed"] == 1
    assert len(out.read_text().splitlines()) == 3


def test_committed_sample_is_well_formed():
    sample = json.loads(fetch.SAMPLE_PATH.read_text())
    assert sample["license"] == "MIT" and sample["split"] == "tool"
    entries = sample["rows"]
    assert len(entries) == 100
    assert len({e["traj_id"] for e in entries}) == 100
    assert all(len(e["sha256"]) == 64 for e in entries)
    assert [e["row_idx"] for e in entries] == fetch.choose_rows(
        total=sample["num_rows_total"], n=100, seed=sample["seed"]
    )


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code, retry_after=None):
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError("https://x", code, "err", headers, None)


def scripted_opener(*outcomes):
    """Each call pops the next outcome: an exception to raise, or a dict to return."""
    queue = list(outcomes)

    def opener(url, timeout):
        outcome = queue.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(json.dumps(outcome).encode())

    return opener


def test_http_get_honors_retry_after_on_rate_limits():
    sleeps = []
    opener = scripted_opener(http_error(429, retry_after=7), {"ok": 1})
    assert fetch.http_get("https://x", opener=opener, sleep=sleeps.append) == {"ok": 1}
    assert sleeps == [7]


def test_http_get_backs_off_on_server_and_network_errors():
    sleeps = []
    opener = scripted_opener(http_error(503), urllib.error.URLError("down"), {"ok": 1})
    assert fetch.http_get("https://x", opener=opener, sleep=sleeps.append) == {"ok": 1}
    assert sleeps == [2, 4]


def test_http_get_fails_fast_on_client_errors_and_gives_up_eventually():
    sleeps = []
    with pytest.raises(urllib.error.HTTPError):
        fetch.http_get("https://x", opener=scripted_opener(http_error(404)), sleep=sleeps.append)
    assert sleeps == []
    with pytest.raises(urllib.error.HTTPError):
        fetch.http_get(
            "https://x",
            retries=3,
            opener=scripted_opener(*[http_error(429)] * 3),
            sleep=sleeps.append,
        )
    assert sleeps == [2, 4]


def test_convert_command_line(tmp_path, capsys):
    rows = tmp_path / "rows.jsonl"
    rows.write_text(json.dumps(ROW) + "\n\n")  # blank lines are skipped
    out = tmp_path / "out" / "trace.jsonl"
    convert.main([str(rows), str(out)])
    assert "wrote 3 requests from 1 trajectories" in capsys.readouterr().out
    assert len(read_jsonl(out)) == 3


class FailingRead(FakeResponse):
    def read(self, *args):
        raise TimeoutError("read timed out")


def test_http_get_retries_failures_while_reading_the_body():
    sleeps, calls = [], iter([FailingRead(b""), FakeResponse(b'{"ok": 1}')])

    def opener(url, timeout):
        return next(calls)

    assert fetch.http_get("https://x", opener=opener, sleep=sleeps.append) == {"ok": 1}
    assert sleeps == [2]


def test_a_failed_fetch_keeps_the_previous_download(tmp_path):
    out = tmp_path / "rows.jsonl"
    out.write_text("complete previous download\n")
    rows = {7: {**ROW, "traj_id": "t7"}, 9: {**ROW, "traj_id": "changed"}}
    sample = {"rows": [{"row_idx": 7, "traj_id": "t7"}, {"row_idx": 9, "traj_id": "t9"}]}
    with pytest.raises(ValueError):
        fetch.fetch_sample(sample, out, get=fake_api(rows), pause=0)
    assert out.read_text() == "complete previous download\n"
    assert list(tmp_path.iterdir()) == [out]  # no leftover temp file


def test_fetch_sample_refuses_changed_row_contents(tmp_path):
    original = {**ROW, "traj_id": "t7"}
    sample = {"rows": [{"row_idx": 7, "traj_id": "t7", "sha256": fetch.row_digest(original)}]}
    edited = {**original, "messages": json.dumps(MESSAGES[:3])}  # same id, different content
    with pytest.raises(ValueError, match="content"):
        fetch.fetch_sample(sample, tmp_path / "rows.jsonl", get=fake_api({7: edited}), pause=0)
    assert (
        fetch.fetch_sample(sample, tmp_path / "rows.jsonl", get=fake_api({7: original}), pause=0)
        == 1
    )


def test_row_digest_ignores_key_order_but_not_content():
    a = {"traj_id": "t", "messages": "[]"}
    assert fetch.row_digest(a) == fetch.row_digest({"messages": "[]", "traj_id": "t"})
    assert fetch.row_digest(a) != fetch.row_digest({**a, "messages": "[{}]"})
