import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

from defusedxml import ElementTree as ET


SNAPSHOTS = {
    "customer_changes": ("StandardSource", "CustomerSource"),
    "vendor_changes": ("StandardSource", "StandardTarget"),
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_xml_element(element):
    """Build a stable XML representation, ignoring indentation whitespace."""
    text = element.text
    if text is not None and not text.strip():
        text = ""

    children = [
        normalize_xml_element(child)
        for child in list(element)
    ]

    return (
        element.tag,
        tuple(sorted(element.attrib.items())),
        text,
        tuple(children),
    )


def semantic_xml_hash(path: Path) -> str:
    root = ET.parse(str(path)).getroot()
    normalized = repr(normalize_xml_element(root))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def compare_files(source: Path, target: Path, relative_path: str) -> dict:
    source_hash = sha256_file(source)
    target_hash = sha256_file(target)

    if source_hash == target_hash:
        classification = "unchanged"
        details = None
    else:
        try:
            source_semantic_hash = semantic_xml_hash(source)
            target_semantic_hash = semantic_xml_hash(target)

            if source_semantic_hash == target_semantic_hash:
                classification = "formatting_only"
                details = "XML content is semantically equivalent."
            else:
                classification = "semantic_modified"
                details = "XML structure, attributes, or values changed."

        except Exception as exc:
            classification = "invalid_xml_change"
            details = str(exc)

    return {
        "file": relative_path,
        "classification": classification,
        "source_sha256": source_hash,
        "target_sha256": target_hash,
        "details": details,
    }


def compare_snapshot_pair(
    customer_dir: Path,
    source_name: str,
    target_name: str,
) -> dict:
    source_dir = customer_dir / source_name
    target_dir = customer_dir / target_name

    if not source_dir.is_dir() or not target_dir.is_dir():
        raise FileNotFoundError(
            f"Missing snapshot directory for {customer_dir.name}: "
            f"{source_name} or {target_name}"
        )

    source_files = {
        path.relative_to(source_dir).as_posix(): path
        for path in source_dir.rglob("*")
        if path.is_file()
    }
    target_files = {
        path.relative_to(target_dir).as_posix(): path
        for path in target_dir.rglob("*")
        if path.is_file()
    }

    records = []

    for relative_path in sorted(source_files.keys() | target_files.keys()):
        source = source_files.get(relative_path)
        target = target_files.get(relative_path)

        if source is None:
            records.append({
                "file": relative_path,
                "classification": "added",
                "source_sha256": None,
                "target_sha256": sha256_file(target),
                "details": f"File added in {target_name}.",
            })
        elif target is None:
            records.append({
                "file": relative_path,
                "classification": "deleted",
                "source_sha256": sha256_file(source),
                "target_sha256": None,
                "details": f"File missing in {target_name}.",
            })
        else:
            records.append(
                compare_files(source, target, relative_path)
            )

    summary = {}
    for record in records:
        category = record["classification"]
        summary[category] = summary.get(category, 0) + 1

    return {
        "source_snapshot": source_name,
        "target_snapshot": target_name,
        "total_files": len(records),
        "classification_summary": summary,
        "records": records,
    }


def generate_file_comparison_report(input_root: Path) -> dict:
    customers = []

    for customer_dir in sorted(input_root.iterdir()):
        if not customer_dir.is_dir():
            continue

        comparisons = {}
        for comparison_name, (source_name, target_name) in SNAPSHOTS.items():
            comparisons[comparison_name] = compare_snapshot_pair(
                customer_dir,
                source_name,
                target_name,
            )

        customers.append({
            "customer_id": customer_dir.name,
            "comparisons": comparisons,
        })

    return {
        "report_type": "AML file-level comparison",
        "customers_processed": len(customers),
        "customers": customers,
    }


def write_json_report(report: dict, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(report, temporary_file, indent=2, ensure_ascii=False)

        os.replace(temporary_path, output_path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def main():
    parser = argparse.ArgumentParser(
        description="Compare AML snapshot files."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("input_data"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("reports/file_comparison_report.json"),
    )
    args = parser.parse_args()

    input_root = args.input.resolve()
    output_path = args.output.resolve()

    if not input_root.is_dir():
        raise SystemExit(f"Input directory does not exist: {input_root}")

    if output_path.is_relative_to(input_root):
        raise SystemExit("Output report must not be written inside input_data.")

    report = generate_file_comparison_report(input_root)
    write_json_report(report, output_path)

    print("AML file comparison completed.")
    print(f"Customers processed: {report['customers_processed']}")

    for customer in report["customers"]:
        print(f"\n{customer['customer_id']}")
        for name, comparison in customer["comparisons"].items():
            print(f"  {name}: {comparison['classification_summary']}")

    print(f"\nReport saved to: {output_path}")


if __name__ == "__main__":
    main()
