"""Natural-language disruption parser for ClassRescue.

The LLM (Gemini by default) is used ONLY to turn a coordinator's message
into a small, validated JSON object:
    {
        "type": "teacher" | "room" | None,
        "name": str | None,
        "from_time": "HH:00" | None,
        "clarification_needed": str | None,
    }

If the API key is missing or the API call fails, a deterministic
keyword-based fallback parser handles the message instead.
All scheduling decisions happen in plain Python in scheduler.py.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Optional, Tuple

from data import KNOWN_ROOMS, KNOWN_TEACHERS, LAB_ROOMS

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

SYSTEM_PROMPT = f"""You parse timetable disruption messages into JSON.
Return ONLY valid JSON with exactly these four keys:
- "type": "teacher" or "room" or null
- "name": exact canonical name from the known lists below, or null if missing/unknown/ambiguous
- "from_time": 24-hour string like "11:00" if a start time is given, or null for whole day
- "clarification_needed": a short question string if name or type is missing/unknown/ambiguous, else null

Known teachers: {", ".join(KNOWN_TEACHERS)}
Known rooms: {", ".join(KNOWN_ROOMS)}

Rules:
- "after 11", "post 11", "from 11" all mean "11:00".
- "today", "all day", or no time mentioned means null.
- Never invent a teacher or room name outside the known lists.
- If a message says "sir is not coming" or "lab is closed" without specifying which one, set "name" to null and ask which one in "clarification_needed".
- If two names are mentioned ambiguously (e.g. "Patil or Joshi"), set "name" to null and ask which one.
- Do not make any scheduling decisions."""


def _empty_result(
    clarification: str,
    dtype: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "type": dtype,
        "name": None,
        "from_time": None,
        "clarification_needed": clarification,
    }


def _normalize_from_time(raw_time: Any) -> Optional[str]:
    """Normalize time strings like '11', '11:00', '1 pm' to 'HH:00' or None."""
    if raw_time is None:
        return None
    text = str(raw_time).strip().lower()
    if not text or text in {"null", "none", "all day", "whole day", "today"}:
        return None

    match = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", text)
    if not match:
        return None

    hour = int(match.group(1))
    ampm = match.group(3)
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    if not (0 <= hour <= 23):
        return None
    return f"{hour:02d}:00"


def _canonical_teacher(raw_name: str) -> Optional[str]:
    """Match a teacher name case-insensitively against KNOWN_TEACHERS."""
    cleaned = re.sub(r"\b(sir|madam|ma'am|maam|prof|professor|mr|mrs|ms|dr)\b\.?", "", raw_name, flags=re.I)
    cleaned = cleaned.strip().lower()
    for teacher in KNOWN_TEACHERS:
        if teacher.lower() == cleaned:
            return teacher
    return None


def _canonical_room(raw_name: str) -> Optional[str]:
    """Match a room name case-insensitively against KNOWN_ROOMS."""
    cleaned = re.sub(r"\broom\b", "", raw_name, flags=re.I).strip().lower()
    cleaned_compact = re.sub(r"\s+", "", cleaned)
    for room in KNOWN_ROOMS:
        if room.lower() == cleaned or re.sub(r"\s+", "", room.lower()) == cleaned_compact:
            return room
    return None


def validate_parsed(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Validate parsed JSON against the known teachers, rooms, and time format."""
    if not isinstance(raw, dict):
        return _empty_result(
            "Could not understand the message. Please specify a teacher or room."
        )

    dtype = raw.get("type")
    if isinstance(dtype, str):
        dtype = dtype.strip().lower()
    if dtype not in {"teacher", "room"}:
        dtype = None

    name = raw.get("name")
    from_time = _normalize_from_time(raw.get("from_time"))
    clarification = raw.get("clarification_needed")
    if isinstance(clarification, str):
        clarification = clarification.strip() or None
    else:
        clarification = None

    # If the parser already asked a question or omitted the name, return safely.
    if not name or not isinstance(name, str):
        if clarification is None:
            if dtype == "teacher":
                clarification = (
                    f"Which teacher is unavailable? Known teachers: {', '.join(KNOWN_TEACHERS)}."
                )
            elif dtype == "room":
                clarification = (
                    f"Which room is unavailable? Known rooms: {', '.join(KNOWN_ROOMS)}."
                )
            else:
                clarification = (
                    "Please specify which teacher or room is unavailable. "
                    f"Teachers: {', '.join(KNOWN_TEACHERS)}. Rooms: {', '.join(KNOWN_ROOMS)}."
                )
        return {
            "type": dtype,
            "name": None,
            "from_time": from_time,
            "clarification_needed": clarification,
        }

    # Try canonicalizing against known teachers/rooms.
    canonical: Optional[str] = None
    if dtype == "teacher":
        canonical = _canonical_teacher(name)
        if canonical is None:
            return _empty_result(
                f"Unknown teacher '{name}'. Known teachers: {', '.join(KNOWN_TEACHERS)}.",
                dtype="teacher",
            )
    elif dtype == "room":
        canonical = _canonical_room(name)
        if canonical is None:
            return _empty_result(
                f"Unknown room '{name}'. Known rooms: {', '.join(KNOWN_ROOMS)}.",
                dtype="room",
            )
    else:
        # Infer type only if name uniquely matches a known entity.
        t_match = _canonical_teacher(name)
        r_match = _canonical_room(name)
        if t_match and not r_match:
            dtype, canonical = "teacher", t_match
        elif r_match and not t_match:
            dtype, canonical = "room", r_match
        else:
            return _empty_result(
                f"'{name}' is not recognized. Teachers: {', '.join(KNOWN_TEACHERS)}. "
                f"Rooms: {', '.join(KNOWN_ROOMS)}."
            )

    return {
        "type": dtype,
        "name": canonical,
        "from_time": from_time,
        "clarification_needed": clarification,
    }


def _extract_time_from_text(text: str) -> Optional[str]:
    """Extract phrases like 'after 11', 'post 11', 'from 11:00', 'after 1 pm'."""
    patterns = [
        r"\b(?:after|post|from|since|starting(?:\s+at)?)\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b",
        r"\b(\d{1,2}:\d{2})\s*(?:onwards?|onward)\b",
        r"\b(\d{1,2})\s*(am|pm)\s*(?:onwards?|onward)\b",
    ]
    lower = text.lower()
    for pat in patterns:
        match = re.search(pat, lower)
        if match:
            raw = " ".join(g for g in match.groups() if g)
            normalized = _normalize_from_time(raw)
            if normalized is not None:
                return normalized
    return None


def fallback_parse(message: str) -> Dict[str, Any]:
    """Keyword-based fallback parser (also used when Gemini secrets are unavailable)."""
    text = (message or "").strip()
    if not text:
        return _empty_result("Please enter a disruption message.")

    lower = text.lower()
    from_time = _extract_time_from_text(text)

    # Detect all known teacher mentions.
    matched_teachers = [
        t for t in KNOWN_TEACHERS if re.search(rf"\b{re.escape(t.lower())}\b", lower)
    ]

    # Detect all known room mentions (handles "Lab 2", "lab2", "Room 303", "303").
    matched_rooms = []
    for room in KNOWN_ROOMS:
        room_lower = room.lower()
        room_compact = room_lower.replace(" ", "")
        if re.search(rf"\b{re.escape(room_lower)}\b", lower) or (
            room_compact != room_lower
            and re.search(rf"\b{re.escape(room_compact)}\b", lower)
        ):
            matched_rooms.append(room)

    # Check for unknown room/lab numbers like "Room 999" or "Lab 5".
    unknown_room_match = re.search(r"\b(room|lab)\s+(\d{1,4})\b", lower)
    if unknown_room_match and not matched_rooms:
        candidate = f"{unknown_room_match.group(1).title()} {unknown_room_match.group(2)}"
        return _empty_result(
            f"Unknown room '{candidate}'. Known rooms: {', '.join(KNOWN_ROOMS)}.",
            dtype="room",
        )

    # Ambiguous: both teachers and rooms, or multiple of the same type.
    if len(matched_teachers) > 1:
        return {
            "type": "teacher",
            "name": None,
            "from_time": from_time,
            "clarification_needed": (
                f"Multiple teachers mentioned ({', '.join(matched_teachers)}). "
                "Which teacher is unavailable?"
            ),
        }
    if len(matched_rooms) > 1:
        return {
            "type": "room",
            "name": None,
            "from_time": from_time,
            "clarification_needed": (
                f"Multiple rooms mentioned ({', '.join(matched_rooms)}). "
                "Which room is unavailable?"
            ),
        }
    if matched_teachers and matched_rooms:
        return {
            "type": None,
            "name": None,
            "from_time": from_time,
            "clarification_needed": (
                f"You mentioned both teacher {matched_teachers[0]} and room {matched_rooms[0]}. "
                "Please report one disruption at a time."
            ),
        }

    if len(matched_teachers) == 1:
        return validate_parsed(
            {
                "type": "teacher",
                "name": matched_teachers[0],
                "from_time": from_time,
                "clarification_needed": None,
            }
        )

    if len(matched_rooms) == 1:
        return validate_parsed(
            {
                "type": "room",
                "name": matched_rooms[0],
                "from_time": from_time,
                "clarification_needed": None,
            }
        )

    # Generic teacher keywords without a name -> ask which teacher.
    if re.search(r"\b(sir|madam|ma'am|maam|teacher|faculty|professor|prof)\b", lower):
        return {
            "type": "teacher",
            "name": None,
            "from_time": from_time,
            "clarification_needed": (
                f"Which teacher is unavailable? Known teachers: {', '.join(KNOWN_TEACHERS)}."
            ),
        }

    # Generic lab keyword without a number -> ask which lab.
    if re.search(r"\blab\b", lower):
        labs = ", ".join(sorted(LAB_ROOMS))
        return {
            "type": "room",
            "name": None,
            "from_time": from_time,
            "clarification_needed": f"Which lab is unavailable? Known labs: {labs}.",
        }

    # Generic room/classroom keyword without a number -> ask which room.
    if re.search(r"\b(room|classroom|projector|ac|pcs?)\b", lower):
        return {
            "type": "room",
            "name": None,
            "from_time": from_time,
            "clarification_needed": (
                f"Which room is unavailable? Known rooms: {', '.join(KNOWN_ROOMS)}."
            ),
        }

    return {
        "type": None,
        "name": None,
        "from_time": from_time,
        "clarification_needed": (
            "I couldn't tell which teacher or room is affected. "
            f"Teachers: {', '.join(KNOWN_TEACHERS)}. Rooms: {', '.join(KNOWN_ROOMS)}."
        ),
    }


def _get_gemini_config() -> Tuple[Optional[str], str]:
    """Read Gemini API key and model name from Streamlit secrets (with env fallback)."""
    api_key: Optional[str] = None
    model_name: str = DEFAULT_GEMINI_MODEL

    try:
        import streamlit as st

        secrets = st.secrets
        api_key = secrets.get("GEMINI_API_KEY") or None
        model_name = secrets.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
    except Exception:
        # Running outside Streamlit (e.g. unit tests) or secrets.toml not created yet.
        api_key = os.getenv("GEMINI_API_KEY") or None
        model_name = os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL

    return api_key, model_name


def _extract_json_object(text: str) -> Dict[str, Any]:
    """Parse JSON from an LLM response, stripping optional markdown code fences."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.S)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_match = re.search(r"\{.*\}", cleaned, flags=re.S)
        if brace_match:
            cleaned = brace_match.group(0)
    return json.loads(cleaned)


def parse_message(message: str) -> Tuple[Dict[str, Any], str, Optional[str]]:
    """Parse a disruption message using Gemini, falling back to keywords on failure.

    Returns:
        (parsed_dict, source, note)
        - source is "gemini" or "fallback"
        - note explains why fallback was used (or None when Gemini succeeded)
    """
    api_key, model_name = _get_gemini_config()
    if not api_key:
        return (
            fallback_parse(message),
            "fallback",
            "No GEMINI_API_KEY found in Streamlit secrets; used keyword fallback parser.",
        )

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model_name,
            contents=message,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.0,
                response_mime_type="application/json",
            ),
        )
        raw_text = response.text or ""
        raw_json = _extract_json_object(raw_text)
        validated = validate_parsed(raw_json)
        return validated, "gemini", None
    except Exception as exc:
        return (
            fallback_parse(message),
            "fallback",
            f"Gemini API failed ({type(exc).__name__}); used keyword fallback parser.",
        )


def parse_disruption(message: str) -> Dict[str, Any]:
    """Convenience wrapper returning only the validated 4-key dict."""
    parsed, _, _ = parse_message(message)
    return parsed
