"""Blinded model labels for a batch (client screen).

A batch with "blind_assignment" lists the candidate models for each group (simulated client,
assistant) and the public labels (A/B, X/Y). `miti blind` assigns labels to models at random
once and writes the key to runs/<batch>/private/blind_key.json, which is never committed and
never shown in transcripts or the transcript index. Protocol.model_ids reads the key, so every
other step (gate, estimate, generation, ledger) sees ordinary role -> model IDs.
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

from .budget import now
from .config import ConfigError, Protocol
from .runs import write_json


def key_path(protocol: Protocol, batch_id: str) -> Path:
    return protocol.root / "runs" / batch_id / "private" / "blind_key.json"


def assign(protocol: Protocol, batch_id: str, rng: secrets.SystemRandom | None = None) -> Path:
    batch = protocol.batch(batch_id)
    spec: dict[str, Any] = batch.raw.get("blind_assignment") or {}
    if not spec:
        raise ConfigError(f"batch {batch_id} has no blind_assignment")
    path = key_path(protocol, batch_id)
    if path.exists():
        raise ConfigError(f"{path} already exists; the assignment is made once and kept")
    rng = rng or secrets.SystemRandom()
    roles: dict[str, str] = {}
    for group, g in spec.items():
        models = list(g["models"])
        if len(models) != len(g["labels"]):
            raise ConfigError(f"blind_assignment.{group}: {len(models)} models for {len(g['labels'])} labels")
        rng.shuffle(models)
        for label, model in zip(g["labels"], models):
            roles[f"{g['role_prefix']}{label}"] = model
    write_json(path, {"batch_id": batch_id, "created_at": now(), "method": "secrets.SystemRandom().shuffle per group",
                      "roles": roles, "note": "PRIVATE: keep out of anything sent to Shaddy or the coders until the client is chosen."})
    return path
