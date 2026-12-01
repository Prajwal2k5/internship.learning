import argparse
import json
import os
import tempfile
from pathlib import Path

from aml_upgrade.identity.semantic_analyzer import analyze_semantic_changes


def run_semantic_analysis(
    input_root: str | Path,
    output_path: str | Path,
):
    input_dir = Path(input_root).resolve()
    report_path = Path(output_path).resolve()

    if not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    if report_path.is_relative_to(input_dir):
        raise ValueError("Report output cannot be inside the AML input directory.")

    report = analyze_semantic_changes(input_dir)

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_data = report.model_dump(mode="json")

    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".tmp",
            prefix="semantic_report_",
            dir=report_path.parent,
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)
            json.dump(report_data, temp_file, indent=2, ensure_ascii=False)

        os.replace(temp_path, report_path)

    except Exception:
        if temp_path and temp_path.exists():
            temp_path.unlink()
        raise

    return report


def main():
    parser = argparse.ArgumentParser(
        description="Generate the AML semantic comparison report."
    )
    parser.add_argument(
        "--input",
        default="input_data",
        help="AML snapshot input directory.",
    )
    parser.add_argument(
        "--output",
        default="reports/semantic_comparison_report.json",
        help="Output JSON report path.",
    )

    args = parser.parse_args()

    report = run_semantic_analysis(args.input, args.output)

    print("\nSemantic analysis completed.")
    print(f"Total identities: {report.total_identities}")
    print(f"Compared identities: {report.compared_identities}")
    print(f"Repeated identities skipped: {report.skipped_repeated_identities}")
    print(f"Non-common identities skipped: {report.skipped_non_common_identities}")
    print(f"Ambiguous structures skipped: {report.skipped_ambiguous_structures}")
    print(f"Classification summary: {report.classification_summary}")
    print(f"Report saved to: {Path(args.output).resolve()}")


if __name__ == "__main__":
    main()
