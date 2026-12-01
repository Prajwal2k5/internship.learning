import pytest

from aml_upgrade.identity.semantic_analyzer import classify_presence_changes


@pytest.mark.parametrize(
    ("ss", "cs", "st", "ss_count", "cs_count", "st_count", "expected"),
    [
        (None, {"name": "A"}, {"name": "A"}, 0, 1, 1, "identical_additions"),
        (None, {"name": "A"}, {"name": "B"}, 0, 1, 1, "add_add_conflict"),
        ({"name": "A"}, None, {"name": "A"}, 1, 0, 1, "customer_deletion"),
        ({"name": "A"}, None, {"name": "B"}, 1, 0, 1, "delete_modify_conflict"),
        ({"name": "A"}, {"name": "A"}, None, 1, 1, 0, "vendor_deletion"),
        ({"name": "A"}, {"name": "B"}, None, 1, 1, 0, "modify_delete_conflict"),
        ({"name": "A"}, None, None, 1, 0, 0, "deleted_by_both"),
        (None, {"name": "A"}, None, 0, 1, 0, "customer_only_addition"),
        (None, None, {"name": "A"}, 0, 0, 1, "vendor_only_addition"),
        (None, None, None, 0, 0, 0, "presence_requires_review"),
    ],
)
def test_presence_classification(
    ss, cs, st, ss_count, cs_count, st_count, expected
):
    result = classify_presence_changes(
        ss_payload=ss,
        cs_payload=cs,
        st_payload=st,
        ss_count=ss_count,
        cs_count=cs_count,
        st_count=st_count,
    )

    assert result == expected
