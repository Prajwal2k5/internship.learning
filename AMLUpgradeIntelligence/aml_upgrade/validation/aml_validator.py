import argparse
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

from aml_upgrade.parsers.aml_parser import parse_aml_file


SNAPSHOTS = (
    "StandardSource",
    "CustomerSource",
    "StandardTarget",
)


def validate_snapshot(snapshot_dir):
    identities = []
    references = []
    missing_identity = []
    query_items = []
    parse_errors = []

    def visit(item, file_name):
        if item.action == "get":
            query_items.append({
                "file": file_name,
                "item_type": item.item_type,
            })
            return

        if not item.item_type or not item.item_id:
            missing_identity.append({
                "file": file_name,
                "item_type": item.item_type,
                "item_id": item.item_id,
            })
        else:
            identities.append(
                f"{item.item_type}:{item.item_id}"
            )

        for field in item.fields:
            if field.reference and field.reference.target_id:
                references.append({
                    "source_item": (
                        f"{item.item_type}:{item.item_id}"
                        if item.item_type and item.item_id
                        else None
                    ),
                    "target_type": field.reference.target_type,
                    "target_id": field.reference.target_id,
                    "file": file_name,
                })

            for nested in field.items:
                visit(nested, file_name)

            for child in field.children:
                visit_field(child, file_name, item)

        for relationship in item.relationships:
            visit(relationship, file_name)

    def visit_field(field, file_name, parent_item):
        if field.reference and field.reference.target_id:
            references.append({
                "source_item": (
                    f"{parent_item.item_type}:{parent_item.item_id}"
                    if parent_item.item_type and parent_item.item_id
                    else None
                ),
                "target_type": field.reference.target_type,
                "target_id": field.reference.target_id,
                "file": file_name,
            })

        for child in field.children:
            visit_field(child, file_name, parent_item)

        for nested in field.items:
            visit(nested, file_name)

    for xml_file in sorted(snapshot_dir.rglob("*.xml")):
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

    counts = Counter(identities)
    duplicates = [
        {"identity": key, "occurrences": count}
        for key, count in sorted(counts.items())
        if count > 1
    ]

    identity_set = set(identities)
    unresolved = []

    for reference in references:
        target_type = reference["target_type"]
        target_id = reference["target_id"]

        if not target_type:
            reference_status = "unknown_target_type"
        elif f"{target_type}:{target_id}" not in identity_set:
            reference_status = "not_found_in_snapshot"
        else:
            continue

        unresolved.append({
            **reference,
            "status": reference_status,
        })

    return {
        "snapshot": snapshot_dir.name,
        "xml_files_checked": len(
            list(snapshot_dir.rglob("*.xml"))
        ),
        "unique_identity_count": len(identity_set),
        "identity_occurrence_count": len(identities),
        "duplicate_identities": duplicates,
        "missing_identity_records": missing_identity,
        "query_items_excluded": query_items,
        "references_checked": len(references),
        "unresolved_reference_warnings": unresolved,
        "parse_errors": parse_errors,
        "validation_status": (
            "FAIL" if parse_errors or missing_identity or duplicates
            else "PASS_WITH_WARNINGS" if unresolved
            else "PASS"
        ),
    }


def generate_validation_report(input_root):
    customers = []

    for customer_dir in sorted(input_root.iterdir()):
        if not customer_dir.is_dir():
            continue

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
                snapshot_dir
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
    parser.add_argument("--input", type=Path, default=Path("input_data"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("reports/validation_report.json"),
    )
    args = parser.parse_args()

    input_root = args.input.resolve()
    output_path = args.output.resolve()

    if not input_root.is_dir():
        raise SystemExit(f"Input directory not found: {input_root}")

    if output_path.is_relative_to(input_root):
        raise SystemExit("Output must not be inside input_data.")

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
                f"    Missing identities: "
                f"{len(result.get('missing_identity_records', []))}"
            )
            print(
                f"    Reference warnings: "
                f"{len(result.get('unresolved_reference_warnings', []))}"
            )
            print(
                f"    Parse errors: "
                f"{len(result.get('parse_errors', []))}"
            )

    print(f"\nReport saved to: {output_path}")


if __name__ == "__main__":
    main()
