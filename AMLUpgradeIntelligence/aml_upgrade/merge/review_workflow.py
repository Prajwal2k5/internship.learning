
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


VALID_DECISIONS = {"approve", "reject", "defer"}
SCHEMA_VERSION = 1


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    data = json.loads(path.read_text(encoding="utf-8"))

    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")

    return data


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def _save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(data, file, indent=2, ensure_ascii=False)
            file.write("\n")

        os.replace(temporary_path, path)

    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def _item_key(customer_id: str, identity_key: str) -> str:
    return f"{customer_id}::{identity_key}"


def _load_queue(path: Path) -> tuple[dict[str, Any], dict[str, dict]]:
    queue = _load_json(path)
    items = queue.get("items")

    if not isinstance(items, list):
        raise ValueError("Review queue must contain an items list.")

    indexed = {}

    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Every review queue item must be an object.")

        customer_id = item.get("customer_id")
        identity_key = item.get("identity_key")

        if not customer_id or not identity_key:
            raise ValueError(
                "Every review item requires customer_id and identity_key."
            )

        key = _item_key(customer_id, identity_key)

        if key in indexed:
            raise ValueError(f"Duplicate review queue identity: {key}")

        indexed[key] = item

    return queue, indexed


def _load_decision_log(
    path: Path,
    queue_hash: str,
) -> dict[str, Any]:
    if not path.exists():
        return {
            "schema_version": SCHEMA_VERSION,
            "source_review_queue_sha256": queue_hash,
            "events": [],
        }

    log = _load_json(path)

    if log.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Unsupported review decision log version.")

    if log.get("source_review_queue_sha256") != queue_hash:
        raise ValueError(
            "The review queue has changed since this decision log "
            "was created. Start a new review log for the updated queue."
        )

    if not isinstance(log.get("events"), list):
        raise ValueError("Decision log events must be a list.")

    return log


def record_review_decision(
    review_queue_path: str | Path,
    decisions_path: str | Path,
    customer_id: str,
    identity_key: str,
    reviewer: str,
    decision: str,
    comment: str = "",
) -> dict[str, Any]:
    """Append an auditable reviewer decision for one queue item."""

    queue_path = Path(review_queue_path).resolve()
    output_path = Path(decisions_path).resolve()

    reviewer = reviewer.strip()
    decision = decision.strip().lower()
    comment = comment.strip()

    if not reviewer:
        raise ValueError("Reviewer name is required.")

    if decision not in VALID_DECISIONS:
        raise ValueError(
            f"Decision must be one of: {', '.join(sorted(VALID_DECISIONS))}"
        )

    if not customer_id.strip() or not identity_key.strip():
        raise ValueError("Customer ID and identity key are required.")

    if queue_path == output_path:
        raise ValueError("Decision log cannot overwrite the review queue.")

    _, indexed_items = _load_queue(queue_path)
    key = _item_key(customer_id.strip(), identity_key.strip())

    if key not in indexed_items:
        raise ValueError(f"Review item not found: {key}")

    queue_hash = _sha256(queue_path)
    log = _load_decision_log(output_path, queue_hash)
    item = indexed_items[key]

    event = {
        "customer_id": customer_id.strip(),
        "identity_key": identity_key.strip(),
        "classification": item.get("classification"),
        "decision": decision,
        "reviewer": reviewer,
        "comment": comment,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }

    log["events"].append(event)
    log["last_updated_utc"] = event["timestamp_utc"]

    _save_json(output_path, log)

    return build_review_status(queue_path, output_path)


def build_review_status(
    review_queue_path: str | Path,
    decisions_path: str | Path,
) -> dict[str, Any]:
    """Return current review status using the latest event per item."""

    queue_path = Path(review_queue_path).resolve()
    output_path = Path(decisions_path).resolve()

    _, indexed_items = _load_queue(queue_path)
    queue_hash = _sha256(queue_path)
    log = _load_decision_log(output_path, queue_hash)

    latest = {}

    for event in log["events"]:
        key = _item_key(
            event.get("customer_id", ""),
            event.get("identity_key", ""),
        )

        if key not in indexed_items:
            raise ValueError(
                f"Decision log contains an item not in the review queue: {key}"
            )

        if event.get("decision") not in VALID_DECISIONS:
            raise ValueError(f"Invalid decision recorded for {key}")

        latest[key] = event

    counts = {
        "pending": 0,
        "approve": 0,
        "reject": 0,
        "defer": 0,
    }

    items = []

    for key, queue_item in indexed_items.items():
        event = latest.get(key)
        decision = event["decision"] if event else "pending"
        counts[decision] += 1

        items.append({
            **queue_item,
            "review_decision": decision,
            "reviewer": event.get("reviewer") if event else None,
            "comment": event.get("comment") if event else None,
            "timestamp_utc": (
                event.get("timestamp_utc") if event else None
            ),
        })

    if counts["pending"] > 0:
        status = "REVIEW_PENDING"
    elif counts["defer"] > 0:
        status = "REVIEW_DEFERRED"
    elif counts["reject"] > 0:
        status = "REVIEW_COMPLETED_WITH_REJECTIONS"
    else:
        status = "REVIEW_COMPLETED_NOT_DEPLOYMENT_APPROVED"

    return {
        "status": status,
        "deployment_ready": False,
        "source_review_queue_sha256": queue_hash,
        "total_items": len(indexed_items),
        "decision_counts": counts,
        "items": items,
        "decision_history_count": len(log["events"]),
        "last_updated_utc": log.get("last_updated_utc"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Record and inspect AML Customer Target review decisions."
    )

    parser.add_argument(
        "--review-queue",
        default="outputs/customer_target_pipeline/review_queue.json",
    )
    parser.add_argument(
        "--decisions",
        default="outputs/customer_target_pipeline/review_decisions.json",
    )
    parser.add_argument("--customer-id")
    parser.add_argument("--identity-key")
    parser.add_argument("--reviewer")
    parser.add_argument("--decision", choices=sorted(VALID_DECISIONS))
    parser.add_argument("--comment", default="")

    args = parser.parse_args()

    if args.decision:
        if not all((args.customer_id, args.identity_key, args.reviewer)):
            parser.error(
                "--decision requires --customer-id, --identity-key, "
                "and --reviewer."
            )

        result = record_review_decision(
            args.review_queue,
            args.decisions,
            args.customer_id,
            args.identity_key,
            args.reviewer,
            args.decision,
            args.comment,
        )
    else:
        result = build_review_status(
            args.review_queue,
            args.decisions,
        )

    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
