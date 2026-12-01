from __future__ import annotations

import argparse
import json
from pathlib import Path

from aml_upgrade.identity.identity_extractor import build_identity_inventory
from aml_upgrade.identity.rename_move_detector import detect_rename_move_candidates


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def build_identity_report(input_root: str | Path) -> dict:
    inventory = build_identity_inventory(input_root)
    data = inventory.model_dump(mode="json")
    records = data.get("records", [])

    return {
        "report_type": "AML Identity Resolution Report",
        "summary": {
            "total_identity_records": len(records),
            "unique_identity_keys": len({
                record.get("identity_key")
                for record in records
                if record.get("identity_key")
            }),
            "query_records_excluded": len(data.get("query_records", [])),
            "duplicate_identity_groups": len(data.get("duplicate_groups", [])),
            "missing_identity_records": len(
                data.get("missing_identity_records", [])
            ),
        },
        "records": records,
        "query_records": data.get("query_records", []),
        "duplicate_groups": data.get("duplicate_groups", []),
        "missing_identity_records": data.get(
            "missing_identity_records", []
        ),
    }


def build_support_matrix() -> str:
    return """# AML Support Matrix

## Supported AML structures

| AML element | Support | Processing |
|---|---|---|
| AML Item | Supported | Parses item type, ID, action and content |
| Item identity | Supported | Matches using item type and item ID |
| Item attributes | Supported | Normalized and compared |
| Scalar properties / fields | Supported | Field values and attributes are compared |
| Property references | Supported | Extracts typed references and target IDs |
| Relationships | Supported | Traverses relationship items and nested content |
| Nested Items | Supported | Recursive parsing and semantic comparison |
| XML files | Supported | Secure parsing, hashes and file-level comparison |
| Formatting-only changes | Supported | Distinguished from semantic XML changes |
| Three-way comparison | Supported | Compares Standard Source, Customer Source and Standard Target |
| Rename / move candidates | Conservative | Fingerprint-based candidate detection; manual review |
| Duplicate identities | Detected | Ambiguous identities are excluded or flagged for review |
| Query records | Excluded from identity matching | Query/action=get records are tracked separately |

## Important limitations

- Identity matching depends on available item type and ID information.
- Repeated identities are treated as ambiguous rather than automatically merged.
- Rename and move detection produces candidates; it does not automatically rename or move AML items.
- Unresolved references may point to external or system-level items not present in the supplied snapshots.
- Risk scores are rule-based engineering indicators, not statistically validated predictions.
- Merge output currently consists of normalized JSON candidates and audit artifacts. Production AML XML generation and deployment are not implemented.
- Supported behaviour is limited to structures exercised by the current parser, comparison logic and automated tests. Unusual or unsupported AML constructs require additional testing.

## Snapshot terminology

| Abbreviation | Snapshot |
|---|---|
| SS | Standard Source |
| CS | Customer Source |
| ST | Standard Target |
| CT | Customer Target (proposed merge destination) |
"""


def build_change_report(
    identity_report: dict,
    semantic_report: dict,
    file_report: dict,
    rename_report: dict,
) -> str:
    lines = [
        "# Week 2 — AML Identity and Semantic Change Report",
        "",
        "## 1. Identity resolution",
        "",
    ]

    for key, value in identity_report.get("summary", {}).items():
        lines.append(f"- **{key.replace('_', ' ').title()}:** {value}")

    lines.extend([
        "",
        "## 2. Semantic comparison",
        "",
        f"- Total identities: {semantic_report.get('total_identities', 0)}",
        f"- Compared identities: {semantic_report.get('compared_identities', 0)}",
        f"- Repeated identities skipped: {semantic_report.get('skipped_repeated_identities', 0)}",
        f"- Non-common identities skipped: {semantic_report.get('skipped_non_common_identities', 0)}",
        "",
        "### Semantic classifications",
        "",
    ])

    for classification, count in semantic_report.get(
        "classification_summary", {}
    ).items():
        lines.append(f"- **{classification}:** {count}")

    lines.extend(["", "## 3. File-level comparison", ""])

    for customer in file_report.get("customers", []):
        lines.append(f"### {customer.get('customer_id', 'Unknown customer')}")

        comparisons = customer.get("comparisons", {})
        for comparison_name, comparison in comparisons.items():
            source = comparison.get("source_snapshot", "Source")
            target = comparison.get("target_snapshot", "Target")
            lines.append(f"**{source} → {target}**")

            for classification, count in comparison.get(
                "classification_summary", {}
            ).items():
                lines.append(f"- {classification}: {count}")

            lines.append("")

    lines.extend([
        "## 4. Rename and move analysis",
        "",
    ])

    for key, value in rename_report.get("summary", {}).items():
        lines.append(f"- **{key.replace('_', ' ').title()}:** {value}")

    lines.extend([
        "",
        "No automatic rename or move is applied. All candidates require review.",
        "",
        "## 5. Review considerations",
        "",
        "- Review duplicate and ambiguous identities before approving changes.",
        "- Check conflicting customer and vendor modifications.",
        "- Verify unresolved references against the wider Aras environment.",
        "- Review rename and move candidates manually.",
        "- Treat merge candidates as proposed changes, not deployment-ready AML.",
        "",
        "## 6. Safety",
        "",
        "- Original AML source files are not modified.",
        "- The merge engine produces JSON candidates and audit records.",
        "- Ambiguous changes are retained for manual review.",
    ])

    return "\n".join(lines) + "\n"


def generate_week2_deliverables(
    input_root: str | Path,
    report_dir: str | Path = "reports",
) -> dict:
    input_root = Path(input_root).resolve()
    report_dir = Path(report_dir).resolve()
    report_dir.mkdir(parents=True, exist_ok=True)

    identity = build_identity_report(input_root)
    rename = detect_rename_move_candidates(input_root)

    semantic_path = report_dir / "semantic_comparison_report.json"
    file_path = report_dir / "file_comparison_report.json"

    if not semantic_path.is_file() or not file_path.is_file():
        raise FileNotFoundError(
            "Run the main AML pipeline first to generate semantic and file reports."
        )

    semantic = json.loads(semantic_path.read_text(encoding="utf-8"))
    file_report = json.loads(file_path.read_text(encoding="utf-8"))

    identity_path = report_dir / "identity_resolution_report.json"
    rename_path = report_dir / "rename_move_candidates.json"
    change_path = report_dir / "week2_change_report.md"
    support_path = report_dir / "AML_SUPPORT_MATRIX.md"

    save_json(identity_path, identity)
    save_json(rename_path, rename)

    change_path.write_text(
        build_change_report(identity, semantic, file_report, rename),
        encoding="utf-8",
    )
    support_path.write_text(build_support_matrix(), encoding="utf-8")

    return {
        "identity_report": str(identity_path),
        "rename_report": str(rename_path),
        "change_report": str(change_path),
        "support_matrix": str(support_path),
        "identity_records": identity["summary"]["total_identity_records"],
        "duplicate_groups": identity["summary"]["duplicate_identity_groups"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate Week 2 AML identity and readable reports."
    )
    parser.add_argument("--input", default="input_data")
    parser.add_argument("--reports", default="reports")
    args = parser.parse_args()

    result = generate_week2_deliverables(args.input, args.reports)
    print("\nWEEK 2 REPORTS GENERATED")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
