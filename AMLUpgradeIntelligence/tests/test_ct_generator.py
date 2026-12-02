import hashlib
import json
from pathlib import Path

import pytest
from lxml import etree

from aml_upgrade.merge.ct_generator import run_ct_generation


FORM_ID = "0F5007E134334E8AAB917254CBC5E8FE"
OLD_PERMISSION = "49D3E3F02E1E4CA49D19EBE53ECD4F09"
NEW_PERMISSION = "E902B143591F448F868487447D926B25"
FIELD_ID = "11111111111111111111111111111111"


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _xml(customer_id, snapshot, include_help=False):
    field = f"""
    <Item type="Field" id="{FIELD_ID}">
      <name>Test Field</name>
      {"<show_help>1</show_help>" if include_help else ""}
      <sort_order>1</sort_order>
    </Item>
    """

    permission = ""

    if customer_id == "Customer_1":
        value = (
            NEW_PERMISSION
            if snapshot == "StandardTarget"
            else OLD_PERMISSION
        )

        keyed_name = (
            "System Item"
            if snapshot == "StandardTarget"
            else OLD_PERMISSION
        )

        permission = f"""
        <Item type="Form" id="{FORM_ID}">
          <permission_id
              keyed_name="{keyed_name}"
              type="Permission">{value}</permission_id>
        </Item>
        """

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f"<AML>{field}{permission}</AML>\n"
    )


def _create_fixture(tmp_path):
    input_root = tmp_path / "input_data"
    customers = []

    for customer_id, filename in (
        ("Customer_1", "Action.xml"),
        ("Customer_2", "Command.xml"),
    ):
        snapshots = []

        for snapshot in (
            "StandardSource",
            "CustomerSource",
            "StandardTarget",
        ):
            include_help = snapshot == "StandardTarget"

            if customer_id == "Customer_2":
                include_help = True

            relative = (
                Path(customer_id)
                / snapshot
                / filename
            )

            source = input_root / relative
            source.parent.mkdir(parents=True, exist_ok=True)

            source.write_text(
                _xml(customer_id, snapshot, include_help),
                encoding="utf-8",
            )

            snapshots.append({
                "snapshot_name": snapshot,
                "directory_present": True,
                "files": [{
                    "customer_id": customer_id,
                    "snapshot_name": snapshot,
                    "relative_path": relative.as_posix(),
                    "file_name": filename,
                    "sha256": _sha256(source),
                    "xml_valid": True,
                    "root_element": "AML",
                }],
            })

        customers.append({
            "customer_id": customer_id,
            "snapshots": snapshots,
        })

    manifest_path = tmp_path / "input_manifest.json"

    manifest_path.write_text(
        json.dumps({
            "schema_version": "1",
            "input_root": str(input_root),
            "customers": customers,
        }),
        encoding="utf-8",
    )

    journal_path = tmp_path / "operation_journal.json"

    journal_path.write_text(
        json.dumps({
            "operations": [{
                "customer_id": "Customer_1",
                "identity_key": f"Field:{FIELD_ID}",
                "operation": "apply_vendor_change",
                "path": "$.fields.show_help.value",
                "reason": "Verified vendor addition",
            }],
        }),
        encoding="utf-8",
    )

    review_items = [{
        "customer_id": "Customer_2",
        "identity_key": "Field:REVIEW",
        "classification": "vendor_only_addition",
    }]

    review_path = tmp_path / "review_queue.json"

    review_path.write_text(
        json.dumps({"items": review_items}),
        encoding="utf-8",
    )

    return (
        input_root,
        manifest_path,
        journal_path,
        review_path,
        review_items,
    )


def test_ct_generation_applies_verified_changes_and_preserves_sources(
    tmp_path,
):
    (
        input_root,
        manifest,
        journal,
        review,
        review_items,
    ) = _create_fixture(tmp_path)

    output = tmp_path / "customer_target"

    # Capture original hashes before CT generation.
    original_hashes = {
        path.relative_to(input_root): _sha256(path)
        for path in input_root.rglob("*.xml")
    }

    result = run_ct_generation(
        manifest,
        journal,
        review,
        output,
    )

    assert result["xml_files_generated"] == 2
    assert result["xml_files_validated"] == 2
    assert result["show_help_updates_applied"] == 1
    assert result["permission_updates_applied"] == 1
    assert result["review_queue_items"] == 1
    assert result["status"] == "GENERATED_NOT_APPROVED"

    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
    )

    # Verify Customer 1 show_help update.
    c1_path = (
        output
        / "Customer_1"
        / "CustomerTarget"
        / "Action.xml"
    )

    c1 = etree.parse(str(c1_path), parser).getroot()

    field = c1.xpath(
        ".//Item[@type='Field' and @id=$item_id]",
        item_id=FIELD_ID,
    )

    assert len(field) == 1
    assert field[0].findtext("show_help") == "1"

    # Verify Customer 1 permission update.
    permission = c1.xpath(
        ".//Item[@type='Form' and @id=$form_id]/permission_id",
        form_id=FORM_ID,
    )

    assert len(permission) == 1
    assert permission[0].text == NEW_PERMISSION
    assert permission[0].get("keyed_name") == "System Item"

    # Verify Customer 2 does not require the Customer 1 Form.
    c2_path = (
        output
        / "Customer_2"
        / "CustomerTarget"
        / "Command.xml"
    )

    c2 = etree.parse(str(c2_path), parser).getroot()

    c2_field = c2.xpath(
        ".//Item[@type='Field' and @id=$item_id]",
        item_id=FIELD_ID,
    )

    assert len(c2_field) == 1
    assert c2_field[0].findtext("show_help") == "1"

    assert not c2.xpath(
        ".//Item[@type='Form' and @id=$form_id]",
        form_id=FORM_ID,
    )

    # Verify unresolved review items are preserved.
    saved_review = json.loads(
        (output / "review_queue.json").read_text(
            encoding="utf-8"
        )
    )

    assert saved_review["items"] == review_items

    # Verify every original XML file remains byte-for-byte unchanged.
    for relative_path, expected_hash in original_hashes.items():
        source_path = input_root / relative_path

        assert source_path.exists()
        assert _sha256(source_path) == expected_hash


def test_ct_generation_refuses_existing_output(tmp_path):
    (
        input_root,
        manifest,
        journal,
        review,
        _,
    ) = _create_fixture(tmp_path)

    output = tmp_path / "customer_target"
    output.mkdir()

    with pytest.raises(FileExistsError):
        run_ct_generation(
            manifest,
            journal,
            review,
            output,
        )


def test_ct_generation_rejects_source_hash_mismatch(tmp_path):
    (
        input_root,
        manifest,
        journal,
        review,
        _,
    ) = _create_fixture(tmp_path)

    source = (
        input_root
        / "Customer_1"
        / "CustomerSource"
        / "Action.xml"
    )

    source.write_text("<AML/>", encoding="utf-8")

    with pytest.raises(
        ValueError,
        match="Source hash mismatch",
    ):
        run_ct_generation(
            manifest,
            journal,
            review,
            tmp_path / "customer_target",
        )

    assert not (
        tmp_path / "customer_target"
    ).exists()
def test_ct_dry_run_previews_changes_without_publishing_output(tmp_path):
    from aml_upgrade.merge.ct_safety import run_ct_dry_run

    (
        input_root,
        manifest,
        journal,
        review,
        _,
    ) = _create_fixture(tmp_path)

    original_hashes = {
        path.relative_to(input_root): _sha256(path)
        for path in input_root.rglob("*.xml")
    }

    result = run_ct_dry_run(manifest, journal, review)

    assert result["status"] == "DRY_RUN_COMPLETED"
    assert result["dry_run"] is True
    assert result["output_published"] is False
    assert result["temporary_output_deleted"] is True
    assert result["xml_files_previewed"] == 2
    assert result["xml_files_validated"] == 2
    assert result["show_help_updates_previewed"] == 1
    assert result["permission_updates_previewed"] == 1
    assert result["review_queue_items"] == 1
    assert result["deployment_ready"] is False

    for relative_path, expected_hash in original_hashes.items():
        assert _sha256(input_root / relative_path) == expected_hash

    assert not (tmp_path / "customer_target").exists()


def test_ct_backup_and_rollback_restore_original_files(tmp_path):
    from aml_upgrade.merge.ct_safety import (
        create_ct_backup,
        restore_ct_backup,
    )

    ct_dir = tmp_path / "customer_target"
    ct_dir.mkdir()
    xml_file = ct_dir / "Customer_1" / "CustomerTarget" / "Action.xml"
    xml_file.parent.mkdir(parents=True)
    xml_file.write_text("<AML><Item id='original'/></AML>", encoding="utf-8")
    report_file = ct_dir / "ct_generation_report.json"
    report_file.write_text('{"status":"GENERATED_NOT_APPROVED"}', encoding="utf-8")

    original_xml = xml_file.read_bytes()
    original_report = report_file.read_bytes()

    backup_dir = tmp_path / "ct_backup"
    backup_result = create_ct_backup(ct_dir, backup_dir)

    assert backup_result["status"] == "BACKUP_CREATED"
    assert backup_result["files_backed_up"] == 2

    # Simulate a later CT modification.
    xml_file.write_text("<AML><Item id='modified'/></AML>", encoding="utf-8")
    (ct_dir / "extra.txt").write_text("unexpected", encoding="utf-8")

    recovery_dir = tmp_path / "recovery_backup"
    result = restore_ct_backup(backup_dir, recovery_dir)

    assert result["status"] == "ROLLBACK_COMPLETED"
    assert result["files_restored"] == 2
    assert xml_file.read_bytes() == original_xml
    assert report_file.read_bytes() == original_report
    assert not (ct_dir / "extra.txt").exists()

    # The pre-rollback CT must remain available in the recovery backup.
    recovery_payload = recovery_dir / "payload"
    recovered_xml = (
        recovery_payload
        / "Customer_1"
        / "CustomerTarget"
        / "Action.xml"
    )
    assert b"modified" in recovered_xml.read_bytes()
    assert (recovery_payload / "extra.txt").read_text(encoding="utf-8") == "unexpected"


def test_ct_rollback_rejects_tampered_backup_without_changing_ct(tmp_path):
    from aml_upgrade.merge.ct_safety import (
        create_ct_backup,
        restore_ct_backup,
    )

    ct_dir = tmp_path / "customer_target"
    ct_dir.mkdir()
    xml_file = ct_dir / "Action.xml"
    xml_file.write_text("<AML><Item id='current'/></AML>", encoding="utf-8")
    original_current = xml_file.read_bytes()

    backup_dir = tmp_path / "ct_backup"
    create_ct_backup(ct_dir, backup_dir)

    backup_xml = backup_dir / "payload" / "Action.xml"
    backup_xml.write_text("<AML><Item id='changed'/></AML>", encoding="utf-8")

    with pytest.raises(ValueError, match="hash mismatch"):
        restore_ct_backup(
            backup_dir,
            tmp_path / "recovery_backup",
        )

    assert xml_file.read_bytes() == original_current
    assert not (tmp_path / "recovery_backup").exists()


def test_ct_backup_refuses_existing_backup_directory(tmp_path):
    from aml_upgrade.merge.ct_safety import create_ct_backup

    ct_dir = tmp_path / "customer_target"
    ct_dir.mkdir()
    (ct_dir / "Action.xml").write_text("<AML/>", encoding="utf-8")

    backup_dir = tmp_path / "ct_backup"
    backup_dir.mkdir()

    with pytest.raises(FileExistsError):
        create_ct_backup(ct_dir, backup_dir)
