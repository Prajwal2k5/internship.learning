
import json
from pathlib import Path

import pytest

from aml_upgrade.orchestration import graph as orchestration


def make_ct_state(tmp_path):
    input_root = tmp_path / "input"
    input_root.mkdir()

    report_dir = tmp_path / "reports"
    merge_dir = tmp_path / "merge"
    ct_dir = tmp_path / "customer_target"

    report_dir.mkdir()
    merge_dir.mkdir()

    manifest = report_dir / "input_manifest.json"
    journal = merge_dir / "operation_journal.json"
    review_queue = merge_dir / "review_queue.json"

    manifest.write_text('{"manifest": 1}', encoding="utf-8")
    journal.write_text('{"journal": 1}', encoding="utf-8")
    review_queue.write_text('{"items": []}', encoding="utf-8")

    return {
        "input_root": str(input_root),
        "report_dir": str(report_dir),
        "merge_dir": str(merge_dir),
        "ct_output_dir": str(ct_dir),
        "manifest_path": str(manifest),
        "journal_path": str(journal),
        "review_queue_path": str(review_queue),
        "stages": {},
        "warnings": [],
    }


def test_graph_contains_all_pipeline_nodes():
    graph = orchestration.build_pipeline_graph()

    expected = {
        "scan",
        "file_comparison",
        "semantic_comparison",
        "dependency_analysis",
        "risk_assessment",
        "validation",
        "merge",
        "week2_reports",
        "impact_explanations",
        "customer_target",
        "summary",
    }

    assert expected.issubset(set(graph.nodes))


def test_impact_explanation_node_uses_gemini_report_name(
    tmp_path,
    monkeypatch,
):
    state = make_ct_state(tmp_path)
    report_dir = Path(state["report_dir"])

    # Create the four source reports required by the node.
    source_reports = [
        "semantic_comparison_report.json",
        "dependency_impact_report.json",
        "risk_assessment_report.json",
        "validation_report.json",
    ]

    for name in source_reports:
        (report_dir / name).write_text(
            "{}",
            encoding="utf-8",
        )

    monkeypatch.setenv("AML_EXPLANATION_ENGINE", "gemini")

    fake_report = {
        "customers_processed": 2,
        "total_semantic_records": 113,
        "explanation_engine": "gemini",
        "ai_generated": True,
        "gemini_batches_succeeded": 6,
        "gemini_batches_failed": 0,
        "customers": [],
        "deployment_ready": False,
    }

    monkeypatch.setattr(
        orchestration,
        "generate_explanation_report",
        lambda *args, **kwargs: fake_report,
    )

    result = orchestration.impact_explanation_node(state)

    expected_path = (
        report_dir / "impact_explanation_report_gemini.json"
    )

    assert expected_path.is_file()
    assert result["explanation_path"] == str(expected_path)

    stage = result["stages"]["impact_explanations"]

    assert stage["status"] == "completed"
    assert stage["explanation_engine"] == "gemini"
    assert stage["ai_generated"] is True
    assert stage["semantic_records_explained"] == 113
    assert stage["gemini_batches_succeeded"] == 6
    assert stage["gemini_batches_failed"] == 0
    assert stage["deployment_ready"] is False


def test_ct_fingerprint_changes_when_input_changes(tmp_path):
    state = make_ct_state(tmp_path)

    paths = [
        Path(state["manifest_path"]),
        Path(state["journal_path"]),
        Path(state["review_queue_path"]),
    ]

    before = orchestration._ct_fingerprint(*paths)

    paths[1].write_text('{"journal": 2}', encoding="utf-8")
    after = orchestration._ct_fingerprint(*paths)

    assert before != after
    assert before["manifest_sha256"] == after["manifest_sha256"]
    assert before["journal_sha256"] != after["journal_sha256"]


def test_ct_generation_writes_recovery_marker(tmp_path, monkeypatch):
    state = make_ct_state(tmp_path)
    ct_dir = Path(state["ct_output_dir"])

    def fake_generator(manifest, journal, review_queue, output_dir):
        output_dir.mkdir(parents=True)
        report = {
            "generated_xml_files": ["one.xml", "two.xml"],
            "validated_xml_files": ["one.xml", "two.xml"],
            "show_help_update_count": 3,
            "show_help_updates_skipped": ["x", "y"],
            "permission_id_updates_applied": ["form-1"],
            "review_queue_count": 1,
            "status": "GENERATED_NOT_APPROVED",
            "deployment_ready": False,
        }
        (output_dir / "ct_generation_report.json").write_text(
            json.dumps(report),
            encoding="utf-8",
        )
        return {
            "output_dir": str(output_dir),
            "xml_files_generated": 2,
            "xml_files_validated": 2,
            "show_help_updates_applied": 3,
            "show_help_updates_skipped": 2,
            "permission_updates_applied": 1,
            "review_queue_items": 1,
            "status": "GENERATED_NOT_APPROVED",
        }

    monkeypatch.setattr(
        orchestration,
        "run_ct_generation",
        fake_generator,
    )

    result = orchestration.ct_node(state)
    marker = ct_dir.parent / f".{ct_dir.name}.orchestration.json"

    assert ct_dir.is_dir()
    assert marker.is_file()
    assert json.loads(marker.read_text(encoding="utf-8"))["status"] == "completed"
    assert result["stages"]["customer_target_generation"]["deployment_ready"] is False


def test_ct_node_reuses_published_output_after_interruption(
    tmp_path,
    monkeypatch,
):
    state = make_ct_state(tmp_path)
    ct_dir = Path(state["ct_output_dir"])
    ct_dir.mkdir()

    report = {
        "generated_xml_files": ["one.xml"],
        "validated_xml_files": ["one.xml"],
        "show_help_update_count": 2,
        "show_help_updates_skipped": [],
        "permission_id_updates_applied": [],
        "review_queue_count": 1,
        "status": "GENERATED_NOT_APPROVED",
        "deployment_ready": False,
    }
    (ct_dir / "ct_generation_report.json").write_text(
        json.dumps(report),
        encoding="utf-8",
    )

    fingerprint = orchestration._ct_fingerprint(
        Path(state["manifest_path"]),
        Path(state["journal_path"]),
        Path(state["review_queue_path"]),
    )
    marker = ct_dir.parent / f".{ct_dir.name}.orchestration.json"
    marker.write_text(
        json.dumps({
            "fingerprint": fingerprint,
            "status": "in_progress",
        }),
        encoding="utf-8",
    )

    def unexpected_generator(*args, **kwargs):
        pytest.fail("CT generation must not run again during recovery")

    monkeypatch.setattr(
        orchestration,
        "run_ct_generation",
        unexpected_generator,
    )

    result = orchestration.ct_node(state)
    stage = result["stages"]["customer_target_generation"]

    assert stage["reused_after_checkpoint_interruption"] is True
    assert stage["xml_files_generated"] == 1
    assert stage["deployment_ready"] is False


def test_ct_node_refuses_existing_output_without_marker(tmp_path):
    state = make_ct_state(tmp_path)
    ct_dir = Path(state["ct_output_dir"])
    ct_dir.mkdir()

    with pytest.raises(
        FileExistsError,
        match="without orchestration recovery metadata",
    ):
        orchestration.ct_node(state)


def test_ct_node_refuses_marker_for_different_inputs(tmp_path):
    state = make_ct_state(tmp_path)
    ct_dir = Path(state["ct_output_dir"])
    ct_dir.mkdir()

    marker = ct_dir.parent / f".{ct_dir.name}.orchestration.json"
    marker.write_text(
        json.dumps({
            "fingerprint": {"manifest_sha256": "wrong"},
            "status": "completed",
        }),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="does not match"):
        orchestration.ct_node(state)


def test_sqlite_checkpoint_resumes_from_interrupted_node(tmp_path):
    from typing import TypedDict

    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph

    class TestState(TypedDict, total=False):
        value: int
        completed: bool

    calls = []

    def first_node(state):
        calls.append("first")
        return {"value": state.get("value", 0) + 1}

    def second_node(state):
        calls.append("second")
        return {"completed": True}

    builder = StateGraph(TestState)
    builder.add_node("first", first_node)
    builder.add_node("second", second_node)
    builder.add_edge(START, "first")
    builder.add_edge("first", "second")
    builder.add_edge("second", END)

    database = tmp_path / "checkpoint.sqlite"
    config = {"configurable": {"thread_id": "resume-test"}}

    with SqliteSaver.from_conn_string(str(database)) as checkpointer:
        app = builder.compile(
            checkpointer=checkpointer,
            interrupt_before=["second"],
        )

        partial = app.invoke({"value": 0}, config=config)

        assert partial["value"] == 1
        assert calls == ["first"]

        checkpoint = app.get_state(config)
        assert checkpoint.next == ("second",)

        resumed = app.invoke(None, config=config)

        assert resumed["value"] == 1
        assert resumed["completed"] is True
        assert calls == ["first", "second"]
