# AML Support Matrix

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
