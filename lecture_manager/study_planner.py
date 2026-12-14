"""Shared Study Timetable / Planner core logic (used by both CLI and Pomodoro)."""

from datetime import datetime, date, time, timedelta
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
    """Return the end_time of the last slot on that day for auto-chaining, or 06:00."""
    conn = get_connection()
    cur = conn.cursor()
    if specific_date is not None:
        cur.execute(
            "SELECT end_time FROM study_timetable "
            "WHERE plan_name=%s AND specific_date=%s "
            "ORDER BY end_time DESC LIMIT 1",
            (plan_name, specific_date),
        )
    elif day_of_week is None:
        cur.execute(
            "SELECT end_time FROM study_timetable "
            "WHERE plan_name=%s AND day_of_week IS NULL AND specific_date IS NULL "
            "ORDER BY end_time DESC LIMIT 1",
            (plan_name,),
        )
    else:
        cur.execute(
            "SELECT end_time FROM study_timetable "
            "WHERE plan_name=%s AND day_of_week=%s AND specific_date IS NULL "
            "ORDER BY end_time DESC LIMIT 1",
            (plan_name, day_of_week),
        )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return parse_time_val(row[0]) if row else time(6, 0)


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


def _enrich_slot(row, work_min=25):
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

    w = row.get("work_min") or work_min or 25
    row["est_pomodoros"] = max(1, round(int(row["duration_min"]) / w))
    row["subject_display"] = row.get("db_subject_name") or row.get("subject_name") or ""
    row["syllabus_display"] = row.get("syllabus_display") or row.get("syllabus_key") or ""
    row["task_display"] = row.get("db_task_text") or row.get("task_title") or ""
    return row


def list_slots(plan_name=None, day_of_week="ALL", include_inactive=False, work_min=25):
    """List timetable slots joined with syllabi, subjects, and pomodoro_tasks."""
    conn = get_connection()
    cur = conn.cursor(dictionary=True)
    where = []
    params = []

    if plan_name:
        where.append("t.plan_name = %s")
        params.append(plan_name)
    if not include_inactive:
        where.append("t.is_active = 1")
    if day_of_week != "ALL":
        if day_of_week is None:
            where.append("t.day_of_week IS NULL AND t.specific_date IS NULL")
        else:
            where.append("t.day_of_week = %s AND t.specific_date IS NULL")
            params.append(day_of_week)

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    cur.execute(f"""
        SELECT t.*,
               sy.display_name AS syllabus_display,
               sub.name AS db_subject_name,
               tk.task_text AS db_task_text
        FROM study_timetable t
        LEFT JOIN syllabi sy ON sy.syllabus_key = t.syllabus_key
        LEFT JOIN subjects sub ON sub.id = t.subject_id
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


def add_slot(
    duration_min,
    start_time=None,
    plan_name="Default",
    day_of_week=None,
    specific_date=None,
    title=None,
    session_type="study",
    syllabus_key=None,
    subject_id=None,
    subject_name=None,
    task_id=None,
    task_title=None,
    work_min=None,
    short_break_min=None,
    long_break_min=None,
    is_active=True,
    allow_overlap=False,
):
    """Add a timetable slot. If start_time is None, chains from the previous slot's end_time."""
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
            session_type, syllabus_key, subject_id, subject_name,
            task_id, task_title, work_min, short_break_min, long_break_min,
            is_active
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (
        plan_name or "Default", title, day_of_week, specific_date,
        st.strftime("%H:%M:%S"), dur, et.strftime("%H:%M:%S"),
        session_type or "study", syllabus_key, subject_id, subject_name,
        task_id, task_title, work_min, short_break_min, long_break_min,
        bool(is_active),
    ))
    new_id = cur.lastrowid
    conn.commit()
    cur.close()
    conn.close()
    return new_id


def update_slot(slot_id, **fields):
    """Update a timetable slot, recalculating end_time if start_time or duration_min changes."""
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

    if "start_time" in fields or "duration_min" in fields:
        st = parse_time_val(fields.get("start_time", existing["start_time"]))
        dur = int(fields.get("duration_min", existing["duration_min"]))
        et = compute_end_time(st, dur)
        fields["start_time"] = st.strftime("%H:%M:%S")
        fields["duration_min"] = dur
        fields["end_time"] = et.strftime("%H:%M:%S")

    allowed = {
        "plan_name", "title", "day_of_week", "specific_date",
        "start_time", "duration_min", "end_time",
        "session_type", "syllabus_key", "subject_id", "subject_name",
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
                    subject_id=s["subject_id"],
                    subject_name=s["subject_name"],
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


def get_current_and_next_slot(now=None, plan_name=None, preview_minutes=15, work_min=25):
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
               sub.name AS db_subject_name,
               tk.task_text AS db_task_text,
               CASE
                   WHEN t.specific_date = %s THEN 1
                   WHEN t.day_of_week = %s THEN 2
                   ELSE 3
               END AS priority_rank
        FROM study_timetable t
        LEFT JOIN syllabi sy ON sy.syllabus_key = t.syllabus_key
        LEFT JOIN subjects sub ON sub.id = t.subject_id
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
    candidates = [_enrich_slot(r, work_min=work_min) for r in cur.fetchall()]
    cur.close()
    conn.close()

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
