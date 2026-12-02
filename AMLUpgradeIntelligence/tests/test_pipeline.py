import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import aml_upgrade.main as pipeline


def make_manifest():
    return SimpleNamespace(
        run_id="pipeline-test-run",
        customers=[
            SimpleNamespace(
                customer_id="Customer_1",
                snapshots=[
                    SimpleNamespace(
                        files=[
                            SimpleNamespace(xml_valid=True),
                            SimpleNamespace(xml_valid=True),
                        ]
                    )
                ],
            ),
            SimpleNamespace(
                customer_id="Customer_2",
                snapshots=[
                    SimpleNamespace(
                        files=[SimpleNamespace(xml_valid=True)]
                    )
                ],
            ),
        ],
    )


def test_pipeline_runs_all_nine_stages(tmp_path, monkeypatch):
    input_root = tmp_path / "input_data"
    input_root.mkdir()

    report_dir = tmp_path / "reports"
    merge_dir = tmp_path / "merge_run"
    ct_dir = tmp_path / "customer_target"

    calls = []
    manifest = make_manifest()
    ct_call = {}

    def fake_scan(path):
        calls.append("scan")
        return manifest

    def fake_write_manifest(value, path):
        calls.append("write_manifest")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")
        return path

    def fake_file_comparison(path):
        calls.append("file_comparison")
        return {"customers_processed": 2}

    def fake_write_json_report(report, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report), encoding="utf-8")

    def fake_semantic_analysis(source, output):
        calls.append("semantic_comparison")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("{}", encoding="utf-8")
        return SimpleNamespace(
            total_identities=113,
            compared_identities=110,
        )

    def fake_dependency_analysis(path):
        calls.append("dependency_analysis")
        return {"customers_processed": 2}

    def fake_risk_report(report):
        calls.append("risk_assessment")
        return {"customers_processed": 2}

    def fake_validation_report(path):
        calls.append("validation")
        return {
            "customers": [
                {
                    "customer_id": "Customer_1",
                    "snapshots": {
                        "StandardSource": {
                            "validation_status": "PASS"
                        }
                    },
                }
            ]
        }

    def fake_merge(semantic_path, output_dir):
        calls.append("merge")
        return {
            "output_dir": str(output_dir),
            "files_written": 5,
            "summary": {
                "input_records": 113,
                "generated_items": 110,
            },
            "review_items": 3,
            "conflicts": 0,
        }

    def fake_week2(input_path, output_path):
        calls.append("week2_reports")
        return {
            "identity_records": 370,
            "duplicate_groups": 6,
        }

    def fake_ct_generation(manifest_path, journal_path, review_path, output_dir):
        calls.append("customer_target_generation")
        ct_call.update(
            manifest=Path(manifest_path),
            journal=Path(journal_path),
            review=Path(review_path),
            output=Path(output_dir),
        )
        return {
            "output_dir": str(output_dir),
            "xml_files_generated": 10,
            "xml_files_validated": 10,
            "show_help_updates_applied": 34,
            "show_help_updates_skipped": 20,
            "permission_updates_applied": 1,
            "review_queue_items": 3,
            "status": "GENERATED_NOT_APPROVED",
        }

    monkeypatch.setattr(pipeline, "scan_snapshots", fake_scan)
    monkeypatch.setattr(pipeline, "write_manifest", fake_write_manifest)
    monkeypatch.setattr(
        pipeline,
        "generate_file_comparison_report",
        fake_file_comparison,
    )
    monkeypatch.setattr(
        pipeline,
        "write_json_report",
        fake_write_json_report,
    )
    monkeypatch.setattr(
        pipeline,
        "run_semantic_analysis",
        fake_semantic_analysis,
    )
    monkeypatch.setattr(
        pipeline,
        "analyze_dependencies",
        fake_dependency_analysis,
    )
    monkeypatch.setattr(
        pipeline,
        "generate_risk_report",
        fake_risk_report,
    )
    monkeypatch.setattr(
        pipeline,
        "generate_validation_report",
        fake_validation_report,
    )
    monkeypatch.setattr(pipeline, "run_merge", fake_merge)
    monkeypatch.setattr(
        pipeline,
        "generate_week2_deliverables",
        fake_week2,
    )
    monkeypatch.setattr(
        pipeline,
        "run_ct_generation",
        fake_ct_generation,
    )

    result = pipeline.run_pipeline(
        input_root,
        report_dir,
        merge_dir,
        ct_dir,
    )

    assert calls == [
        "scan",
        "write_manifest",
        "file_comparison",
        "semantic_comparison",
        "dependency_analysis",
        "risk_assessment",
        "validation",
        "merge",
        "week2_reports",
        "customer_target_generation",
    ]

    assert ct_call["manifest"] == report_dir / "input_manifest.json"
    assert ct_call["journal"] == merge_dir / "operation_journal.json"
    assert ct_call["review"] == merge_dir / "review_queue.json"
    assert ct_call["output"] == ct_dir

    ct_stage = result["stages"]["customer_target_generation"]
    assert ct_stage["status"] == "GENERATED_NOT_APPROVED"
    assert ct_stage["xml_files_generated"] == 10
    assert ct_stage["xml_files_validated"] == 10
    assert ct_stage["deployment_ready"] is False
    assert ct_stage["source_xml_modified"] is False

    summary_path = report_dir / "pipeline_summary.json"
    assert summary_path.is_file()

    saved_summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert "customer_target_generation" in saved_summary["stages"]


def test_pipeline_rejects_output_inside_input_directory(tmp_path, monkeypatch):
    input_root = tmp_path / "input_data"
    input_root.mkdir()

    def unexpected_scan(path):
        pytest.fail("Scanning must not start when output overlaps input data")

    monkeypatch.setattr(pipeline, "scan_snapshots", unexpected_scan)

    with pytest.raises(ValueError, match="separate from input_data"):
        pipeline.run_pipeline(
            input_root,
            input_root / "reports",
            tmp_path / "merge_run",
            tmp_path / "customer_target",
        )

