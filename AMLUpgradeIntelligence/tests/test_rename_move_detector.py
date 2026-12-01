from aml_upgrade.identity.rename_move_detector import (
    detect_rename_move_candidates,
)
from aml_upgrade.models.aml_item import NormalizedAMLItem


def make_record(item, source_file, nesting_path):
    return {
        "item": item,
        "source_file": source_file,
        "nesting_path": nesting_path,
    }


def make_item(item_id, name="Example"):
    return NormalizedAMLItem(
        item_type="Form",
        item_id=item_id,
        attributes={"name": name},
    )


def test_detects_unique_rename_candidate(monkeypatch):
    old_item = make_item("old-id")
    new_item = make_item("new-id")

    grouped = {
        ("Customer_1", "Form:old-id"): {
            "StandardSource": [
                make_record(
                    old_item,
                    "Customer_1/StandardSource/Action.xml",
                    "Item[0]",
                )
            ],
            "StandardTarget": [],
        },
        ("Customer_1", "Form:new-id"): {
            "StandardSource": [],
            "StandardTarget": [
                make_record(
                    new_item,
                    "Customer_1/StandardTarget/Action.xml",
                    "Item[0]",
                )
            ],
        },
    }

    monkeypatch.setattr(
        "aml_upgrade.identity.rename_move_detector.collect_snapshot_items",
        lambda _: grouped,
    )

    report = detect_rename_move_candidates("unused")

    assert report["summary"]["rename_candidates"] == 1
    assert report["rename_candidates"][0]["old_identity_key"] == "Form:old-id"
    assert report["rename_candidates"][0]["new_identity_key"] == "Form:new-id"
    assert report["safety"]["automatic_renames_applied"] is False


def test_does_not_match_items_with_different_content(monkeypatch):
    grouped = {
        ("Customer_1", "Form:old-id"): {
            "StandardSource": [
                make_record(
                    make_item("old-id", "Old name"),
                    "Customer_1/StandardSource/Action.xml",
                    "Item[0]",
                )
            ],
            "StandardTarget": [],
        },
        ("Customer_1", "Form:new-id"): {
            "StandardSource": [],
            "StandardTarget": [
                make_record(
                    make_item("new-id", "Different name"),
                    "Customer_1/StandardTarget/Action.xml",
                    "Item[0]",
                )
            ],
        },
    }

    monkeypatch.setattr(
        "aml_upgrade.identity.rename_move_detector.collect_snapshot_items",
        lambda _: grouped,
    )

    report = detect_rename_move_candidates("unused")

    assert report["summary"]["rename_candidates"] == 0
    assert report["summary"]["ambiguous_candidates"] == 0


def test_marks_multiple_matching_items_as_ambiguous(monkeypatch):
    grouped = {
        ("Customer_1", "Form:old-1"): {
            "StandardSource": [
                make_record(
                    make_item("old-1"),
                    "Customer_1/StandardSource/Action.xml",
                    "Item[0]",
                )
            ],
            "StandardTarget": [],
        },
        ("Customer_1", "Form:old-2"): {
            "StandardSource": [
                make_record(
                    make_item("old-2"),
                    "Customer_1/StandardSource/Action.xml",
                    "Item[1]",
                )
            ],
            "StandardTarget": [],
        },
        ("Customer_1", "Form:new-1"): {
            "StandardSource": [],
            "StandardTarget": [
                make_record(
                    make_item("new-1"),
                    "Customer_1/StandardTarget/Action.xml",
                    "Item[0]",
                )
            ],
        },
    }

    monkeypatch.setattr(
        "aml_upgrade.identity.rename_move_detector.collect_snapshot_items",
        lambda _: grouped,
    )

    report = detect_rename_move_candidates("unused")

    assert report["summary"]["rename_candidates"] == 0
    assert report["summary"]["ambiguous_candidates"] == 1


def test_ignores_relationship_index_shifts(monkeypatch):
    item = make_item("same-id")

    grouped = {
        ("Customer_1", "Form:same-id"): {
            "StandardSource": [
                make_record(
                    item,
                    "Customer_1/StandardSource/Action.xml",
                    "Item[0]/Relationships/Item[2]",
                )
            ],
            "StandardTarget": [
                make_record(
                    item,
                    "Customer_1/StandardTarget/Action.xml",
                    "Item[0]/Relationships/Item[3]",
                )
            ],
        }
    }

    monkeypatch.setattr(
        "aml_upgrade.identity.rename_move_detector.collect_snapshot_items",
        lambda _: grouped,
    )

    report = detect_rename_move_candidates("unused")

    assert report["summary"]["possible_location_changes"] == 0


def test_detects_meaningful_file_location_change(monkeypatch):
    item = make_item("same-id")

    grouped = {
        ("Customer_1", "Form:same-id"): {
            "StandardSource": [
                make_record(
                    item,
                    "Customer_1/StandardSource/Action.xml",
                    "Item[0]",
                )
            ],
            "StandardTarget": [
                make_record(
                    item,
                    "Customer_1/StandardTarget/Other.xml",
                    "Item[0]",
                )
            ],
        }
    }

    monkeypatch.setattr(
        "aml_upgrade.identity.rename_move_detector.collect_snapshot_items",
        lambda _: grouped,
    )

    report = detect_rename_move_candidates("unused")

    assert report["summary"]["possible_location_changes"] == 1
    assert report["possible_location_changes"][0]["automatic_action"] == "none"


def test_skips_repeated_identity_occurrences(monkeypatch):
    item = make_item("same-id")
    record = make_record(
        item,
        "Customer_1/StandardSource/Action.xml",
        "Item[0]",
    )

    grouped = {
        ("Customer_1", "Form:same-id"): {
            "StandardSource": [record, record],
            "StandardTarget": [record],
        }
    }

    monkeypatch.setattr(
        "aml_upgrade.identity.rename_move_detector.collect_snapshot_items",
        lambda _: grouped,
    )

    report = detect_rename_move_candidates("unused")

    assert report["summary"]["repeated_identities_skipped"] == 1
    assert report["summary"]["possible_location_changes"] == 0
