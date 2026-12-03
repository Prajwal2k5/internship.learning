
from types import SimpleNamespace

from aml_upgrade.validation import aml_validator


def make_item(item_type, item_id, action, fields=None, relationships=None):
    return SimpleNamespace(
        item_type=item_type,
        item_id=item_id,
        action=action,
        fields=fields or [],
        relationships=relationships or [],
    )


def make_field(reference=None, items=None, children=None):
    return SimpleNamespace(
        reference=reference,
        items=items or [],
        children=children or [],
    )


def make_reference(target_type, target_id):
    return SimpleNamespace(
        target_type=target_type,
        target_id=target_id,
    )


def validate_documents(tmp_path, monkeypatch, documents):
    snapshot_dir = tmp_path / "StandardSource"
    snapshot_dir.mkdir()

    for filename in documents:
        (snapshot_dir / filename).write_text("<AML/>", encoding="utf-8")

    def fake_parse(xml_file):
        return SimpleNamespace(items=documents[xml_file.name])

    monkeypatch.setattr(aml_validator, "parse_aml_file", fake_parse)
    return aml_validator.validate_snapshot(snapshot_dir)


def create_customer_package(tmp_path, monkeypatch, documents):
    input_root = tmp_path / "input_data"
    customer_dir = input_root / "Customer_1"
    document_index = {}

    for folder_name, files in documents.items():
        folder_dir = customer_dir / folder_name
        folder_dir.mkdir(parents=True, exist_ok=True)

        for filename, items in files.items():
            xml_file = folder_dir / filename
            xml_file.write_text("<AML/>", encoding="utf-8")

            relative_path = xml_file.relative_to(customer_dir).as_posix()
            document_index[relative_path] = items

    def fake_parse(xml_file):
        relative_path = xml_file.relative_to(customer_dir).as_posix()
        return SimpleNamespace(items=document_index[relative_path])

    monkeypatch.setattr(aml_validator, "parse_aml_file", fake_parse)
    return input_root


def test_same_file_add_edit_pair_is_reported_as_repeated_operation(
    tmp_path, monkeypatch
):
    field_add = make_item("Field", "field-123", "add")
    body = make_item("Body", "body-123", "add", relationships=[field_add])
    field_edit = make_item("Field", "field-123", "edit")

    result = validate_documents(
        tmp_path,
        monkeypatch,
        {"Activity Template.xml": [body, field_edit]},
    )

    assert result["unique_identity_count"] == 2
    assert result["identity_occurrence_count"] == 3
    assert result["duplicate_identities"] == []
    assert len(result["repeated_identity_operations"]) == 1
    assert result["repeated_identity_operations"][0]["identity"] == "Field:field-123"
    assert result["repeated_identity_operations"][0]["actions"] == ["add", "edit"]
    assert result["validation_status"] == "PASS"


def test_two_add_operations_with_same_identity_remain_duplicates(
    tmp_path, monkeypatch
):
    first = make_item("Field", "field-123", "add")
    second = make_item("Field", "field-123", "add")

    result = validate_documents(
        tmp_path,
        monkeypatch,
        {"Fields.xml": [first, second]},
    )

    assert result["duplicate_identities"] == [
        {"identity": "Field:field-123", "occurrences": 2}
    ]
    assert result["repeated_identity_operations"] == []
    assert result["validation_status"] == "FAIL"


def test_add_edit_pair_across_different_files_remains_duplicate(
    tmp_path, monkeypatch
):
    field_add = make_item("Field", "field-123", "add")
    field_edit = make_item("Field", "field-123", "edit")

    result = validate_documents(
        tmp_path,
        monkeypatch,
        {"Add.xml": [field_add], "Edit.xml": [field_edit]},
    )

    assert len(result["duplicate_identities"]) == 1
    assert result["repeated_identity_operations"] == []
    assert result["validation_status"] == "FAIL"


def test_unresolved_reference_warning_is_preserved(tmp_path, monkeypatch):
    reference = make_reference("Property", "missing-property")
    action = make_item(
        "Action",
        "action-123",
        "add",
        fields=[make_field(reference=reference)],
    )

    result = validate_documents(
        tmp_path,
        monkeypatch,
        {"Action.xml": [action]},
    )

    assert result["references_checked"] == 1
    assert len(result["unresolved_reference_warnings"]) == 1
    assert result["unresolved_reference_warnings"][0]["status"] == "not_found_in_snapshot"
    assert result["validation_status"] == "PASS_WITH_WARNINGS"


def test_reference_resolves_when_definition_exists_in_another_snapshot(
    tmp_path, monkeypatch
):
    reference = make_reference("Property", "property-123")
    action = make_item(
        "Action",
        "action-123",
        "add",
        fields=[make_field(reference=reference)],
    )
    property_definition = make_item("Property", "property-123", "add")

    input_root = create_customer_package(
        tmp_path,
        monkeypatch,
        {
            "StandardSource": {"Action.xml": [action]},
            "CustomerSource": {"Property.xml": [property_definition]},
        },
    )

    report = aml_validator.generate_validation_report(input_root)
    result = report["customers"][0]["snapshots"]["StandardSource"]
    resolved = result["resolved_references"][0]

    assert result["references_checked"] == 1
    assert len(result["resolved_references"]) == 1
    assert result["unresolved_reference_warnings"] == []
    assert resolved["classification"] == "SOURCE_ONLY"
    assert resolved["resolution_scope"] == "source_snapshots"
    assert result["validation_status"] == "PASS_WITH_WARNINGS"


def test_reference_remains_unresolved_when_absent_from_all_snapshots(
    tmp_path, monkeypatch
):
    reference = make_reference("Property", "missing-property")
    action = make_item(
        "Action",
        "action-123",
        "add",
        fields=[make_field(reference=reference)],
    )

    input_root = create_customer_package(
        tmp_path,
        monkeypatch,
        {
            "StandardSource": {"Action.xml": [action]},
            "CustomerSource": {},
            "StandardTarget": {},
        },
    )

    report = aml_validator.generate_validation_report(input_root)
    result = report["customers"][0]["snapshots"]["StandardSource"]

    assert result["resolved_references"] == []
    assert len(result["unresolved_reference_warnings"]) == 1
    assert result["unresolved_reference_warnings"][0]["classification"] == "UNRESOLVED_IN_PACKAGE"
    assert result["reference_resolution_summary"]["unresolved_in_package"] == 1
    assert result["validation_status"] == "PASS_WITH_WARNINGS"


def test_same_id_with_different_item_type_does_not_resolve_reference(
    tmp_path, monkeypatch
):
    reference = make_reference("Property", "shared-id-123")
    action = make_item(
        "Action",
        "action-123",
        "add",
        fields=[make_field(reference=reference)],
    )
    method_definition = make_item("Method", "shared-id-123", "add")

    input_root = create_customer_package(
        tmp_path,
        monkeypatch,
        {
            "StandardSource": {"Action.xml": [action]},
            "CustomerSource": {"Method.xml": [method_definition]},
            "StandardTarget": {},
        },
    )

    report = aml_validator.generate_validation_report(input_root)
    result = report["customers"][0]["snapshots"]["StandardSource"]

    assert result["resolved_references"] == []
    assert len(result["unresolved_reference_warnings"]) == 1
    assert result["unresolved_reference_warnings"][0]["target_type"] == "Property"
    assert result["unresolved_reference_warnings"][0]["classification"] == "UNRESOLVED_IN_PACKAGE"


def test_missing_reference_is_not_automatically_classified_as_external(
    tmp_path, monkeypatch
):
    reference = make_reference("Permission", "external-candidate-123")
    action = make_item(
        "Action",
        "action-123",
        "add",
        fields=[make_field(reference=reference)],
    )

    input_root = create_customer_package(
        tmp_path,
        monkeypatch,
        {"StandardSource": {"Action.xml": [action]}},
    )

    report = aml_validator.generate_validation_report(input_root)
    result = report["customers"][0]["snapshots"]["StandardSource"]

    warning = result["unresolved_reference_warnings"][0]
    summary = result["reference_resolution_summary"]

    assert warning["classification"] == "UNRESOLVED_IN_PACKAGE"
    assert summary["external_dependency_unverified"] == 0
    assert warning["classification"] != "EXTERNAL_DEPENDENCY_UNVERIFIED"


def test_duplicate_and_repeated_operation_detection_remain_unchanged(
    tmp_path, monkeypatch
):
    field_add = make_item("Field", "field-123", "add")
    field_edit = make_item("Field", "field-123", "edit")
    duplicate_first = make_item("Property", "property-123", "add")
    duplicate_second = make_item("Property", "property-123", "add")

    result = validate_documents(
        tmp_path,
        monkeypatch,
        {
            "Activity.xml": [
                field_add,
                field_edit,
                duplicate_first,
                duplicate_second,
            ],
        },
    )

    assert len(result["repeated_identity_operations"]) == 1
    assert result["repeated_identity_operations"][0]["identity"] == "Field:field-123"
    assert result["duplicate_identities"] == [
        {"identity": "Property:property-123", "occurrences": 2}
    ]
    assert result["validation_status"] == "FAIL"


def test_reference_resolves_when_definition_exists_in_standard_target(
    tmp_path, monkeypatch
):
    reference = make_reference("Property", "property-123")
    action = make_item(
        "Action",
        "action-123",
        "add",
        fields=[make_field(reference=reference)],
    )
    property_definition = make_item("Property", "property-123", "add")

    input_root = create_customer_package(
        tmp_path,
        monkeypatch,
        {
            "StandardSource": {"Action.xml": [action]},
            "CustomerSource": {},
            "StandardTarget": {"Property.xml": [property_definition]},
        },
    )

    report = aml_validator.generate_validation_report(input_root)
    result = report["customers"][0]["snapshots"]["StandardSource"]
    resolved = result["resolved_references"][0]

    assert resolved["classification"] == "RESOLVED_IN_TARGET"
    assert resolved["resolution_scope"] == "StandardTarget"
    assert result["reference_resolution_summary"]["resolved_in_target"] == 1
    assert result["unresolved_reference_warnings"] == []


def test_reference_resolves_in_extra_package_xml(tmp_path, monkeypatch):
    reference = make_reference("Permission", "permission-123")
    action = make_item(
        "Action",
        "action-123",
        "add",
        fields=[make_field(reference=reference)],
    )
    permission_definition = make_item("Permission", "permission-123", "add")

    input_root = create_customer_package(
        tmp_path,
        monkeypatch,
        {
            "StandardSource": {"Action.xml": [action]},
            "CustomerSource": {},
            "StandardTarget": {},
            "PackageExtras": {"System.xml": [permission_definition]},
        },
    )

    report = aml_validator.generate_validation_report(input_root)
    result = report["customers"][0]["snapshots"]["StandardSource"]
    resolved = result["resolved_references"][0]

    assert resolved["classification"] == "RESOLVED_IN_PACKAGE"
    assert resolved["resolution_scope"] == "customer_package"
    assert result["reference_resolution_summary"]["resolved_in_package"] == 1


def test_property_reference_explains_missing_export_definition(
    tmp_path, monkeypatch
):
    reference = make_reference("Property", "missing-property")

    action = make_item(
        "Action",
        "action-123",
        "add",
        fields=[make_field(reference=reference)],
    )

    property_query = make_item(
        "Property",
        None,
        "get",
    )

    input_root = create_customer_package(
        tmp_path,
        monkeypatch,
        {
            "StandardSource": {
                "Action.xml": [action],
            },
            "CustomerSource": {
                "Property.xml": [property_query],
            },
            "StandardTarget": {},
        },
    )

    report = aml_validator.generate_validation_report(input_root)

    result = report["customers"][0]["snapshots"]["StandardSource"]
    warning = result["unresolved_reference_warnings"][0]

    assert warning["classification"] == "UNRESOLVED_IN_PACKAGE"
    assert warning["target_type"] == "Property"
    assert "No full Property definition" in warning["resolution_note"]
    assert "does not establish whether the Property exists" in warning["resolution_note"]

    customer_source = report["customers"][0]["snapshots"]["CustomerSource"]

    assert len(customer_source["query_items_excluded"]) == 1


def test_unresolved_references_are_counted_by_type(
    tmp_path, monkeypatch
):
    action = make_item(
        "Action",
        "action-123",
        "add",
        fields=[
            make_field(
                reference=make_reference(
                    "Property", "missing-property-1"
                )
            ),
            make_field(
                reference=make_reference(
                    "Property", "missing-property-2"
                )
            ),
            make_field(
                reference=make_reference(
                    "Permission", "missing-permission"
                )
            ),
            make_field(
                reference=make_reference(
                    None, "unknown-target"
                )
            ),
        ],
    )

    result = validate_documents(
        tmp_path,
        monkeypatch,
        {"Action.xml": [action]},
    )

    summary = result["reference_resolution_summary"]

    assert summary["unresolved_in_package"] == 4
    assert summary["unresolved_reference_counts_by_type"] == {
        "Permission": 1,
        "Property": 2,
        "UNKNOWN": 1,
    }

    assert sum(
        summary["unresolved_reference_counts_by_type"].values()
    ) == len(result["unresolved_reference_warnings"])


def test_unresolved_reference_type_counts_are_empty_when_no_warnings(
    tmp_path, monkeypatch
):
    action = make_item(
        "Action",
        "action-123",
        "add",
    )

    result = validate_documents(
        tmp_path,
        monkeypatch,
        {"Action.xml": [action]},
    )

    summary = result["reference_resolution_summary"]

    assert summary["unresolved_in_package"] == 0
    assert summary["unresolved_reference_counts_by_type"] == {}
    assert result["validation_status"] == "PASS"
