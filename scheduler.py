"""Pure-Python scheduling, clash-checking, repair, and notice logic.

No LLM calls and no Streamlit imports live here, so every decision is
deterministic, easy to explain, and directly testable.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional, Tuple

from data import (
    CLASSROOMS,
    FREE_ROOMS,
    FREE_TEACHERS,
    KNOWN_ROOMS,
    KNOWN_TEACHERS,
    LAB_ROOMS,
    PERIOD_START,
    PERIODS,
    get_initial_timetable,
    get_original_by_id,
    is_lab_session,
)

UNASSIGNED = "UNASSIGNED"


def parse_from_hour(from_time: Optional[str]) -> int:
    """Convert a disruption `from_time` string into an integer start hour.

    `None` or empty string means the whole day (returns 0).
    """
    if not from_time:
        return 0
    text = str(from_time).strip()
    if ":" in text:
        return int(text.split(":", 1)[0])
    return int(text)


def is_resource_unavailable(
    resource_type: str,
    name: str,
    period: str,
    disruptions: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Return the matching disruption if a teacher or room is unavailable.

    Returns None when the resource is available in `period`.
    """
    start = PERIOD_START[period]
    for d in disruptions:
        if d.get("type") == resource_type and d.get("name") == name:
            from_hour = parse_from_hour(d.get("from_time"))
            if start >= from_hour:
                return d
    return None


def _count_classes_for_teacher(
    teacher: str,
    timetable: List[Dict[str, str]],
    exclude_id: Optional[str] = None,
) -> int:
    """Count how many active classes a teacher currently teaches today."""
    return sum(
        1
        for row in timetable
        if row["id"] != exclude_id
        and row.get("status") != "unsolved"
        and row["faculty"] == teacher
    )


def _occupying_row(
    timetable: List[Dict[str, str]],
    period: str,
    field: str,
    value: str,
    exclude_id: Optional[str] = None,
) -> Optional[Dict[str, str]]:
    """Return the active row using `field == value` during `period`, if any."""
    for row in timetable:
        if row["id"] == exclude_id:
            continue
        if row.get("status") == "unsolved":
            continue
        if row["period"] == period and row[field] == value:
            return row
    return None


def _room_matches_type(room: str, needs_lab: bool) -> bool:
    """Return True if `room` matches whether the session needs a lab."""
    return (room in LAB_ROOMS) if needs_lab else (room in CLASSROOMS)


def _room_type_label(room: str) -> str:
    return "lab" if room in LAB_ROOMS else "classroom"


def _evaluate_teachers_for_period(
    period: str,
    timetable: List[Dict[str, str]],
    disruptions: List[Dict[str, Any]],
    exclude_id: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Find qualifying free substitute teachers for `period` and explain rejections."""
    candidates: List[Dict[str, Any]] = []
    rejected: List[Dict[str, str]] = []

    for teacher in KNOWN_TEACHERS:
        disruption = is_resource_unavailable("teacher", teacher, period, disruptions)
        if disruption is not None:
            when = disruption.get("from_time") or "all day"
            rejected.append(
                {
                    "kind": "teacher",
                    "name": teacher,
                    "period": period,
                    "reason": f"Unavailable during {period} (disruption from {when}).",
                }
            )
            continue

        busy_row = _occupying_row(timetable, period, "faculty", teacher, exclude_id)
        if busy_row is not None:
            rejected.append(
                {
                    "kind": "teacher",
                    "name": teacher,
                    "period": period,
                    "reason": (
                        f"Already teaching {busy_row['class_name']} "
                        f"{busy_row['subject']} in {busy_row['room']} at {period}."
                    ),
                }
            )
            continue

        free_slots = FREE_TEACHERS.get(teacher, [])
        if period not in free_slots:
            free_desc = ", ".join(free_slots) if free_slots else "none"
            rejected.append(
                {
                    "kind": "teacher",
                    "name": teacher,
                    "period": period,
                    "reason": f"Not listed as free at {period} (free slots: {free_desc}).",
                }
            )
            continue

        load = _count_classes_for_teacher(teacher, timetable, exclude_id)
        candidates.append({"name": teacher, "load": load})

    # Fewest classes today wins; break ties alphabetically for determinism.
    candidates.sort(key=lambda c: (c["load"], c["name"]))

    # Record non-winning qualified candidates as rejected with load reason.
    if len(candidates) > 1:
        winner = candidates[0]
        for runner_up in candidates[1:]:
            rejected.append(
                {
                    "kind": "teacher",
                    "name": runner_up["name"],
                    "period": period,
                    "reason": (
                        f"Free at {period}, but has {runner_up['load']} class(es) today "
                        f"(more than {winner['name']}'s {winner['load']})."
                    ),
                }
            )

    return candidates, rejected


def _evaluate_rooms_for_period(
    period: str,
    needs_lab: bool,
    timetable: List[Dict[str, str]],
    disruptions: List[Dict[str, Any]],
    exclude_id: str,
) -> Tuple[List[str], List[Dict[str, str]]]:
    """Find qualifying free rooms of the right type for `period` and explain rejections."""
    candidates: List[str] = []
    rejected: List[Dict[str, str]] = []
    required_label = "lab" if needs_lab else "classroom"

    for room in KNOWN_ROOMS:
        if not _room_matches_type(room, needs_lab):
            free_note = (
                f"Free at {period}, but wrong "
                if period in FREE_ROOMS.get(room, [])
                else "Wrong "
            )
            rejected.append(
                {
                    "kind": "room",
                    "name": room,
                    "period": period,
                    "reason": (
                        f"{free_note}room type ({_room_type_label(room)}, "
                        f"needs a {required_label})."
                    ),
                }
            )
            continue

        disruption = is_resource_unavailable("room", room, period, disruptions)
        if disruption is not None:
            when = disruption.get("from_time") or "all day"
            rejected.append(
                {
                    "kind": "room",
                    "name": room,
                    "period": period,
                    "reason": f"Unavailable during {period} (disruption from {when}).",
                }
            )
            continue

        busy_row = _occupying_row(timetable, period, "room", room, exclude_id)
        if busy_row is not None:
            rejected.append(
                {
                    "kind": "room",
                    "name": room,
                    "period": period,
                    "reason": (
                        f"Already occupied by {busy_row['class_name']} "
                        f"{busy_row['subject']} at {period}."
                    ),
                }
            )
            continue

        free_slots = FREE_ROOMS.get(room, [])
        if period not in free_slots:
            free_desc = ", ".join(free_slots) if free_slots else "none"
            rejected.append(
                {
                    "kind": "room",
                    "name": room,
                    "period": period,
                    "reason": f"Not listed as free at {period} (free slots: {free_desc}).",
                }
            )
            continue

        candidates.append(room)

    # Sort deterministically; record runner-ups if more than one qualifies.
    candidates.sort()
    if len(candidates) > 1:
        winner = candidates[0]
        for runner_up in candidates[1:]:
            rejected.append(
                {
                    "kind": "room",
                    "name": runner_up,
                    "period": period,
                    "reason": f"Free {required_label} at {period}, but {winner} was chosen first.",
                }
            )

    return candidates, rejected


def _try_same_period_fix(
    row: Dict[str, str],
    need_teacher: bool,
    need_room: bool,
    orig: Dict[str, str],
    timetable: List[Dict[str, str]],
    disruptions: List[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, str]]]:
    """Rule 1: try to fix the class in the same period."""
    period = row["period"]
    needs_lab = is_lab_session(orig)
    rejected: List[Dict[str, str]] = []

    chosen_teacher = row["faculty"]
    chosen_room = row["room"]
    reason_parts: List[str] = []

    if need_teacher:
        teacher_candidates, teacher_rejected = _evaluate_teachers_for_period(
            period, timetable, disruptions, row["id"]
        )
        rejected.extend(teacher_rejected)
        if not teacher_candidates:
            return None, rejected
        winner = teacher_candidates[0]
        chosen_teacher = winner["name"]
        if len(teacher_candidates) > 1:
            reason_parts.append(
                f"{chosen_teacher} is free at {period} and has the fewest classes "
                f"today ({winner['load']})."
            )
        else:
            reason_parts.append(
                f"{chosen_teacher} is the only free substitute teacher at {period}."
            )

    if need_room:
        room_candidates, room_rejected = _evaluate_rooms_for_period(
            period, needs_lab, timetable, disruptions, row["id"]
        )
        rejected.extend(room_rejected)
        if not room_candidates:
            return None, rejected
        chosen_room = room_candidates[0]
        kind_label = "lab" if needs_lab else "classroom"
        reason_parts.append(f"Room {chosen_room} is a free {kind_label} at {period}.")

    fix = {
        "period": period,
        "faculty": chosen_teacher,
        "room": chosen_room,
        "proposed_time_change": False,
        "reason": " ".join(reason_parts),
    }
    return fix, rejected


def _try_later_period_fix(
    row: Dict[str, str],
    orig: Dict[str, str],
    timetable: List[Dict[str, str]],
    disruptions: List[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, str]]]:
    """Rule 2: try moving the class to a later period where class, teacher, and room are free."""
    current_start = PERIOD_START[row["period"]]
    later_periods = [p for p in PERIODS if PERIOD_START[p] > current_start]
    needs_lab = is_lab_session(orig)
    rejected: List[Dict[str, str]] = []

    for later_period in later_periods:
        # 1. The student class must be free in this later period.
        class_busy = _occupying_row(
            timetable, later_period, "class_name", row["class_name"], row["id"]
        )
        if class_busy is not None:
            rejected.append(
                {
                    "kind": "period",
                    "name": later_period,
                    "period": later_period,
                    "reason": (
                        f"Class {row['class_name']} is already attending "
                        f"{class_busy['subject']} at {later_period}."
                    ),
                }
            )
            continue

        # 2. Pick a teacher: keep the same/original teacher if free and available.
        preferred_teacher = orig["faculty"]
        chosen_teacher: Optional[str] = None
        kept_same_teacher = False

        pref_disruption = is_resource_unavailable(
            "teacher", preferred_teacher, later_period, disruptions
        )
        pref_busy = _occupying_row(
            timetable, later_period, "faculty", preferred_teacher, row["id"]
        )
        pref_free = later_period in FREE_TEACHERS.get(preferred_teacher, [])

        if pref_disruption is None and pref_busy is None and pref_free:
            chosen_teacher = preferred_teacher
            kept_same_teacher = True
        else:
            teacher_candidates, teacher_rejected = _evaluate_teachers_for_period(
                later_period, timetable, disruptions, row["id"]
            )
            rejected.extend(teacher_rejected)
            if teacher_candidates:
                chosen_teacher = teacher_candidates[0]["name"]

        if chosen_teacher is None:
            continue

        # 3. Pick a room of the right type that is free in this later period.
        room_candidates, room_rejected = _evaluate_rooms_for_period(
            later_period, needs_lab, timetable, disruptions, row["id"]
        )
        rejected.extend(room_rejected)

        if not room_candidates:
            continue

        chosen_room = room_candidates[0]
        teacher_note = (
            f"keeping same teacher {chosen_teacher}"
            if kept_same_teacher
            else f"with substitute {chosen_teacher}"
        )
        kind_label = "lab" if needs_lab else "classroom"
        reason = (
            f"No same-time option at {row['period']}. Moved to later period "
            f"{later_period} ({teacher_note}) in free {kind_label} {chosen_room}; "
            f"class {row['class_name']} is free then. Coordinator approval required."
        )
        return (
            {
                "period": later_period,
                "faculty": chosen_teacher,
                "room": chosen_room,
                "proposed_time_change": True,
                "reason": reason,
            },
            rejected,
        )

    return None, rejected


def validate_timetable(
    timetable: List[Dict[str, str]],
    disruptions: List[Dict[str, Any]],
    original_by_id: Optional[Dict[str, Dict[str, str]]] = None,
) -> Tuple[bool, List[str]]:
    """Verify a proposed timetable has zero clashes or rule violations.

    Checks:
    1. No teacher, class, or room is used twice in the same period.
    2. No unavailable teacher or room is used at/after its disruption time.
    3. Every substitute teacher or new room (vs original timetable) was
       listed as free in FREE_TEACHERS / FREE_ROOMS for that period.
    4. Lab sessions remain in lab rooms; classroom sessions stay in classrooms.
    """
    if original_by_id is None:
        original_by_id = get_original_by_id()

    errors: List[str] = []
    seen_teacher: Dict[Tuple[str, str], str] = {}
    seen_class: Dict[Tuple[str, str], str] = {}
    seen_room: Dict[Tuple[str, str], str] = {}

    for row in timetable:
        label = f"{row['class_name']} {row['subject']} ({row['period']})"

        # Unsolved sessions are intentionally unassigned and reported to the coordinator.
        if row.get("status") == "unsolved":
            if row.get("faculty") != UNASSIGNED and is_resource_unavailable(
                "teacher", row.get("faculty", ""), row["period"], disruptions
            ):
                errors.append(f"{label}: unsolved row still references unavailable teacher {row['faculty']}.")
            continue

        period = row["period"]
        faculty = row["faculty"]
        room = row["room"]
        class_name = row["class_name"]

        if period not in PERIODS:
            errors.append(f"{label}: unknown period '{period}'.")
            continue
        if faculty not in KNOWN_TEACHERS:
            errors.append(f"{label}: unknown teacher '{faculty}'.")
        if room not in KNOWN_ROOMS:
            errors.append(f"{label}: unknown room '{room}'.")

        # 1. Double-booking checks.
        t_key = (period, faculty)
        if t_key in seen_teacher:
            errors.append(f"Teacher clash: {faculty} booked twice in {period} ({seen_teacher[t_key]} & {label}).")
        else:
            seen_teacher[t_key] = label

        c_key = (period, class_name)
        if c_key in seen_class:
            errors.append(f"Class clash: {class_name} booked twice in {period} ({seen_class[c_key]} & {label}).")
        else:
            seen_class[c_key] = label

        r_key = (period, room)
        if r_key in seen_room:
            errors.append(f"Room clash: {room} booked twice in {period} ({seen_room[r_key]} & {label}).")
        else:
            seen_room[r_key] = label

        # 2. Unavailability checks.
        t_dis = is_resource_unavailable("teacher", faculty, period, disruptions)
        if t_dis is not None:
            errors.append(f"Unavailable teacher used: {faculty} in {period} ({label}).")

        r_dis = is_resource_unavailable("room", room, period, disruptions)
        if r_dis is not None:
            errors.append(f"Unavailable room used: {room} in {period} ({label}).")

        # 3 & 4. Free-period & room-type checks against original schedule.
        orig = original_by_id.get(row["id"])
        if orig is not None:
            if is_lab_session(orig) and room not in LAB_ROOMS:
                errors.append(f"Room type violation: lab session {label} assigned to non-lab room '{room}'.")
            if not is_lab_session(orig) and room not in CLASSROOMS:
                errors.append(f"Room type violation: classroom session {label} assigned to lab '{room}'.")

            moved = period != orig["period"]
            if faculty != orig["faculty"] or moved:
                if period not in FREE_TEACHERS.get(faculty, []):
                    errors.append(
                        f"Teacher {faculty} was not free at {period} for {label}."
                    )
            if room != orig["room"]:
                if period not in FREE_ROOMS.get(room, []):
                    errors.append(
                        f"Room {room} was not free at {period} for {label}."
                    )

    return len(errors) == 0, errors


def _format_single_notice(action: Dict[str, Any]) -> str:
    """Build a short template-based sentence for one affected class."""
    cls = action["class_name"]
    subj = action["subject"]
    old_p = action["old_period"]
    new_p = action["new_period"]
    old_t = action["old_faculty"]
    new_t = action["new_faculty"]
    old_r = action["old_room"]
    new_r = action["new_room"]

    if action["resolution"] == "no_solution":
        return f"{cls} {subj} ({old_p}) is cancelled for now; no cover available."

    if new_p != old_p:
        parts = [f"{cls} {subj} moved {old_p} to {new_p}"]
        if new_r != old_r:
            parts.append(f"in {new_r}")
        if new_t != old_t:
            parts.append(f"with {new_t}")
        else:
            parts.append(f"({new_t})")
        return " ".join(parts) + "."

    if new_t != old_t and new_r != old_r:
        return f"{cls} {subj} ({new_p}): {new_t} in {new_r}."
    if new_t != old_t:
        return f"{cls} {subj} ({new_p}) in {new_r}: taken by {new_t} (replaces {old_t})."
    if new_r != old_r:
        return f"{cls} {subj} ({new_p}) by {new_t}: moved to {new_r} (was {old_r})."
    return f"{cls} {subj} ({old_p}) unchanged."


def build_student_notice(actions: List[Dict[str, Any]]) -> str:
    """Generate a copyable template-based notice guaranteed to stay under 40 words."""
    if not actions:
        return "Notice: No timetable changes are required today."

    sentences = [_format_single_notice(a) for a in actions]
    notice = "Notice: " + " ".join(sentences)
    if len(notice.split()) < 40:
        return notice

    # Compact fallback template when many classes change in one disruption.
    compact_parts = []
    for a in actions:
        if a["resolution"] == "no_solution":
            compact_parts.append(f"{a['class_name']} {a['subject']} {a['old_period']} suspended")
        elif a["new_period"] != a["old_period"]:
            compact_parts.append(
                f"{a['class_name']} {a['subject']}->{a['new_period']} {a['new_room']}"
            )
        elif a["new_faculty"] != a["old_faculty"]:
            compact_parts.append(
                f"{a['class_name']} {a['subject']} {a['new_period']}:{a['new_faculty']}"
            )
        else:
            compact_parts.append(
                f"{a['class_name']} {a['subject']} {a['new_period']}:{a['new_room']}"
            )
    short = "Notice: " + "; ".join(compact_parts) + "."
    words = short.split()
    return " ".join(words[:39]) if len(words) >= 40 else short


def plan_disruption(
    current_timetable: List[Dict[str, str]],
    existing_disruptions: List[Dict[str, Any]],
    new_disruption: Dict[str, Any],
) -> Dict[str, Any]:
    """Compute a proposed timetable update for a single new disruption.

    Pure function: does NOT mutate `current_timetable` or `existing_disruptions`.
    The UI stages this proposal until the coordinator clicks Approve or Reject.
    """
    working = deepcopy(current_timetable)
    original_by_id = get_original_by_id()
    all_disruptions = deepcopy(existing_disruptions) + [deepcopy(new_disruption)]

    # Find every class row affected by the new disruption OR an invalidated earlier fix.
    affected_rows: List[Dict[str, str]] = []
    for row in working:
        if row.get("status") == "unsolved":
            continue
        t_bad = is_resource_unavailable("teacher", row["faculty"], row["period"], all_disruptions)
        r_bad = is_resource_unavailable("room", row["room"], row["period"], all_disruptions)
        if t_bad is not None or r_bad is not None:
            affected_rows.append(row)

    # Process in chronological order so earlier periods see later classes as occupied.
    affected_rows.sort(key=lambda r: (PERIOD_START[r["period"]], r["id"]))

    actions: List[Dict[str, Any]] = []
    repaired_notices: List[str] = []
    has_time_change = False

    for row in affected_rows:
        orig = original_by_id[row["id"]]
        old_period = row["period"]
        old_faculty = row["faculty"]
        old_room = row["room"]
        was_earlier_fix = row.get("status") in {"changed", "repaired", "time_change"}

        need_teacher = (
            is_resource_unavailable("teacher", old_faculty, old_period, all_disruptions)
            is not None
        )
        need_room = (
            is_resource_unavailable("room", old_room, old_period, all_disruptions)
            is not None
        )

        if was_earlier_fix:
            broken_item = old_faculty if need_teacher else old_room
            repaired_notices.append(
                f"Earlier fix for {row['class_name']} {row['subject']} ({old_period}) "
                f"using {broken_item} no longer works and must be repaired."
            )

        rejected_options: List[Dict[str, str]] = []

        # Rule 1: same time (free substitute teacher or free room of right type).
        fix, same_rejected = _try_same_period_fix(
            row, need_teacher, need_room, orig, working, all_disruptions
        )
        rejected_options.extend(same_rejected)

        # Rule 2: later period where class, teacher, and room are all free.
        if fix is None:
            fix, later_rejected = _try_later_period_fix(
                row, orig, working, all_disruptions
            )
            rejected_options.extend(later_rejected)

        if fix is not None:
            row["period"] = fix["period"]
            row["faculty"] = fix["faculty"]
            row["room"] = fix["room"]
            if fix["proposed_time_change"]:
                row["status"] = "time_change"
                has_time_change = True
                resolution = "time_change"
            elif was_earlier_fix:
                row["status"] = "repaired"
                resolution = "repaired"
            else:
                row["status"] = "changed"
                resolution = "same_time"
            row["note"] = fix["reason"]
            reason = fix["reason"]
            if was_earlier_fix:
                reason = (
                    f"Repaired earlier fix (previous {old_faculty if need_teacher else old_room} "
                    f"became unavailable). {reason}"
                )
        else:
            # Rule 3: no solution exists; mark clearly as unsolved so no unavailable resource stays.
            row["faculty"] = UNASSIGNED if need_teacher else row["faculty"]
            row["room"] = UNASSIGNED if need_room else row["room"]
            row["status"] = "unsolved"
            resolution = "no_solution"
            reason = (
                f"No solution for {row['class_name']} {row['subject']} ({old_period}): "
                f"no free substitute/room available at {old_period} or any later period."
            )
            row["note"] = reason

        actions.append(
            {
                "id": row["id"],
                "class_name": row["class_name"],
                "subject": row["subject"],
                "old_period": old_period,
                "new_period": row["period"],
                "old_faculty": old_faculty,
                "new_faculty": row["faculty"],
                "old_room": old_room,
                "new_room": row["room"],
                "was_earlier_fix": was_earlier_fix,
                "resolution": resolution,
                "needs_approval": resolution == "time_change",
                "reason": reason,
                "rejected_options": rejected_options,
            }
        )

    # Sort final timetable chronologically for tidy display.
    working.sort(key=lambda r: (PERIOD_START[r["period"]], r["class_name"], r["id"]))

    clash_ok, clash_errors = validate_timetable(working, all_disruptions, original_by_id)
    notice = build_student_notice(actions)

    return {
        "disruption": deepcopy(new_disruption),
        "all_disruptions": all_disruptions,
        "affected_classes": actions,
        "repaired_notices": repaired_notices,
        "has_time_change": has_time_change,
        "proposed_timetable": working if clash_ok else deepcopy(current_timetable),
        "clash_check_passed": clash_ok,
        "clash_errors": clash_errors,
        "notice": notice,
    }


def create_initial_state() -> Dict[str, Any]:
    """Create a fresh app state dict (used by Streamlit session_state and tests)."""
    return {
        "timetable": get_initial_timetable(),
        "disruptions": [],
        "undo_stack": [],
        "history": [],
        "pending_proposal": None,
        "last_result": None,
        "last_notice": "",
    }


def apply_proposal(state: Dict[str, Any], proposal: Dict[str, Any]) -> bool:
    """Apply an approved proposal to `state`, saving an undo snapshot first.

    Returns False without changing `state` if the proposal failed the clash check.
    """
    if not proposal.get("clash_check_passed", False):
        return False

    snapshot = {
        "timetable": deepcopy(state["timetable"]),
        "disruptions": deepcopy(state["disruptions"]),
        "history": deepcopy(state["history"]),
        "last_result": deepcopy(state["last_result"]),
        "last_notice": state["last_notice"],
    }
    state["undo_stack"].append(snapshot)
    state["timetable"] = deepcopy(proposal["proposed_timetable"])
    state["disruptions"] = deepcopy(proposal["all_disruptions"])
    state["history"].append(
        {
            "disruption": deepcopy(proposal["disruption"]),
            "notice": proposal["notice"],
            "actions_count": len(proposal["affected_classes"]),
        }
    )
    state["last_result"] = deepcopy(proposal)
    state["last_notice"] = proposal["notice"]
    state["pending_proposal"] = None
    return True


def reject_proposal(state: Dict[str, Any]) -> None:
    """Discard the pending proposal without changing the live timetable."""
    state["pending_proposal"] = None


def undo_last_change(state: Dict[str, Any]) -> bool:
    """Revert the most recently approved timetable change.

    Returns True if a change was undone, False if the undo stack was empty.
    """
    if not state.get("undo_stack"):
        return False

    snapshot = state["undo_stack"].pop()
    state["timetable"] = snapshot["timetable"]
    state["disruptions"] = snapshot["disruptions"]
    state["history"] = snapshot["history"]
    state["last_result"] = snapshot["last_result"]
    state["last_notice"] = snapshot["last_notice"]
    state["pending_proposal"] = None
    return True
