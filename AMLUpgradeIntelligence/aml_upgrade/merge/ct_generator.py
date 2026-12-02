from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from lxml import etree


PARSER_OPTIONS = {
    "strip_cdata": False,
    "remove_blank_text": False,
    "resolve_entities": False,
    "no_network": True,
    "load_dtd": False,
    "recover": False,
}

BLOCKED_FILES = {"Alias.xml", "Activity Template.xml"}

PERMISSION_FORM_ID = "0F5007E134334E8AAB917254CBC5E8FE"
OLD_PERMISSION_ID = "49D3E3F02E1E4CA49D19EBE53ECD4F09"
NEW_PERMISSION_ID = "E902B143591F448F868487447D926B25"
NEW_PERMISSION_NAME = "System Item"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Required JSON file not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_xml(path: Path) -> etree._ElementTree:
    tree = etree.parse(str(path), etree.XMLParser(**PARSER_OPTIONS))
    if tree.docinfo.doctype:
        raise ValueError(f"DOCTYPE is not allowed: {path}")
    if etree.QName(tree.getroot()).localname != "AML":
        raise ValueError(f"Unexpected XML root in {path}")
    return tree


def _write_xml(tree: etree._ElementTree, destination: Path) -> None:
    info = tree.docinfo
    original = etree.tostring(tree, encoding="UTF-8")
    has_declaration = original.lstrip().startswith(b"<?xml")

    data = etree.tostring(
        tree,
        encoding=info.encoding or "UTF-8",
        xml_declaration=has_declaration,
        standalone=info.standalone,
        pretty_print=False,
    )
    destination.write_bytes(data)


def _local_name(element: etree._Element) -> str:
    return etree.QName(element).localname


def _find_item(
    documents: dict[str, etree._ElementTree],
    item_type: str,
    item_id: str,
) -> list[tuple[str, etree._Element]]:
    found = []
    for filename, tree in documents.items():
        matches = tree.xpath(
            "//*[local-name()='Item' and @type=$item_type and @id=$item_id]",
            item_type=item_type,
            item_id=item_id,
        )
        found.extend((filename, item) for item in matches)
    return found


def _find_child(item: etree._Element, child_name: str) -> list[etree._Element]:
    return [
        child for child in item
        if isinstance(child.tag, str) and _local_name(child) == child_name
    ]


def _field_child_names(item: etree._Element) -> list[str]:
    return [
        _local_name(child)
        for child in item
        if isinstance(child.tag, str) and _local_name(child) != "show_help"
    ]


def _snapshot_files(customer: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    result = {}
    for snapshot in customer.get("snapshots", []):
        name = snapshot["snapshot_name"]
        result[name] = {
            file["file_name"]: file
            for file in snapshot.get("files", [])
        }
    return result


def run_ct_generation(
    manifest_path: str | Path,
    journal_path: str | Path,
    review_queue_path: str | Path,
    output_dir: str | Path,
) -> dict[str, Any]:
    manifest_path = Path(manifest_path).resolve()
    journal_path = Path(journal_path).resolve()
    review_queue_path = Path(review_queue_path).resolve()
    destination = Path(output_dir).resolve()

    if destination.exists():
        raise FileExistsError(
            f"CT output already exists; choose a new output directory: {destination}"
        )

    manifest = _load_json(manifest_path)
    journal = _load_json(journal_path)
    existing_review = _load_json(review_queue_path)

    input_root = Path(manifest["input_root"]).resolve()
    if not input_root.is_dir():
        raise FileNotFoundError(f"Input root not found: {input_root}")

    operations = journal.get("operations", [])
    show_help_ids: dict[str, set[str]] = {}

    for operation in operations:
        if (
            operation.get("operation") == "apply_vendor_change"
            and operation.get("path", "").startswith("$.fields.show_help.")
            and operation.get("identity_key", "").startswith("Field:")
        ):
            customer_id = operation["customer_id"]
            item_id = operation["identity_key"].split(":", 1)[1]
            show_help_ids.setdefault(customer_id, set()).add(item_id)

    staging = Path(tempfile.mkdtemp(
        prefix="customer_target_staging_",
        dir=str(destination.parent),
    ))

    review_items = list(existing_review.get("items", []))
    applied_show_help = []
    skipped_show_help = []
    applied_permission_updates = []
    generated_files = []
    modified_trees: dict[tuple[str, str], etree._ElementTree] = {}

    try:
        for customer in manifest.get("customers", []):
            customer_id = customer["customer_id"]
            snapshots = _snapshot_files(customer)

            required = ("StandardSource", "CustomerSource", "StandardTarget")
            if any(name not in snapshots for name in required):
                raise ValueError(
                    f"{customer_id}: one or more required snapshots are missing"
                )

            ss_files = snapshots["StandardSource"]
            cs_files = snapshots["CustomerSource"]
            st_files = snapshots["StandardTarget"]

            if set(ss_files) != set(cs_files) or set(cs_files) != set(st_files):
                raise ValueError(
                    f"{customer_id}: snapshot file sets differ; refusing CT generation"
                )

            documents: dict[str, dict[str, dict[str, etree._ElementTree]]] = {
                "StandardSource": {},
                "CustomerSource": {},
                "StandardTarget": {},
            }

            for filename in sorted(cs_files):
                entries = {
                    "StandardSource": ss_files[filename],
                    "CustomerSource": cs_files[filename],
                    "StandardTarget": st_files[filename],
                }

                for snapshot_name, entry in entries.items():
                    source_path = input_root / entry["relative_path"]
                    if not source_path.is_file():
                        raise FileNotFoundError(source_path)
                    if _sha256(source_path) != entry["sha256"]:
                        raise ValueError(
                            f"Source hash mismatch; input may have changed: {source_path}"
                        )
                    documents[snapshot_name][filename] = {
                        "tree": _parse_xml(source_path),
                        "path": source_path,
                    }

                relative_cs = Path(cs_files[filename]["relative_path"])
                snapshot_folder = Path(customer_id) / "CustomerSource"
                relative_file = relative_cs.relative_to(snapshot_folder)

                output_path = (
                    staging / customer_id / "CustomerTarget" / relative_file
                )
                output_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(
                    documents["CustomerSource"][filename]["path"],
                    output_path,
                )
                generated_files.append(
                    str(Path(customer_id) / "CustomerTarget" / relative_file)
                )

            ss_docs = {
                name: data["tree"]
                for name, data in documents["StandardSource"].items()
            }
            cs_docs = {
                name: data["tree"]
                for name, data in documents["CustomerSource"].items()
            }
            st_docs = {
                name: data["tree"]
                for name, data in documents["StandardTarget"].items()
            }

            # Apply only verified, unique show_help field additions.
            for item_id in sorted(show_help_ids.get(customer_id, set())):
                ss_matches = _find_item(ss_docs, "Field", item_id)
                cs_matches = _find_item(cs_docs, "Field", item_id)
                st_matches = _find_item(st_docs, "Field", item_id)

                if len(ss_matches) != 1 or len(cs_matches) != 1 or len(st_matches) != 1:
                    skipped_show_help.append({
                        "customer_id": customer_id,
                        "item_id": item_id,
                        "reason": "Field identity is missing or ambiguous across snapshots",
                    })
                    continue

                ss_file, ss_field = ss_matches[0]
                cs_file, cs_field = cs_matches[0]
                st_file, st_field = st_matches[0]

                if len({ss_file, cs_file, st_file}) != 1:
                    skipped_show_help.append({
                        "customer_id": customer_id,
                        "item_id": item_id,
                        "reason": "Field is located in different files across snapshots",
                    })
                    continue

                if cs_file in BLOCKED_FILES:
                    skipped_show_help.append({
                        "customer_id": customer_id,
                        "item_id": item_id,
                        "file": cs_file,
                        "reason": "File contains unresolved repeated identities",
                    })
                    continue

                ss_help = _find_child(ss_field, "show_help")
                cs_help = _find_child(cs_field, "show_help")
                st_help = _find_child(st_field, "show_help")

                if ss_help or cs_help or len(st_help) != 1 or (st_help[0].text or "").strip() != "1":
                    skipped_show_help.append({
                        "customer_id": customer_id,
                        "item_id": item_id,
                        "file": cs_file,
                        "reason": "show_help values do not match the verified addition pattern",
                    })
                    continue

                if _field_child_names(cs_field) != _field_child_names(st_field):
                    skipped_show_help.append({
                        "customer_id": customer_id,
                        "item_id": item_id,
                        "file": cs_file,
                        "reason": "Field child structure differs beyond show_help",
                    })
                    continue

                st_children = list(st_field)
                st_position = next(
                    index for index, child in enumerate(st_children)
                    if child is st_help[0]
                )

                cs_field.insert(st_position, copy.deepcopy(st_help[0]))
                modified_trees[(customer_id, cs_file)] = cs_docs[cs_file]

                applied_show_help.append({
                    "customer_id": customer_id,
                    "item_id": item_id,
                    "file": cs_file,
                })

            # Apply the verified permission_id update only to Customer_1.
            if customer_id == "Customer_1":
                ss_forms = _find_item(ss_docs, "Form", PERMISSION_FORM_ID)
                cs_forms = _find_item(cs_docs, "Form", PERMISSION_FORM_ID)
                st_forms = _find_item(st_docs, "Form", PERMISSION_FORM_ID)

                if len(ss_forms) != 1 or len(cs_forms) != 1 or len(st_forms) != 1:
                    raise ValueError(
                        f"{customer_id}: permission Form is missing or ambiguous"
                    )

                ss_file, ss_form = ss_forms[0]
                cs_file, cs_form = cs_forms[0]
                st_file, st_form = st_forms[0]

                if len({ss_file, cs_file, st_file}) != 1:
                    raise ValueError(
                        f"{customer_id}: permission Form file locations differ"
                    )

                ss_permission = _find_child(ss_form, "permission_id")
                cs_permission = _find_child(cs_form, "permission_id")
                st_permission = _find_child(st_form, "permission_id")

                if (
                    len(ss_permission) != 1
                    or len(cs_permission) != 1
                    or len(st_permission) != 1
                ):
                    raise ValueError(
                        f"{customer_id}: permission_id field is missing or ambiguous"
                    )

                if (
                    (ss_permission[0].text or "").strip() != OLD_PERMISSION_ID
                    or (cs_permission[0].text or "").strip() != OLD_PERMISSION_ID
                    or (st_permission[0].text or "").strip() != NEW_PERMISSION_ID
                    or ss_permission[0].get("keyed_name") != OLD_PERMISSION_ID
                    or cs_permission[0].get("keyed_name") != OLD_PERMISSION_ID
                    or st_permission[0].get("keyed_name") != NEW_PERMISSION_NAME
                ):
                    raise ValueError(
                        f"{customer_id}: permission_id values differ from verified source values"
                    )

                cs_permission[0].text = NEW_PERMISSION_ID
                cs_permission[0].set("keyed_name", NEW_PERMISSION_NAME)
                modified_trees[(customer_id, cs_file)] = cs_docs[cs_file]

                applied_permission_updates.append({
                    "customer_id": customer_id,
                    "form_id": PERMISSION_FORM_ID,
                    "file": cs_file,
                    "old_value": OLD_PERMISSION_ID,
                    "new_value": NEW_PERMISSION_ID,
                })

            # Serialize only XML files that received supported changes.
            for (modified_customer, filename), tree in list(modified_trees.items()):
                if modified_customer != customer_id:
                    continue
                output_path = (
                    staging / customer_id / "CustomerTarget" / filename
                )
                _write_xml(tree, output_path)

        # Parse every generated XML file again before accepting the output.
        validated_files = []
        for path in sorted(staging.rglob("*.xml")):
            _parse_xml(path)
            validated_files.append(str(path.relative_to(staging)))

        report = {
            "status": "GENERATED_NOT_APPROVED",
            "description": (
                "Customer Target copy generated from Customer Source with "
                "only verified deterministic field updates."
            ),
            "source_snapshots_modified": False,
            "deployment_ready": False,
            "generated_xml_files": generated_files,
            "validated_xml_files": validated_files,
            "show_help_updates_applied": applied_show_help,
            "show_help_update_count": len(applied_show_help),
            "show_help_updates_skipped": skipped_show_help,
            "permission_id_updates_applied": applied_permission_updates,
            "review_queue_items": review_items,
            "review_queue_count": len(review_items),
        }

        (staging / "ct_generation_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (staging / "review_queue.json").write_text(
            json.dumps({"items": review_items}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            raise FileExistsError(destination)
        os.replace(staging, destination)

        return {
            "output_dir": str(destination),
            "xml_files_generated": len(generated_files),
            "xml_files_validated": len(validated_files),
            "show_help_updates_applied": len(applied_show_help),
            "show_help_updates_skipped": len(skipped_show_help),
            "permission_updates_applied": len(applied_permission_updates),
            "review_queue_items": len(review_items),
            "status": "GENERATED_NOT_APPROVED",
        }

    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a conservative AML Customer Target XML snapshot."
    )
    parser.add_argument(
        "--manifest",
        default="reports/input_manifest.json",
    )
    parser.add_argument(
        "--journal",
        default="outputs/merge_run/operation_journal.json",
    )
    parser.add_argument(
        "--review",
        default="outputs/merge_run/review_queue.json",
    )
    parser.add_argument(
        "--output",
        default="outputs/customer_target",
    )
    args = parser.parse_args()

    result = run_ct_generation(
        args.manifest,
        args.journal,
        args.review,
        args.output,
    )
    print("CUSTOMER TARGET GENERATION COMPLETED")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
