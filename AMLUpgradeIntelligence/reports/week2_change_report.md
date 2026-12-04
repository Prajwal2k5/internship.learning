# Week 2 — AML Identity and Semantic Change Report

## 1. Identity resolution

- **Total Identity Records:** 370
- **Unique Identity Keys:** 113
- **Query Records Excluded:** 27
- **Duplicate Identity Groups:** 6
- **Missing Identity Records:** 0

## 2. Semantic comparison

- Total identities: 113
- Compared identities: 110
- Repeated identities skipped: 2
- Non-common identities skipped: 1

### Semantic classifications

- **ambiguous_repeated_identity:** 2
- **unchanged:** 44
- **vendor_only_addition:** 1
- **vendor_only_change:** 66

## 3. File-level comparison

### Customer_1
**StandardSource → CustomerSource**
- unchanged: 5

**StandardSource → StandardTarget**
- semantic_modified: 5

### Customer_2
**StandardSource → CustomerSource**
- unchanged: 5

**StandardSource → StandardTarget**
- unchanged: 4
- semantic_modified: 1

## 4. Rename and move analysis

- **Rename Candidates:** 0
- **Ambiguous Candidates:** 0
- **Possible Location Changes:** 0
- **Repeated Identities Skipped:** 2

No automatic rename or move is applied. All candidates require review.

## 5. Review considerations

- Review duplicate and ambiguous identities before approving changes.
- Check conflicting customer and vendor modifications.
- Verify unresolved references against the wider Aras environment.
- Review rename and move candidates manually.
- Treat merge candidates as proposed changes, not deployment-ready AML.

## 6. Safety

- Original AML source files are not modified.
- The merge engine produces JSON candidates and audit records.
- Ambiguous changes are retained for manual review.
