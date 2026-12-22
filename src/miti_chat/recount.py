"""Recount saved behavior labels under the current counting rules (no API calls).

Protocol 0.5 settled the mixed-persuasion rule: if separate thought units in one volley are
labeled PERSUADE and PWP, the volley counts one PWP and no PERSUADE. Records coded earlier keep
their labels, so their counts can be recalculated without new judge calls. A recount never
edits the original record: it writes a new counts record under coding/<recount_id>/ that
links back to the scoring run, the behavior record and the global record it was built from.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from . import counts as C
from .budget import now
from .coding import judge_slug, output_dir
from .runs import RunPaths, run_id, write_json

COUNTING_RULE = ("miti-chat-pilot-0.5: each code at most once per volley; CR supersedes SR; "
                 "one persuasion category per volley, PWP supersedes PERSUADE (E.4.c.1 applied to the volley)")


def recount_one(paths: RunPaths, scoring_run_id: str, judge_model: str, transcript_id: str,
                recount_id: str) -> dict[str, Any]:
    src = output_dir(paths, scoring_run_id, judge_model, transcript_id)
    old = json.loads((src / "counts.json").read_text(encoding="utf-8"))
    beh = json.loads((src / "behaviors.json").read_text(encoding="utf-8"))
    volleys = old.get("labels_by_volley")
    if not volleys:
        raise SystemExit(f"{transcript_id}: no saved labels to recount (behavior record "
                         f"{beh.get('pipeline_validation_status')})")
    ids = [v["volley_id"] for v in volleys]
    vc = C.count_volleys([v["labels"] for v in volleys], ids)
    assert vc.counts is not None
    rec = {
        "record_id": f"recount_{uuid.uuid4().hex[:12]}",
        "record_type": "recount",
        "recount_id": recount_id,
        "created_at": now(),
        "api_calls": 0,
        "counting_rule": COUNTING_RULE,
        "transcript_id": transcript_id,
        "judge_model": judge_model,
        "recount_of": {"scoring_run_id": scoring_run_id,
                       "counts_file": str((src / "counts.json").relative_to(paths.root)),
                       "behaviors_record_id": old["behaviors_record_id"],
                       "globals_record_id": old["globals_record_id"],
                       "original_protocol_version": beh.get("protocol_version"),
                       "original_behaviors_pipeline_status": old.get("behaviors_pipeline_status"),
                       "original_counts_finalized": old.get("counts_finalized")},
        "judge_status": beh.get("judge_status"),
        "judge_review_notes": (beh.get("parsed_output") or {}).get("review_notes", []),
        "global_ratings": old.get("global_ratings"),
        "global_summaries": old.get("global_summaries"),
        "labels_by_volley": [{"volley_id": v["volley_id"], "labels": v["labels"], "counted": c}
                             for v, c in zip(volleys, vc.counted_by_volley)],
        "mixed_persuasion_volleys": C.mixed_persuasion_log(beh.get("resolved_utterances") or [],
                                                           vc.mixed_persuasion_volleys),
        "counts_finalized": True,
        "behavior_counts": vc.counts,
        "behavior_summaries": C.behavior_summaries(vc.counts),
    }
    write_json(paths.coding / recount_id / judge_slug(judge_model) / transcript_id / "counts.json", rec)
    return rec


def recount(paths: RunPaths, scoring_run_id: str, transcript_ids: list[str] | None = None,
            judges: list[str] | None = None) -> tuple[str, list[dict[str, Any]]]:
    run_dir = paths.coding / scoring_run_id
    if not run_dir.is_dir():
        raise SystemExit(f"no scoring run {scoring_run_id!r} in {paths.coding}")
    targets = []
    for p in sorted(run_dir.glob("*/*/counts.json")):
        c = json.loads(p.read_text(encoding="utf-8"))
        if (transcript_ids and c["transcript_id"] not in transcript_ids) or (judges and c["judge_model"] not in judges):
            continue
        targets.append((c["judge_model"], c["transcript_id"]))
    if not targets:
        raise SystemExit("nothing to recount (check --transcripts / --judges)")
    rid = run_id("recount")
    recs = [recount_one(paths, scoring_run_id, j, t, rid) for j, t in targets]
    write_json(paths.manifests / f"{rid}.json", {"recount_id": rid, "recount_of_scoring_run": scoring_run_id,
                                                 "counting_rule": COUNTING_RULE, "api_calls": 0,
                                                 "records": [r["record_id"] for r in recs]})
    return rid, recs
