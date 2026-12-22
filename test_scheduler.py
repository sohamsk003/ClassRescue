"""Acceptance and unit tests for ClassRescue.

Run with either:
    python test_scheduler.py
or:
    pytest -v
"""

from __future__ import annotations

import unittest
from copy import deepcopy

from data import get_initial_timetable
from parser import fallback_parse, validate_parsed
from scheduler import (
    UNASSIGNED,
    apply_proposal,
    create_initial_state,
    plan_disruption,
    reject_proposal,
    undo_last_change,
    validate_timetable,
)


def _find_class(timetable, class_name: str, subject: str):
    for row in timetable:
        if row["class_name"] == class_name and row["subject"] == subject:
            return row
    raise AssertionError(f"Class {class_name} {subject} not found in timetable")


class TestClassRescueAcceptance(unittest.TestCase):
    """Acceptance tests A through E plus extra safety checks."""

    def test_a_patil_leave_after_11(self):
        """A. 'Patil sir is on leave after 11': SY-B DSA 11-12 goes to Deshmukh."""
        parsed = fallback_parse("Patil sir is on leave after 11")
        self.assertEqual(parsed["type"], "teacher")
        self.assertEqual(parsed["name"], "Patil")
        self.assertEqual(parsed["from_time"], "11:00")
        self.assertIsNone(parsed["clarification_needed"])

        state = create_initial_state()
        proposal = plan_disruption(state["timetable"], state["disruptions"], parsed)

        self.assertTrue(proposal["clash_check_passed"], proposal["clash_errors"])
        # Only SY-B DSA (11-12) is affected; 10-11 SY-A DSA is untouched.
        self.assertEqual(len(proposal["affected_classes"]), 1)
        action = proposal["affected_classes"][0]
        self.assertEqual(action["class_name"], "SY-B")
        self.assertEqual(action["subject"], "DSA")
        self.assertEqual(action["new_period"], "11-12")
        self.assertEqual(action["new_faculty"], "Deshmukh")
        self.assertFalse(action["needs_approval"])

        # Rejected options should explain why Joshi, Kulkarni, and Patil weren't picked.
        rejected_names = {r["name"] for r in action["rejected_options"] if r["kind"] == "teacher"}
        self.assertTrue({"Joshi", "Kulkarni", "Patil"}.issubset(rejected_names))
        joshi_rej = next(r for r in action["rejected_options"] if r["name"] == "Joshi")
        self.assertIn("1", joshi_rej["reason"])  # Joshi has 1 class vs Deshmukh's 0

        # Notice must be under 40 words.
        self.assertLess(len(proposal["notice"].split()), 40)

        # Verify staging: state must NOT change until Approve is called.
        before = _find_class(state["timetable"], "SY-B", "DSA")
        self.assertEqual(before["faculty"], "Patil")

        self.assertTrue(apply_proposal(state, proposal))
        after_a = _find_class(state["timetable"], "SY-B", "DSA")
        self.assertEqual(after_a["faculty"], "Deshmukh")
        self.assertEqual(_find_class(state["timetable"], "SY-A", "DSA")["faculty"], "Patil")

    def test_b_lab2_down_after_a(self):
        """B. Then 'Lab 2 PCs are down today': propose SY-A DBMS Lab at 12-13 in Lab 1."""
        state = create_initial_state()
        prop_a = plan_disruption(
            state["timetable"],
            state["disruptions"],
            fallback_parse("Patil sir is on leave after 11"),
        )
        self.assertTrue(apply_proposal(state, prop_a))

        parsed_b = fallback_parse("Lab 2 PCs are down today")
        self.assertEqual(parsed_b["type"], "room")
        self.assertEqual(parsed_b["name"], "Lab 2")
        self.assertIsNone(parsed_b["from_time"])
        self.assertIsNone(parsed_b["clarification_needed"])

        prop_b = plan_disruption(state["timetable"], state["disruptions"], parsed_b)
        self.assertTrue(prop_b["clash_check_passed"], prop_b["clash_errors"])
        self.assertTrue(prop_b["has_time_change"])
        self.assertEqual(len(prop_b["affected_classes"]), 1)

        action = prop_b["affected_classes"][0]
        self.assertEqual(action["class_name"], "SY-A")
        self.assertEqual(action["subject"], "DBMS Lab")
        self.assertEqual(action["new_period"], "12-13")
        self.assertEqual(action["new_room"], "Lab 1")
        self.assertEqual(action["new_faculty"], "Kulkarni")
        self.assertTrue(action["needs_approval"])

        # Classroom 303 should be explicitly rejected for being wrong room type.
        r303 = [r for r in action["rejected_options"] if r["kind"] == "room" and r["name"] == "303"]
        self.assertTrue(any("lab" in r["reason"].lower() for r in r303))

        self.assertLess(len(prop_b["notice"].split()), 40)
        self.assertTrue(apply_proposal(state, prop_b))
        moved = _find_class(state["timetable"], "SY-A", "DBMS Lab")
        self.assertEqual(moved["period"], "12-13")
        self.assertEqual(moved["room"], "Lab 1")
        self.assertEqual(moved["faculty"], "Kulkarni")

    def test_c_deshmukh_absent_after_a_repairs_with_joshi(self):
        """C. After A, 'Deshmukh sir is absent': repair SY-B DSA using Joshi."""
        state = create_initial_state()
        prop_a = plan_disruption(
            state["timetable"],
            state["disruptions"],
            fallback_parse("Patil sir is on leave after 11"),
        )
        self.assertTrue(apply_proposal(state, prop_a))

        parsed_c = fallback_parse("Deshmukh sir is absent")
        self.assertEqual(parsed_c["type"], "teacher")
        self.assertEqual(parsed_c["name"], "Deshmukh")
        self.assertIsNone(parsed_c["from_time"])

        prop_c = plan_disruption(state["timetable"], state["disruptions"], parsed_c)
        self.assertTrue(prop_c["clash_check_passed"], prop_c["clash_errors"])
        self.assertTrue(prop_c["repaired_notices"])
        self.assertEqual(len(prop_c["affected_classes"]), 1)

        action = prop_c["affected_classes"][0]
        self.assertTrue(action["was_earlier_fix"])
        self.assertEqual(action["resolution"], "repaired")
        self.assertEqual(action["class_name"], "SY-B")
        self.assertEqual(action["subject"], "DSA")
        self.assertEqual(action["new_faculty"], "Joshi")
        self.assertEqual(action["new_period"], "11-12")
        self.assertLess(len(prop_c["notice"].split()), 40)

        self.assertTrue(apply_proposal(state, prop_c))
        self.assertEqual(_find_class(state["timetable"], "SY-B", "DSA")["faculty"], "Joshi")

    def test_d_joshi_absent_after_c(self):
        """D. Then 'Joshi sir is absent': no solution for SY-B DSA 11-12, and handle 12-13 Maths."""
        state = create_initial_state()
        for msg in ["Patil sir is on leave after 11", "Deshmukh sir is absent"]:
            prop = plan_disruption(state["timetable"], state["disruptions"], fallback_parse(msg))
            self.assertTrue(apply_proposal(state, prop))

        parsed_d = fallback_parse("Joshi sir is absent")
        prop_d = plan_disruption(state["timetable"], state["disruptions"], parsed_d)

        self.assertTrue(prop_d["clash_check_passed"], prop_d["clash_errors"])
        self.assertEqual(len(prop_d["affected_classes"]), 2)

        dsa_action = next(
            a for a in prop_d["affected_classes"]
            if a["class_name"] == "SY-B" and a["subject"] == "DSA"
        )
        maths_action = next(
            a for a in prop_d["affected_classes"]
            if a["class_name"] == "SY-B" and a["subject"] == "Maths"
        )

        # SY-B DSA 11-12 must report no solution.
        self.assertEqual(dsa_action["resolution"], "no_solution")
        self.assertEqual(dsa_action["new_faculty"], UNASSIGNED)
        self.assertTrue(dsa_action["rejected_options"])

        # SY-B Maths 12-13 must also be handled (Kulkarni is free at 12-13).
        self.assertEqual(maths_action["resolution"], "same_time")
        self.assertEqual(maths_action["new_period"], "12-13")
        self.assertEqual(maths_action["new_faculty"], "Kulkarni")

        self.assertLess(len(prop_d["notice"].split()), 40)
        self.assertTrue(apply_proposal(state, prop_d))

    def test_e_ambiguous_sir_not_coming(self):
        """E. 'Sir is not coming': ask which teacher and make no changes."""
        parsed = fallback_parse("Sir is not coming")
        self.assertEqual(parsed["type"], "teacher")
        self.assertIsNone(parsed["name"])
        self.assertIsNotNone(parsed["clarification_needed"])
        self.assertIn("teacher", parsed["clarification_needed"].lower())

    def test_post_11_phrasing_and_validation(self):
        """'won't be there post 11' should parse to 11:00 and pass validation."""
        parsed = fallback_parse("Patil won't be there post 11")
        validated = validate_parsed(parsed)
        self.assertEqual(validated["type"], "teacher")
        self.assertEqual(validated["name"], "Patil")
        self.assertEqual(validated["from_time"], "11:00")
        self.assertIsNone(validated["clarification_needed"])

    def test_unknown_and_ambiguous_room_validation(self):
        """Unknown or ambiguous room names must trigger a clarification question."""
        unknown = validate_parsed({"type": "room", "name": "999", "from_time": None, "clarification_needed": None})
        self.assertIsNone(unknown["name"])
        self.assertIsNotNone(unknown["clarification_needed"])

        ambig = fallback_parse("Lab is closed today")
        self.assertIsNone(ambig["name"])
        self.assertIsNotNone(ambig["clarification_needed"])
        self.assertIn("Lab 1", ambig["clarification_needed"])
        self.assertIn("Lab 2", ambig["clarification_needed"])

    def test_clash_check_rejects_invalid_timetables(self):
        """Clash checker must catch double-booking, unavailable teacher, non-free sub, and lab mismatch."""
        # 1. Non-free substitute (Kulkarni is NOT free at 11-12).
        bad_sub = get_initial_timetable()
        _find_class(bad_sub, "SY-B", "DSA")["faculty"] = "Kulkarni"
        ok, errors = validate_timetable(bad_sub, [{"type": "teacher", "name": "Patil", "from_time": "11:00"}])
        self.assertFalse(ok)
        self.assertTrue(errors)

        # 2. Unavailable teacher still assigned.
        bad_unavail = get_initial_timetable()
        ok, errors = validate_timetable(bad_unavail, [{"type": "teacher", "name": "Patil", "from_time": "11:00"}])
        self.assertFalse(ok)
        self.assertTrue(any("Unavailable teacher" in e for e in errors))

        # 3. Lab session placed in a classroom.
        bad_lab = get_initial_timetable()
        _find_class(bad_lab, "SY-A", "DBMS Lab")["room"] = "303"
        ok, errors = validate_timetable(bad_lab, [{"type": "room", "name": "Lab 2", "from_time": None}])
        self.assertFalse(ok)
        self.assertTrue(any("Room type" in e for e in errors))

    def test_reject_and_undo_workflow(self):
        """Reject leaves state untouched; Undo reverts the last approved change."""
        state = create_initial_state()
        original = deepcopy(state["timetable"])

        # Rejecting a proposal changes nothing.
        prop_a = plan_disruption(
            state["timetable"],
            state["disruptions"],
            fallback_parse("Patil sir is on leave after 11"),
        )
        state["pending_proposal"] = prop_a
        reject_proposal(state)
        self.assertIsNone(state["pending_proposal"])
        self.assertEqual(state["timetable"], original)
        self.assertEqual(state["disruptions"], [])

        # Approving then undoing restores the previous snapshot cleanly.
        self.assertTrue(apply_proposal(state, prop_a))
        self.assertEqual(_find_class(state["timetable"], "SY-B", "DSA")["faculty"], "Deshmukh")
        self.assertEqual(len(state["undo_stack"]), 1)

        prop_b = plan_disruption(
            state["timetable"],
            state["disruptions"],
            fallback_parse("Lab 2 PCs are down today"),
        )
        self.assertTrue(apply_proposal(state, prop_b))
        self.assertEqual(len(state["undo_stack"]), 2)
        self.assertEqual(_find_class(state["timetable"], "SY-A", "DBMS Lab")["room"], "Lab 1")

        # Undo B -> back to state after A.
        self.assertTrue(undo_last_change(state))
        self.assertEqual(_find_class(state["timetable"], "SY-A", "DBMS Lab")["room"], "Lab 2")
        self.assertEqual(_find_class(state["timetable"], "SY-B", "DSA")["faculty"], "Deshmukh")
        self.assertEqual(len(state["disruptions"]), 1)

        # Undo A -> back to original.
        self.assertTrue(undo_last_change(state))
        self.assertEqual(state["timetable"], original)
        self.assertEqual(state["disruptions"], [])
        self.assertFalse(undo_last_change(state))  # Empty stack returns False.


if __name__ == "__main__":
    unittest.main(verbosity=2)
