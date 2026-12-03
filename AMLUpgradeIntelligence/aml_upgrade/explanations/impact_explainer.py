from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections import Counter

from dotenv import load_dotenv
from pathlib import Path
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Report not found: {path}")

    with path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")

    return data


def index_customers(report: dict[str, Any]) -> dict[str, dict]:
    return {
        customer["customer_id"]: customer
        for customer in report.get("customers", [])
        if customer.get("customer_id")
    }


def explain_semantic_record(record: dict[str, Any]) -> dict[str, Any]:
    classification = record.get("classification", "unknown")
    customer_fields = record.get("customer_changed_fields", [])
    vendor_fields = record.get("vendor_changed_fields", [])
    conflicts = record.get("conflicting_fields", [])
    ambiguous = record.get("ambiguous_structure_paths", [])

    if conflicts:
        explanation = (
            f"{record.get('item_type', 'AML item')} "
            f"{record.get('item_id', '')} has conflicting changes "
            "that require manual reconciliation."
        )
    elif vendor_fields and customer_fields:
        explanation = (
            "Both customer and vendor changes were detected. "
            "Review the changed fields to ensure both sets of changes "
            "are preserved."
        )
    elif vendor_fields:
        explanation = (
            "Vendor-side changes were detected. Review the changed "
            "properties and their effect on customer configurations."
        )
    elif customer_fields:
        explanation = (
            "Customer-side customizations were detected. Ensure these "
            "customizations are preserved during the upgrade."
        )
    elif ambiguous:
        explanation = (
            "The AML structure contains ambiguous paths. "
            "Automatic reconciliation should be avoided until reviewed."
        )
    else:
        explanation = (
            f"The item was classified as '{classification}'. "
            "Review the classification and associated comparison data."
        )

    return {
        "identity_key": record.get("identity_key"),
        "item_type": record.get("item_type"),
        "item_id": record.get("item_id"),
        "classification": classification,
        "presence_classification": record.get("presence_classification"),
        "explanation": explanation,
        "customer_changed_fields": customer_fields,
        "vendor_changed_fields": vendor_fields,
        "conflicting_fields": conflicts,
        "ambiguous_structure_paths": ambiguous,
        "occurrences": {
            "standard_source": record.get("standard_source_occurrences", 0),
            "customer_source": record.get("customer_source_occurrences", 0),
            "standard_target": record.get("standard_target_occurrences", 0),
        },
    }


def explain_risk(comparison: dict[str, Any]) -> str:
    level = comparison.get("risk_level", "Unknown")
    score = comparison.get("risk_score", 0)
    counts = comparison.get("change_counts", {})
    breakdown = comparison.get("score_breakdown", {})

    explanation = (
        f"Risk is {level} with a score of {score}. "
        f"Change-related score: {breakdown.get('change_score', 0)}; "
        f"dependency impact score: {breakdown.get('impact_score', 0)}; "
        f"parse-error penalty: {breakdown.get('parse_error_penalty', 0)}. "
        f"Detected changes: {counts.get('deleted', 0)} deleted, "
        f"{counts.get('modified', 0)} modified, "
        f"{counts.get('added', 0)} added and "
        f"{counts.get('ambiguous', 0)} ambiguous."
    )

    if comparison.get("impacted_items", 0):
        explanation += (
            f" {comparison['impacted_items']} dependent items "
            "were identified for review."
        )

    if comparison.get("unresolved_reference_warnings", 0):
        explanation += (
            f" There are {comparison['unresolved_reference_warnings']} "
            "unresolved-reference warnings. These are warnings, not "
            "automatically confirmed broken dependencies."
        )

    if comparison.get("parse_errors", 0):
        explanation += (
            f" {comparison['parse_errors']} XML parsing errors "
            "were detected and must be resolved."
        )

    return explanation


def explain_validation(customer: dict[str, Any]) -> dict[str, Any]:
    snapshots = {}

    for snapshot_name, result in customer.get("snapshots", {}).items():
        duplicates = result.get("duplicate_identities", [])
        missing = result.get("missing_identity_records", [])
        unresolved = result.get("unresolved_reference_warnings", [])
        status = result.get("validation_status", "UNKNOWN")

        explanation = f"Validation status: {status}."

        if duplicates:
            explanation += (
                f" {len(duplicates)} duplicate identity groups "
                "were found. Resolve these before relying on "
                "automatic identity matching."
            )

        if missing:
            explanation += (
                f" {len(missing)} records have missing identity information."
            )

        if unresolved:
            explanation += (
                f" {len(unresolved)} unresolved-reference warnings "
                "require investigation. They are not necessarily "
                "broken references."
            )

        snapshots[snapshot_name] = {
            "validation_status": status,
            "duplicate_identity_count": len(duplicates),
            "duplicate_identities": duplicates,
            "missing_identity_count": len(missing),
            "missing_identity_records": missing,
            "unresolved_reference_warning_count": len(unresolved),
            "explanation": explanation,
        }

    return snapshots


def build_customer_explanation(
    customer_id: str,
    semantic_records: list[dict],
    dependency_customer: dict,
    risk_customer: dict,
    validation_customer: dict,
) -> dict[str, Any]:
    explained_records = [
        explain_semantic_record(record)
        for record in semantic_records
    ]

    classification_counts = dict(
        Counter(
            record.get("classification", "unknown")
            for record in semantic_records
        )
    )

    comparisons = {}

    for name, risk in risk_customer.get("comparisons", {}).items():
        dependency = dependency_customer.get(
            "comparisons", {}
        ).get(name, {})

        recommendations = list(risk.get("recommendations", []))
        validation_findings = []

        for snapshot, result in validation_customer.get(
            "snapshots", {}
        ).items():
            if result.get("duplicate_identities"):
                validation_findings.append(
                    f"Resolve duplicate identities in {snapshot}."
                )

            if result.get("missing_identity_records"):
                validation_findings.append(
                    f"Resolve missing identities in {snapshot}."
                )

        recommendations.extend(validation_findings)

        comparisons[name] = {
            "source_snapshot": risk.get("source_snapshot"),
            "target_snapshot": risk.get("target_snapshot"),
            "risk_score": risk.get("risk_score"),
            "risk_level": risk.get("risk_level"),
            "risk_explanation": explain_risk(risk),
            "change_counts": risk.get("change_counts", {}),
            "score_breakdown": risk.get("score_breakdown", {}),
            "changed_items": dependency.get("changed_items", []),
            "impacted_items": dependency.get("impacted_items", []),
            "total_impacted_items": dependency.get(
                "total_impacted_items", 0
            ),
            "unresolved_reference_warnings": risk.get(
                "unresolved_reference_warnings", 0
            ),
            "parse_errors": risk.get("parse_errors", 0),
            "recommendations": list(dict.fromkeys(recommendations)),
        }

    return {
        "customer_id": customer_id,
        "semantic_classification_counts": classification_counts,
        "semantic_records": explained_records,
        "comparisons": comparisons,
        "validation": explain_validation(validation_customer),
    }


def generate_explanation_report(
    semantic_report: dict,
    dependency_report: dict,
    risk_report: dict,
    validation_report: dict,
) -> dict[str, Any]:
    dependency_customers = index_customers(dependency_report)
    risk_customers = index_customers(risk_report)
    validation_customers = index_customers(validation_report)

    semantic_by_customer: dict[str, list[dict]] = {}

    for record in semantic_report.get("records", []):
        customer_id = record.get("customer_id")
        if customer_id:
            semantic_by_customer.setdefault(customer_id, []).append(record)

    customer_ids = sorted(
        set(dependency_customers)
        | set(risk_customers)
        | set(validation_customers)
        | set(semantic_by_customer)
    )

    customers = []

    for customer_id in customer_ids:
        customers.append(
            build_customer_explanation(
                customer_id,
                semantic_by_customer.get(customer_id, []),
                dependency_customers.get(customer_id, {}),
                risk_customers.get(customer_id, {}),
                validation_customers.get(customer_id, {}),
            )
        )

    # Always build deterministic explanations first. They remain available
    # even when Gemini is enabled or the Gemini request fails.
    report: dict[str, Any] = {
        "report_type": "AML Upgrade Impact Explanation",
        "schema_version": 1,
        "explanation_engine": "deterministic",
        "ai_generated": False,
        "fallback_available": True,
        "source_reports": {
            "semantic": "semantic_comparison_report.json",
            "dependency": "dependency_impact_report.json",
            "risk": "risk_assessment_report.json",
            "validation": "validation_report.json",
        },
        "customers_processed": len(customers),
        "total_semantic_records": sum(
            len(customer["semantic_records"])
            for customer in customers
        ),
        "customers": customers,
        "deployment_ready": False,
        "note": (
            "Explanations are generated from existing analysis reports. "
            "Risk scores are not recalculated. Unresolved references are "
            "warnings and are not automatically treated as broken."
        ),
    }

    requested_engine = os.getenv(
        "AML_EXPLANATION_ENGINE", "deterministic"
    ).strip().lower()

    # Deterministic mode is the default and requires no Gemini credentials.
    if requested_engine != "gemini":
        return report

    try:
        from aml_upgrade.explanations.gemini_provider import (
            generate_batch_explanations,
        )
    except Exception as exc:
        report["gemini_batches_succeeded"] = 0
        report["gemini_batches_failed"] = 0
        report["gemini_fallback_reason"] = type(exc).__name__
        return report

    batch_size = 20
    succeeded = 0
    failed = 0
    failure_types: set[str] = set()

    # Only these already-extracted analysis fields are sent to Gemini.
    # Raw AML/XML payloads and source documents are deliberately excluded.
    safe_fields = (
        "identity_key",
        "item_type",
        "item_id",
        "classification",
        "presence_classification",
        "customer_changed_fields",
        "vendor_changed_fields",
        "conflicting_fields",
        "ambiguous_structure_paths",
        "occurrences",
    )

    for customer in customers:
        records = customer.get("semantic_records", [])

        for start in range(0, len(records), batch_size):
            batch = records[start:start + batch_size]

            # record_index is local to this batch because the provider
            # validates and returns one explanation per batch record.
            safe_batch = [
                {
                    "record_index": index,
                    **{
                        field: record.get(field)
                        for field in safe_fields
                    },
                }
                for index, record in enumerate(batch)
            ]

            try:
                explanations = generate_batch_explanations(safe_batch)

                if len(explanations) != len(batch):
                    raise ValueError(
                        "Gemini returned an unexpected number of explanations."
                    )

                for record, explanation in zip(batch, explanations):
                    cleaned = explanation.strip()
                    if not cleaned:
                        raise ValueError(
                            "Gemini returned an empty explanation."
                        )
                    # Preserve the deterministic 'explanation' field and
                    # store the AI version separately for traceability.
                    record["ai_explanation"] = cleaned

                succeeded += 1

            except Exception as exc:
                # Never fail the report because of a provider/API problem.
                # Existing deterministic explanations remain untouched.
                failed += 1
                failure_types.add(type(exc).__name__)

    report["gemini_batches_succeeded"] = succeeded
    report["gemini_batches_failed"] = failed

    if succeeded:
        report["explanation_engine"] = "hybrid" if failed else "gemini"
        report["ai_generated"] = True

    if failed:
        report["gemini_fallback_reason"] = ", ".join(sorted(failure_types))

    return report


def write_report(report: dict, output_path: Path) -> None:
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
            json.dump(report, file, indent=2, ensure_ascii=False)
            file.write("\n")

        os.replace(temporary_path, output_path)

    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def main() -> None:
    # Load project .env only for CLI execution. Unit tests that call
    # generate_explanation_report() directly remain deterministic unless
    # AML_EXPLANATION_ENGINE is explicitly set in their environment.
    load_dotenv()

    parser = argparse.ArgumentParser(
        description=(
            "Generate AML upgrade impact explanations using deterministic "
            "rules, with optional Gemini enhancement."
        )
    )

    parser.add_argument(
        "--semantic",
        type=Path,
        default=Path("reports/semantic_comparison_report.json"),
    )
    parser.add_argument(
        "--dependency",
        type=Path,
        default=Path("reports/dependency_impact_report.json"),
    )
    parser.add_argument(
        "--risk",
        type=Path,
        default=Path("reports/risk_assessment_report.json"),
    )
    parser.add_argument(
        "--validation",
        type=Path,
        default=Path("reports/validation_report.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("reports/impact_explanation_report.json"),
    )

    args = parser.parse_args()

    report = generate_explanation_report(
        load_json(args.semantic),
        load_json(args.dependency),
        load_json(args.risk),
        load_json(args.validation),
    )

    write_report(report, args.output.resolve())

    print("AML impact explanations generated.")
    print(f"Customers processed: {report['customers_processed']}")
    print(f"Semantic records explained: {report['total_semantic_records']}")
    print(f"Explanation engine: {report['explanation_engine']}")
    print(f"AI-generated explanations: {report['ai_generated']}")
    if "gemini_batches_succeeded" in report:
        print(
            "Gemini batches: "
            f"{report['gemini_batches_succeeded']} succeeded, "
            f"{report['gemini_batches_failed']} failed"
        )
    if report.get("gemini_fallback_reason"):
        print(f"Gemini fallback: {report['gemini_fallback_reason']}")
    print(f"Report saved to: {args.output.resolve()}")


if __name__ == "__main__":
    main()
