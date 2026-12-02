import argparse
import json
import os
import tempfile
from pathlib import Path

from aml_upgrade.scanner.snapshot_scanner import (
    scan_snapshots,
    write_manifest,
)
from aml_upgrade.identity.report_runner import run_semantic_analysis
from aml_upgrade.identity.week2_reports import generate_week2_deliverables
from aml_upgrade.comparison.file_comparator import (
    generate_file_comparison_report,
    write_json_report,
)
from aml_upgrade.dependencies.dependency_analyzer import (
    analyze_dependencies,
)
from aml_upgrade.risk.risk_scorer import generate_risk_report
from aml_upgrade.validation.aml_validator import (
    generate_validation_report,
)
from aml_upgrade.merge.merge_runner import run_merge
from aml_upgrade.merge.ct_generator import run_ct_generation


def save_json(path, data):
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

        os.replace(temporary_path, path)

    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def _paths_overlap(first, second):
    """Return True if either path contains the other."""
    return (
        first == second
        or first in second.parents
        or second in first.parents
    )


def run_pipeline(
    input_root,
    report_dir,
    merge_dir,
    ct_output_dir="outputs/customer_target_pipeline",
):
    input_root = Path(input_root).resolve()
    report_dir = Path(report_dir).resolve()
    merge_dir = Path(merge_dir).resolve()
    ct_output_dir = Path(ct_output_dir).resolve()

    if not input_root.is_dir():
        raise FileNotFoundError(
            f"AML input directory not found: {input_root}"
        )

    destinations = {
        "reports": report_dir,
        "merge": merge_dir,
        "customer_target": ct_output_dir,
    }

    # All generated output must remain outside the original input snapshots.
    for name, destination in destinations.items():
        if _paths_overlap(input_root, destination):
            raise ValueError(
                f"The {name} output directory must remain separate "
                "from input_data."
            )

    # CT output must not overlap reports or merge artifacts.
    if _paths_overlap(ct_output_dir, report_dir):
        raise ValueError(
            "Customer Target output must not overlap the reports directory."
        )

    if _paths_overlap(ct_output_dir, merge_dir):
        raise ValueError(
            "Customer Target output must not overlap the merge directory."
        )

    report_dir.mkdir(parents=True, exist_ok=True)

    summary = {
        "pipeline": "Enterprise AML Upgrade Intelligence",
        "input_directory": str(input_root),
        "stages": {},
        "warnings": [],
    }

    print("\n========== AML UPGRADE PIPELINE ==========\n")

    # 1. Scan snapshots
    print("[1/9] Scanning AML snapshots...")

    manifest = scan_snapshots(input_root)

    manifest_path = write_manifest(
        manifest,
        report_dir / "input_manifest.json",
    )

    total_files = 0
    invalid_files = 0

    for customer in manifest.customers:
        for snapshot in customer.snapshots:
            total_files += len(snapshot.files)
            invalid_files += sum(
                not file.xml_valid for file in snapshot.files
            )

    summary["stages"]["scan"] = {
        "status": "completed",
        "run_id": manifest.run_id,
        "customers": len(manifest.customers),
        "xml_files": total_files,
        "invalid_xml_files": invalid_files,
        "report": str(manifest_path),
    }

    print(f"    Customers: {len(manifest.customers)}")
    print(f"    XML files: {total_files}")
    print(f"    Invalid XML files: {invalid_files}")

    if invalid_files:
        raise RuntimeError(
            "Pipeline stopped: invalid XML files were found during scanning."
        )

    # 2. File-level comparison
    print("\n[2/9] Comparing snapshot files...")

    file_report = generate_file_comparison_report(input_root)
    file_path = report_dir / "file_comparison_report.json"

    write_json_report(file_report, file_path)

    summary["stages"]["file_comparison"] = {
        "status": "completed",
        "customers": file_report["customers_processed"],
        "report": str(file_path),
    }

    # 3. Semantic comparison
    print("\n[3/9] Running semantic comparison...")

    semantic_path = report_dir / "semantic_comparison_report.json"

    semantic_report = run_semantic_analysis(
        input_root,
        semantic_path,
    )

    summary["stages"]["semantic_comparison"] = {
        "status": "completed",
        "total_identities": semantic_report.total_identities,
        "compared_identities": semantic_report.compared_identities,
        "report": str(semantic_path),
    }

    # 4. Dependency and impact analysis
    print("\n[4/9] Analyzing dependencies and impact...")

    dependency_report = analyze_dependencies(input_root)
    dependency_path = report_dir / "dependency_impact_report.json"

    save_json(dependency_path, dependency_report)

    summary["stages"]["dependency_analysis"] = {
        "status": "completed",
        "customers": dependency_report["customers_processed"],
        "report": str(dependency_path),
    }

    # 5. Risk assessment
    print("\n[5/9] Calculating upgrade risks...")

    risk_report = generate_risk_report(dependency_report)
    risk_path = report_dir / "risk_assessment_report.json"

    save_json(risk_path, risk_report)

    summary["stages"]["risk_assessment"] = {
        "status": "completed",
        "customers": risk_report["customers_processed"],
        "report": str(risk_path),
    }

    # 6. Structural validation
    print("\n[6/9] Validating AML snapshots...")

    validation_report = generate_validation_report(input_root)
    validation_path = report_dir / "validation_report.json"

    save_json(validation_path, validation_report)

    validation_failures = []
    validation_warnings = []

    for customer in validation_report["customers"]:
        for snapshot_name, result in customer["snapshots"].items():
            status = result.get("validation_status")

            if status in ("FAIL", "MISSING_SNAPSHOT"):
                validation_failures.append(
                    f"{customer['customer_id']}/{snapshot_name}: {status}"
                )

            elif status == "PASS_WITH_WARNINGS":
                validation_warnings.append(
                    f"{customer['customer_id']}/{snapshot_name}: "
                    "reference warnings require review"
                )

    summary["stages"]["validation"] = {
        "status": "completed",
        "failures": validation_failures,
        "warnings": validation_warnings,
        "report": str(validation_path),
    }

    summary["warnings"].extend(validation_failures)
    summary["warnings"].extend(validation_warnings)

    # 7. Conservative merge
    print("\n[7/9] Generating merge candidates and audit artifacts...")

    merge_result = run_merge(
        semantic_path,
        merge_dir,
    )

    summary["stages"]["merge"] = {
        "status": "completed",
        "output_directory": merge_result["output_dir"],
        "files_written": merge_result["files_written"],
        "summary": merge_result["summary"],
        "review_items": merge_result["review_items"],
        "conflicts": merge_result["conflicts"],
        "source_xml_modified": False,
        "aml_xml_generated": False,
    }

    # 8. Identity, rename/move and readable reports
    print("\n[8/9] Generating Week 2 reports...")

    week2_result = generate_week2_deliverables(
        input_root,
        report_dir,
    )

    summary["stages"]["week2_reports"] = {
        "status": "completed",
        **week2_result,
    }

    # 9. Customer Target generation
    print("\n[9/9] Generating Customer Target XML...")

    journal_path = merge_dir / "operation_journal.json"
    review_queue_path = merge_dir / "review_queue.json"

    ct_result = run_ct_generation(
        manifest_path,
        journal_path,
        review_queue_path,
        ct_output_dir,
    )

    summary["stages"]["customer_target_generation"] = {
        "status": "completed",
        **ct_result,
        "source_xml_modified": False,
        "deployment_ready": False,
    }

    # Save final pipeline summary
    summary_path = report_dir / "pipeline_summary.json"

    save_json(summary_path, summary)

    print("\n========== PIPELINE COMPLETED ==========")
    print(f"Customers processed: {len(manifest.customers)}")
    print(f"XML files scanned: {total_files}")
    print(f"Merge review items: {merge_result['review_items']}")
    print(f"Merge conflicts: {merge_result['conflicts']}")
    print(f"Validation findings: {len(summary['warnings'])}")

    print(
        "Identity records: "
        f"{week2_result['identity_records']}"
    )

    print(
        "Duplicate identity groups: "
        f"{week2_result['duplicate_groups']}"
    )

    print(
        "CT XML files generated: "
        f"{ct_result['xml_files_generated']}"
    )

    print(
        "CT status: "
        f"{ct_result['status']}"
    )

    print(f"\nSummary: {summary_path}")
    print(f"Merge artifacts: {merge_dir}")
    print(f"Week 2 reports: {report_dir}")
    print(f"Customer Target: {ct_output_dir}")

    return summary


def main():
    parser = argparse.ArgumentParser(
        description="Run the complete AML upgrade intelligence pipeline."
    )

    parser.add_argument(
        "--input-root",
        default="input_data",
        help="Directory containing customer AML snapshots.",
    )

    parser.add_argument(
        "--reports",
        default="reports",
        help="Directory for generated JSON reports.",
    )

    parser.add_argument(
        "--merge-output",
        default="outputs/merge_run",
        help="Directory for merge candidates and audit artifacts.",
    )

    parser.add_argument(
        "--ct-output",
        default="outputs/customer_target_pipeline",
        help="Directory for generated Customer Target XML.",
    )

    parser.add_argument(
        "--orchestrated",
        action="store_true",
        help="Run the pipeline using LangGraph with SQLite checkpointing.",
    )

    parser.add_argument(
        "--thread-id",
        default="aml-upgrade-default",
        help="LangGraph checkpoint thread ID. Use a new ID for a fresh run.",
    )

    parser.add_argument(
        "--checkpoint-db",
        default="outputs/checkpoints/aml_pipeline.sqlite",
        help="SQLite database used to persist LangGraph checkpoints.",
    )

    args = parser.parse_args()

    try:
        input_root = Path(args.input_root).expanduser()
        reports = Path(args.reports).expanduser()
        merge_output = Path(args.merge_output).expanduser()
        ct_output = Path(args.ct_output).expanduser()

        if args.orchestrated:
            from aml_upgrade.orchestration.graph import (
                run_orchestrated_pipeline,
            )

            run_orchestrated_pipeline(
                input_root=input_root,
                report_dir=reports,
                merge_dir=merge_output,
                ct_output_dir=ct_output,
                checkpoint_db=Path(args.checkpoint_db).expanduser(),
                thread_id=args.thread_id,
            )
        else:
            run_pipeline(
                input_root,
                reports,
                merge_output,
                ct_output,
            )

    except Exception as exc:
        parser.exit(
            1,
            f"\nAML pipeline failed: {type(exc).__name__}: {exc}\n",
        )

if __name__ == "__main__":
    main()
