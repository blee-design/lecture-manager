# lecture_manager/dashboard.py

import os
import re
import subprocess
from datetime import datetime, timedelta
from collections import Counter
from .db import get_connection, TABLE_NAME
from .file_manager import ROOT_DIR, collect_tally_data, show_paper_breakdown, collect_facebook_tally_data, _papers
from .utils import print_colored, color_text, COLORS, TRASH_DIR

# Box drawing helpers
BOX_WIDTH = 72
_ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')


def _visible_len(s):
    return len(_ANSI_RE.sub('', s))


def _box_header(title):
    prefix = f"╭─ {title} "
    remaining = BOX_WIDTH - _visible_len(prefix) - 1
    if remaining < 2:
        remaining = 2
    return prefix + "─" * remaining + "╮"


def _box_footer():
    return "╰" + "─" * (BOX_WIDTH - 2) + "╯"


def _box_line(content=""):
    padding = BOX_WIDTH - 4 - _visible_len(content)
    if padding < 0:
        padding = 0
    return f"│ {content}{' ' * padding} │"


def _box_blank():
    return "│" + " " * (BOX_WIDTH - 2) + "│"


def get_storage_usage(path):
    """Get total size of a directory in human-readable format."""
    try:
        result = subprocess.run(['du', '-sh', path], capture_output=True, text=True)
        return result.stdout.split()[0] if result.returncode == 0 else "N/A"
    except Exception:
        return "N/A"


def _fmt_bytes(num_bytes):
    if num_bytes <= 0:
        return "0B"
    for unit in ('B', 'K', 'M', 'G', 'T'):
        if num_bytes < 1024.0 or unit == 'T':
            return f"{int(num_bytes)}{unit}" if unit == 'B' else f"{num_bytes:.1f}{unit}"
        num_bytes /= 1024.0


def get_paper_sizes():
    """Return {display_name: human-readable video size} for each paper (excludes Facebook & trash)."""
    exts = ('.mp4', '.mkv', '.webm', '.avi', '.mov')
    facebook_dir = os.path.abspath(os.path.join(ROOT_DIR, 'facebook'))
    trash_dir = os.path.abspath(TRASH_DIR)
    sizes = {}
    for key, cfg in _papers().items():
        folder = cfg.get('folder_name', '')
        display = cfg.get('display_name', folder or key)
        if not folder:
            continue
        full_path = os.path.join(ROOT_DIR, folder)
        if not os.path.exists(full_path):
            sizes[display] = "0B"
            continue
        total_bytes = 0
        for root, dirs, files in os.walk(full_path):
            abs_root = os.path.abspath(root)
            if abs_root.startswith(facebook_dir) or abs_root.startswith(trash_dir):
                dirs[:] = []
                continue
            for f in files:
                if f.lower().endswith(exts):
                    try:
                        total_bytes += os.path.getsize(os.path.join(root, f))
                    except OSError:
                        pass
        sizes[display] = _fmt_bytes(total_bytes)
    return sizes


def get_file_type_counts():
    """Count local lecture video files by extension (excludes Facebook & trash)."""
    exts = ('.mp4', '.mkv', '.webm', '.avi', '.mov')
    counts = Counter()
    facebook_dir = os.path.abspath(os.path.join(ROOT_DIR, 'facebook'))
    trash_dir = os.path.abspath(TRASH_DIR)
    for root, dirs, files in os.walk(ROOT_DIR):
        abs_root = os.path.abspath(root)
        if abs_root.startswith(facebook_dir) or abs_root.startswith(trash_dir):
            dirs[:] = []
            continue
        for f in files:
            if f.lower().endswith(exts):
                counts[os.path.splitext(f)[1].lower()] += 1
    return counts


def get_recent_records(limit=5):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"""
        SELECT id, video_id, syllabus_id, subject, chapter, lecturer, nepali_date, time
        FROM {TABLE_NAME}
        ORDER BY id DESC
        LIMIT %s
    """, (limit,))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_top_lecturers(limit=5):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(f"""
        SELECT lecturer, COUNT(*) AS count
        FROM {TABLE_NAME}
        WHERE lecturer IS NOT NULL AND lecturer != ''
        GROUP BY lecturer
        ORDER BY count DESC
        LIMIT %s
    """, (limit,))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_subject_counts(limit=5):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(f"""
        SELECT subject, COUNT(*) AS count
        FROM {TABLE_NAME}
        WHERE subject IS NOT NULL AND subject != ''
        GROUP BY subject
        ORDER BY count DESC
        LIMIT %s
    """, (limit,))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_subject_breakdown():
    """Return non-zero lecture counts grouped by (paper, subject)."""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"""
        SELECT
            COALESCE(NULLIF(TRIM(paper), ''), '(Unassigned Paper)') AS paper,
            COALESCE(NULLIF(TRIM(subject), ''), '(Unassigned Subject)') AS subject,
            COUNT(*) AS records,
            COUNT(DISTINCT NULLIF(TRIM(chapter), '')) AS chapters
        FROM {TABLE_NAME}
        GROUP BY paper, subject
        HAVING COUNT(*) > 0
        ORDER BY paper ASC, records DESC, subject ASC
    """)
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def show_subject_breakdown():
    """Print a non-zero subject breakdown grouped by paper."""
    rows = get_subject_breakdown()
    if not rows:
        return

    papers = _papers()
    grouped = {}
    for r in rows:
        pkey = r['paper']
        pinfo = papers.get(pkey, {})
        pname = pinfo.get('display_name') or pinfo.get('name') or pkey
        grouped.setdefault(pname, []).append(r)

    print(_box_header("🧩  SUBJECT BREAKDOWN (Non-Zero Only)"))
    print(_box_blank())
    print(_box_line(f"{'Subject':<46} {'Records':>8} {'Ch.':>5}"))
    print(_box_line("─" * (BOX_WIDTH - 4)))

    grand_total = 0
    for pname, items in grouped.items():
        p_total = sum(int(i['records']) for i in items)
        grand_total += p_total
        p_label = pname if len(pname) <= 50 else pname[:47] + "..."
        print(_box_line(color_text(f"{p_label:<52}{p_total:>8}", COLORS.CYAN)))
        for item in items:
            sub = item['subject']
            sub_label = ("  " + sub)
            if len(sub_label) > 46:
                sub_label = sub_label[:43] + "..."
            rec = int(item['records'])
            ch = int(item['chapters'])
            print(_box_line(f"{sub_label:<46} {rec:>8} {ch:>5}"))
        print(_box_blank())

    print(_box_line("─" * (BOX_WIDTH - 4)))
    print(_box_line(color_text(f"{'TOTAL':<46} {grand_total:>8}", COLORS.GREEN)))
    print(_box_blank())
    print(_box_footer())
    print()


def _bar(pct, width=24, fill='█', empty='░'):
    """Render a proportional bar, pct in 0..100."""
    filled = int(round((pct / 100.0) * width))
    filled = max(0, min(width, filled))
    return fill * filled + empty * (width - filled)


def get_pomodoro_summary():
    """Collect study momentum metrics from Pomodoro tables (graceful fallback)."""
    data = {
        'available': False,
        'today_sessions': 0,
        'today_min': 0,
        'week_min': 0,
        'month_min': 0,
        'daily_goal': 12,
        'weekly_goal_hours': 10,
        'monthly_goal_hours': 40,
        'streak': 0,
        'studied_today': False,
        'top_week_subject': None,
        'pending_tasks': 0,
        'high_priority_tasks': 0,
    }
    conn = None
    cursor = None
    try:
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # Settings
        try:
            cursor.execute("SELECT * FROM pomodoro_settings WHERE id = 1")
            cfg = cursor.fetchone()
            if cfg:
                data['daily_goal'] = int(cfg.get('daily_goal') or 12)
                data['weekly_goal_hours'] = int(cfg.get('weekly_goal_hours') or 10)
                data['monthly_goal_hours'] = int(cfg.get('monthly_goal_hours') or 40)
        except Exception:
            pass

        # Today, Week, Month work sessions & minutes
        cursor.execute("""
            SELECT
                SUM(CASE WHEN DATE(timestamp) = CURDATE() THEN 1 ELSE 0 END) AS today_sessions,
                COALESCE(SUM(CASE WHEN DATE(timestamp) = CURDATE() THEN duration_min ELSE 0 END), 0) AS today_min,
                COALESCE(SUM(CASE WHEN DATE(timestamp) >= DATE_SUB(CURDATE(), INTERVAL (DAYOFWEEK(CURDATE()) - 1) DAY)
                                  THEN duration_min ELSE 0 END), 0) AS week_min,
                COALESCE(SUM(CASE WHEN DATE(timestamp) >= DATE_FORMAT(CURDATE(), '%Y-%m-01')
                                  THEN duration_min ELSE 0 END), 0) AS month_min
            FROM pomodoro_log
            WHERE phase = 'work'
        """)
        row = cursor.fetchone()
        if row:
            data['today_sessions'] = int(row['today_sessions'] or 0)
            data['today_min'] = int(row['today_min'] or 0)
            data['week_min'] = int(row['week_min'] or 0)
            data['month_min'] = int(row['month_min'] or 0)
            data['available'] = True

        # Streak (active if studied today or yesterday)
        cursor.execute("""
            SELECT DISTINCT DATE(timestamp) AS study_date
            FROM pomodoro_log
            WHERE phase = 'work'
            ORDER BY study_date DESC
        """)
        dates = {r['study_date'] for r in cursor.fetchall() if r.get('study_date')}
        today = datetime.now().date()
        data['studied_today'] = today in dates
        check = today if data['studied_today'] else (today - timedelta(days=1))
        streak = 0
        while check in dates:
            streak += 1
            check -= timedelta(days=1)
        data['streak'] = streak

        # Top subject in last 7 days
        try:
            cursor.execute("""
                SELECT subject, COALESCE(SUM(duration_min), 0) AS mins
                FROM pomodoro_log
                WHERE phase = 'work'
                  AND timestamp >= DATE_SUB(NOW(), INTERVAL 7 DAY)
                  AND subject IS NOT NULL AND subject != ''
                GROUP BY subject
                ORDER BY mins DESC
                LIMIT 1
            """)
            top_sub = cursor.fetchone()
            if top_sub:
                data['top_week_subject'] = (top_sub['subject'], int(top_sub['mins'] or 0))
        except Exception:
            pass

        # Pending tasks
        try:
            cursor.execute("""
                SELECT
                    COUNT(*) AS total_pending,
                    SUM(CASE WHEN LOWER(COALESCE(priority, '')) = 'high' THEN 1 ELSE 0 END) AS high_prio
                FROM pomodoro_tasks
                WHERE COALESCE(completed, 0) = 0
            """)
            trow = cursor.fetchone()
            if trow:
                data['pending_tasks'] = int(trow['total_pending'] or 0)
                data['high_priority_tasks'] = int(trow['high_prio'] or 0)
        except Exception:
            pass

    except Exception:
        pass
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return data


def get_syllabus_and_qb_summary():
    """Collect syllabus coverage and Question Bank stats (graceful fallback)."""
    data = {
        'active_subjects': 0,
        'active_chapters': 0,
        'covered_syllabi': 0,
        'untagged_lectures': 0,
        'total_questions': 0,
        'qb_top_subjects': [],
    }
    conn = None
    cursor = None
    try:
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # Lecture syllabus coverage
        cursor.execute(f"""
            SELECT
                COUNT(DISTINCT CASE WHEN syllabus_id IS NOT NULL AND syllabus_id != '' THEN syllabus_id END) AS covered,
                SUM(CASE WHEN syllabus_id IS NULL OR syllabus_id = '' THEN 1 ELSE 0 END) AS untagged
            FROM {TABLE_NAME}
        """)
        lrow = cursor.fetchone()
        if lrow:
            data['covered_syllabi'] = int(lrow['covered'] or 0)
            data['untagged_lectures'] = int(lrow['untagged'] or 0)

        # Active subjects & chapters
        try:
            cursor.execute("SELECT COUNT(*) AS cnt FROM subjects WHERE COALESCE(active, 1) = 1")
            data['active_subjects'] = int((cursor.fetchone() or {}).get('cnt') or 0)
            cursor.execute("SELECT COUNT(*) AS cnt FROM chapters WHERE COALESCE(active, 1) = 1")
            data['active_chapters'] = int((cursor.fetchone() or {}).get('cnt') or 0)
        except Exception:
            pass

        # Question Bank
        try:
            cursor.execute("SELECT COUNT(*) AS cnt FROM questions")
            data['total_questions'] = int((cursor.fetchone() or {}).get('cnt') or 0)
            if data['total_questions'] > 0:
                cursor.execute("""
                    SELECT subject, COUNT(*) AS cnt
                    FROM questions
                    WHERE subject IS NOT NULL AND subject != ''
                    GROUP BY subject
                    ORDER BY cnt DESC
                    LIMIT 3
                """)
                data['qb_top_subjects'] = [
                    (r['subject'], int(r['cnt'] or 0)) for r in cursor.fetchall()
                ]
        except Exception:
            pass

    except Exception:
        pass
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return data


def build_smart_insights(tally, pomo, qb_sys, fb_tally):
    """Generate prioritized actionable recommendations for the user."""
    insights = []

    missing = len(tally['missing'])
    orphan = len(tally['orphan'])
    mismatched = len(tally['mismatched'])
    unresolved = tally['unresolved']
    file_issues = missing + orphan + mismatched + unresolved
    if file_issues > 0:
        insights.append((
            COLORS.YELLOW,
            f"⚠️  {file_issues} library file issue(s) — run Tally (menu 3 → 5) to resolve."
        ))

    untagged = qb_sys.get('untagged_lectures', 0)
    if untagged > 0:
        insights.append((
            COLORS.CYAN,
            f"🏷️  {untagged} lecture(s) missing a Syllabus ID — assign to improve coverage."
        ))

    fb_issues = len(fb_tally.get('missing', [])) + len(fb_tally.get('orphan', []))
    if fb_issues > 0:
        insights.append((
            COLORS.YELLOW,
            f"📘  {fb_issues} Facebook sync issue(s) detected."
        ))

    if pomo.get('available'):
        streak = pomo['streak']
        today_s = pomo['today_sessions']
        goal = pomo['daily_goal']
        if streak > 0 and not pomo['studied_today']:
            insights.append((
                COLORS.RED,
                f"🔥  Protect your {streak}-day streak — log a Pomodoro session today!"
            ))
        elif today_s < goal:
            rem = goal - today_s
            insights.append((
                COLORS.CYAN,
                f"⏱️  {rem} Pomodoro(s) remaining for today's goal ({today_s}/{goal})."
            ))
        else:
            insights.append((
                COLORS.GREEN,
                f"🎉  Daily Pomodoro goal achieved ({today_s}/{goal})!"
            ))

        if pomo['high_priority_tasks'] > 0:
            insights.append((
                COLORS.MAGENTA,
                f"📌  {pomo['high_priority_tasks']} high-priority task(s) pending ({pomo['pending_tasks']} total)."
            ))
        elif pomo['pending_tasks'] > 0:
            insights.append((
                COLORS.BLUE,
                f"📝  {pomo['pending_tasks']} pending Pomodoro task(s) in queue."
            ))

    if not insights:
        insights.append((COLORS.GREEN, "✅  Everything is synced and on track!"))
    return insights


def show_dashboard():
    """Display a beautiful terminal dashboard with library statistics."""

    # ---------- Collect data once ----------
    tally = collect_tally_data()

    total_records = len(tally['records'])
    total_files = len(tally['all_files'])
    correctly_placed = len(tally['correctly_placed'])
    cloud_only = len(tally.get('cloud_only', []))
    missing = len(tally['missing'])
    orphan = len(tally['orphan'])
    mismatched = len(tally['mismatched'])
    unresolved = tally['unresolved']

    storage = get_storage_usage(ROOT_DIR)
    paper_sizes = get_paper_sizes()
    file_counts = get_file_type_counts()
    recent = get_recent_records(5)
    top_lecturers = get_top_lecturers(5)
    top_subjects = get_subject_counts(5)
    pomo = get_pomodoro_summary()
    qb_sys = get_syllabus_and_qb_summary()
    fb_tally = collect_facebook_tally_data()

    # ---------- Title banner ----------
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    title = "📊  LECTURE LIBRARY DASHBOARD"
    left_pad = (BOX_WIDTH - len(title) - len(now) - 4)
    if left_pad < 4:
        left_pad = 4

    print()
    print("╔" + "═" * (BOX_WIDTH - 2) + "╗")
    title_line = f"  {title}{' ' * left_pad}{now}  "
    print("║" + title_line[:BOX_WIDTH - 2].ljust(BOX_WIDTH - 2) + "║")
    print("╚" + "═" * (BOX_WIDTH - 2) + "╝")
    print()

    # ---------- Quick stats (2 rows of 3) ----------
    print(_box_header("📈  QUICK STATS"))
    print(_box_blank())

    def stat_cell(label, value, color=COLORS.CYAN, ok=False):
        mark = "  ✓" if ok else ""
        return f"{label:<20}{color_text(str(value) + mark, color)}"

    print(_box_line(
        stat_cell("Lecture Records", total_records) + "     " +
        stat_cell("Local Video Files", total_files)
    ))
    print(_box_line(
        stat_cell("Cloud / YouTube", cloud_only, COLORS.CYAN) + "     " +
        stat_cell("Correctly Placed", correctly_placed, COLORS.GREEN, ok=(correctly_placed > 0))
    ))
    print(_box_line(
        stat_cell("Library Size", storage, COLORS.BLUE)
    ))
    print(_box_blank())

    missing_cell = stat_cell("Missing", missing, COLORS.RED if missing else COLORS.GREEN)
    orphan_cell = stat_cell("Orphan", orphan, COLORS.YELLOW if orphan else COLORS.GREEN)
    print(_box_line(missing_cell + "     " + orphan_cell))

    mismatched_cell = stat_cell("Mismatched", mismatched,
                                COLORS.YELLOW if mismatched else COLORS.GREEN)
    unresolved_cell = stat_cell("Unresolved", unresolved,
                                COLORS.MAGENTA if unresolved else COLORS.GREEN)
    print(_box_line(mismatched_cell + "     " + unresolved_cell))
    print(_box_blank())

    # Sync score & health summary
    sync_pct = (correctly_placed / total_records * 100.0) if total_records else 100.0
    sync_color = COLORS.GREEN if sync_pct >= 98 else (COLORS.YELLOW if sync_pct >= 85 else COLORS.RED)
    sync_bar = _bar(sync_pct, width=22)
    print(_box_line(f"Sync Score : {color_text(sync_bar, sync_color)}  {sync_pct:5.1f}%"))

    if missing == 0 and mismatched == 0 and unresolved == 0 and orphan == 0:
        health = color_text("✅  Library is perfectly synced.", COLORS.GREEN)
    else:
        health = color_text("⚠️  Run Tally (menu 3 → 5) to investigate issues.", COLORS.YELLOW)
    print(_box_line(health))
    print(_box_blank())
    print(_box_footer())
    print()

    # ---------- Smart Insights & Next Actions ----------
    insights = build_smart_insights(tally, pomo, qb_sys, fb_tally)
    print(_box_header("🧠  SMART INSIGHTS & NEXT ACTIONS"))
    print(_box_blank())
    for col, msg in insights:
        text = msg if _visible_len(msg) <= BOX_WIDTH - 4 else msg[:BOX_WIDTH - 7] + "..."
        print(_box_line(color_text(text, col)))
    print(_box_blank())
    print(_box_footer())
    print()

    # ---------- Study Momentum (Pomodoro) ----------
    if pomo['available']:
        print(_box_header("⏱️   STUDY MOMENTUM (POMODORO)"))
        print(_box_blank())
        goal = pomo['daily_goal'] or 1
        today_pct = min(100.0, pomo['today_sessions'] / goal * 100.0)
        today_bar = _bar(today_pct, width=18)
        today_col = COLORS.GREEN if pomo['today_sessions'] >= goal else COLORS.CYAN
        print(_box_line(
            f"Today      : {color_text(today_bar, today_col)}  "
            f"{pomo['today_sessions']}/{goal} ({pomo['today_min']}m)"
        ))

        streak_txt = f"🔥 {pomo['streak']}-day" + ("" if pomo['studied_today'] else " (pending today)")
        week_hrs = pomo['week_min'] / 60.0
        month_hrs = pomo['month_min'] / 60.0
        week_str = f"{week_hrs:.1f}h / {pomo['weekly_goal_hours']}h"
        month_str = f"{month_hrs:.1f}h / {pomo['monthly_goal_hours']}h"
        print(_box_line(
            f"Streak     : {color_text(streak_txt, COLORS.YELLOW if pomo['streak'] else COLORS.RED)}"
        ))
        print(_box_line(
            f"Week / Mo  : {color_text(week_str, COLORS.BLUE)}   "
            f"Month: {color_text(month_str, COLORS.MAGENTA)}"
        ))
        if pomo['top_week_subject']:
            sub_name, sub_mins = pomo['top_week_subject']
            sub_short = sub_name if len(sub_name) <= 32 else sub_name[:29] + "..."
            print(_box_line(f"7d Top Sub : {color_text(sub_short, COLORS.GREEN)} ({sub_mins}m)"))
        print(_box_line(
            f"Tasks Queue: {pomo['pending_tasks']} pending  "
            f"(high priority: {color_text(str(pomo['high_priority_tasks']), COLORS.RED if pomo['high_priority_tasks'] else COLORS.GREEN)})"
        ))
        print(_box_blank())
        print(_box_footer())
        print()

    # ---------- Syllabus & Question Bank ----------
    if qb_sys['active_subjects'] or qb_sys['total_questions']:
        print(_box_header("🎯  SYLLABUS & QUESTION BANK"))
        print(_box_blank())
        print(_box_line(
            f"Syllabus   : {color_text(str(qb_sys['active_subjects']), COLORS.CYAN)} subjects, "
            f"{color_text(str(qb_sys['active_chapters']), COLORS.CYAN)} chapters  "
            f"({qb_sys['covered_syllabi']} IDs covered)"
        ))
        if qb_sys['active_chapters'] > 0:
            cov_pct = min(100.0, qb_sys['covered_syllabi'] / qb_sys['active_chapters'] * 100.0)
            cov_bar = _bar(cov_pct, width=20)
            print(_box_line(f"Coverage   : {color_text(cov_bar, COLORS.GREEN)}  {cov_pct:5.1f}%"))
        print(_box_line(
            f"Questions  : {color_text(str(qb_sys['total_questions']), COLORS.MAGENTA)} total in Question Bank"
        ))
        if qb_sys['qb_top_subjects']:
            top_qb = ", ".join(f"{s[:16]} ({c})" for s, c in qb_sys['qb_top_subjects'])
            if len(top_qb) > BOX_WIDTH - 17:
                top_qb = top_qb[:BOX_WIDTH - 20] + "..."
            print(_box_line(f"QB Top Sub : {top_qb}"))
        print(_box_blank())
        print(_box_footer())
        print()

    # ---------- Storage per paper (non-zero only) ----------
    nonzero_paper_sizes = {k: v for k, v in paper_sizes.items() if v and v != "0B"}
    if nonzero_paper_sizes:
        print(_box_header("📁  STORAGE PER PAPER"))
        print(_box_blank())
        for folder, size in nonzero_paper_sizes.items():
            name = folder if len(folder) <= 52 else folder[:49] + "..."
            content = f"{name:<54}{color_text(size, COLORS.BLUE)}"
            print(_box_line(content))
        print(_box_blank())
        print(_box_footer())
        print()

    # ---------- File types ----------
    if file_counts:
        total_ext = sum(file_counts.values())
        print(_box_header("🎬  LECTURE FILE TYPES (Local Disk)"))
        print(_box_blank())
        for ext, count in sorted(file_counts.items(), key=lambda x: -x[1]):
            pct = (count / total_ext * 100) if total_ext else 0
            bar = _bar(pct, width=24)
            line = f"{ext:<6} {count:>5} files  {color_text(bar, COLORS.CYAN)}  {pct:5.1f}%"
            print(_box_line(line))
        print(_box_blank())
        print(_box_footer())
        print()

    # ---------- Recent lectures ----------
    if recent:
        print(_box_header("🕒  RECENTLY ADDED LECTURES"))
        print(_box_blank())
        for rec in recent:
            syllabus = (rec.get('syllabus_id') or '')[:12]
            subject = (rec.get('subject') or '')[:28]
            lecturer = (rec.get('lecturer') or '')[:16]
            date_str = rec.get('nepali_date') or ''
            time_str = rec.get('time') or ''
            line = f"{syllabus:<12}  {subject:<28}  {lecturer:<16}  {date_str} {time_str}"
            if _visible_len(line) > BOX_WIDTH - 4:
                line = line[:BOX_WIDTH - 5]
            print(_box_line(line))
        print(_box_blank())
        print(_box_footer())
        print()

    # ---------- Top lecturers ----------
    if top_lecturers:
        print(_box_header("👨‍🏫  TOP LECTURERS"))
        print(_box_blank())
        max_count = max(c for _, c in top_lecturers) or 1
        for lecturer, count in top_lecturers:
            name = (lecturer or '')[:22]
            pct = count / max_count * 100
            bar = _bar(pct, width=20)
            line = f"{name:<22}  {color_text(bar, COLORS.MAGENTA)}  {count}"
            print(_box_line(line))
        print(_box_blank())
        print(_box_footer())
        print()

    # ---------- Top subjects ----------
    if top_subjects:
        print(_box_header("📚  TOP SUBJECTS"))
        print(_box_blank())
        max_count = max(c for _, c in top_subjects) or 1
        for subject, count in top_subjects:
            name = (subject or '')[:34]
            pct = count / max_count * 100
            bar = _bar(pct, width=16)
            line = f"{name:<34}  {color_text(bar, COLORS.GREEN)}  {count}"
            print(_box_line(line))
        print(_box_blank())
        print(_box_footer())
        print()

    # ---------- Facebook ----------
    fb_tally = collect_facebook_tally_data()
    fb_dir = os.path.join(ROOT_DIR, 'facebook')
    fb_size = get_storage_usage(fb_dir) if os.path.exists(fb_dir) else "0B"
    if fb_tally['total_entries'] > 0 or fb_tally['orphan'] or fb_tally['missing']:
        fb_video_files = sum(
            1 for fp in fb_tally['files_found']
            if fp.lower().endswith(('.mp4', '.mkv', '.webm', '.avi', '.mov'))
        )
        fb_photo_files = len(fb_tally['files_found']) - fb_video_files
        print(_box_header("📘  FACEBOOK (Separate from Lectures)"))
        print(_box_blank())
        print(_box_line(f"  Entries : {fb_tally['total_entries']}  "
                        f"(videos: {fb_tally['by_type']['video']}, "
                        f"photos: {fb_tally['by_type']['photo']})"))
        print(_box_line(f"  On Disk : {len(fb_tally['files_found'])} files  "
                        f"(videos: {fb_video_files}, photos: {fb_photo_files})  "
                        f"[{color_text(fb_size, COLORS.BLUE)}]"))
        if fb_tally['missing']:
            print(_box_line(color_text(f"  ❌ Missing: {len(fb_tally['missing'])} entries", COLORS.RED)))
        if fb_tally['orphan']:
            print(_box_line(color_text(f"  🗑️  Orphan: {len(fb_tally['orphan'])} files", COLORS.YELLOW)))
        if not fb_tally['missing'] and not fb_tally['orphan']:
            print(_box_line(color_text("  ✅ All synced.", COLORS.GREEN)))
        print(_box_blank())
        print(_box_footer())
        print()

    # ---------- Subject breakdown (non-zero only) ----------
    show_subject_breakdown()

    # ---------- Paper breakdown (non-zero only) ----------
    show_paper_breakdown(tally_data=tally, non_zero_only=True)

    # ---------- Footer ----------
    print()
    print_colored(f"  Dashboard generated at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", COLORS.BLUE)
    print()
