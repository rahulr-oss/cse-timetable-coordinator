import re


ROOM_ALLOCATION_PATTERN = re.compile(
    r"\b(?P<semester>VIII|VII|VI|IV|V|III|II|I)"
    r"[:\s-]+"
    r"(?P<stream>[A-Za-z]{2,6})"
    r"[\s-]+"
    r"(?P<timetable>T\d+(?:\([A-Za-z0-9]+\))?)"
    r"[\s-]+"
    r"(?P<room>[A-Za-z]{2,5}[\s-]?\d{2,4}[A-Za-z]?)"
    r"(?:\s+(?P<subject>.+))?$",
    re.IGNORECASE,
)


def normalize_room(raw_room):
    """Normalize room variants like 'jwb-107', 'JWB107', 'JWB  107' -> 'JWB 107'."""
    cleaned = re.sub(r"[\s-]+", " ", raw_room.strip().upper())
    cleaned = re.sub(r"^([A-Z]{2,5})(\d)", r"\1 \2", cleaned)
    return cleaned


def _room_sort_key(room_name):
    """Sort naturally by building code and numeric room number (e.g., JWB 102 before JWB 107)."""
    match = re.match(r"^([A-Z]+)\s*(\d+)([A-Z]*)$", room_name)
    if match:
        return (match.group(1), int(match.group(2)), match.group(3))
    return (room_name, 0, "")


def parse_room_allocation(raw_text):
    """
    Validate and extract (semester, stream, timetable, room, subject)
    from a timetable cell string. Returns None if the cell is not a valid
    classroom allocation.
    """
    if not raw_text:
        return None

    collapsed = re.sub(r"\s+", " ", str(raw_text).strip())
    if not collapsed:
        return None

    match = ROOM_ALLOCATION_PATTERN.search(collapsed)
    if not match:
        return None

    subject = (match.group("subject") or "").strip()

    return {
        "semester": match.group("semester").upper(),
        "stream": match.group("stream").upper(),
        "timetable": match.group("timetable").upper(),
        "room": normalize_room(match.group("room")),
        "subject": subject if subject else "—",
        "raw": collapsed,
    }


def get_room_availability(day, period, db_conn):
    """
    Extract all unique classrooms across the entire department timetable
    and compute occupancy for the selected day and period.
    """
    query = """
        SELECT
            t.faculty_id,
            f.name AS faculty_name,
            t.day,
            t.period,
            t.subject_details
        FROM timetable t
        JOIN faculty f ON f.id = t.faculty_id
        WHERE t.is_occupied = TRUE
          AND t.subject_details IS NOT NULL
          AND TRIM(t.subject_details) <> '';
    """

    with db_conn.cursor() as cursor:
        cursor.execute(query)
        rows = cursor.fetchall()

    all_rooms = set()
    occupied_map = {}

    for row in rows:
        parsed = parse_room_allocation(row["subject_details"])
        if not parsed:
            continue

        room_code = parsed["room"]
        all_rooms.add(room_code)

        if row["day"] == day and int(row["period"]) == int(period):
            occupied_map.setdefault(room_code, []).append(
                {
                    "room": room_code,
                    "faculty_id": row["faculty_id"],
                    "faculty_name": row["faculty_name"],
                    "semester": parsed["semester"],
                    "stream": parsed["stream"],
                    "timetable": parsed["timetable"],
                    "subject": parsed["subject"],
                    "day": day,
                    "period": int(period),
                }
            )

    sorted_rooms = sorted(all_rooms, key=_room_sort_key)

    room_cards = []
    occupied_count = 0
    available_count = 0

    for room_code in sorted_rooms:
        allocations = occupied_map.get(room_code, [])
        is_occupied = len(allocations) > 0

        if is_occupied:
            occupied_count += 1
        else:
            available_count += 1

        room_cards.append(
            {
                "room": room_code,
                "is_occupied": is_occupied,
                "status": "OCCUPIED" if is_occupied else "AVAILABLE",
                "allocations": allocations,
            }
        )

    return {
        "total_rooms": len(sorted_rooms),
        "occupied_count": occupied_count,
        "available_count": available_count,
        "rooms": room_cards,
    }