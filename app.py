"""ClassRescue - Streamlit UI for handling timetable disruptions.

Run locally:
    streamlit run app.py

This file handles only display and user interactions (session_state,
Approve/Reject staging, Undo, Reset). Parsing happens in parser.py and
all scheduling/clash-checking decisions happen in scheduler.py.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd
import streamlit as st

from data import FREE_ROOMS, FREE_TEACHERS, LAB_ROOMS, get_original_by_id
from parser import parse_message
from scheduler import (
    apply_proposal,
    create_initial_state,
    plan_disruption,
    reject_proposal,
    undo_last_change,
)

# Page setup
st.set_page_config(
    page_title="ClassRescue",
    page_icon="🛟",
    layout="wide",
)

# Color palette for highlighting changed cells in the timetable
COLOR_CHANGED = "#d1fae5"      # soft green: substitute / room change / repair
COLOR_TIME_CHANGE = "#fef3c7"  # soft amber: proposed later-period move
COLOR_UNSOLVED = "#fee2e2"     # soft red: no solution found


def _init_session_state() -> None:
    """Initialize all persistent app state on first load."""
    if "app_state" not in st.session_state:
        st.session_state.app_state = create_initial_state()
    if "ui_feedback" not in st.session_state:
        st.session_state.ui_feedback = None  # tuple: (level, message)
    if "last_parse_info" not in st.session_state:
        st.session_state.last_parse_info = None
    if "message_input" not in st.session_state:
        st.session_state.message_input = ""


def _build_styled_timetable(
    timetable: List[Dict[str, str]],
    original_by_id: Dict[str, Dict[str, str]],
):
    """Build a pandas Styler that highlights only the cells that changed."""
    rows = []
    style_grid = []

    for row in timetable:
        orig = original_by_id.get(row["id"], {})
        status = row.get("status", "original")

        status_label = {
            "original": "Original",
            "changed": "Changed",
            "repaired": "Repaired",
            "time_change": "Time Change",
            "unsolved": "No Solution",
        }.get(status, status.title())

        rows.append(
            {
                "Time": row["period"],
                "Class": row["class_name"],
                "Subject": row["subject"],
                "Faculty": row["faculty"],
                "Room": row["room"],
                "Status": status_label,
            }
        )

        # Highlight individual changed columns vs the original timetable.
        if status == "unsolved":
            row_styles = [f"background-color: {COLOR_UNSOLVED}; color: #7f1d1d; font-weight: 600;"] * 6
        else:
            bg = COLOR_TIME_CHANGE if status == "time_change" else COLOR_CHANGED
            row_styles = [
                f"background-color: {bg}; font-weight: 600;"
                if row["period"] != orig.get("period")
                else "",
                "",
                "",
                f"background-color: {bg}; font-weight: 600;"
                if row["faculty"] != orig.get("faculty")
                else "",
                f"background-color: {bg}; font-weight: 600;"
                if row["room"] != orig.get("room")
                else "",
                f"background-color: {bg}; font-weight: 600;"
                if status != "original"
                else "",
            ]
        style_grid.append(row_styles)

    df = pd.DataFrame(rows)
    style_df = pd.DataFrame(style_grid, columns=df.columns, index=df.index)
    return df.style.apply(lambda _: style_df, axis=None)


def _format_disruption_label(d: Dict[str, Any]) -> str:
    when = f"from {d['from_time']}" if d.get("from_time") else "whole day"
    kind = d.get("type", "resource").title()
    return f"{kind}: **{d.get('name')}** ({when})"


def _render_rejected_options(rejected: List[Dict[str, str]]) -> None:
    """Display rejected teachers, rooms, or periods with reasons."""
    if not rejected:
        st.caption("No alternative teachers or rooms needed to be rejected.")
        return
    rej_df = pd.DataFrame(
        [
            {
                "Type": r["kind"].title(),
                "Candidate": r["name"],
                "Period": r["period"],
                "Why Rejected": r["reason"],
            }
            for r in rejected
        ]
    )
    st.dataframe(rej_df, hide_index=True, use_container_width=True)


def _render_proposal_details(proposal: Dict[str, Any], heading: str) -> None:
    """Show affected classes, reasons, repaired notices, and rejected candidates."""
    st.subheader(heading)

    # Clash-check banner
    if proposal["clash_check_passed"]:
        st.success("Clash check passed: no double-booking, no unavailable resource used, all substitutes/rooms were free.")
    else:
        st.error("Clash check FAILED — this proposal cannot be applied:")
        for err in proposal["clash_errors"]:
            st.write(f"- {err}")

    # Notice if any earlier fix broke and is being repaired
    for repair_msg in proposal.get("repaired_notices", []):
        st.warning(f"Repair needed: {repair_msg}")

    actions = proposal.get("affected_classes", [])
    if not actions:
        st.info("No classes are affected by this disruption.")
        return

    for action in actions:
        old_desc = f"{action['old_period']} | {action['old_faculty']} | {action['old_room']}"
        new_desc = f"{action['new_period']} | {action['new_faculty']} | {action['new_room']}"

        if action["resolution"] == "no_solution":
            badge = "NO SOLUTION"
            border_fn = st.error
        elif action["resolution"] == "time_change":
            badge = "PROPOSED TIME CHANGE (approval required)"
            border_fn = st.warning
        elif action["resolution"] == "repaired":
            badge = "REPAIRED EARLIER FIX"
            border_fn = st.info
        else:
            badge = "SAME-TIME FIX"
            border_fn = st.success

        with st.container(border=True):
            st.markdown(f"**{action['class_name']} — {action['subject']}** (`{badge}`)")
            st.write(f"Before: `{old_desc}`  →  After: `{new_desc}`")
            border_fn(action["reason"])

            with st.expander(
                f"Rejected teachers / rooms / periods ({len(action['rejected_options'])})",
                expanded=True,
            ):
                _render_rejected_options(action["rejected_options"])


def _handle_analyze_message(message: str) -> None:
    """Parse message and stage a pending proposal (never auto-applies)."""
    state = st.session_state.app_state
    cleaned = message.strip()
    if not cleaned:
        st.session_state.ui_feedback = ("warning", "Please type a disruption message first.")
        return

    parsed, source, note = parse_message(cleaned)
    st.session_state.last_parse_info = {
        "raw_message": cleaned,
        "parsed": parsed,
        "source": source,
        "note": note,
    }

    if parsed.get("clarification_needed") or not parsed.get("name"):
        state["pending_proposal"] = None
        st.session_state.ui_feedback = (
            "warning",
            f"Clarification needed (no changes made): {parsed.get('clarification_needed')}",
        )
        return

    # Stage proposal without mutating the live timetable.
    proposal = plan_disruption(state["timetable"], state["disruptions"], parsed)
    state["pending_proposal"] = proposal
    st.session_state.ui_feedback = (
        "info",
        "Proposal ready below. Review the changes and click **Approve & Apply** or **Reject**.",
    )


def _render_sidebar(state: Dict[str, Any]) -> None:
    """Sidebar with free periods reference, active disruptions, Undo, and Reset."""
    with st.sidebar:
        st.header("Controls")
        col1, col2 = st.columns(2)
        with col1:
            can_undo = len(state["undo_stack"]) > 0
            if st.button("↩️ Undo last", disabled=not can_undo, use_container_width=True):
                if undo_last_change(state):
                    st.session_state.ui_feedback = ("info", "Last approved change undone.")
                    st.rerun()
        with col2:
            if st.button("🔄 Reset", use_container_width=True):
                st.session_state.app_state = create_initial_state()
                st.session_state.ui_feedback = ("info", "Reset to today's original timetable.")
                st.session_state.last_parse_info = None
                st.session_state.message_input = ""
                st.rerun()

        st.divider()
        st.subheader(f"Active Disruptions ({len(state['disruptions'])})")
        if not state["disruptions"]:
            st.caption("None yet.")
        else:
            for idx, d in enumerate(state["disruptions"], start=1):
                st.write(f"{idx}. {_format_disruption_label(d)}")

        st.divider()
        st.subheader("Free Periods Reference")
        st.caption("Substitutes and replacement rooms are allowed ONLY in these slots.")
        st.markdown("**Teachers**")
        for teacher, slots in sorted(FREE_TEACHERS.items()):
            label = ", ".join(slots) if slots else "None"
            st.write(f"- {teacher}: {label}")
        st.markdown("**Rooms**")
        for room, slots in sorted(FREE_ROOMS.items()):
            if slots:
                rtype = "Lab" if room in LAB_ROOMS else "Classroom"
                st.write(f"- {room} ({rtype}): {', '.join(slots)}")


def main() -> None:
    _init_session_state()
    state = st.session_state.app_state
    original_by_id = get_original_by_id()

    _render_sidebar(state)

    # Header
    st.title("ClassRescue")
    st.caption(
        "Report a teacher or room disruption in plain English. "
        "ClassRescue finds affected classes, builds a clash-free fix in plain Python, "
        "explains rejected options, and drafts a short student notice."
    )

    # Quick legend
    st.markdown(
        f"<span style='background:{COLOR_CHANGED};padding:2px 8px;border-radius:4px;margin-right:8px;'>Changed / Repaired</span>"
        f"<span style='background:{COLOR_TIME_CHANGE};padding:2px 8px;border-radius:4px;margin-right:8px;'>Proposed Time Change</span>"
        f"<span style='background:{COLOR_UNSOLVED};padding:2px 8px;border-radius:4px;'>No Solution</span>",
        unsafe_allow_html=True,
    )

    st.divider()

    # 1. Current live timetable
    st.subheader("Current Timetable")
    st.dataframe(
        _build_styled_timetable(state["timetable"], original_by_id),
        hide_index=True,
        use_container_width=True,
    )

    # 2. Report a disruption
    st.subheader("Report a Disruption")
    with st.form("disruption_form", clear_on_submit=False):
        msg = st.text_input(
            "What changed?",
            key="message_input",
            placeholder="e.g., Patil sir is on leave after 11",
        )
        submitted = st.form_submit_button("Analyze Disruption", type="primary")
        if submitted:
            _handle_analyze_message(msg)
            st.rerun()

    # Feedback banner from the last action
    if st.session_state.ui_feedback:
        level, text = st.session_state.ui_feedback
        if level == "success":
            st.success(text)
        elif level == "warning":
            st.warning(text)
        elif level == "error":
            st.error(text)
        else:
            st.info(text)

    # Show parsed JSON (transparency that AI is used ONLY for parsing)
    if st.session_state.last_parse_info:
        info = st.session_state.last_parse_info
        with st.expander(f"Parsed Disruption JSON (source: {info['source']})", expanded=False):
            if info["note"]:
                st.caption(info["note"])
            st.json(info["parsed"])

    # 3. Pending proposal with Approve / Reject buttons (before anything is applied!)
    pending = state.get("pending_proposal")
    if pending is not None:
        st.divider()
        _render_proposal_details(pending, "Pending Proposal (Not Yet Applied)")

        st.subheader("Preview: Updated Timetable")
        st.dataframe(
            _build_styled_timetable(pending["proposed_timetable"], original_by_id),
            hide_index=True,
            use_container_width=True,
        )

        st.subheader("Draft Student Notice")
        word_count = len(pending["notice"].split())
        st.caption(f"Template notice ({word_count} words — limit: under 40 words)")
        st.code(pending["notice"], language=None)

        approve_col, reject_col, _ = st.columns([1.2, 1.0, 2.8])
        with approve_col:
            can_approve = bool(pending["clash_check_passed"])
            if st.button(
                "✅ Approve & Apply",
                type="primary",
                disabled=not can_approve,
                use_container_width=True,
            ):
                if apply_proposal(state, pending):
                    st.session_state.ui_feedback = (
                        "success",
                        "Approved! Timetable updated and student notice ready below.",
                    )
                else:
                    st.session_state.ui_feedback = (
                        "error",
                        "Could not apply proposal because the clash check failed.",
                    )
                st.rerun()
        with reject_col:
            if st.button("❌ Reject", use_container_width=True):
                reject_proposal(state)
                st.session_state.ui_feedback = (
                    "info",
                    "Proposal rejected. No changes were made to the timetable.",
                )
                st.rerun()

    # 4. Last applied result & copyable student notice
    elif state.get("last_result") is not None:
        st.divider()
        _render_proposal_details(state["last_result"], "Last Applied Change")
        st.subheader("Student Notice (Copyable)")
        notice = state["last_notice"]
        st.caption(f"{len(notice.split())} words (under 40 words)")
        st.code(notice, language=None)


if __name__ == "__main__":
    main()
