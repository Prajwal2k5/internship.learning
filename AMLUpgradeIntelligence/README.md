# Enterprise AML Upgrade Intelligence, Impact Analysis & Orchestration Platform

## 1. Project Overview

This project analyzes Aras Innovator AML snapshots to support upgrade impact analysis and controlled merge preparation.

It compares three snapshots:

- **Standard Source (SS):** Original vendor-provided AML.
- **Customer Source (CS):** Existing customer AML, including customizations.
- **Standard Target (ST):** New vendor-provided AML version.

The platform identifies file-level and semantic changes, analyzes dependencies, assesses upgrade risks, validates AML structures, and generates reviewable merge candidates with an audit trail.

## 2. Key Features

- **Snapshot scanning:** Discovers customer snapshots, records file metadata and SHA-256 hashes, and checks XML validity.
- **File comparison:** Compares snapshot files and classifies additions, deletions, unchanged files, formatting-only changes, and semantic modifications.
- **Semantic comparison:** Compares AML items using identity and normalized content.
- **Dependency analysis:** Extracts references, builds dependency relationships, and identifies potentially impacted dependent items.
- **Risk assessment:** Calculates transparent, rule-based risk scores from changes and their potential impact.
- **AML validation:** Checks XML parsing, item identities, duplicate identities, and unresolved references.
- **Rename/move detection:** Identifies conservative rename or move candidates for further review.
- **Merge preparation:** Generates candidate items, conflicts, review queues, and an operation journal.
- **Pipeline orchestration:** Runs the major analysis stages through one command and produces a consolidated summary.

## 3. Technology Stack

- Python
- XML processing with `defusedxml`
- Pydantic
- pytest
- JSON-based reports and audit artifacts

## 4. Project Structure

```text
AMLUpgradeIntelligence/
|
|-- aml_upgrade/
|   |-- comparison/       # File-level comparison
|   |-- core/             # Shared core functionality
|   |-- dependencies/     # Dependency and impact analysis
|   |-- identity/         # Identity, semantic and rename/move analysis
|   |-- merge/            # Merge policies and candidate generation
|   |-- models/           # Data models
|   |-- parsers/          # AML parsing
|   |-- risk/             # Risk scoring
|   |-- scanner/          # Snapshot discovery and scanning
|   |-- validation/       # AML validation
|   |-- main.py           # Pipeline entry point
|
|-- input_data/
|   |-- Customer_1/
|   |   |-- StandardSource/
|   |   |-- CustomerSource/
|   |   |-- StandardTarget/
|   |
|   |-- Customer_2/
|       |-- StandardSource/
|       |-- CustomerSource/
|       |-- StandardTarget/
|
|-- outputs/              # Generated merge artifacts
|-- reports/              # Generated analysis reports
|-- tests/                # Automated tests
|-- requirements.txt
|-- README.md
```

## 5. Setup

Use Python 3.13 or a compatible Python version.

Create and activate a virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Install dependencies:

```powershell
python -m pip install -r requirements.txt
```

## 6. Input Data Organization

Place each customer's three snapshots under `input_data`:

```text
input_data/
    Customer_1/
        StandardSource/
        CustomerSource/
        StandardTarget/
    Customer_2/
        StandardSource/
        CustomerSource/
        StandardTarget/
```

The scanner discovers XML files recursively within these snapshot directories.

## 7. Run the Complete Pipeline

From the project directory, run:

```powershell
python -m aml_upgrade.main
```

Optional custom paths:

```powershell
python -m aml_upgrade.main `
    --input-root input_data `
    --reports reports `
    --merge-output outputs/merge_run
```

The pipeline executes these stages:

1. Scan customer snapshots.
2. Compare snapshot files.
3. Perform semantic comparison.
4. Analyze dependencies and potential impact.
5. Calculate risk scores.
6. Validate AML snapshots.
7. Generate merge candidates and audit artifacts.

## 8. Generated Reports

The `reports/` directory contains:

| Report | Purpose |
|---|---|
| `input_manifest.json` | Snapshot inventory, file metadata and scan results |
| `file_comparison_report.json` | File-level comparison results |
| `semantic_comparison_report.json` | Item-level semantic changes and classifications |
| `dependency_impact_report.json` | Dependencies, references and potentially impacted items |
| `risk_assessment_report.json` | Rule-based risk scores and risk levels |
| `validation_report.json` | XML, identity, duplicate and reference validation findings |
| `rename_move_candidates.json` | Candidate rename and move detections, when generated |
| `pipeline_summary.json` | Consolidated pipeline execution summary |

## 9. Merge Artifacts

The `outputs/merge_run/` directory contains:

| Artifact | Purpose |
|---|---|
| `merged_candidates.json` | Normalized candidate items for the proposed merge |
| `operation_journal.json` | Ordered record of merge decisions |
| `review_queue.json` | Items requiring manual review |
| `conflicts.json` | Detected merge conflicts |
| `merge_summary.json` | Merge statistics and source report information |
| `merge_result.json` | Complete structured merge result |

The merge process follows conservative rules. Ambiguous or unsafe changes are withheld for review rather than being silently applied.

**Important:** These outputs are JSON-based merge candidates and audit artifacts. The current implementation does not generate deployable AML XML or modify the original source XML files.

## 10. Risk Assessment

Risk scores are calculated using transparent, rule-based weights for changes, ambiguous identities, impacted items, and parsing errors.

The current scoring model is an engineering assessment aid, not a statistically validated predictive model.

Unresolved references are reported as warnings because some references may point to external or system-level AML items that are not included in the supplied snapshots.

## 11. Validation and Manual Review

Validation findings must be reviewed before an upgrade is approved.

- Duplicate identities can make item matching ambiguous.
- Missing identities can prevent reliable comparison.
- Unresolved references may require checking against the wider Aras environment.
- Items placed in the merge review queue require manual assessment.

A successful pipeline run does not mean that every AML change is safe to deploy.

## 12. Run Tests

Execute the automated test suite:

```powershell
python -m pytest -q
```

The current test suite has **67 passing tests**.

## 13. Safety and Scope

- Original AML input files are treated as read-only.
- Generated reports and merge artifacts are stored separately from the input snapshots.
- XML parsing uses secure parsing functionality.
- Ambiguous changes are not automatically accepted.
- Merge operations are recorded for traceability.
- Production deployment and generation of final Customer Target AML XML are outside the current implementation.

## 14. Current Verification

The integrated pipeline was executed against the supplied sample data:

- Customers processed: 2
- XML files scanned: 30
- Invalid XML files found during scanning: 0
- Merge review items: 3
- Merge conflicts: 0
- Validation findings: 6
- Automated tests: 67 passed

These results describe the supplied sample data and do not represent validation against every possible Aras Innovator environment.
