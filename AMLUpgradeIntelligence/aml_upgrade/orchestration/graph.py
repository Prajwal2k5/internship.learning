
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, TypedDict

from dotenv import load_dotenv
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from aml_upgrade.scanner.snapshot_scanner import scan_snapshots, write_manifest
from aml_upgrade.comparison.file_comparator import (
    generate_file_comparison_report,
    write_json_report,
)
from aml_upgrade.identity.report_runner import run_semantic_analysis
from aml_upgrade.identity.week2_reports import generate_week2_deliverables
from aml_upgrade.dependencies.dependency_analyzer import analyze_dependencies
from aml_upgrade.risk.risk_scorer import generate_risk_report
from aml_upgrade.validation.aml_validator import generate_validation_report
from aml_upgrade.merge.merge_runner import run_merge
from aml_upgrade.merge.ct_generator import run_ct_generation
from aml_upgrade.explanations.impact_explainer import (
    generate_explanation_report,
    load_json,
    write_report,
)

from aml_upgrade.main import save_json, _paths_overlap


class PipelineState(TypedDict, total=False):
    input_root: str
    report_dir: str
    merge_dir: str
    ct_output_dir: str
    manifest_path: str
    semantic_path: str
    dependency_path: str
    journal_path: str
    review_queue_path: str
    explanation_path: str
    stages: dict[str, dict[str, Any]]
    warnings: list[str]
    total_files: int
    invalid_files: int
    final_summary: dict[str, Any]


def _paths(state: PipelineState) -> tuple[Path, Path, Path, Path]:
    return (
        Path(state["input_root"]).resolve(),
        Path(state["report_dir"]).resolve(),
        Path(state["merge_dir"]).resolve(),
        Path(state["ct_output_dir"]).resolve(),
    )


def _validate_paths(state: PipelineState) -> None:
    input_root, report_dir, merge_dir, ct_dir = _paths(state)

    if not input_root.is_dir():
        raise FileNotFoundError(
            f"AML input directory not found: {input_root}"
        )

    destinations = {
        "reports": report_dir,
        "merge": merge_dir,
        "customer_target": ct_dir,
    }

    for name, destination in destinations.items():
        if _paths_overlap(input_root, destination):
            raise ValueError(
                f"The {name} output directory must remain separate "
                "from input_data."
            )

    if _paths_overlap(ct_dir, report_dir):
        raise ValueError(
            "Customer Target output must not overlap reports."
        )

    if _paths_overlap(ct_dir, merge_dir):
        raise ValueError(
            "Customer Target output must not overlap merge artifacts."
        )


def _stage(
    state: PipelineState,
    name: str,
    result: dict[str, Any],
) -> dict:
    stages = dict(state.get("stages", {}))
    stages[name] = {"status": "completed", **result}
    return {"stages": stages}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()

    with path.open("rb") as source:
        for chunk in iter(
            lambda: source.read(1024 * 1024), b""
        ):
            digest.update(chunk)

    return digest.hexdigest()


def _ct_fingerprint(
    manifest_path: Path,
    journal_path: Path,
    review_queue_path: Path,
) -> dict[str, str]:
    return {
        "manifest_sha256": _sha256(manifest_path),
        "journal_sha256": _sha256(journal_path),
        "review_queue_sha256": _sha256(review_queue_path),
    }


def scan_node(state: PipelineState) -> dict:
    _validate_paths(state)

    input_root, report_dir, _, _ = _paths(state)
    report_dir.mkdir(parents=True, exist_ok=True)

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
                not item.xml_valid for item in snapshot.files
            )

    if invalid_files:
        raise RuntimeError(
            f"Pipeline stopped: {invalid_files} invalid XML files "
            "were found."
        )

    return {
        "manifest_path": str(manifest_path),
        "total_files": total_files,
        "invalid_files": invalid_files,
        **_stage(state, "scan", {
            "run_id": manifest.run_id,
            "customers": len(manifest.customers),
            "xml_files": total_files,
            "invalid_xml_files": invalid_files,
            "report": str(manifest_path),
        }),
    }


def file_comparison_node(state: PipelineState) -> dict:
    input_root, report_dir, _, _ = _paths(state)

    report = generate_file_comparison_report(input_root)
    path = report_dir / "file_comparison_report.json"
    write_json_report(report, path)

    return _stage(state, "file_comparison", {
        "customers": report["customers_processed"],
        "report": str(path),
    })


def semantic_node(state: PipelineState) -> dict:
    input_root, report_dir, _, _ = _paths(state)

    path = report_dir / "semantic_comparison_report.json"
    report = run_semantic_analysis(input_root, path)

    return {
        "semantic_path": str(path),
        **_stage(state, "semantic_comparison", {
            "total_identities": report.total_identities,
            "compared_identities": report.compared_identities,
            "report": str(path),
        }),
    }


def dependency_node(state: PipelineState) -> dict:
    input_root, report_dir, _, _ = _paths(state)

    report = analyze_dependencies(input_root)
    path = report_dir / "dependency_impact_report.json"
    save_json(path, report)

    return {
        "dependency_path": str(path),
        **_stage(state, "dependency_analysis", {
            "customers": report["customers_processed"],
            "report": str(path),
        }),
    }


def risk_node(state: PipelineState) -> dict:
    _, report_dir, _, _ = _paths(state)

    dependency_report = json.loads(
        Path(state["dependency_path"]).read_text(
            encoding="utf-8"
        )
    )

    report = generate_risk_report(dependency_report)
    path = report_dir / "risk_assessment_report.json"
    save_json(path, report)

    return _stage(state, "risk_assessment", {
        "customers": report["customers_processed"],
        "report": str(path),
    })


def validation_node(state: PipelineState) -> dict:
    input_root, report_dir, _, _ = _paths(state)

    report = generate_validation_report(input_root)
    path = report_dir / "validation_report.json"
    save_json(path, report)

    failures: list[str] = []
    warnings: list[str] = []

    for customer in report["customers"]:
        for snapshot_name, result in customer["snapshots"].items():
            status = result.get("validation_status")
            label = f"{customer['customer_id']}/{snapshot_name}"

            if status in ("FAIL", "MISSING_SNAPSHOT"):
                failures.append(f"{label}: {status}")

            elif status == "PASS_WITH_WARNINGS":
                warnings.append(
                    f"{label}: reference warnings require review"
                )

    return {
        "warnings": failures + warnings,
        **_stage(state, "validation", {
            "failures": failures,
            "warnings": warnings,
            "report": str(path),
        }),
    }


def merge_node(state: PipelineState) -> dict:
    _, _, merge_dir, _ = _paths(state)

    result = run_merge(state["semantic_path"], merge_dir)

    return {
        "journal_path": str(
            merge_dir / "operation_journal.json"
        ),
        "review_queue_path": str(
            merge_dir / "review_queue.json"
        ),
        **_stage(state, "merge", {
            "output_directory": result["output_dir"],
            "files_written": result["files_written"],
            "summary": result["summary"],
            "review_items": result["review_items"],
            "conflicts": result["conflicts"],
            "source_xml_modified": False,
            "aml_xml_generated": False,
        }),
    }


def week2_node(state: PipelineState) -> dict:
    input_root, report_dir, _, _ = _paths(state)

    result = generate_week2_deliverables(
        input_root,
        report_dir,
    )

    return _stage(state, "week2_reports", result)


def impact_explanation_node(state: PipelineState) -> dict:
    """
    Generate deterministic explanations with optional Gemini enhancement.

    Gemini explains existing analysis results only. It does not make
    risk, merge, approval, or deployment decisions.
    """
    # Load project environment variables before selecting the engine.
    load_dotenv()

    _, report_dir, _, _ = _paths(state)

    semantic_report = load_json(
        report_dir / "semantic_comparison_report.json"
    )
    dependency_report = load_json(
        report_dir / "dependency_impact_report.json"
    )
    risk_report = load_json(
        report_dir / "risk_assessment_report.json"
    )
    validation_report = load_json(
        report_dir / "validation_report.json"
    )

    report = generate_explanation_report(
        semantic_report,
        dependency_report,
        risk_report,
        validation_report,
    )

    requested_engine = os.getenv(
        "AML_EXPLANATION_ENGINE",
        "deterministic",
    ).strip().lower()

    if requested_engine == "gemini":
        output_name = "impact_explanation_report_gemini.json"
    else:
        output_name = "impact_explanation_report.json"

    output_path = report_dir / output_name
    write_report(report, output_path)

    stage_result: dict[str, Any] = {
        "customers_processed": report["customers_processed"],
        "semantic_records_explained": (
            report["total_semantic_records"]
        ),
        "explanation_engine": report["explanation_engine"],
        "ai_generated": report["ai_generated"],
        "report": str(output_path),
        "deployment_ready": False,
    }

    if "gemini_batches_succeeded" in report:
        stage_result["gemini_batches_succeeded"] = (
            report["gemini_batches_succeeded"]
        )
        stage_result["gemini_batches_failed"] = (
            report["gemini_batches_failed"]
        )

    if report.get("gemini_fallback_reason"):
        stage_result["gemini_fallback_reason"] = (
            report["gemini_fallback_reason"]
        )

    return {
        "explanation_path": str(output_path),
        **_stage(state, "impact_explanations", stage_result),
    }


def _atomic_json(
    path: Path,
    payload: dict[str, Any],
) -> None:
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
            json.dump(
                payload,
                file,
                indent=2,
                ensure_ascii=False,
            )
            file.write("\n")

        os.replace(temporary_path, path)

    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def ct_node(state: PipelineState) -> dict:
    _, _, _, ct_dir = _paths(state)

    manifest_path = Path(state["manifest_path"])
    journal_path = Path(state["journal_path"])
    review_queue_path = Path(state["review_queue_path"])

    fingerprint = _ct_fingerprint(
        manifest_path,
        journal_path,
        review_queue_path,
    )

    marker_path = (
        ct_dir.parent
        / f".{ct_dir.name}.orchestration.json"
    )

    if ct_dir.exists():
        if not marker_path.is_file():
            raise FileExistsError(
                "CT output already exists without orchestration "
                "recovery metadata. It will not be reused or "
                "overwritten. Choose a new CT output path."
            )

        marker = json.loads(
            marker_path.read_text(encoding="utf-8")
        )

        if marker.get("fingerprint") != fingerprint:
            raise RuntimeError(
                "Existing CT output does not match the current "
                "pipeline inputs. Choose a new CT output path."
            )

        if marker.get("status") not in (
            "in_progress",
            "completed",
        ):
            raise RuntimeError(
                "CT recovery metadata has an invalid status."
            )

        report_path = ct_dir / "ct_generation_report.json"

        if not report_path.is_file():
            raise RuntimeError(
                "CT output exists but its generation report is missing."
            )

        report = json.loads(
            report_path.read_text(encoding="utf-8")
        )

        if report.get("deployment_ready") is not False:
            raise RuntimeError(
                "Existing CT report has an unexpected approval state."
            )

        result = {
            "output_dir": str(ct_dir),
            "xml_files_generated": len(
                report.get("generated_xml_files", [])
            ),
            "xml_files_validated": len(
                report.get("validated_xml_files", [])
            ),
            "show_help_updates_applied": report.get(
                "show_help_update_count", 0
            ),
            "show_help_updates_skipped": len(
                report.get("show_help_updates_skipped", [])
            ),
            "permission_updates_applied": len(
                report.get("permission_id_updates_applied", [])
            ),
            "review_queue_items": report.get(
                "review_queue_count", 0
            ),
            "status": report.get(
                "status", "GENERATED_NOT_APPROVED"
            ),
            "reused_after_checkpoint_interruption": True,
        }

    else:
        marker_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        _atomic_json(marker_path, {
            "fingerprint": fingerprint,
            "status": "in_progress",
        })

        result = run_ct_generation(
            manifest_path,
            journal_path,
            review_queue_path,
            ct_dir,
        )

        _atomic_json(marker_path, {
            "fingerprint": fingerprint,
            "status": "completed",
        })

    return _stage(state, "customer_target_generation", {
        **result,
        "source_xml_modified": False,
        "deployment_ready": False,
    })


def summary_node(state: PipelineState) -> dict:
    _, report_dir, _, _ = _paths(state)

    stages = dict(state.get("stages", {}))

    summary = {
        "pipeline": "Enterprise AML Upgrade Intelligence",
        "input_directory": state["input_root"],
        "stages": stages,
        "warnings": state.get("warnings", []),
        "total_xml_files": state.get("total_files", 0),
        "invalid_xml_files": state.get("invalid_files", 0),
        "orchestration": "LangGraph with SQLite checkpoints",
        "deployment_ready": False,
    }

    summary_path = report_dir / "pipeline_summary.json"
    save_json(summary_path, summary)
    summary["summary_report"] = str(summary_path)

    print(
        "\n========== LANGGRAPH PIPELINE COMPLETED =========="
    )
    print(
        f"XML files scanned: {state.get('total_files', 0)}"
    )
    print(
        f"Validation findings: {len(state.get('warnings', []))}"
    )
    print(
        f"Customer Target: {state['ct_output_dir']}"
    )
    print("Deployment ready: No")
    print(f"Summary: {summary_path}")

    return {"final_summary": summary}


def build_pipeline_graph(checkpointer=None):
    graph = StateGraph(PipelineState)

    graph.add_node("scan", scan_node)
    graph.add_node("file_comparison", file_comparison_node)
    graph.add_node("semantic_comparison", semantic_node)
    graph.add_node("dependency_analysis", dependency_node)
    graph.add_node("risk_assessment", risk_node)
    graph.add_node("validation", validation_node)
    graph.add_node("merge", merge_node)
    graph.add_node("week2_reports", week2_node)
    graph.add_node(
        "impact_explanations",
        impact_explanation_node,
    )
    graph.add_node("customer_target", ct_node)
    graph.add_node("summary", summary_node)

    graph.add_edge(START, "scan")
    graph.add_edge("scan", "file_comparison")
    graph.add_edge("file_comparison", "semantic_comparison")
    graph.add_edge("semantic_comparison", "dependency_analysis")
    graph.add_edge("dependency_analysis", "risk_assessment")
    graph.add_edge("risk_assessment", "validation")
    graph.add_edge("validation", "merge")
    graph.add_edge("merge", "week2_reports")
    graph.add_edge("week2_reports", "impact_explanations")
    graph.add_edge("impact_explanations", "customer_target")
    graph.add_edge("customer_target", "summary")
    graph.add_edge("summary", END)

    return graph.compile(checkpointer=checkpointer)


def run_orchestrated_pipeline(
    input_root: str | Path,
    report_dir: str | Path,
    merge_dir: str | Path,
    ct_output_dir: str | Path,
    checkpoint_db: str | Path = (
        "outputs/checkpoints/aml_pipeline.sqlite"
    ),
    thread_id: str = "aml-upgrade-default",
) -> dict[str, Any]:

    # Load .env before the graph starts executing its nodes.
    load_dotenv()

    if not thread_id.strip():
        raise ValueError("thread_id must not be empty.")

    initial_state: PipelineState = {
        "input_root": str(Path(input_root).resolve()),
        "report_dir": str(Path(report_dir).resolve()),
        "merge_dir": str(Path(merge_dir).resolve()),
        "ct_output_dir": str(Path(ct_output_dir).resolve()),
        "stages": {},
        "warnings": [],
    }

    _validate_paths(initial_state)

    database_path = Path(checkpoint_db).resolve()
    database_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    config = {
        "configurable": {
            "thread_id": thread_id,
        }
    }

    with SqliteSaver.from_conn_string(
        str(database_path)
    ) as checkpointer:

        app = build_pipeline_graph(
            checkpointer=checkpointer
        )

        saved_state = app.get_state(config)

        if saved_state.values:
            for key in (
                "input_root",
                "report_dir",
                "merge_dir",
                "ct_output_dir",
            ):
                if (
                    saved_state.values.get(key)
                    != initial_state[key]
                ):
                    raise ValueError(
                        f"Checkpoint thread '{thread_id}' "
                        f"belongs to a different {key}. "
                        "Use a new thread_id."
                    )

            if not saved_state.next:
                if "final_summary" in saved_state.values:
                    return saved_state.values["final_summary"]

                raise RuntimeError(
                    "This checkpoint thread has no pending "
                    "graph node and no completed summary. "
                    "Use a new thread_id."
                )

            print(
                f"Resuming LangGraph thread '{thread_id}' "
                f"from node: {saved_state.next}"
            )

            result = app.invoke(None, config=config)

        else:
            print(
                f"Starting new LangGraph thread '{thread_id}'."
            )

            result = app.invoke(
                initial_state,
                config=config,
            )

    return result.get("final_summary", result)
