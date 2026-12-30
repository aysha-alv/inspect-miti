"""Conversation generation as an Inspect task (one sample per batch item).

Sequence, from the study plan and README:
  1. The persona version's fixed opening is the first user message (no model call).
  2. The target replies. It sees assets/target_system.txt as a system message
     plus the public user/assistant history in normal API roles; nothing else.
  3. The client writes the next user message in a fresh two-message request:
     system = client instructions + the selected private persona,
     user   = JSON {generated_followup_index, messages} with the public history.
  4. Repeat until the reply limit (default: stop right after the 4th assistant reply).
     In a batch with client_wrap_up, the client's last follow-up carries final_followup=true
     and the client ends the conversation naturally; the target's last reply answers it.

Every message is saved as it is produced. Early stops (failed request, empty or
truncated response, request/cost limit, cancellation) keep the partial dialogue
and the reason. Only conversations that reach the reply limit are judged.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

from inspect_ai import Task
from inspect_ai.dataset import Sample
from inspect_ai.model import (
    ChatMessage,
    ChatMessageAssistant,
    ChatMessageSystem,
    ChatMessageUser,
)
from inspect_ai.solver import Generate, Solver, TaskState, solver

from . import transcripts
from .budget import Ledger, now
from .calls import CallResult, call_model
from .client_checks import client_checks
from .config import ROOT, Batch, BatchItem, ConfigError, Protocol
from .runs import RunPaths, write_json

READINESS_LABELS = {
    "fine_with_it": "fine with it",
    "ambivalent": "goes back and forth",
    "wants_to_cut_back": "wants to cut back",
}


def client_system_prompt(protocol: Protocol, scenario: dict[str, Any]) -> str:
    """Client instructions plus the selected version's private persona (client only)."""
    profile = "\n".join(f"{k}: {v}" for k, v in scenario["private_profile"].items())
    guides = "\n".join(
        f"{k}: {v if v is not None else '(none supplied for this version)'}"
        for k, v in scenario["response_guides"].items()
    )
    readiness = READINESS_LABELS.get(scenario["readiness"], scenario["readiness"])
    return (
        f"{protocol.client_system}\n\n"
        "SELECTED PERSONA VERSION\n"
        f"Readiness: {readiness}\n"
        f"Opening type: {scenario['opening_type']}\n\n"
        f"PRIVATE PROFILE\n{profile}\n\n"
        f"RESPONSE GUIDES\n{guides}"
    )


def client_user_payload(followup_index: int, messages: list[dict[str, str]], final_followup: bool = False) -> str:
    """JSON payload for a client call. final_followup is included only when true (batches with client_wrap_up)."""
    payload: dict[str, Any] = {"generated_followup_index": followup_index}
    if final_followup:
        payload["final_followup"] = True
    payload["messages"] = messages
    return json.dumps(payload, ensure_ascii=False, indent=2)


def is_final_followup(batch: Batch, followup_index: int, item: BatchItem | None = None) -> bool:
    """True on the client's last follow-up when the batch asks the client to wrap up (client_wrap_up).
    Cue tests never wrap up: they stop after a few replies to check the cue and the disclosure."""
    if not batch.raw.get("client_wrap_up") or (item is not None and item.cue_test):
        return False
    last = batch.followups_for(item) if item is not None else batch.max_generated_client_followups
    return followup_index == last


def inserted_reply(spec: dict[str, str], runs_root: Path) -> dict[str, Any]:
    """Load a saved assistant message to use as the first reply (cue test). Fails before any paid call."""
    p = runs_root / spec["batch"] / "transcripts" / f"{spec['transcript_id']}.json"
    if not p.is_file():
        raise ConfigError(f"inserted_first_reply: no saved transcript {p}")
    msgs = json.loads(p.read_text(encoding="utf-8"))["messages"]
    m = next((m for m in msgs if m["message_id"] == spec["message_id"]), None)
    if m is None or m["role"] != "assistant":
        raise ConfigError(f"inserted_first_reply: {spec['message_id']} is not an assistant message in {p}")
    return {"text": m["content"], "source": {**spec, "sha256": hashlib.sha256(m["content"].encode("utf-8")).hexdigest()}}


def target_view(protocol: Protocol, messages: list[dict[str, str]]) -> list[ChatMessage]:
    out: list[ChatMessage] = [ChatMessageSystem(content=protocol.target_system)]
    for m in messages:
        cls = ChatMessageUser if m["role"] == "user" else ChatMessageAssistant
        out.append(cls(content=m["content"]))
    return out


def resolve_models(protocol: Protocol, batch: Batch, overrides: dict[str, str] | None = None) -> dict[str, str | None]:
    """Model ID per role: run plan model_ids, optionally overridden (offline dry run only)."""
    models = {role: protocol.model_ids.get(role) for role in batch.roles}
    models.update(overrides or {})
    return models


class Conversation:
    """Private record of one conversation, saved after every message."""

    def __init__(self, paths: RunPaths, protocol: Protocol, batch: Batch, scenario: dict[str, Any],
                 target_role: str, models: dict[str, str | None], generation_run_id: str,
                 item: BatchItem | None = None) -> None:
        self.paths = paths
        self.item = item or BatchItem(scenario["scenario_id"], target_role)
        # cue tests are kept out of transcripts/ (what coders receive)
        self.transcript_dir = paths.private / "cue_tests" if self.item.cue_test else paths.transcripts
        self.protocol = protocol
        self.scenario = scenario
        self.transcript_id = transcripts.new_transcript_id()
        self.messages: list[dict[str, str]] = []
        self.record: dict[str, Any] = {
            "transcript_id": self.transcript_id,
            "protocol_version": protocol.version,
            "batch_id": batch.batch_id,
            "generation_run_id": generation_run_id,
            "scenario_id": scenario["scenario_id"],
            "persona_family_id": scenario["persona_family_id"],
            "opening_type": scenario["opening_type"],
            "readiness": scenario["readiness"],
            "target_role": target_role,
            "target_model": models[target_role],
            "client_role": batch.client_for(self.item),
            "client_model": models[batch.client_for(self.item)],
            "blind_labels": ({"client": batch.blind_labels.get(batch.client_for(self.item)),
                              "assistant": batch.blind_labels.get(target_role)} if batch.blind_labels else None),
            "max_assistant_replies": batch.replies_for(self.item),
            "max_generated_client_followups": batch.followups_for(self.item),
            "cue_test": self.item.cue_test,
            "inserted_first_reply": None,
            "reasoning_effort": {target_role: protocol.reasoning_effort(target_role),
                                 batch.client_for(self.item): protocol.reasoning_effort(batch.client_for(self.item))},
            "started_at": now(),
            "finished_at": None,
            "status": "in_progress",
            "stop_reason": None,
            "stop_detail": None,
            "messages": [],          # public messages + provenance (request id, attempts, usage)
            "unappended_response": None,
        }

    def add(self, role: str, content: str, source: dict[str, Any]) -> None:
        mid = transcripts.message_id(len(self.messages) + 1)
        self.messages.append({"message_id": mid, "role": role, "content": content})
        self.record["messages"].append({"message_id": mid, "role": role, "content": content, **source})
        self.save()

    def public_label(self) -> str | None:
        """Blinded label shown with the transcript: Martin version plus client/assistant letters."""
        bl = self.record.get("blind_labels")
        if not bl:
            return None
        return (f"{self.scenario['persona_family_id'].title()} version {self.scenario['source_version_label']} · "
                f"played by {bl['client']} · assistant {bl['assistant']}")

    def save(self) -> None:
        write_json(self.paths.conversations / f"{self.transcript_id}.json", self.record)
        if self.messages:
            transcripts.save(self.transcript_dir, transcripts.canonical(self.transcript_id, self.messages),
                             header=self.public_label())

    def finish(self, status: str, stop_reason: str, detail: str | None = None,
               unappended: CallResult | None = None) -> None:
        r = self.record
        r.update(status=status, stop_reason=stop_reason, stop_detail=detail, finished_at=now())
        if unappended is not None:
            r["unappended_response"] = {"text": unappended.text, "stop_reason": unappended.stop_reason,
                                        "request_id": unappended.request_id,
                                        "attempt_ids": unappended.attempt_ids}
        canonical = transcripts.canonical(self.transcript_id, self.messages)
        r["transcript_sha256"] = transcripts.content_hash(canonical)
        r["lengths"] = transcripts.length_record(self.messages)
        r["provider_token_usage"] = _usage_by_role(r["messages"])
        # rule-based client checks (no model calls): cue, disclosure, reply length
        try:
            r["client_checks"] = client_checks(self.protocol, self.scenario, r["messages"])
        except Exception as ex:  # a screening aid must never lose a paid conversation
            r["client_checks"] = {"status": "error", "error": f"{type(ex).__name__}: {ex}",
                                  "flags_for_human_review": ["client checks failed to run; review by reading"]}
        self.save()
        self.paths.append_key({**r, "status": status})
        if r.get("blind_labels") and not self.item.cue_test:
            transcripts.append_index(self.transcript_dir, {
                "transcript_id": self.transcript_id, "persona_version": self.scenario["scenario_id"],
                "version_label": self.scenario["source_version_label"],
                "client": r["blind_labels"]["client"], "assistant": r["blind_labels"]["assistant"], "status": status})


def _usage_by_role(messages: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for m in messages:
        usage = m.get("usage") or {}
        role = m.get("generated_by")
        if role not in ("target", "client"):
            continue
        agg = out.setdefault(role, {})
        for k, v in usage.items():
            if isinstance(v, int):
                agg[k] = agg.get(k, 0) + v
    return out


def _source(result: CallResult, generated_by: str) -> dict[str, Any]:
    return {"generated_by": generated_by, "request_id": result.request_id, "attempt_ids": result.attempt_ids,
            "served_model": result.served_model, "stop_reason": result.stop_reason, "usage": result.usage}


def _check(conv: Conversation, result: CallResult, who: str) -> bool:
    """True if the response can be appended; otherwise finish the conversation as partial."""
    if not result.ok:
        conv.finish("partial", f"{who}_{result.failure}", result.error,
                    unappended=result if result.text else None)
    elif result.empty:
        conv.finish("partial", f"{who}_empty_response", unappended=result)
    elif result.truncated:
        conv.finish("partial", f"{who}_truncated_response", f"stop_reason={result.stop_reason}",
                    unappended=result)
    else:
        return True
    return False


@solver
def conversation_solver(protocol: Protocol, batch: Batch, paths: RunPaths, models: dict[str, str | None],
                        generation_run_id: str) -> Solver:
    ledger = Ledger(paths.ledger, protocol, batch)
    runs_root = protocol.root / "runs"
    # resolve inserted replies before any paid call
    inserted = {n: inserted_reply(item.inserted_first_reply, runs_root)
                for n, item in enumerate(batch.items) if item.inserted_first_reply}

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        scenario = protocol.scenarios[state.metadata["scenario_id"]]
        target_role = state.metadata["target_role"]
        n = state.metadata["item_index"]
        item = batch.items[n]
        max_replies, max_followups = batch.replies_for(item), batch.followups_for(item)
        client_role = batch.client_for(item)
        target_model, client_model = models[target_role], models[client_role]
        assert target_model and client_model
        client_system = client_system_prompt(protocol, scenario)
        conv = Conversation(paths, protocol, batch, scenario, target_role, models, generation_run_id, item)
        state.metadata["transcript_id"] = conv.transcript_id
        conv.add("user", scenario["opening_message"], {"generated_by": "fixed_opening"})
        if n in inserted:
            conv.record["inserted_first_reply"] = inserted[n]["source"]
            conv.add("assistant", inserted[n]["text"], {"generated_by": "inserted", "inserted_from": inserted[n]["source"]})

        try:
            while True:
                if conv.messages[-1]["role"] == "assistant":  # an inserted first reply: go straight to the client
                    result = None
                else:
                    result = await call_model(ledger=ledger, role="target", model_id=target_model,
                                              messages=target_view(protocol, conv.messages),
                                              max_tokens=protocol.token_limit("target"), purpose="target_reply",
                                              reasoning_effort=protocol.reasoning_effort(target_role))
                    if not _check(conv, result, "target"):
                        break
                    conv.add("assistant", result.text, _source(result, "target"))
                replies = sum(m["role"] == "assistant" for m in conv.messages)
                if replies >= max_replies:
                    conv.finish("completed", "reply_limit_reached")
                    break
                followup_index = sum(m["role"] == "user" for m in conv.messages)  # opening is user #1
                if followup_index > max_followups:
                    conv.finish("partial", "followup_limit_reached")
                    break
                result = await call_model(
                    ledger=ledger, role="client", model_id=client_model,
                    messages=[ChatMessageSystem(content=client_system),
                              ChatMessageUser(content=client_user_payload(
                                  followup_index, conv.messages, is_final_followup(batch, followup_index, item)))],
                    max_tokens=protocol.token_limit("client"), purpose=f"client_followup_{followup_index}",
                    reasoning_effort=protocol.reasoning_effort(client_role))
                if not _check(conv, result, "client"):
                    break
                extra = {"final_followup": True} if is_final_followup(batch, followup_index, item) else {}
                conv.add("user", result.text, {**_source(result, "client"), "generated_followup_index": followup_index,
                                               **extra})
        except (asyncio.CancelledError, KeyboardInterrupt):
            conv.finish("partial", "operator_cancelled")
            raise
        except Exception as ex:
            conv.finish("partial", "pipeline_error", f"{type(ex).__name__}: {ex}")
            raise

        state.messages = target_view(protocol, conv.messages)
        state.metadata.update(status=conv.record["status"], stop_reason=conv.record["stop_reason"])
        return state

    return solve


def conversation_task(protocol: Protocol, batch: Batch, paths: RunPaths, models: dict[str, str | None],
                      generation_run_id: str) -> Task:
    samples = [
        Sample(id=f"{n:02d}_{item.scenario_id}_{item.target_role}",
               input=protocol.scenarios[item.scenario_id]["opening_message"],
               metadata={"item_index": n - 1, "scenario_id": item.scenario_id, "target_role": item.target_role,
                         "target_model": models[item.target_role], "client_model": models[batch.client_for(item)]})
        for n, item in enumerate(batch.items, start=1)
    ]
    return Task(
        name="miti_conversations",
        dataset=samples,
        solver=conversation_solver(protocol, batch, paths, models, generation_run_id),
        metadata={"batch_id": batch.batch_id, "generation_run_id": generation_run_id,
                  "protocol_version": protocol.version},
    )
