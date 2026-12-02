
import json

import pytest

from aml_upgrade.merge.review_workflow import (
    build_review_status,
    record_review_decision,
)


@pytest.fixture
def review_files(tmp_path):
    queue_path = tmp_path / "review_queue.json"
    decisions_path = tmp_path / "review_decisions.json"

    queue = {
        "items": [
            {
                "customer_id": "Customer_1",
                "identity_key": "Field:AAA",
                "classification": "ambiguous_repeated_identity",
                "reason": "Repeated identity requires review.",
            },
            {
                "customer_id": "Customer_2",
                "identity_key": "Field:BBB",
                "classification": "vendor_only_addition",
                "reason": "Vendor addition requires review.",
            },
        ]
    }

    queue_path.write_text(json.dumps(queue), encoding="utf-8")

    return queue_path, decisions_path


def test_initial_status_has_pending_items(review_files):
    queue_path, decisions_path = review_files

    result = build_review_status(queue_path, decisions_path)

    assert result["status"] == "REVIEW_PENDING"
    assert result["total_items"] == 2
    assert result["decision_counts"]["pending"] == 2
    assert result["deployment_ready"] is False


def test_record_approval(review_files):
    queue_path, decisions_path = review_files

    result = record_review_decision(
        queue_path,
        decisions_path,
        "Customer_1",
        "Field:AAA",
        "Reviewer A",
        "approve",
        "Reviewed and accepted.",
    )

    assert result["decision_counts"]["approve"] == 1
    assert result["decision_counts"]["pending"] == 1
    assert result["items"][0]["review_decision"] == "approve"
    assert result["items"][0]["reviewer"] == "Reviewer A"
    assert result["deployment_ready"] is False


def test_latest_decision_is_used_and_history_preserved(review_files):
    queue_path, decisions_path = review_files

    record_review_decision(
        queue_path, decisions_path,
        "Customer_1", "Field:AAA",
        "Reviewer A", "approve",
    )

    result = record_review_decision(
        queue_path, decisions_path,
        "Customer_1", "Field:AAA",
        "Reviewer B", "defer", "Needs another inspection.",
    )

    history = json.loads(decisions_path.read_text(encoding="utf-8"))

    assert len(history["events"]) == 2
    assert result["decision_history_count"] == 2
    assert result["items"][0]["review_decision"] == "defer"
    assert result["decision_counts"]["defer"] == 1
    assert result["status"] == "REVIEW_PENDING"


def test_invalid_decision_is_rejected(review_files):
    queue_path, decisions_path = review_files

    with pytest.raises(ValueError, match="Decision must be"):
        record_review_decision(
            queue_path, decisions_path,
            "Customer_1", "Field:AAA",
            "Reviewer A", "maybe",
        )


def test_unknown_item_is_rejected(review_files):
    queue_path, decisions_path = review_files

    with pytest.raises(ValueError, match="Review item not found"):
        record_review_decision(
            queue_path, decisions_path,
            "Customer_9", "Field:UNKNOWN",
            "Reviewer A", "approve",
        )


def test_changed_queue_rejects_old_decision_log(review_files):
    queue_path, decisions_path = review_files

    record_review_decision(
        queue_path, decisions_path,
        "Customer_1", "Field:AAA",
        "Reviewer A", "approve",
    )

    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    queue["items"].append({
        "customer_id": "Customer_3",
        "identity_key": "Field:CCC",
        "classification": "new_item",
    })
    queue_path.write_text(json.dumps(queue), encoding="utf-8")

    with pytest.raises(ValueError, match="review queue has changed"):
        build_review_status(queue_path, decisions_path)
