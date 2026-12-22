"""Static timetable data and domain constants for ClassRescue.

All times use 24-hour format (e.g., "10-11" means 10:00 to 11:00).
Keep this file plain Python with no external dependencies so it is easy
to edit and test.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Dict, List, Set

# Ordered teaching periods for the day (24-hour clock).
PERIODS: List[str] = ["10-11", "11-12", "12-13"]

# Map each period label to its integer start hour for simple comparisons.
PERIOD_START: Dict[str, int] = {
    "10-11": 10,
    "11-12": 11,
    "12-13": 12,
}

# Room classification: a lab session MUST stay in a lab.
LAB_ROOMS: Set[str] = {"Lab 1", "Lab 2"}
CLASSROOMS: Set[str] = {"301", "302", "303"}
ALL_ROOMS: Set[str] = LAB_ROOMS | CLASSROOMS

# Today's initial timetable.
# Each entry gets a stable `id` so we can track original values across repairs.
INITIAL_CLASSES: List[Dict[str, str]] = [
    {
        "id": "C1",
        "period": "10-11",
        "class_name": "SY-A",
        "subject": "DSA",
        "faculty": "Patil",
        "room": "301",
    },
    {
        "id": "C2",
        "period": "11-12",
        "class_name": "SY-A",
        "subject": "DBMS Lab",
        "faculty": "Kulkarni",
        "room": "Lab 2",
    },
    {
        "id": "C3",
        "period": "11-12",
        "class_name": "SY-B",
        "subject": "DSA",
        "faculty": "Patil",
        "room": "302",
    },
    {
        "id": "C4",
        "period": "12-13",
        "class_name": "SY-B",
        "subject": "Maths",
        "faculty": "Joshi",
        "room": "302",
    },
]

# Free periods where substitute teachers are allowed to take a class.
# Converted from ranges:
# - Joshi 10-12     -> 10-11, 11-12
# - Deshmukh 11-13  -> 11-12, 12-13
# - Kulkarni 12-13  -> 12-13
FREE_TEACHERS: Dict[str, List[str]] = {
    "Joshi": ["10-11", "11-12"],
    "Deshmukh": ["11-12", "12-13"],
    "Kulkarni": ["12-13"],
    "Patil": [],
}

# Free periods where replacement rooms are allowed to be used.
# Converted from ranges:
# - Room 303 10-13 -> 10-11, 11-12, 12-13
# - Lab 1 12-13    -> 12-13
FREE_ROOMS: Dict[str, List[str]] = {
    "303": ["10-11", "11-12", "12-13"],
    "Lab 1": ["12-13"],
    "Lab 2": [],
    "301": [],
    "302": [],
}

# Canonical sets of known entities (used by both parser validation & scheduler).
KNOWN_TEACHERS: List[str] = sorted(
    set(FREE_TEACHERS.keys()) | {c["faculty"] for c in INITIAL_CLASSES}
)
KNOWN_ROOMS: List[str] = sorted(ALL_ROOMS)


def is_lab_session(session: Dict[str, str]) -> bool:
    """Return True if a class session requires a lab room."""
    return (
        session.get("room") in LAB_ROOMS
        or "lab" in session.get("subject", "").lower()
    )


def get_initial_timetable() -> List[Dict[str, str]]:
    """Return a fresh deep copy of today's initial timetable."""
    timetable = deepcopy(INITIAL_CLASSES)
    for row in timetable:
        row["status"] = "original"
        row["note"] = ""
    return timetable


def get_original_by_id() -> Dict[str, Dict[str, str]]:
    """Lookup map from session id to its original schedule row."""
    return {row["id"]: deepcopy(row) for row in INITIAL_CLASSES}
