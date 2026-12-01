import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

from aml_upgrade.identity.semantic_analyzer import (
    canonicalize_item,
    collect_snapshot_items,
)


def _snapshot_name(grouped, keyword):
    """Find a snapshot key without depending on capitalization."""
    names = {
        snapshot
        for snapshots in grouped.values()
        for snapshot in snapshots
    }

    matches = [
        name for name in names
        if keyword.lower() in name.lower().replace("_", "").replace(" ", "")
    ]

    if len(matches) != 1:
        raise ValueError(
            f"Expected one {keyword} snapshot, found: {matches}"
        )

    return matches[0]


def _fingerprint(item):
    """Create a stable content fingerprint, excluding the item's own ID."""
    payload = canonicalize_item(item)
    payload.pop("item_id", None)

    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )

    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _single_occurrence(records):
    """Return the only occurrence, or None for repeated identities."""
    if len(records) != 1:
        return None
    return records[0]


def detect_rename_move_candidates(input_root):
    """
    Detect conservative rename and possible location-change candidates.

    This module reports candidates only. It never changes AML source files
    or automatically applies a rename or move.
    """
    grouped = collect_snapshot_items(input_root)

    ss_name = _snapshot_name(grouped, "StandardSource")
    st_name = _snapshot_name(grouped, "StandardTarget")

    removed = []
    added = []
    location_changes = []
    repeated_skipped = 0

    for (customer_id, identity_key), snapshots in grouped.items():
        ss_records = snapshots.get(ss_name, [])
        st_records = snapshots.get(st_name, [])

        if len(ss_records) > 1 or len(st_records) > 1:
            repeated_skipped += 1
            continue

        ss_record = _single_occurrence(ss_records)
        st_record = _single_occurrence(st_records)

        if ss_record and not st_record:
            removed.append({
                "customer_id": customer_id,
                "identity_key": identity_key,
                "item": ss_record["item"],
                "source_file": ss_record["source_file"],
                "nesting_path": ss_record["nesting_path"],
                "fingerprint": _fingerprint(ss_record["item"]),
            })

        elif st_record and not ss_record:
            added.append({
                "customer_id": customer_id,
                "identity_key": identity_key,
                "item": st_record["item"],
                "source_file": st_record["source_file"],
                "nesting_path": st_record["nesting_path"],
                "fingerprint": _fingerprint(st_record["item"]),
            })

        elif ss_record and st_record:
            def normalized_location(record):
                parts = record["source_file"].split("/")
                normalized_parts = [
                    part for part in parts
                    if part.lower().replace("_", "").replace(" ", "")
                    not in {"standardsource", "standardtarget"}
                ]
                normalized_nesting_path = re.sub(
                    r"Item\[\d+\]",
                    "Item[*]",
                    record["nesting_path"],
                )
                return (
                    "/".join(normalized_parts),
                    normalized_nesting_path,
                )

            old_location = normalized_location(ss_record)
            new_location = normalized_location(st_record)

            if old_location != new_location:
                location_changes.append({
                    "customer_id": customer_id,
                    "identity_key": identity_key,
                    "classification": "possible_location_change_review",
                    "standard_source_location": {
                        "source_file": ss_record["source_file"],
                        "nesting_path": ss_record["nesting_path"],
                    },
                    "standard_target_location": {
                        "source_file": st_record["source_file"],
                        "nesting_path": st_record["nesting_path"],
                    },
                    "automatic_action": "none",
                })

    removed_by_fingerprint = defaultdict(list)
    added_by_fingerprint = defaultdict(list)

    for record in removed:
        removed_by_fingerprint[
            (record["customer_id"], record["fingerprint"])
        ].append(record)

    for record in added:
        added_by_fingerprint[
            (record["customer_id"], record["fingerprint"])
        ].append(record)

    rename_candidates = []
    ambiguous_candidates = []

    common_fingerprints = (
        set(removed_by_fingerprint)
        & set(added_by_fingerprint)
    )

    for key in sorted(common_fingerprints):
        old_records = removed_by_fingerprint[key]
        new_records = added_by_fingerprint[key]

        candidate = {
            "customer_id": key[0],
            "old_identity_key": old_records[0]["identity_key"],
            "new_identity_key": new_records[0]["identity_key"],
            "classification": "rename_candidate",
            "reason": "Same item type and content fingerprint; item ID differs",
            "automatic_action": "none",
        }

        if len(old_records) == 1 and len(new_records) == 1:
            rename_candidates.append(candidate)
        else:
            candidate["classification"] = "ambiguous_rename_candidate"
            candidate["reason"] = (
                "Multiple old or new items share the same content fingerprint"
            )
            ambiguous_candidates.append(candidate)

    return {
        "source_snapshot": ss_name,
        "target_snapshot": st_name,
        "rename_candidates": rename_candidates,
        "ambiguous_candidates": ambiguous_candidates,
        "possible_location_changes": location_changes,
        "summary": {
            "rename_candidates": len(rename_candidates),
            "ambiguous_candidates": len(ambiguous_candidates),
            "possible_location_changes": len(location_changes),
            "repeated_identities_skipped": repeated_skipped,
        },
        "safety": {
            "source_xml_modified": False,
            "automatic_renames_applied": False,
            "automatic_moves_applied": False,
            "manual_review_required": True,
        },
    }


def main():
    parser = argparse.ArgumentParser(
        description="Detect possible AML rename and location changes."
    )
    parser.add_argument("--input", default="input_data")
    parser.add_argument(
        "--output",
        default="reports/rename_move_candidates.json",
    )
    args = parser.parse_args()

    input_root = Path(args.input).expanduser().resolve()
    output_path = Path(args.output).expanduser().resolve()

    if output_path.is_relative_to(input_root):
        raise ValueError("Output file must not be inside the input AML folder.")

    report = detect_rename_move_candidates(input_root)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print("AML rename/move candidate detection completed")
    print(f"Summary: {report['summary']}")
    print(f"Report: {output_path}")


if __name__ == "__main__":
    main()
