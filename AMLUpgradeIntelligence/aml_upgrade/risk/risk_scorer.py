import argparse
import json
import os
import tempfile
from pathlib import Path


WEIGHTS = {
    "deleted": 5,
    "modified": 3,
    "added": 2,
    "ambiguous": 4,
}

IMPACT_WEIGHT = 1


def classify_risk(score):
    if score >= 50:
        return "Critical"
    if score >= 10:
        return "High"
    if score >= 1:
        return "Medium"
    return "Low"


def score_comparison(comparison):
    summary = comparison.get("classification_summary", {})

    breakdown = {
        category: int(summary.get(category, 0))
        for category in WEIGHTS
    }

    change_score = sum(
        count * WEIGHTS[category]
        for category, count in breakdown.items()
    )

    impacted_count = int(comparison.get("total_impacted_items", 0))
    impact_score = min(10, impacted_count * IMPACT_WEIGHT)

    total_score = change_score + impact_score

    unresolved_count = len(
        comparison.get("unresolved_references", [])
    )
    parse_error_count = len(comparison.get("parse_errors", []))

    if parse_error_count:
        total_score += 50

    risk_level = classify_risk(total_score)

    recommendations = []

    if breakdown["deleted"]:
        recommendations.append(
            "Review deleted AML items and check dependent configurations."
        )

    if breakdown["modified"]:
        recommendations.append(
            "Review modified AML items and validate their changed properties."
        )

    if breakdown["added"]:
        recommendations.append(
            "Validate newly added AML items and their references."
        )

    if breakdown["ambiguous"]:
        recommendations.append(
            "Resolve ambiguous identities before approving the upgrade."
        )

    if impacted_count:
        recommendations.append(
            "Review impacted dependent items and perform regression testing."
        )

    if unresolved_count:
        recommendations.append(
            "Investigate unresolved references; some may be external system references."
        )

    if parse_error_count:
        recommendations.append(
            "Fix XML parsing errors before proceeding with the upgrade."
        )

    if not recommendations:
        recommendations.append(
            "No detected changes requiring additional review."
        )

    return {
        "source_snapshot": comparison.get("source_snapshot"),
        "target_snapshot": comparison.get("target_snapshot"),
        "risk_score": total_score,
        "risk_level": risk_level,
        "score_breakdown": {
            "change_score": change_score,
            "impact_score": impact_score,
            "parse_error_penalty": 50 if parse_error_count else 0,
        },
        "change_counts": breakdown,
        "impacted_items": impacted_count,
        "unresolved_reference_warnings": unresolved_count,
        "parse_errors": parse_error_count,
        "recommendations": recommendations,
    }


def generate_risk_report(dependency_report):
    customers = []

    for customer in dependency_report.get("customers", []):
        comparisons = {}

        for name, comparison in customer.get(
            "comparisons", {}
        ).items():
            comparisons[name] = score_comparison(comparison)

        customers.append({
            "customer_id": customer.get("customer_id"),
            "comparisons": comparisons,
        })

    return {
        "report_type": "AML Upgrade Risk Assessment",
        "method": {
            "deleted_item_weight": 5,
            "modified_item_weight": 3,
            "added_item_weight": 2,
            "ambiguous_identity_weight": 4,
            "impacted_dependency_weight": 1,
            "maximum_impact_score": 10,
            "parse_error_penalty": 50,
            "risk_thresholds": {
                "Low": "0",
                "Medium": "1-9",
                "High": "10-49",
                "Critical": "50 or more",
            },
            "note": (
                "Unresolved references are reported as warnings and "
                "are not automatically treated as broken dependencies."
            ),
        },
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
        description="Generate AML upgrade risk assessment."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("reports/dependency_impact_report.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("reports/risk_assessment_report.json"),
    )
    args = parser.parse_args()

    input_path = args.input.resolve()
    output_path = args.output.resolve()

    if not input_path.is_file():
        raise SystemExit(f"Dependency report not found: {input_path}")

    with input_path.open("r", encoding="utf-8") as file:
        dependency_report = json.load(file)

    report = generate_risk_report(dependency_report)
    write_report(report, output_path)

    print("AML risk assessment completed.")

    for customer in report["customers"]:
        print(f"\n{customer['customer_id']}")

        for name, result in customer["comparisons"].items():
            print(
                f"  {name}: {result['risk_level']} "
                f"(score: {result['risk_score']})"
            )

    print(f"\nReport saved to: {output_path}")


if __name__ == "__main__":
    main()
