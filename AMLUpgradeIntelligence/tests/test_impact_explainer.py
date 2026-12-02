
from aml_upgrade.explanations.impact_explainer import (
    build_customer_explanation,
    explain_risk,
    explain_semantic_record,
    explain_validation,
    generate_explanation_report,
)


def test_semantic_explanation_preserves_changed_fields():
    record = {
        "customer_id": "Customer_1",
        "identity_key": "Body:123",
        "item_type": "Body",
        "item_id": "123",
        "classification": "vendor_only_change",
        "presence_classification": "present_in_all",
        "customer_changed_fields": [],
        "vendor_changed_fields": ["fields.name"],
        "conflicting_fields": [],
        "ambiguous_structure_paths": [],
        "standard_source_occurrences": 1,
        "customer_source_occurrences": 1,
        "standard_target_occurrences": 1,
    }

    result = explain_semantic_record(record)

    assert result["classification"] == "vendor_only_change"
    assert result["vendor_changed_fields"] == ["fields.name"]
    assert "Vendor-side changes" in result["explanation"]


def test_risk_explanation_uses_existing_score_and_warnings():
    comparison = {
        "risk_score": 209,
        "risk_level": "Critical",
        "change_counts": {
            "deleted": 0,
            "modified": 64,
            "added": 0,
            "ambiguous": 2,
        },
        "score_breakdown": {
            "change_score": 200,
            "impact_score": 9,
            "parse_error_penalty": 0,
        },
        "impacted_items": 9,
        "unresolved_reference_warnings": 324,
        "parse_errors": 0,
    }

    result = explain_risk(comparison)

    assert "Critical" in result
    assert "209" in result
    assert "64 modified" in result
    assert "9 dependent items" in result
    assert "324 unresolved-reference warnings" in result
    assert "not automatically confirmed broken" in result


def test_validation_explanation_identifies_duplicate_groups():
    customer = {
        "snapshots": {
            "StandardSource": {
                "validation_status": "FAIL",
                "duplicate_identities": [
                    {"identity": "Field:123", "occurrences": 2}
                ],
                "missing_identity_records": [],
                "unresolved_reference_warnings": [],
            }
        }
    }

    result = explain_validation(customer)

    snapshot = result["StandardSource"]
    assert snapshot["validation_status"] == "FAIL"
    assert snapshot["duplicate_identity_count"] == 1
    assert "duplicate identity groups" in snapshot["explanation"]


def test_customer_explanation_preserves_dependency_information():
    result = build_customer_explanation(
        "Customer_1",
        [],
        {
            "comparisons": {
                "vendor_changes": {
                    "changed_items": ["Body:123"],
                    "impacted_items": ["Field:456"],
                    "total_impacted_items": 1,
                }
            }
        },
        {
            "comparisons": {
                "vendor_changes": {
                    "source_snapshot": "StandardSource",
                    "target_snapshot": "StandardTarget",
                    "risk_score": 209,
                    "risk_level": "Critical",
                    "change_counts": {"modified": 64},
                    "score_breakdown": {
                        "change_score": 200,
                        "impact_score": 9,
                        "parse_error_penalty": 0,
                    },
                    "impacted_items": 9,
                    "unresolved_reference_warnings": 324,
                    "parse_errors": 0,
                    "recommendations": ["Review impacted items."],
                }
            }
        },
        {"snapshots": {}},
    )

    comparison = result["comparisons"]["vendor_changes"]

    assert comparison["risk_score"] == 209
    assert comparison["changed_items"] == ["Body:123"]
    assert comparison["impacted_items"] == ["Field:456"]
    assert comparison["total_impacted_items"] == 1
    assert comparison["unresolved_reference_warnings"] == 324


def test_report_generation_combines_all_four_reports():
    semantic = {
        "records": [
            {
                "customer_id": "Customer_1",
                "identity_key": "Body:123",
                "item_type": "Body",
                "item_id": "123",
                "classification": "vendor_only_change",
                "presence_classification": "present_in_all",
                "customer_changed_fields": [],
                "vendor_changed_fields": ["fields.name"],
                "conflicting_fields": [],
                "ambiguous_structure_paths": [],
            }
        ]
    }

    dependency = {
        "customers": [
            {
                "customer_id": "Customer_1",
                "comparisons": {
                    "vendor_changes": {
                        "changed_items": ["Body:123"],
                        "impacted_items": ["Field:456"],
                        "total_impacted_items": 1,
                    }
                },
            }
        ]
    }

    risk = {
        "customers": [
            {
                "customer_id": "Customer_1",
                "comparisons": {
                    "vendor_changes": {
                        "source_snapshot": "StandardSource",
                        "target_snapshot": "StandardTarget",
                        "risk_score": 209,
                        "risk_level": "Critical",
                        "change_counts": {"modified": 64},
                        "score_breakdown": {
                            "change_score": 200,
                            "impact_score": 9,
                            "parse_error_penalty": 0,
                        },
                        "impacted_items": 9,
                        "unresolved_reference_warnings": 324,
                        "parse_errors": 0,
                        "recommendations": [],
                    }
                },
            }
        ]
    }

    validation = {
        "customers": [
            {
                "customer_id": "Customer_1",
                "snapshots": {},
            }
        ]
    }

    report = generate_explanation_report(
        semantic, dependency, risk, validation
    )

    assert report["customers_processed"] == 1
    assert report["total_semantic_records"] == 1
    assert report["ai_generated"] is False
    assert report["deployment_ready"] is False

    comparison = report["customers"][0]["comparisons"]["vendor_changes"]
    assert comparison["risk_score"] == 209
    assert comparison["risk_level"] == "Critical"
