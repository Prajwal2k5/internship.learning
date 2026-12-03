
import argparse
import json
import os
import tempfile
from collections import defaultdict
from pathlib import Path

from aml_upgrade.parsers.aml_parser import parse_aml_file


SNAPSHOTS = (
    "StandardSource",
    "CustomerSource",
    "StandardTarget",
)


def collect_item_identities(item, identities):
    """Collect non-query AML item identities recursively."""

    if item.action != "get" and item.item_type and item.item_id:
        identities.add(f"{item.item_type}:{item.item_id}")

    for field in item.fields:
        for nested in field.items:
            collect_item_identities(nested, identities)

        for child in field.children:
            collect_field_identities(child, identities)

    for relationship in item.relationships:
        collect_item_identities(relationship, identities)


def collect_field_identities(field, identities):
    """Collect identities nested inside an AML field."""

    for child in field.children:
        collect_field_identities(child, identities)

    for nested in field.items:
        collect_item_identities(nested, identities)


def collect_snapshot_identities(snapshot_dir):
    """Build an identity index for one snapshot."""

    identities = set()
    snapshot_dir = Path(snapshot_dir)

    if not snapshot_dir.is_dir():
        return identities

    for xml_file in snapshot_dir.rglob("*.xml"):
        try:
            document = parse_aml_file(xml_file)

            for item in document.items:
                collect_item_identities(item, identities)

        except Exception:
            # Parsing errors are reported during snapshot validation.
            continue

    return identities


def collect_customer_identity_indexes(customer_dir):
    """
    Build separate identity indexes for SS, CS, ST and extra package XML.

    Extra package XML means files outside the three recognised snapshot
    directories.
    """

    customer_dir = Path(customer_dir)

    snapshot_indexes = {
        name: collect_snapshot_identities(customer_dir / name)
        for name in SNAPSHOTS
    }

    extra_package_identities = set()

    for xml_file in customer_dir.rglob("*.xml"):
        relative_path = xml_file.relative_to(customer_dir)

        if (
            relative_path.parts
            and relative_path.parts[0] in SNAPSHOTS
        ):
            continue

        try:
            document = parse_aml_file(xml_file)

            for item in document.items:
                collect_item_identities(
                    item,
                    extra_package_identities,
                )

        except Exception:
            continue

    source_identities = (
        snapshot_indexes["StandardSource"]
        | snapshot_indexes["CustomerSource"]
    )

    target_identities = snapshot_indexes["StandardTarget"]

    package_identities = (
        source_identities
        | target_identities
        | extra_package_identities
    )

    return {
        "snapshots": snapshot_indexes,
        "source": source_identities,
        "target": target_identities,
        "extra_package": extra_package_identities,
        "package": package_identities,
    }


def collect_package_identities(customer_dir):
    """Backward-compatible package-wide identity collector."""

    return collect_customer_identity_indexes(
        customer_dir
    )["package"]


def validate_snapshot(
    snapshot_dir,
    package_identity_set=None,
    target_identity_set=None,
    source_identity_set=None,
    extra_package_identity_set=None,
):
    snapshot_dir = Path(snapshot_dir)

    identity_occurrences = defaultdict(list)
    references = []
    missing_identity = []
    query_items = []
    parse_errors = []

    # Backward-compatible standalone validation.
    if package_identity_set is None:
        local_identities = collect_snapshot_identities(
            snapshot_dir
        )

        package_identity_set = set(local_identities)

        if snapshot_dir.name == "StandardTarget":
            target_identity_set = set(local_identities)
            source_identity_set = set()
        elif snapshot_dir.name in (
            "StandardSource",
            "CustomerSource",
        ):
            source_identity_set = set(local_identities)
            target_identity_set = set()
        else:
            source_identity_set = set()
            target_identity_set = set()

        extra_package_identity_set = set()

    target_identity_set = set(target_identity_set or [])
    source_identity_set = set(source_identity_set or [])
    extra_package_identity_set = set(
        extra_package_identity_set or []
    )
    package_identity_set = set(package_identity_set or [])

    def visit(item, file_name, parent_identity=None):
        if item.action == "get":
            query_items.append({
                "file": file_name,
                "item_type": item.item_type,
            })
            return

        current_identity = None

        if not item.item_type or not item.item_id:
            missing_identity.append({
                "file": file_name,
                "item_type": item.item_type,
                "item_id": item.item_id,
            })
        else:
            current_identity = (
                f"{item.item_type}:{item.item_id}"
            )

            identity_occurrences[current_identity].append({
                "action": item.action or "<no action>",
                "file": file_name,
                "parent": parent_identity,
            })

        for field in item.fields:
            if field.reference and field.reference.target_id:
                references.append({
                    "source_item": current_identity,
                    "target_type": field.reference.target_type,
                    "target_id": field.reference.target_id,
                    "file": file_name,
                })

            for nested in field.items:
                visit(nested, file_name, current_identity)

            for child in field.children:
                visit_field(child, file_name, item)

        for relationship in item.relationships:
            visit(relationship, file_name, current_identity)

    def visit_field(field, file_name, parent_item):
        parent_identity = (
            f"{parent_item.item_type}:{parent_item.item_id}"
            if parent_item.item_type and parent_item.item_id
            else None
        )

        if field.reference and field.reference.target_id:
            references.append({
                "source_item": parent_identity,
                "target_type": field.reference.target_type,
                "target_id": field.reference.target_id,
                "file": file_name,
            })

        for child in field.children:
            visit_field(child, file_name, parent_item)

        for nested in field.items:
            visit(nested, file_name, parent_identity)

    xml_files = sorted(snapshot_dir.rglob("*.xml"))

    for xml_file in xml_files:
        relative_name = xml_file.relative_to(
            snapshot_dir
        ).as_posix()

        try:
            document = parse_aml_file(xml_file)

            for item in document.items:
                visit(item, relative_name)

        except Exception as exc:
            parse_errors.append({
                "file": relative_name,
                "error": str(exc),
            })

    # Preserve existing duplicate and repeated-operation detection.
    duplicates = []
    repeated_identity_operations = []

    for identity, occurrences in sorted(
        identity_occurrences.items()
    ):
        if len(occurrences) <= 1:
            continue

        actions = [
            entry["action"]
            for entry in occurrences
        ]
        files = {
            entry["file"]
            for entry in occurrences
        }

        is_same_file_add_edit_pair = (
            len(occurrences) == 2
            and set(actions) == {"add", "edit"}
            and len(files) == 1
        )

        if is_same_file_add_edit_pair:
            repeated_identity_operations.append({
                "identity": identity,
                "occurrences": len(occurrences),
                "file": occurrences[0]["file"],
                "actions": actions,
                "operations": occurrences,
            })
        else:
            duplicates.append({
                "identity": identity,
                "occurrences": len(occurrences),
            })

    identity_set = set(identity_occurrences)

    identity_occurrence_count = sum(
        len(occurrences)
        for occurrences in identity_occurrences.values()
    )

    resolved = []
    unresolved = []

    classification_counts = {
        "RESOLVED_IN_TARGET": 0,
        "SOURCE_ONLY": 0,
        "RESOLVED_IN_PACKAGE": 0,
        "UNRESOLVED_IN_PACKAGE": 0,
    }

    for reference in references:
        target_type = reference["target_type"]
        target_id = reference["target_id"]

        if not target_type:
            unresolved.append({
                **reference,
                "status": "unknown_target_type",
                "package_status": "unknown_target_type",
                "classification": "UNRESOLVED_IN_PACKAGE",
            })
            classification_counts[
                "UNRESOLVED_IN_PACKAGE"
            ] += 1
            continue

        target_identity = f"{target_type}:{target_id}"

        # Priority 1: the reference exists in Standard Target.
        if target_identity in target_identity_set:
            resolved.append({
                **reference,
                "status": "resolved_in_target",
                "classification": "RESOLVED_IN_TARGET",
                "resolution_scope": "StandardTarget",
            })
            classification_counts[
                "RESOLVED_IN_TARGET"
            ] += 1
            continue

        # Priority 2: it exists in SS or CS but not in ST.
        if target_identity in source_identity_set:
            resolved.append({
                **reference,
                "status": "source_only",
                "classification": "SOURCE_ONLY",
                "resolution_scope": "source_snapshots",
            })
            classification_counts["SOURCE_ONLY"] += 1
            continue

        # Priority 3: it exists in other package XML files.
        if target_identity in extra_package_identity_set:
            resolved.append({
                **reference,
                "status": "resolved_in_package",
                "classification": "RESOLVED_IN_PACKAGE",
                "resolution_scope": "customer_package",
            })
            classification_counts[
                "RESOLVED_IN_PACKAGE"
            ] += 1
            continue

        # Priority 4: no definition was found in the supplied package.
        resolution_note = (
            "No full Property definition was found in the supplied "
            "AML snapshots or extra package XML. Query-only Property "
            "items, if present, are not complete definitions. This "
            "does not establish whether the Property exists in the "
            "connected Aras environment."
            if target_type == "Property"
            else
            "No matching item definition was found in the supplied "
            "AML snapshots or extra package XML."
        )

        unresolved.append({
            **reference,
            "status": "not_found_in_snapshot",
            "package_status": "not_found_in_package",
            "classification": "UNRESOLVED_IN_PACKAGE",
            "resolution_note": resolution_note,
        })
        classification_counts[
            "UNRESOLVED_IN_PACKAGE"
        ] += 1

    total_resolved = len(resolved)
    total_unresolved = len(unresolved)

    # NEW: Count unresolved references by AML target item type.
    # Missing target types are grouped under UNKNOWN.
    unresolved_reference_counts_by_type = defaultdict(int)

    for warning in unresolved:
        target_type = warning.get("target_type") or "UNKNOWN"
        unresolved_reference_counts_by_type[target_type] += 1

    unresolved_reference_counts_by_type = dict(
        sorted(unresolved_reference_counts_by_type.items())
    )

    return {
        "snapshot": snapshot_dir.name,
        "xml_files_checked": len(xml_files),
        "unique_identity_count": len(identity_set),
        "identity_occurrence_count": identity_occurrence_count,
        "duplicate_identities": duplicates,
        "repeated_identity_operations": repeated_identity_operations,
        "missing_identity_records": missing_identity,
        "query_items_excluded": query_items,
        "references_checked": len(references),

        "resolved_references": resolved,
        "unresolved_reference_warnings": unresolved,

        "reference_resolution_summary": {
            "total_references": len(references),

            # Backward-compatible total resolved count.
            "resolved": total_resolved,

            "resolved_in_target": classification_counts[
                "RESOLVED_IN_TARGET"
            ],
            "source_only": classification_counts[
                "SOURCE_ONLY"
            ],
            "resolved_in_package": classification_counts[
                "RESOLVED_IN_PACKAGE"
            ],
            "unresolved_in_package": total_unresolved,

            # NEW: Unresolved reference counts grouped by target type.
            "unresolved_reference_counts_by_type": (
                unresolved_reference_counts_by_type
            ),

            "external_dependency_unverified": 0,
            "classification_counts": classification_counts,
        },

        "parse_errors": parse_errors,
        "validation_status": (
            "FAIL"
            if parse_errors or missing_identity or duplicates
            else "PASS_WITH_WARNINGS"
            if unresolved or classification_counts["SOURCE_ONLY"]
            else "PASS"
        ),
    }


def generate_validation_report(input_root):
    input_root = Path(input_root)
    customers = []

    for customer_dir in sorted(input_root.iterdir()):
        if not customer_dir.is_dir():
            continue

        indexes = collect_customer_identity_indexes(
            customer_dir
        )

        snapshots = {}

        for snapshot_name in SNAPSHOTS:
            snapshot_dir = customer_dir / snapshot_name

            if not snapshot_dir.is_dir():
                snapshots[snapshot_name] = {
                    "validation_status": "MISSING_SNAPSHOT",
                    "parse_errors": [],
                }
                continue

            snapshots[snapshot_name] = validate_snapshot(
                snapshot_dir,
                package_identity_set=indexes["package"],
                target_identity_set=indexes["target"],
                source_identity_set=indexes["source"],
                extra_package_identity_set=indexes[
                    "extra_package"
                ],
            )

        customers.append({
            "customer_id": customer_dir.name,
            "snapshots": snapshots,
        })

    return {
        "report_type": "AML Structural Validation",
        "customers_processed": len(customers),
        "customers": customers,
    }


def write_report(report, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(report, file, indent=2)

        os.replace(temporary_path, output_path)

    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def main():
    parser = argparse.ArgumentParser(
        description="Validate AML XML snapshots."
    )

    parser.add_argument(
        "--input",
        type=Path,
        default=Path("input_data"),
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=Path("reports/validation_report.json"),
    )

    args = parser.parse_args()

    input_root = args.input.resolve()
    output_path = args.output.resolve()

    if not input_root.is_dir():
        raise SystemExit(
            f"Input directory not found: {input_root}"
        )

    if output_path.is_relative_to(input_root):
        raise SystemExit(
            "Output must not be inside input_data."
        )

    report = generate_validation_report(input_root)
    write_report(report, output_path)

    print("AML validation completed.")
    print(f"Customers processed: {report['customers_processed']}")

    for customer in report["customers"]:
        print(f"\n{customer['customer_id']}")

        for name, result in customer["snapshots"].items():
            print(
                f"  {name}: {result['validation_status']}"
            )

            print(
                f"    Unique identities: "
                f"{result.get('unique_identity_count', 0)}"
            )

            print(
                f"    Duplicates: "
                f"{len(result.get('duplicate_identities', []))}"
            )

            print(
                f"    Repeated add/edit operations: "
                f"{len(result.get('repeated_identity_operations', []))}"
            )

            print(
                f"    Missing identities: "
                f"{len(result.get('missing_identity_records', []))}"
            )

            summary = result.get(
                "reference_resolution_summary",
                {},
            )

            print(
                f"    Resolved in ST: "
                f"{summary.get('resolved_in_target', 0)}"
            )

            print(
                f"    Source only: "
                f"{summary.get('source_only', 0)}"
            )

            print(
                f"    Resolved in extra package: "
                f"{summary.get('resolved_in_package', 0)}"
            )

            print(
                f"    Unresolved in package: "
                f"{summary.get('unresolved_in_package', 0)}"
            )

            # NEW: Display unresolved reference counts by type.
            print("    Unresolved references by type:")

            unresolved_by_type = summary.get(
                "unresolved_reference_counts_by_type",
                {},
            )

            if unresolved_by_type:
                for item_type, count in unresolved_by_type.items():
                    print(f"      {item_type}: {count}")
            else:
                print("      None")

            print(
                f"    Parse errors: "
                f"{len(result.get('parse_errors', []))}"
            )

    print(f"\nReport saved to: {output_path}")


if __name__ == "__main__":
    main()
