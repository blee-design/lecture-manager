"""Shared Study Timetable / Planner core logic (used by both CLI and Pomodoro)."""

import json
import os
import re
from datetime import datetime, date, time, timedelta

from .utils import get_export_dir


def _exports_dir():
    return get_export_dir("study_timetable")


EXPORTS_DIR = _exports_dir()


def get_default_export_path(plan_name=None):
    """Return exports/study_timetable/timetable_... path for full backup or single plan."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    edir = _exports_dir()
    os.makedirs(edir, exist_ok=True)
    if plan_name is None:
        return os.path.join(edir, f"timetable_full_backup_{ts}.json")
    safe_plan = "".join(c if c.isalnum() or c in "-_" else "_" for c in plan_name)
    return os.path.join(edir, f"timetable_{safe_plan}_{ts}.json")


def resolve_import_path(filepath):
    """If a bare filename is given, search CWD then exports/study_timetable/."""
    if os.path.exists(filepath) or os.path.dirname(filepath):
        return filepath
    candidate = os.path.join(_exports_dir(), filepath)
    if os.path.exists(candidate):
        return candidate
    return filepath

from .db import get_connection
from .app_config import get_setting

DAY_NAMES = [
    "Sunday", "Monday", "Tuesday", "Wednesday",
    "Thursday", "Friday", "Saturday",
]
DAY_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


def today_dow(dt=None):
    """Return day_of_week with Sunday=0 .. Saturday=6."""
    d = dt or datetime.now()
    return (d.weekday() + 1) % 7


def parse_day(value):
    """Parse day name or 0..6 into 0=Sun..6=Sat, or None for Daily."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in ("", "daily", "all", "everyday", "none", "*"):
        return None
    if s.isdigit():
        num = int(s)
        if 0 <= num <= 6:
            return num
        raise ValueError(f"Day number must be 0 (Sun) to 6 (Sat), got {num}")
    for idx, name in enumerate(DAY_NAMES):
        if name.lower().startswith(s[:3]):
            return idx
    raise ValueError(f"Unrecognized day: {value}")


def parse_day_or_date(value):
    """Parse weekday ('0'..'6', 'sun', 'daily') OR date ('today', 'tomorrow', 'YYYY-MM-DD').

    Returns (day_of_week, specific_date) where specific_date is datetime.date or None.
    """
    if isinstance(value, datetime):
        return None, value.date()
    if isinstance(value, date):
        return None, value
    if value is None:
        return None, None
    s = str(value).strip().lower()
    if s == "today":
        return None, date.today()
    if s in ("tomorrow", "tmr", "tmrw"):
        return None, date.today() + timedelta(days=1)
    if s == "yesterday":
        return None, date.today() - timedelta(days=1)
    # Try ISO date YYYY-MM-DD
    if re.match(r'^\d{4}-\d{2}-\d{2}$', s):
        return None, date.fromisoformat(s)
    return parse_day(value), None


def parse_time_val(val):
    """Normalize TIME / timedelta / 'HH:MM' into datetime.time."""
    if isinstance(val, time):
        return val.replace(second=0, microsecond=0)
    if isinstance(val, timedelta):
        total = int(val.total_seconds()) % 86400
        h, rem = divmod(total, 3600)
        m, _ = divmod(rem, 60)
        return time(h, m)
    s = str(val).strip()
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p"):
        try:
            return datetime.strptime(s, fmt).time().replace(second=0, microsecond=0)
        except ValueError:
            continue
    raise ValueError(f"Invalid time format '{val}'. Use HH:MM (24-hour, e.g. 06:30).")


def fmt_time(val):
    """Format time/timedelta as 'HH:MM'."""
    t = parse_time_val(val)
    return t.strftime("%H:%M")


def compute_end_time(start_t, duration_min):
    """Compute end_time from start_time + duration_min."""
    if int(duration_min) <= 0:
        raise ValueError("duration_min must be greater than 0")
    base = datetime.combine(date.today(), parse_time_val(start_t))
    end_dt = base + timedelta(minutes=int(duration_min))
    return end_dt.time()


def is_timetable_enabled():
    return bool(get_setting("pomodoro_timetable_enabled", False))


def get_active_plan():
    plan = get_setting("pomodoro_timetable_plan", "Default")
    return (plan or "Default").strip()


def list_plans():
    """Return all distinct plan names (always including 'Default')."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT plan_name FROM study_timetable ORDER BY plan_name")
    plans = [r[0] for r in cur.fetchall() if r[0]]
    cur.close()
    conn.close()
    if "Default" not in plans:
        plans.insert(0, "Default")
    return plans


def get_next_start_time(plan_name="Default", day_of_week=None, specific_date=None):
    """Return end_time + trailing break of the last active slot on that day, or 06:00."""
    conn = get_connection()
    cur = conn.cursor()
    if specific_date is not None:
        cur.execute(
            "SELECT end_time, short_break_min, long_break_min FROM study_timetable "
            "WHERE plan_name=%s AND specific_date=%s AND is_active=1 "
            "ORDER BY end_time DESC LIMIT 1",
            (plan_name, specific_date),
        )
    elif day_of_week is None:
        cur.execute(
            "SELECT end_time, short_break_min, long_break_min FROM study_timetable "
            "WHERE plan_name=%s AND day_of_week IS NULL AND specific_date IS NULL AND is_active=1 "
            "ORDER BY end_time DESC LIMIT 1",
            (plan_name,),
        )
    else:
        cur.execute(
            "SELECT end_time, short_break_min, long_break_min FROM study_timetable "
            "WHERE plan_name=%s AND day_of_week=%s AND specific_date IS NULL AND is_active=1 "
            "ORDER BY end_time DESC LIMIT 1",
            (plan_name, day_of_week),
        )
    row = cur.fetchone()
    cur.close()
    conn.close()
    if not row:
        return time(6, 0)
    end_t = parse_time_val(row[0])
    brk_min = int(row[1] or row[2] or 0)
    if brk_min > 0:
        return compute_end_time(end_t, brk_min)
    return end_t


def get_next_break_info(plan_name="Default", day_of_week=None, specific_date=None):
    """Return cycle position and whether the next slot gets a short or long break."""
    p_defs = get_pomodoro_defaults()
    cycles = max(1, int(p_defs.get("cycles_before_long") or 4))

    conn = get_connection()
    cur = conn.cursor()
    if specific_date is not None:
        cur.execute(
            "SELECT COUNT(*) FROM study_timetable "
            "WHERE plan_name=%s AND specific_date=%s AND is_active=1",
            (plan_name, specific_date),
        )
    elif day_of_week is None:
        cur.execute(
            "SELECT COUNT(*) FROM study_timetable "
            "WHERE plan_name=%s AND day_of_week IS NULL AND specific_date IS NULL AND is_active=1",
            (plan_name,),
        )
    else:
        cur.execute(
            "SELECT COUNT(*) FROM study_timetable "
            "WHERE plan_name=%s AND day_of_week=%s AND specific_date IS NULL AND is_active=1",
            (plan_name, day_of_week),
        )
    existing_cnt = int((cur.fetchone() or [0])[0] or 0)
    cur.close()
    conn.close()

    slot_num = existing_cnt + 1
    is_long = (slot_num % cycles == 0)
    cycle_pos = cycles if is_long else (slot_num % cycles)
    return {
        "slot_num": slot_num,
        "cycle_pos": cycle_pos,
        "cycles_before_long": cycles,
        "break_kind": "long" if is_long else "short",
        "default_min": p_defs["long_break_min"] if is_long else p_defs["short_break_min"],
        "work_min": p_defs["work_min"],
    }


def check_overlap(plan_name, day_of_week, specific_date, start_t, duration_min, exclude_id=None):
    """Return an overlapping active slot dict if any, else None."""
    st = parse_time_val(start_t)
    et = compute_end_time(st, duration_min)
    conn = get_connection()
    cur = conn.cursor(dictionary=True)

    where = ["plan_name=%s", "is_active=1", "start_time < %s", "end_time > %s"]
    params = [plan_name, et.strftime("%H:%M:%S"), st.strftime("%H:%M:%S")]

    if specific_date is not None:
        where.append("specific_date=%s")
        params.append(specific_date)
    elif day_of_week is None:
        where.append("day_of_week IS NULL AND specific_date IS NULL")
    else:
        where.append("day_of_week=%s AND specific_date IS NULL")
        params.append(day_of_week)

    if exclude_id is not None:
        where.append("id != %s")
        params.append(exclude_id)

    cur.execute(
        f"SELECT id, title, start_time, end_time FROM study_timetable "
        f"WHERE {' AND '.join(where)} LIMIT 1",
        tuple(params),
    )
    hit = cur.fetchone()
    cur.close()
    conn.close()
    return hit


def get_pomodoro_defaults():
    """Return work/break durations from pomodoro_settings, falling back to app_config defaults."""
    fallback = {
        "work_min": int(get_setting("pomodoro_default_work_min", 25) or 25),
        "short_break_min": 5,
        "long_break_min": 15,
        "cycles_before_long": 4,
    }
    try:
        conn = get_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute(
            "SELECT work_min, short_break_min, long_break_min, cycles_before_long "
            "FROM pomodoro_settings WHERE id = 1"
        )
        row = cur.fetchone()
        cur.close()
        conn.close()
        if row:
            return {
                "work_min": int(row["work_min"]) if row.get("work_min") else fallback["work_min"],
                "short_break_min": int(row["short_break_min"]) if row.get("short_break_min") else 5,
                "long_break_min": int(row["long_break_min"]) if row.get("long_break_min") else 15,
                "cycles_before_long": int(row["cycles_before_long"]) if row.get("cycles_before_long") else 4,
            }
    except Exception:
        pass
    return fallback


def get_default_work_min():
    """Return configured Pomodoro work_min from pomodoro_settings, falling back to app_config."""
    return get_pomodoro_defaults()["work_min"]


def _enrich_slot(row, work_min=None):
    """Attach human-readable display fields and estimated Pomodoro count."""
    if not row:
        return None
    row["start_str"] = fmt_time(row["start_time"])
    row["end_str"] = fmt_time(row["end_time"])
    if row.get("specific_date"):
        row["day_label"] = str(row["specific_date"])
    elif row.get("day_of_week") is None:
        row["day_label"] = "Daily"
    else:
        row["day_label"] = DAY_NAMES[int(row["day_of_week"])]

    w = row.get("work_min") or work_min or get_default_work_min()
    row["est_pomodoros"] = max(1, round(int(row["duration_min"]) / w))
    row["paper_display"] = row.get("db_paper_name") or row.get("paper_name") or ""
    row["subject_display"] = row.get("db_subject_name") or row.get("subject_name") or ""
    row["syllabus_display"] = row.get("syllabus_display") or row.get("syllabus_key") or ""
    row["chapter_display"] = row.get("db_chapter_name") or row.get("chapter_name") or ""
    row["task_display"] = row.get("db_task_text") or row.get("task_title") or ""
    return row


def list_slots(plan_name=None, day_of_week="ALL", specific_date=None, include_inactive=False, work_min=None):
    if work_min is None:
        work_min = get_default_work_min()
    """List timetable slots joined with syllabi, papers, subjects, chapters, and pomodoro_tasks."""
    conn = get_connection()
    cur = conn.cursor(dictionary=True)
    where = []
    params = []

    if plan_name:
        where.append("t.plan_name = %s")
        params.append(plan_name)
    if not include_inactive:
        where.append("t.is_active = 1")
    if specific_date is not None:
        if isinstance(specific_date, str):
            specific_date = date.fromisoformat(specific_date.strip())
        where.append("t.specific_date = %s")
        params.append(specific_date)
    elif day_of_week != "ALL":
        if day_of_week is None:
            where.append("t.day_of_week IS NULL AND t.specific_date IS NULL")
        else:
            where.append("t.day_of_week = %s AND t.specific_date IS NULL")
            params.append(day_of_week)

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    cur.execute(f"""
        SELECT t.*,
               sy.display_name AS syllabus_display,
               p.display_name AS db_paper_name,
               sub.name AS db_subject_name,
               ch.name AS db_chapter_name,
               tk.task_text AS db_task_text
        FROM study_timetable t
        LEFT JOIN syllabi sy ON sy.syllabus_key = t.syllabus_key
        LEFT JOIN papers p ON p.paper_key = t.paper_key
        LEFT JOIN subjects sub ON sub.id = t.subject_id
        LEFT JOIN chapters ch ON ch.id = t.chapter_id
        LEFT JOIN pomodoro_tasks tk ON tk.id = t.task_id
        {where_sql}
        ORDER BY
            CASE WHEN t.specific_date IS NOT NULL THEN 0
                 WHEN t.day_of_week IS NULL THEN 1
                 ELSE 2 END,
            t.specific_date ASC,
            t.day_of_week ASC,
            t.start_time ASC
    """, tuple(params))
    rows = [_enrich_slot(r, work_min=work_min) for r in cur.fetchall()]
    cur.close()
    conn.close()
    return rows


def resolve_syllabus_code(syllabus_key, code_input, paper_key=None):
    """
    Resolve a syllabus code like '01.04' or 'P1-01.04' (with optional paper_key)
    into {paper_key, paper_name, syllabus_code, subject_id, subject_name, chapter_id, chapter_name}.
    """
    if not syllabus_key or not code_input:
        return {}
    raw = str(code_input).strip()
    paper_hint = None

    m_pref = re.match(r'^(P(\d+)|Pretest)[-_:\s]+(.+)$', raw, re.IGNORECASE)
    if m_pref:
        if m_pref.group(2):
            paper_hint = int(m_pref.group(2))
        else:
            paper_hint = "pretest"
        raw = m_pref.group(3).strip()

    m_code = re.match(r'^(\d{1,2})(?:\.(\d{1,2}))?$', raw)
    if not m_code:
        return {}
    subj_code = m_code.group(1).zfill(2)
    chap_code = m_code.group(2).zfill(2) if m_code.group(2) else None
    norm_code = f"{subj_code}.{chap_code}" if chap_code else subj_code

    conn = get_connection()
    cur = conn.cursor(dictionary=True)

    if paper_hint is not None:
        cur.execute("""
            SELECT p.paper_key FROM papers p
            JOIN syllabi sy ON sy.id = p.syllabus_id
            WHERE sy.syllabus_key = %s AND p.active = 1
            ORDER BY p.display_order, p.display_name
        """, (syllabus_key,))
        p_rows = cur.fetchall()
        if paper_hint == "pretest":
            for pr in p_rows:
                if "pretest" in pr["paper_key"].lower():
                    paper_key = pr["paper_key"]
                    break
        elif isinstance(paper_hint, int):
            non_pre = [pr["paper_key"] for pr in p_rows if "pretest" not in pr["paper_key"].lower()]
            if 1 <= paper_hint <= len(non_pre):
                paper_key = non_pre[paper_hint - 1]

    where = ["sy.syllabus_key = %s", "s.active = 1", "s.chapter = %s"]
    params = [syllabus_key, subj_code]
    if paper_key:
        where.append("p.paper_key = %s")
        params.append(paper_key)

    if chap_code:
        cur.execute(f"""
            SELECT p.paper_key, p.display_name AS paper_name,
                   s.id AS subject_id, s.name AS subject_name,
                   c.id AS chapter_id, c.name AS chapter_name
            FROM chapters c
            JOIN subjects s ON s.id = c.subject_id
            JOIN papers p ON p.paper_key = s.paper
            JOIN syllabi sy ON sy.id = p.syllabus_id
            WHERE {' AND '.join(where)} AND c.chapter_code = %s AND c.active = 1
            ORDER BY p.display_order LIMIT 1
        """, tuple(params + [chap_code]))
        row = cur.fetchone()
        if row:
            cur.close()
            conn.close()
            row["syllabus_code"] = norm_code
            return row

    cur.execute(f"""
        SELECT p.paper_key, p.display_name AS paper_name,
               s.id AS subject_id, s.name AS subject_name
        FROM subjects s
        JOIN papers p ON p.paper_key = s.paper
        JOIN syllabi sy ON sy.id = p.syllabus_id
        WHERE {' AND '.join(where)}
        ORDER BY p.display_order LIMIT 1
    """, tuple(params))
    row = cur.fetchone()
    cur.close()
    conn.close()
    if row:
        row["syllabus_code"] = norm_code
        row["chapter_id"] = None
        row["chapter_name"] = None
        return row
    return {}


def add_slot(
    duration_min,
    start_time=None,
    plan_name="Default",
    day_of_week=None,
    specific_date=None,
    title=None,
    session_type="study",
    syllabus_key=None,
    paper_key=None,
    paper_name=None,
    syllabus_code=None,
    subject_id=None,
    subject_name=None,
    chapter_id=None,
    chapter_name=None,
    task_id=None,
    task_title=None,
    work_min=None,
    short_break_min=None,
    long_break_min=None,
    is_active=True,
    allow_overlap=False,
):
    """Add a timetable slot. Auto-resolves paper/subject/chapter if syllabus_code or subject is given."""
    if syllabus_key and syllabus_code:
        resolved = resolve_syllabus_code(syllabus_key, syllabus_code, paper_key=paper_key)
        if resolved:
            paper_key = paper_key or resolved.get("paper_key")
            paper_name = paper_name or resolved.get("paper_name")
            syllabus_code = resolved.get("syllabus_code") or syllabus_code
            subject_id = subject_id or resolved.get("subject_id")
            subject_name = subject_name or resolved.get("subject_name")
            chapter_id = chapter_id or resolved.get("chapter_id")
            chapter_name = chapter_name or resolved.get("chapter_name")
    elif (subject_id or subject_name) and not (paper_key and paper_name):
        sub_info = _resolve_subject_details(subject_id=subject_id, syllabus_key=syllabus_key, subject_name=subject_name)
        if sub_info:
            paper_key = paper_key or sub_info.get("paper_key")
            paper_name = paper_name or sub_info.get("paper_name")
            subject_id = subject_id or sub_info.get("subject_id")
            subject_name = subject_name or sub_info.get("subject_name")

    if start_time is None:
        st = get_next_start_time(plan_name, day_of_week, specific_date)
    else:
        st = parse_time_val(start_time)

    dur = int(duration_min)
    et = compute_end_time(st, dur)

    if not allow_overlap:
        hit = check_overlap(plan_name, day_of_week, specific_date, st, dur)
        if hit:
            raise ValueError(
                f"Overlaps with existing slot #{hit['id']} "
                f"({fmt_time(hit['start_time'])}–{fmt_time(hit['end_time'])})"
            )

    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO study_timetable (
            plan_name, title, day_of_week, specific_date,
            start_time, duration_min, end_time,
            session_type, syllabus_key, paper_key, paper_name, syllabus_code,
            subject_id, subject_name, chapter_id, chapter_name,
            task_id, task_title, work_min, short_break_min, long_break_min,
            is_active
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (
        plan_name or "Default", title, day_of_week, specific_date,
        st.strftime("%H:%M:%S"), dur, et.strftime("%H:%M:%S"),
        session_type or "study", syllabus_key, paper_key, paper_name, syllabus_code,
        subject_id, subject_name, chapter_id, chapter_name,
        task_id, task_title, work_min, short_break_min, long_break_min,
        bool(is_active),
    ))
    new_id = cur.lastrowid
    conn.commit()
    cur.close()
    conn.close()
    return new_id


def _resolve_subject_details(subject_id=None, syllabus_key=None, subject_name=None):
    """Resolve paper_key, paper_name, subject_id, subject_name from subjects/papers."""
    if not subject_id and not subject_name:
        return {}
    conn = get_connection()
    cur = conn.cursor(dictionary=True)
    row = None
    if subject_id:
        cur.execute("""
            SELECT s.id AS subject_id, s.name AS subject_name,
                   p.paper_key, p.display_name AS paper_name
            FROM subjects s
            JOIN papers p ON p.paper_key = s.paper
            WHERE s.id = %s LIMIT 1
        """, (subject_id,))
        row = cur.fetchone()
    elif subject_name:
        if syllabus_key:
            cur.execute("""
                SELECT s.id AS subject_id, s.name AS subject_name,
                       p.paper_key, p.display_name AS paper_name
                FROM subjects s
                JOIN papers p ON p.paper_key = s.paper
                JOIN syllabi sy ON sy.id = p.syllabus_id
                WHERE sy.syllabus_key = %s AND LOWER(s.name) = LOWER(%s)
                LIMIT 1
            """, (syllabus_key, subject_name.strip()))
            row = cur.fetchone()
        if not row:
            cur.execute("""
                SELECT s.id AS subject_id, s.name AS subject_name,
                       p.paper_key, p.display_name AS paper_name
                FROM subjects s
                JOIN papers p ON p.paper_key = s.paper
                WHERE LOWER(s.name) = LOWER(%s)
                LIMIT 1
            """, (subject_name.strip(),))
            row = cur.fetchone()
    cur.close()
    conn.close()
    return row or {}


def _time_to_min(t):
    pt = parse_time_val(t)
    return pt.hour * 60 + pt.minute


def _min_to_str(m):
    m = m % (24 * 60)
    return f"{m // 60:02d}:{m % 60:02d}"


def plan_cascade_shift(
    slot_id,
    new_start_time,
    new_duration_min,
    plan_name=None,
    day_of_week=None,
    specific_date=None,
    fixed_types=("class",),
    max_keep_gap=15,
):
    """Compute minimal downstream shifts when updating a slot causes overlaps.

    Preserves small buffers (<= max_keep_gap minutes), stops at the first
    gap large enough to absorb the overflow, and flags fixed session types
    (e.g. 'class') or midnight overflows as blockers.
    """
    conn = get_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM study_timetable WHERE id = %s", (slot_id,))
    existing = cur.fetchone()
    if not existing:
        cur.close()
        conn.close()
        return {"shifts": [], "blockers": []}

    p_name = plan_name if plan_name is not None else existing["plan_name"]
    dow = day_of_week if day_of_week is not None else existing["day_of_week"]
    sdate = specific_date if specific_date is not None else existing["specific_date"]

    where = ["plan_name = %s", "is_active = 1", "id != %s"]
    params = [p_name, slot_id]
    if sdate is not None:
        where.append("specific_date = %s")
        params.append(sdate)
    else:
        where.append("specific_date IS NULL")
        if dow is None:
            where.append("day_of_week IS NULL")
        else:
            where.append("day_of_week = %s")
            params.append(dow)

    cur.execute(
        f"SELECT id, title, session_type, start_time, end_time, duration_min "
        f"FROM study_timetable WHERE {' AND '.join(where)} "
        f"ORDER BY start_time, id",
        tuple(params),
    )
    others = cur.fetchall()
    cur.close()
    conn.close()

    new_start_min = _time_to_min(new_start_time)
    new_end_min = new_start_min + int(new_duration_min)
    old_end_min = _time_to_min(existing["end_time"])

    shifts = []
    blockers = []
    if new_end_min > 24 * 60:
        blockers.append(f"Slot #{slot_id} extends past midnight.")

    cursor_end = new_end_min
    orig_prev_end = old_end_min
    fixed_set = {t.lower() for t in (fixed_types or ())}

    for s in others:
        s_start = _time_to_min(s["start_time"])
        s_dur = int(s["duration_min"])
        s_end = s_start + s_dur

        if s_end <= new_start_min:
            continue
        if s_start >= cursor_end:
            break

        raw_gap = s_start - orig_prev_end
        keep_gap = raw_gap if (0 <= raw_gap <= max_keep_gap) else 0
        shifted_start = cursor_end + keep_gap
        shifted_end = shifted_start + s_dur

        is_fixed = (s.get("session_type") or "").lower() in fixed_set
        if is_fixed:
            blockers.append(
                f"Hits fixed '{s['session_type']}' slot #{s['id']} ({_min_to_str(s_start)}–{_min_to_str(s_end)})."
            )
        if shifted_end > 24 * 60:
            blockers.append(f"Slot #{s['id']} would extend past midnight.")

        shifts.append({
            "id": s["id"],
            "title": s.get("title") or "",
            "session_type": s.get("session_type") or "study",
            "old_start": _min_to_str(s_start),
            "old_end": _min_to_str(s_end),
            "new_start": _min_to_str(shifted_start),
            "new_end": _min_to_str(shifted_end),
            "gap_min": keep_gap,
            "duration_min": s_dur,
            "is_fixed": is_fixed,
        })
        cursor_end = shifted_end
        orig_prev_end = s_end

    return {"shifts": shifts, "blockers": blockers}


def apply_cascade_shift(shifts):
    """Apply planned start/end shifts in a single DB transaction."""
    if not shifts:
        return 0
    conn = get_connection()
    cur = conn.cursor()
    for sh in shifts:
        cur.execute(
            "UPDATE study_timetable SET start_time = %s, end_time = %s WHERE id = %s",
            (f"{sh['new_start']}:00", f"{sh['new_end']}:00", sh["id"]),
        )
    conn.commit()
    cur.close()
    conn.close()
    return len(shifts)


def update_slot(slot_id, allow_overlap=False, **fields):
    """Update a timetable slot, recalculating end_time and auto-resolving syllabus/subject fields."""
    if not fields:
        return False
    conn = get_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM study_timetable WHERE id = %s", (slot_id,))
    existing = cur.fetchone()
    if not existing:
        cur.close()
        conn.close()
        return False

    skey = fields.get("syllabus_key", existing.get("syllabus_key"))
    if fields.get("syllabus_code") and skey:
        pkey_hint = fields.get("paper_key", existing.get("paper_key"))
        res = resolve_syllabus_code(skey, fields["syllabus_code"], paper_key=pkey_hint)
        if not res and pkey_hint:
            res = resolve_syllabus_code(skey, fields["syllabus_code"])
        if res:
            fields.setdefault("paper_key", res.get("paper_key"))
            fields.setdefault("paper_name", res.get("paper_name"))
            fields["syllabus_code"] = res.get("syllabus_code") or fields["syllabus_code"]
            fields.setdefault("subject_id", res.get("subject_id"))
            fields.setdefault("subject_name", res.get("subject_name"))
            fields.setdefault("chapter_id", res.get("chapter_id"))
            fields.setdefault("chapter_name", res.get("chapter_name"))
    elif ("subject_id" in fields or "subject_name" in fields) and "paper_key" not in fields:
        sub_info = _resolve_subject_details(
            subject_id=fields.get("subject_id"),
            syllabus_key=skey,
            subject_name=fields.get("subject_name"),
        )
        if sub_info:
            fields["paper_key"] = sub_info.get("paper_key")
            fields["paper_name"] = sub_info.get("paper_name")
            fields["subject_id"] = sub_info.get("subject_id")
            fields["subject_name"] = sub_info.get("subject_name")

    if "start_time" in fields or "duration_min" in fields:
        st = parse_time_val(fields.get("start_time", existing["start_time"]))
        dur = int(fields.get("duration_min", existing["duration_min"]))
        et = compute_end_time(st, dur)
        fields["start_time"] = st.strftime("%H:%M:%S")
        fields["duration_min"] = dur
        fields["end_time"] = et.strftime("%H:%M:%S")
    else:
        st = parse_time_val(existing["start_time"])
        dur = int(existing["duration_min"])

    if not allow_overlap and fields.get("is_active", existing.get("is_active", True)):
        if any(k in fields for k in ("start_time", "duration_min", "day_of_week", "specific_date", "plan_name", "is_active")):
            hit = check_overlap(
                fields.get("plan_name", existing["plan_name"]),
                fields.get("day_of_week", existing["day_of_week"]),
                fields.get("specific_date", existing["specific_date"]),
                st,
                dur,
                exclude_id=slot_id,
            )
            if hit:
                cur.close()
                conn.close()
                raise ValueError(
                    f"Overlaps with existing slot #{hit['id']} "
                    f"({fmt_time(hit['start_time'])}–{fmt_time(hit['end_time'])})"
                )

    allowed = {
        "plan_name", "title", "day_of_week", "specific_date",
        "start_time", "duration_min", "end_time",
        "session_type", "syllabus_key", "paper_key", "paper_name", "syllabus_code",
        "subject_id", "subject_name", "chapter_id", "chapter_name",
        "task_id", "task_title", "work_min", "short_break_min", "long_break_min",
        "is_active",
    }
    updates = [(k, v) for k, v in fields.items() if k in allowed]
    if not updates:
        cur.close()
        conn.close()
        return False

    set_sql = ", ".join(f"{k} = %s" for k, _ in updates)
    vals = [v for _, v in updates] + [slot_id]
    cur.execute(f"UPDATE study_timetable SET {set_sql} WHERE id = %s", tuple(vals))
    conn.commit()
    cur.close()
    conn.close()
    return True


def delete_slot(slot_id):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM study_timetable WHERE id = %s", (slot_id,))
    conn.commit()
    affected = cur.rowcount > 0
    cur.close()
    conn.close()
    return affected


def toggle_slot(slot_id, is_active=None):
    conn = get_connection()
    cur = conn.cursor()
    if is_active is None:
        cur.execute("UPDATE study_timetable SET is_active = NOT is_active WHERE id = %s", (slot_id,))
    else:
        cur.execute("UPDATE study_timetable SET is_active = %s WHERE id = %s", (bool(is_active), slot_id))
    conn.commit()
    cur.close()
    conn.close()


def copy_day(source_day, target_days, plan_name="Default", overwrite=False):
    """Clone all active slots from source_day (0=Sun..6=Sat) to target_days."""
    src_slots = list_slots(plan_name=plan_name, day_of_week=source_day, include_inactive=False)
    if not src_slots:
        return 0

    conn = get_connection()
    cur = conn.cursor()
    if overwrite:
        for td in target_days:
            if td != source_day:
                cur.execute(
                    "DELETE FROM study_timetable WHERE plan_name=%s AND day_of_week=%s AND specific_date IS NULL",
                    (plan_name, td),
                )
        conn.commit()
    cur.close()
    conn.close()

    created = 0
    for td in target_days:
        if td == source_day:
            continue
        for s in src_slots:
            try:
                add_slot(
                    duration_min=s["duration_min"],
                    start_time=s["start_time"],
                    plan_name=plan_name,
                    day_of_week=td,
                    title=s["title"],
                    session_type=s["session_type"],
                    syllabus_key=s["syllabus_key"],
                    paper_key=s.get("paper_key"),
                    paper_name=s.get("paper_name"),
                    syllabus_code=s.get("syllabus_code"),
                    subject_id=s["subject_id"],
                    subject_name=s["subject_name"],
                    chapter_id=s.get("chapter_id"),
                    chapter_name=s.get("chapter_name"),
                    task_id=s["task_id"],
                    task_title=s["task_title"],
                    work_min=s["work_min"],
                    short_break_min=s["short_break_min"],
                    long_break_min=s["long_break_min"],
                    allow_overlap=not overwrite,
                )
                created += 1
            except ValueError:
                pass
    return created


def get_effective_slots_for_date(target_date=None, plan_name="Default", include_inactive=False, work_min=None):
    """Return (slots, is_date_override) for target_date.

    If target_date has at least one active specific_date slot in plan_name,
    those specific_date slots completely replace the recurring weekly/daily routine.
    Otherwise, returns recurring slots matching target_date's weekday or Daily (NULL).
    """
    if target_date is None:
        target_date = date.today()
    elif isinstance(target_date, str):
        target_date = date.fromisoformat(target_date.strip())
    elif isinstance(target_date, datetime):
        target_date = target_date.date()

    date_slots = list_slots(
        plan_name=plan_name,
        specific_date=target_date,
        include_inactive=include_inactive,
        work_min=work_min,
    )
    if any(s.get("is_active") for s in date_slots):
        return date_slots, True

    dow = today_dow(target_date)
    all_recurring = list_slots(
        plan_name=plan_name,
        day_of_week="ALL",
        include_inactive=include_inactive,
        work_min=work_min,
    )
    recurring_slots = [
        s for s in all_recurring
        if s.get("specific_date") is None and s.get("day_of_week") in (dow, None)
    ]
    recurring_slots.sort(key=lambda s: parse_time_val(s["start_time"]))
    return recurring_slots, False


def copy_to_date(source, target_date, plan_name="Default", overwrite=False):
    """Clone active slots from a weekday (0..6 / 'daily') or another date to target_date."""
    if isinstance(target_date, str):
        _, target_date = parse_day_or_date(target_date)
    if not isinstance(target_date, date):
        raise ValueError(f"Invalid target date: {target_date}")

    src_dow, src_date = parse_day_or_date(source)
    if src_date is not None:
        src_slots = list_slots(plan_name=plan_name, specific_date=src_date, include_inactive=False)
    else:
        src_slots = list_slots(plan_name=plan_name, day_of_week=src_dow, include_inactive=False)

    if not src_slots:
        return 0

    if overwrite:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM study_timetable WHERE plan_name=%s AND specific_date=%s",
            (plan_name, target_date),
        )
        conn.commit()
        cur.close()
        conn.close()

    created = 0
    for s in src_slots:
        try:
            add_slot(
                duration_min=s["duration_min"],
                start_time=s["start_time"],
                plan_name=plan_name,
                day_of_week=None,
                specific_date=target_date,
                title=s["title"],
                session_type=s["session_type"],
                syllabus_key=s["syllabus_key"],
                paper_key=s.get("paper_key"),
                paper_name=s.get("paper_name"),
                syllabus_code=s.get("syllabus_code"),
                subject_id=s["subject_id"],
                subject_name=s["subject_name"],
                chapter_id=s.get("chapter_id"),
                chapter_name=s.get("chapter_name"),
                task_id=s["task_id"],
                task_title=s["task_title"],
                work_min=s["work_min"],
                short_break_min=s["short_break_min"],
                long_break_min=s["long_break_min"],
                allow_overlap=not overwrite,
            )
            created += 1
        except ValueError:
            pass
    return created


def get_current_and_next_slot(now=None, plan_name=None, preview_minutes=15, work_min=None):
    if work_min is None:
        work_min = get_default_work_min()
    """
    Return {'enabled': bool, 'plan': str, 'current': slot|None, 'next': slot|None, 'within_preview': bool}.
    Priority: specific_date=today > day_of_week=today_dow() > daily (NULL).
    """
    enabled = is_timetable_enabled()
    active_plan = plan_name or get_active_plan()
    if not enabled and plan_name is None:
        return {"enabled": False, "plan": active_plan, "current": None, "next": None, "within_preview": False}

    dt = now or datetime.now()
    today_date = dt.date()
    dow = today_dow(dt)
    cur_t = dt.time().replace(microsecond=0)

    conn = get_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("""
        SELECT t.*,
               sy.display_name AS syllabus_display,
               p.display_name AS db_paper_name,
               sub.name AS db_subject_name,
               ch.name AS db_chapter_name,
               tk.task_text AS db_task_text,
               CASE
                   WHEN t.specific_date = %s THEN 1
                   WHEN t.day_of_week = %s THEN 2
                   ELSE 3
               END AS priority_rank
        FROM study_timetable t
        LEFT JOIN syllabi sy ON sy.syllabus_key = t.syllabus_key
        LEFT JOIN papers p ON p.paper_key = t.paper_key
        LEFT JOIN subjects sub ON sub.id = t.subject_id
        LEFT JOIN chapters ch ON ch.id = t.chapter_id
        LEFT JOIN pomodoro_tasks tk ON tk.id = t.task_id
        WHERE t.plan_name = %s
          AND t.is_active = 1
          AND (
              t.specific_date = %s
              OR (t.specific_date IS NULL AND t.day_of_week = %s)
              OR (t.specific_date IS NULL AND t.day_of_week IS NULL)
          )
        ORDER BY priority_rank ASC, t.start_time ASC
    """, (today_date, dow, active_plan, today_date, dow))
    all_candidates = [_enrich_slot(r, work_min=work_min) for r in cur.fetchall()]
    cur.close()
    conn.close()

    # If today has any active date-specific override, ignore recurring weekly/daily slots
    override_slots = [s for s in all_candidates if s.get("specific_date") == today_date]
    candidates = override_slots if override_slots else all_candidates

    current_slot = None
    next_slot = None

    for s in candidates:
        st = parse_time_val(s["start_time"])
        et = parse_time_val(s["end_time"])
        if st <= cur_t < et:
            if current_slot is None:
                current_slot = s
        elif st > cur_t and next_slot is None:
            next_slot = s

    within_preview = False
    if next_slot is not None:
        st_dt = datetime.combine(today_date, parse_time_val(next_slot["start_time"]))
        diff_min = (st_dt - dt).total_seconds() / 60.0
        within_preview = 0 <= diff_min <= preview_minutes

    return {
        "enabled": True,
        "plan": active_plan,
        "current": current_slot,
        "next": next_slot,
        "within_preview": within_preview,
    }


def _slot_to_export_dict(s):
    return {
        "day": s["day_label"],
        "specific_date": str(s["specific_date"]) if s.get("specific_date") else None,
        "start_time": s["start_str"],
        "duration_min": int(s["duration_min"]),
        "title": s.get("title"),
        "session_type": s.get("session_type") or "study",
        "syllabus_key": s.get("syllabus_key"),
        "paper_key": s.get("paper_key"),
        "paper_name": s.get("paper_name"),
        "syllabus_code": s.get("syllabus_code"),
        "subject_name": s.get("subject_display") or None,
        "chapter_name": s.get("chapter_display") or None,
        "task_title": s.get("task_display") or None,
        "work_min": s.get("work_min"),
        "short_break_min": s.get("short_break_min"),
        "long_break_min": s.get("long_break_min"),
        "is_active": bool(s.get("is_active", True)),
    }


def export_timetable(filepath, plan_name=None):
    """
    Export one plan (if plan_name is given) or a FULL backup of all plans (plan_name=None)
    to a human-readable JSON file. Returns total exported slot count.
    """
    plans_to_export = [plan_name] if plan_name else list_plans()
    plans_data = {}
    total = 0

    for pname in plans_to_export:
        slots = list_slots(plan_name=pname, include_inactive=True)
        if slots or plan_name:
            plans_data[pname] = [_slot_to_export_dict(s) for s in slots]
            total += len(slots)

    payload = {
        "version": 1,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "backup_type": "single_plan" if plan_name else "full_backup",
        "active_plan": get_active_plan(),
        "autoload_enabled": is_timetable_enabled(),
        "plans": plans_data,
    }
    parent = os.path.dirname(filepath)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    return total


def _resolve_subject_id(syllabus_key, subject_name):
    if not subject_name:
        return None
    conn = get_connection()
    cur = conn.cursor()
    if syllabus_key:
        cur.execute("""
            SELECT s.id FROM subjects s
            JOIN papers p ON p.paper_key = s.paper
            JOIN syllabi sy ON sy.id = p.syllabus_id
            WHERE sy.syllabus_key = %s AND LOWER(s.name) = LOWER(%s)
            LIMIT 1
        """, (syllabus_key, subject_name.strip()))
        row = cur.fetchone()
        if row:
            cur.close()
            conn.close()
            return row[0]
    cur.execute("SELECT id FROM subjects WHERE LOWER(name) = LOWER(%s) LIMIT 1", (subject_name.strip(),))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row[0] if row else None


def import_timetable(filepath, target_plan=None, replace=False):
    """
    Import a single-plan or full-backup JSON file into study_timetable.
    Returns {'imported': int, 'skipped': int, 'plans': list[str]}.
    """
    filepath = resolve_import_path(filepath)
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)

    if "plans" in data and isinstance(data["plans"], dict):
        plans_map = data["plans"]
    elif "slots" in data and isinstance(data["slots"], list):
        pname = target_plan or data.get("plan_name") or "Default"
        plans_map = {pname: data["slots"]}
    else:
        raise ValueError("Invalid timetable JSON: expected 'plans' or 'slots'.")

    if target_plan and len(plans_map) == 1:
        only_slots = next(iter(plans_map.values()))
        plans_map = {target_plan: only_slots}

    imported = 0
    skipped = 0
    touched_plans = []
    imported_items = []
    skipped_items = []

    for pname, slot_list in plans_map.items():
        touched_plans.append(pname)
        if replace:
            conn = get_connection()
            cur = conn.cursor()
            cur.execute("DELETE FROM study_timetable WHERE plan_name = %s", (pname,))
            conn.commit()
            cur.close()
            conn.close()

        for item in slot_list:
            spec_date = item.get("specific_date") or None
            dow = None if spec_date else parse_day(item.get("day"))
            st = item.get("start_time") or None
            dur = int(item.get("duration_min", 60))
            skey = item.get("syllabus_key") or None
            sub_name = item.get("subject_name") or None
            sub_id = _resolve_subject_id(skey, sub_name)
            day_lbl = spec_date or (DAY_NAMES[dow] if dow is not None else "Daily")

            try:
                new_id = add_slot(
                    duration_min=dur,
                    start_time=st,
                    plan_name=pname,
                    day_of_week=dow,
                    specific_date=spec_date,
                    title=item.get("title"),
                    session_type=item.get("session_type") or "study",
                    syllabus_key=skey,
                    paper_key=item.get("paper_key"),
                    paper_name=item.get("paper_name"),
                    syllabus_code=item.get("syllabus_code"),
                    subject_id=sub_id,
                    subject_name=sub_name,
                    chapter_name=item.get("chapter_name"),
                    task_title=item.get("task_title"),
                    work_min=item.get("work_min"),
                    short_break_min=item.get("short_break_min"),
                    long_break_min=item.get("long_break_min"),
                    is_active=item.get("is_active", True),
                    allow_overlap=False,
                )
                imported += 1
                imported_items.append({
                    "id": new_id,
                    "plan_name": pname,
                    "day": day_lbl,
                    "start_time": st or "?",
                    "duration_min": dur,
                    "paper_name": item.get("paper_name"),
                    "subject_name": sub_name or item.get("title") or "(no subject)",
                    "syllabus_code": item.get("syllabus_code"),
                    "task_title": item.get("task_title"),
                    "short_break_min": item.get("short_break_min"),
                    "long_break_min": item.get("long_break_min"),
                })
            except ValueError as err:
                skipped += 1
                skipped_items.append({
                    "plan_name": pname,
                    "day": day_lbl,
                    "start_time": st or "?",
                    "subject_name": sub_name or item.get("title") or "(no subject)",
                    "reason": str(err),
                })

    return {
        "imported": imported,
        "skipped": skipped,
        "plans": touched_plans,
        "imported_items": imported_items,
        "skipped_items": skipped_items,
    }
