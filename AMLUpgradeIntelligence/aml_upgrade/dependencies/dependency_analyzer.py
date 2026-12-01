import argparse
import json
import os
import tempfile
from collections import defaultdict, deque
from pathlib import Path

from aml_upgrade.parsers.aml_parser import parse_aml_file


SNAPSHOTS = {
    "customer_changes": ("StandardSource", "CustomerSource"),
    "vendor_changes": ("StandardSource", "StandardTarget"),
}


def identity(item):
    if not item.item_type or not item.item_id:
        return None
    if item.action == "get":
        return None
    return f"{item.item_type}:{item.item_id}"


def canonical_item(item):
    data = item.model_dump(mode="json")

    def clean(value):
        if isinstance(value, dict):
            result = {
                key: clean(child)
                for key, child in value.items()
                if key != "action"
            }
            if isinstance(result.get("attributes"), dict):
                result["attributes"].pop("action", None)
            return result
        if isinstance(value, list):
            return [clean(child) for child in value]
        return value

    return clean(data)


def collect_references(item):
    references = []

    def walk_fields(fields):
        for field in fields:
            ref = field.reference

            if ref and ref.target_id and ref.target_type:
                references.append(
                    f"{ref.target_type}:{ref.target_id}"
                )

            walk_fields(field.children)

            for nested_item in field.items:
                walk_item(nested_item)

    def walk_item(current):
        walk_fields(current.fields)
        for relationship in current.relationships:
            walk_item(relationship)

    walk_fields(item.fields)

    for relationship in item.relationships:
        walk_item(relationship)

    return sorted(set(references))


def collect_snapshot(snapshot_dir):
    items = defaultdict(list)
    references = defaultdict(set)
    parse_errors = []

    for xml_file in sorted(snapshot_dir.rglob("*.xml")):
        try:
            document = parse_aml_file(xml_file)

            def visit(item):
                key = identity(item)

                if key:
                    items[key].append({
                        "item": canonical_item(item),
                        "file": xml_file.relative_to(
                            snapshot_dir
                        ).as_posix(),
                    })

                    references[key].update(
                        collect_references(item)
                    )

                for relationship in item.relationships:
                    visit(relationship)

                for field in item.fields:
                    for nested in field.items:
                        visit(nested)

            for item in document.items:
                visit(item)

        except Exception as exc:
            parse_errors.append({
                "file": str(xml_file.relative_to(snapshot_dir)),
                "error": str(exc),
            })

    return items, references, parse_errors


def build_dependency_graph(items, references):
    reverse_graph = defaultdict(set)
    unresolved = []

    for source_id, targets in references.items():
        for target_id in targets:
            reverse_graph[target_id].add(source_id)

            if target_id not in items:
                unresolved.append({
                    "source_item": source_id,
                    "missing_target": target_id,
                })

    return reverse_graph, unresolved


def find_impacted_items(changed_items, reverse_graph):
    impacted = set()
    queue = deque(changed_items)
    visited = set(changed_items)

    while queue:
        current = queue.popleft()

        for dependent in reverse_graph.get(current, set()):
            if dependent not in visited:
                visited.add(dependent)
                impacted.add(dependent)
                queue.append(dependent)

    return sorted(impacted)


def compare_snapshots(
    customer_id,
    source_name,
    target_name,
    source_data,
    target_data,
):
    source_items, source_refs, source_errors = source_data
    target_items, target_refs, target_errors = target_data

    all_ids = source_items.keys() | target_items.keys()

    classifications = {
        "added": [],
        "deleted": [],
        "modified": [],
        "unchanged": [],
        "ambiguous": [],
    }

    for item_id in sorted(all_ids):
        source_occurrences = source_items.get(item_id, [])
        target_occurrences = target_items.get(item_id, [])

        if len(source_occurrences) > 1 or len(target_occurrences) > 1:
            classifications["ambiguous"].append(item_id)
        elif not source_occurrences:
            classifications["added"].append(item_id)
        elif not target_occurrences:
            classifications["deleted"].append(item_id)
        elif source_occurrences[0]["item"] != target_occurrences[0]["item"]:
            classifications["modified"].append(item_id)
        else:
            classifications["unchanged"].append(item_id)

    changed = (
        classifications["added"]
        + classifications["deleted"]
        + classifications["modified"]
    )

    source_reverse, source_unresolved = build_dependency_graph(
        source_items, source_refs
    )
    target_reverse, target_unresolved = build_dependency_graph(
        target_items, target_refs
    )

    combined_reverse = defaultdict(set)

    for graph in (source_reverse, target_reverse):
        for target, dependents in graph.items():
            combined_reverse[target].update(dependents)

    impacted = find_impacted_items(changed, combined_reverse)

    return {
        "customer_id": customer_id,
        "source_snapshot": source_name,
        "target_snapshot": target_name,
        "classification_summary": {
            name: len(values)
            for name, values in classifications.items()
        },
        "changed_items": changed,
        "impacted_items": impacted,
        "total_impacted_items": len(impacted),
        "unresolved_references": (
            source_unresolved + target_unresolved
        ),
        "parse_errors": source_errors + target_errors,
        "classifications": classifications,
    }


def analyze_dependencies(input_root):
    report = {
        "report_type": "AML Dependency and Impact Analysis",
        "customers_processed": 0,
        "customers": [],
    }

    for customer_dir in sorted(input_root.iterdir()):
        if not customer_dir.is_dir():
            continue

        cache = {
            snapshot: collect_snapshot(customer_dir / snapshot)
            for snapshot in (
                "StandardSource",
                "CustomerSource",
                "StandardTarget",
            )
        }

        comparisons = {}

        for name, (source, target) in SNAPSHOTS.items():
            comparisons[name] = compare_snapshots(
                customer_dir.name,
                source,
                target,
                cache[source],
                cache[target],
            )

        report["customers"].append({
            "customer_id": customer_dir.name,
            "comparisons": comparisons,
        })

    report["customers_processed"] = len(report["customers"])
    return report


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
        description="Analyze AML dependencies and upgrade impact."
    )
    parser.add_argument("--input", type=Path, default=Path("input_data"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("reports/dependency_impact_report.json"),
    )
    args = parser.parse_args()

    input_root = args.input.resolve()
    output_path = args.output.resolve()

    if not input_root.is_dir():
        raise SystemExit(f"Input directory not found: {input_root}")

    if output_path.is_relative_to(input_root):
        raise SystemExit("Output must not be inside input_data.")

    report = analyze_dependencies(input_root)
    write_report(report, output_path)

    print("AML dependency analysis completed.")
    print(f"Customers processed: {report['customers_processed']}")

    for customer in report["customers"]:
        print(f"\n{customer['customer_id']}")

        for name, result in customer["comparisons"].items():
            print(f"  {name}")
            print(f"    Changes: {result['classification_summary']}")
            print(f"    Impacted items: {result['total_impacted_items']}")
            print(
                "    Unresolved references: "
                f"{len(result['unresolved_references'])}"
            )
            print(f"    Parse errors: {len(result['parse_errors'])}")

    print(f"\nReport saved to: {output_path}")


if __name__ == "__main__":
    main()
