from aml_upgrade.identity.week2_reports import (
    build_identity_report,
    build_change_report,
    build_support_matrix,
)


class FakeInventory:
    def model_dump(self, mode="json"):
        return {
            "records": [
                {"identity_key": "Form:1"},
                {"identity_key": "Form:1"},
                {"identity_key": "Property:2"},
            ],
            "query_records": [{"item_type": "Method"}],
            "duplicate_groups": [{"identity": "Form:1"}],
            "missing_identity_records": [],
        }


def test_identity_report_counts(monkeypatch):
    import aml_upgrade.identity.week2_reports as reports

    monkeypatch.setattr(
        reports, "build_identity_inventory", lambda root: FakeInventory()
    )

    result = build_identity_report("input_data")

    assert result["summary"]["total_identity_records"] == 3
    assert result["summary"]["unique_identity_keys"] == 2
    assert result["summary"]["duplicate_identity_groups"] == 1
    assert result["summary"]["query_records_excluded"] == 1


def test_support_matrix_documents_merge_limitation():
    matrix = build_support_matrix()

    assert "Relationships" in matrix
    assert "Three-way comparison" in matrix
    assert "Production AML XML generation" in matrix


def test_change_report_contains_semantic_and_file_changes():
    result = build_change_report(
        {
            "summary": {"total_identity_records": 3}
        },
        {
            "total_identities": 3,
            "compared_identities": 2,
            "classification_summary": {"vendor_only_change": 2},
        },
        {
            "customers": [{
                "customer_id": "Customer_1",
                "comparisons": {
                    "vendor_changes": {
                        "source_snapshot": "StandardSource",
                        "target_snapshot": "StandardTarget",
                        "classification_summary": {
                            "semantic_modified": 1
                        },
                    }
                },
            }]
        },
        {"summary": {"rename_candidates": 0}},
    )

    assert "vendor_only_change" in result
    assert "semantic_modified" in result
    assert "Customer_1" in result
    assert "Rename and move analysis" in result
