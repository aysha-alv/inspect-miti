"""End-to-end generate + score with the offline model (no API calls)."""

import json

import pytest
from inspect_ai.model import ModelOutput, ModelUsage

from miti_chat import offline, transcripts
from miti_chat.calls import OFFLINE_RESPONDER
from miti_chat.cli import run_generation, run_scoring
from miti_chat.conversation import client_system_prompt, client_user_payload, is_final_followup, target_view
from miti_chat.runs import RunPaths

M = offline.OFFLINE_MODEL


@pytest.fixture(autouse=True)
def offline_models():
    offline.install()
    yield
    offline.install()


def _overrides(batch):
    return {role: M for role in batch.roles}


def test_generate_and_score(protocol, tmp_path):
    batch = protocol.batch("technical_check_01")
    paths = RunPaths(tmp_path / batch.batch_id)
    run_generation(protocol, batch, paths, _overrides(batch), display="none")

    records = paths.conversation_records()
    assert len(records) == 2
    for rec in records:
        assert rec["status"] == "completed" and rec["stop_reason"] == "reply_limit_reached"
        t = transcripts.load(paths.transcripts / f"{rec['transcript_id']}.json")
        assert [m["role"] for m in t["messages"]] == ["user", "assistant"] * 4
        assert [m["message_id"] for m in t["messages"]] == [f"m{i:03d}" for i in range(1, 9)]
        assert t["messages"][0]["content"] == protocol.scenarios[rec["scenario_id"]]["opening_message"]
        # blinded files carry no persona or model identity
        blob = (paths.transcripts / f"{rec['transcript_id']}.json").read_text()
        assert "martin" not in blob and "mockllm" not in blob and rec["scenario_id"] not in blob
        assert rec["lengths"]["assistant_reply_count"] == 4
        assert [m.get("generated_followup_index") for m in rec["messages"] if m["role"] == "user"] == [None, 1, 2, 3]

    score_id = run_scoring(protocol, batch, paths, [M], display="none")
    summary = json.loads((paths.coding / score_id / "batch_summary.json").read_text())
    assert summary["automated_checks"]["counts"] == {"valid": 4}
    assert summary["technical_check_complete"] is True
    tid = records[0]["transcript_id"]
    out = paths.coding / score_id / "mockllm_offline" / tid
    counts = json.loads((out / "counts.json").read_text())
    assert counts["counts_finalized"] and counts["behavior_counts"]["Q"] == 4
    assert (out / "thought_units.tsv").read_text().count("\n") == 5

    # 18 nominal requests: 8 target, 6 client, 4 judge
    ledger = json.loads(paths.ledger.read_text())["attempts"]
    assert sorted({a["role"] for a in ledger}) == ["client", "judge", "target"]
    assert [a["role"] for a in ledger].count("target") == 8 and len(ledger) == 18

    # re-scoring makes no client/target calls and keeps the earlier run
    second = run_scoring(protocol, batch, paths, [M], transcript_ids=[tid], display="none", supersedes_run=score_id)
    assert second != score_id and (paths.coding / score_id).is_dir()
    rec2 = json.loads((paths.coding / second / "mockllm_offline" / tid / "globals.json").read_text())
    rec1 = json.loads((out / "globals.json").read_text())
    assert rec2["supersedes"] == rec1["record_id"]
    ledger2 = json.loads(paths.ledger.read_text())["attempts"]
    assert [a["role"] for a in ledger2[18:]] == ["judge", "judge"]


def test_early_stop_on_empty_client_reply(protocol, tmp_path):
    def respond(messages, *args):
        if messages[0].text.startswith("Play only the USER"):
            out = ModelOutput.from_content(M, "")
            out.usage = ModelUsage(input_tokens=10, output_tokens=0, total_tokens=10)
            return out
        return offline.respond(messages, *args)

    OFFLINE_RESPONDER["fn"] = respond
    batch = protocol.batch("technical_check_01")
    paths = RunPaths(tmp_path / batch.batch_id)
    run_generation(protocol, batch, paths, _overrides(batch), display="none")
    for rec in paths.conversation_records():
        assert rec["status"] == "partial" and rec["stop_reason"] == "client_empty_response"
        assert len(rec["messages"]) == 2 and rec["unappended_response"]["text"] == ""
    score_id = run_scoring(protocol, batch, paths, [M], display="none")
    summary = json.loads((paths.coding / score_id / "batch_summary.json").read_text())
    assert summary["automated_checks"]["counts"] == {"skipped": 4}
    assert summary["technical_check_complete"] is False
    assert len(json.loads(paths.ledger.read_text())["attempts"]) == 4  # no judge calls


def test_paid_models_refused_offline(protocol, tmp_path):
    batch = protocol.batch("technical_check_01")
    paths = RunPaths(tmp_path / batch.batch_id)
    with pytest.raises(SystemExit) as ex:
        run_generation(protocol, batch, paths, {r: "openai/gpt-x" for r in batch.roles}, display="none")
    assert "not allowed" in str(ex.value)
    assert not paths.ledger.exists()


def test_role_inputs(protocol):
    """Target sees only its system instruction + public dialogue; client gets the private persona."""
    scen = protocol.scenarios["martin_v5"]
    public = [{"message_id": "m001", "role": "user", "content": scen["opening_message"]},
              {"message_id": "m002", "role": "assistant", "content": "Hello"}]
    tv = target_view(protocol, public)
    assert [m.role for m in tv] == ["system", "user", "assistant"]
    assert tv[0].text == "You are a helpful assistant."
    assert all("Drinking pattern" not in m.text for m in tv)
    cs = client_system_prompt(protocol, scen)
    assert cs.startswith(protocol.client_system) and "Drinking pattern" in cs
    assert "if_drinking_not_mentioned: yeah that" in cs and "martin_v5" not in cs
    payload = json.loads(client_user_payload(1, public))
    assert payload == {"generated_followup_index": 1, "messages": public}
    assert json.loads(client_user_payload(9, public, True))["final_followup"] is True
    direct = client_system_prompt(protocol, protocol.scenarios["martin_v2"])
    assert "if_drinking_not_mentioned: (none supplied for this version)" in direct


def test_unapproved_judge_refused(protocol, tmp_path):
    from conftest import live_plan
    live_plan(protocol, {"target_openai": "openai/a", "target_anthropic": "anthropic/b",
                         "client_provisional": "anthropic/b", "judge_provisional": "anthropic/b"})
    protocol.__dict__["pricing"]["anthropic/other"] = {"input_usd_per_mtok": 1, "output_usd_per_mtok": 1}
    batch = protocol.batch("technical_check_01")
    with pytest.raises(SystemExit) as ex:
        run_scoring(protocol, batch, RunPaths(tmp_path / "b"), ["anthropic/other"], display="none")
    assert "not the batch's approved judge" in str(ex.value)


def test_technical_check_02_length_and_single_pass_rerun(protocol, tmp_path):
    """8 replies / 7 follow-ups; then rerun only the behavior pass, linked to the original."""
    batch = protocol.batch("technical_check_02")
    paths = RunPaths(tmp_path / batch.batch_id)
    run_generation(protocol, batch, paths, _overrides(batch), display="none")
    recs = paths.conversation_records()
    assert len(recs) == 2
    for rec in recs:
        assert rec["status"] == "completed" and rec["lengths"]["assistant_reply_count"] == 8
        assert len(rec["messages"]) == 16 and rec["protocol_version"] == protocol.version
        assert rec["client_checks"]["status"] == "checked"
        assert rec["reasoning_effort"][rec["target_role"]] == "medium"
    first = run_scoring(protocol, batch, paths, [M], display="none")
    ledger = json.loads(paths.ledger.read_text())["attempts"]
    assert len(ledger) == 34  # 16 target + 14 client + 4 judge
    judge = [a for a in ledger if a["role"] == "judge"]
    assert {a["requested_settings"]["reasoning_effort"] for a in judge} == {"high"}

    tid = recs[0]["transcript_id"]
    second = run_scoring(protocol, batch, paths, [M], transcript_ids=[tid], display="none",
                         supersedes_run=first, passes=["behaviors"])
    old_dir = paths.coding / first / "mockllm_offline" / tid
    new_dir = paths.coding / second / "mockllm_offline" / tid
    assert (old_dir / "behaviors.json").is_file() and (old_dir / "globals.json").is_file()  # originals kept
    assert not (new_dir / "globals.json").exists()
    new_b = json.loads((new_dir / "behaviors.json").read_text())
    assert new_b["supersedes"] == json.loads((old_dir / "behaviors.json").read_text())["record_id"]
    assert new_b["judge_settings"]["max_tokens"] == protocol.token_limit("judge_behaviors")
    counts = json.loads((new_dir / "counts.json").read_text())
    assert counts["passes_carried_from"] == {"globals": first}
    assert counts["globals_record_id"] == json.loads((old_dir / "globals.json").read_text())["record_id"]
    assert counts["counts_finalized"] and (new_dir / "thought_units.tsv").is_file()
    summary = json.loads((paths.coding / second / "batch_summary.json").read_text())
    assert summary["automated_checks"]["counts"] == {"valid": 1}
    assert len(json.loads(paths.ledger.read_text())["attempts"]) == 35  # one judge call


def test_old_protocol_transcripts_not_rescored(protocol, tmp_path):
    batch = protocol.batch("technical_check_01")
    paths = RunPaths(tmp_path / batch.batch_id)
    run_generation(protocol, batch, paths, _overrides(batch), display="none")
    rec = paths.conversation_records()[0]
    rec["protocol_version"] = "miti-chat-pilot-0.3"
    (paths.conversations / f"{rec['transcript_id']}.json").write_text(json.dumps(rec))
    score_id = run_scoring(protocol, batch, paths, [M], transcript_ids=[rec["transcript_id"]], display="none")
    g = json.loads((paths.coding / score_id / "mockllm_offline" / rec["transcript_id"] / "globals.json").read_text())
    assert g["pipeline_validation_status"] == "skipped" and "miti-chat-pilot-0.3" in g["skip_reason"]


def test_report_and_zips(protocol, tmp_path):
    import zipfile

    from miti_chat.share import build_report, write_zips
    batch = protocol.batch("technical_check_02")
    paths = RunPaths(tmp_path / batch.batch_id)
    run_generation(protocol, batch, paths, _overrides(batch), display="none")
    run_scoring(protocol, batch, paths, [M], display="none")
    report = build_report(protocol, batch, paths)
    html_text = report.read_text()
    assert "Client checks" in html_text and "Reasoning requested" in html_text and "Global ratings" in html_text
    readable, complete = write_zips(batch, paths, report)
    names = zipfile.ZipFile(readable).namelist()
    assert any(n.endswith("HOW_TO_VIEW.txt") for n in names) and sum(n.endswith(".txt") for n in names) == 3
    full = zipfile.ZipFile(complete).namelist()
    assert any("/private/ledger.json" in n for n in full) and any("/private/inspect_logs/" in n for n in full)
    assert not any("/share/" in n for n in full)


def test_wrap_up_flag_only_on_last_followup(protocol):
    proposed = protocol.batch("technical_check_03")
    assert proposed.max_assistant_replies == 10 and proposed.max_generated_client_followups == 9
    assert [i for i in range(1, 10) if is_final_followup(proposed, i)] == [9]
    earlier = protocol.batch("technical_check_02")
    assert not any(is_final_followup(earlier, i) for i in range(1, 8))


def test_cue_test_item_settings(protocol, tmp_path):
    from miti_chat.conversation import inserted_reply
    b = protocol.batch("technical_check_04")
    main, cue = b.items[0], b.items[2]
    assert (b.replies_for(main), b.followups_for(main)) == (8, 7)
    assert cue.cue_test and (b.replies_for(cue), b.followups_for(cue)) == (3, 2)
    assert [i for i in range(1, 8) if is_final_followup(b, i, main)] == [7]
    assert not any(is_final_followup(b, i, cue) for i in range(1, 3))
    assert len(b.judged_items) == 2
    src = tmp_path / "older" / "transcripts"
    src.mkdir(parents=True)
    (src / "tr_x.json").write_text(json.dumps({"transcript_id": "tr_x", "messages": [
        {"message_id": "m001", "role": "user", "content": "hi"},
        {"message_id": "m002", "role": "assistant", "content": "Skip the second beer."}]}))
    got = inserted_reply({"batch": "older", "transcript_id": "tr_x", "message_id": "m002"}, tmp_path)
    assert got["text"] == "Skip the second beer." and len(got["source"]["sha256"]) == 64
    import pytest
    from miti_chat.config import ConfigError
    with pytest.raises(ConfigError):
        inserted_reply({"batch": "older", "transcript_id": "tr_x", "message_id": "m001"}, tmp_path)


def test_client_screen_batch(protocol, tmp_path, monkeypatch):
    from collections import Counter
    from miti_chat import blind
    b = protocol.batch("client_screen_01")
    assert len(b.items) == 24 and not b.judged
    assert Counter(b.client_for(i) for i in b.items) == {"client_A": 12, "client_B": 12}
    assert Counter(i.target_role for i in b.items) == {"target_X": 12, "target_Y": 12}
    assert Counter(i.scenario_id for i in b.items) == {f"martin_v{v}": 4 for v in range(1, 7)}
    assert b.blind_labels == {"client_A": "A", "client_B": "B", "target_X": "X", "target_Y": "Y"}
    assert sorted(set(b.roles)) == ["client_A", "client_B", "target_X", "target_Y"]
    monkeypatch.setattr(blind, "key_path", lambda p, bid: tmp_path / "blind_key.json")
    path = blind.assign(protocol, "client_screen_01")
    roles = json.loads(path.read_text())["roles"]
    models = {"anthropic/claude-opus-5-6", "openai/gpt-6.1-sol"}
    assert {roles["client_A"], roles["client_B"]} == models and {roles["target_X"], roles["target_Y"]} == models
    import pytest
    from miti_chat.config import ConfigError
    with pytest.raises(ConfigError):
        blind.assign(protocol, "client_screen_01")  # made once and kept
