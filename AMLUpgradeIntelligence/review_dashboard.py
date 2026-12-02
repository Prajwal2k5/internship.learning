import json
from pathlib import Path

import streamlit as st

from aml_upgrade.merge.review_workflow import (
    build_review_status,
    record_review_decision,
)

PROJECT_ROOT = Path(__file__).resolve().parent
QUEUE_PATH = PROJECT_ROOT / "outputs" / "customer_target_pipeline" / "review_queue.json"
DECISIONS_PATH = PROJECT_ROOT / "outputs" / "customer_target_pipeline" / "review_decisions.json"

st.set_page_config(
    page_title="AML CT Review Dashboard",
    page_icon="🔍",
    layout="wide",
)

st.title("AML Upgrade Intelligence")
st.subheader("Customer Target — Review & Approval Dashboard")

st.info(
    "Review unresolved merge items and record reviewer decisions. "
    "This dashboard does not authorize deployment."
)

if not QUEUE_PATH.is_file():
    st.error(f"Review queue not found: {QUEUE_PATH}")
    st.stop()

try:
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    queue_items = queue.get("items", [])

    status = build_review_status(QUEUE_PATH, DECISIONS_PATH)

except Exception as exc:
    st.error(f"Unable to load review data: {exc}")
    st.stop()

counts = status["decision_counts"]

# Summary metrics
col1, col2, col3, col4 = st.columns(4)

col1.metric("Total Items", status["total_items"])
col2.metric("Pending", counts["pending"])
col3.metric("Approved", counts["approve"])
col4.metric("Rejected", counts["reject"])

st.caption(f"Review status: **{status['status']}**")
st.caption("Deployment ready: **No**")

st.divider()

# Review item selection
st.header("1. Review Queue")

if not queue_items:
    st.success("There are no unresolved review items.")
    st.stop()


def item_label(item):
    return (
        f"{item['customer_id']} | "
        f"{item['identity_key']} | "
        f"{item['classification']}"
    )


selected_item = st.selectbox(
    "Select an item to inspect",
    options=queue_items,
    format_func=item_label,
)

st.subheader("Selected Item")

left, right = st.columns(2)

with left:
    st.write("**Customer:**", selected_item["customer_id"])
    st.write("**Identity:**", selected_item["identity_key"])
    st.write("**Classification:**", selected_item["classification"])

with right:
    st.write(
        "**Standard Source occurrences:**",
        selected_item["standard_source_occurrences"],
    )
    st.write(
        "**Customer Source occurrences:**",
        selected_item["customer_source_occurrences"],
    )
    st.write(
        "**Standard Target occurrences:**",
        selected_item["standard_target_occurrences"],
    )

st.warning(selected_item.get("reason", "Manual review required."))

# Show current decision
selected_status = next(
    (
        item for item in status["items"]
        if item["customer_id"] == selected_item["customer_id"]
        and item["identity_key"] == selected_item["identity_key"]
    ),
    None,
)

if selected_status:
    st.write(
        "**Current decision:**",
        selected_status["review_decision"].upper(),
    )

    if selected_status["reviewer"]:
        st.write("**Last reviewer:**", selected_status["reviewer"])

    if selected_status["comment"]:
        st.write("**Last comment:**", selected_status["comment"])

st.divider()

# Record decision
st.header("2. Record Reviewer Decision")

with st.form("review_decision_form"):
    reviewer = st.text_input(
        "Reviewer name",
        placeholder="Enter your name",
    )

    decision = st.selectbox(
        "Decision",
        options=["approve", "reject", "defer"],
        format_func=lambda value: value.replace("_", " ").title(),
    )

    comment = st.text_area(
        "Review comments",
        placeholder="Explain the reason for your decision...",
    )

    submitted = st.form_submit_button(
        "Save Review Decision",
        type="primary",
    )

    if submitted:
        if not reviewer.strip():
            st.error("Reviewer name is required.")

        elif not comment.strip():
            st.error("Please provide a review comment.")

        else:
            try:
                updated_status = record_review_decision(
                    review_queue_path=QUEUE_PATH,
                    decisions_path=DECISIONS_PATH,
                    customer_id=selected_item["customer_id"],
                    identity_key=selected_item["identity_key"],
                    reviewer=reviewer,
                    decision=decision,
                    comment=comment,
                )

                st.success("Review decision saved successfully.")
                st.json({
                    "status": updated_status["status"],
                    "decision_counts": updated_status["decision_counts"],
                    "deployment_ready": updated_status["deployment_ready"],
                })
                st.rerun()

            except Exception as exc:
                st.error(f"Unable to save decision: {exc}")

st.divider()

# Decision history
st.header("3. Review Decision History")

if DECISIONS_PATH.exists():
    history = json.loads(
        DECISIONS_PATH.read_text(encoding="utf-8")
    )

    events = history.get("events", [])

    if events:
        st.dataframe(
            events,
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No reviewer decisions recorded yet.")
else:
    st.info("No reviewer decisions recorded yet.")

st.divider()

st.header("4. Deployment Safety")

st.error(
    "Customer Target is not deployment-approved. "
    "Recording item-level decisions does not automatically authorize deployment."
)

st.write("Generated CT files remain unchanged by this dashboard.")
st.write("Original SS, CS and ST snapshots remain unchanged.")
st.write("Decision log:", str(DECISIONS_PATH))
