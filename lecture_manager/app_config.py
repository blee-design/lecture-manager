import json
from .db import get_connection
from .utils import print_colored, color_text, COLORS

# Logically grouped default settings:
# (key, default_value, category, value_type, description)
DEFAULT_SETTINGS = [
    # 1. Identity & Branding
    ("user_name", "Udaya Raj Joshi", "Identity & Branding", "str",
     "Display name shown in welcome banner, certificates, and exports"),
    ("app_subtitle", "Manage your lecture library with style", "Identity & Branding", "str",
     "Subtitle shown under the title in the CLI welcome banner"),
    ("default_lecturer", "", "Identity & Branding", "str",
     "Optional default lecturer name pre-filled when adding lectures"),

    # 2. Pomodoro
    ("pomodoro_session_types",
     ["study", "class", "revision", "pretest", "exam", "quiz", "newspaper"],
     "Pomodoro", "json_list",
     "Session type pills/options available in Pomodoro Timer"),
    ("pomodoro_log_limit", 50, "Pomodoro", "int",
     "Number of recent study log entries displayed in Pomodoro UI"),
    ("pomodoro_state_expiry_sec", 7200, "Pomodoro", "int",
     "Seconds before a paused/saved Pomodoro session expires (7200 = 2h)"),
    ("pomodoro_sound_enabled", True, "Pomodoro", "bool",
     "Play completion sound when a Pomodoro work/break phase finishes"),
    ("pomodoro_default_work_min", 25, "Pomodoro", "int",
     "Default Pomodoro work duration (min) used by Study Timetable & CLI"),
    ("pomodoro_timetable_enabled", False, "Pomodoro", "bool",
     "Auto-load Pomodoro session type, syllabus, subject, and task from Study Timetable"),
    ("pomodoro_timetable_plan", "Default", "Pomodoro", "str",
     "Active Study Timetable plan profile name (e.g. Default, Exam Crunch)"),

    # SIM Manager
    ("sim_brands", ["NTC", "NCELL", "SMART", "SKY"], "SIM Manager", "json_list",
     "Allowed SIM telecom brands in SIM Details Manager"),

    # 3. Web & Question Bank
    ("web_host", "0.0.0.0", "Web & Question Bank", "str",
     "Host address for the Flask web interface"),
    ("web_port", 5000, "Web & Question Bank", "int",
     "Port number for the Flask web interface"),
    ("web_debug", False, "Web & Question Bank", "bool",
     "Enable Flask debug mode"),
    ("web_read_only", True, "Web & Question Bank", "bool",
     "Block write/edit routes in the web interface (read-only mode)"),
    ("default_exam_type", "Open", "Web & Question Bank", "str",
     "Default exam type when adding questions"),
    ("video_compress_height", 480, "Media & Paths", "int",
     "Target video height (px) for library compression"),
    ("video_compress_crf", 28, "Media & Paths", "int",
     "FFmpeg CRF quality factor for compression (lower = higher quality)"),
    ("root_dir", "~/foxCloud/office/RootData", "Media & Paths", "str",
     "Root directory for organized lecture library and Facebook media"),
    ("trash_dir", "~/.lecture_trash", "Media & Paths", "str",
     "Directory for soft-deleted / trashed lecture files"),
    ("download_dir", "", "Media & Paths", "str",
     "Temp download directory (blank = <project>/downloads)"),
    ("exports_dir", "", "Media & Paths", "str",
     "Base exports directory (blank = <project>/exports)"),
    ("backups_dir", "", "Media & Paths", "str",
     "Full backups directory (blank = <project>/backups)"),
    ("exports_study_timetable_dir", "", "Media & Paths", "str",
     "Study Timetable exports/backups directory (blank = <exports_dir>/study_timetable)"),
    ("exports_pomodoro_dir", "", "Media & Paths", "str",
     "Pomodoro exports directory (blank = <exports_dir>/pomodoro)"),
    ("exports_questions_dir", "", "Media & Paths", "str",
     "Question Bank exports directory (blank = <exports_dir>/questions)"),
    ("exports_lectures_dir", "", "Media & Paths", "str",
     "Lectures exports directory (blank = <exports_dir>/lectures)"),
    ("exports_syllabus_dir", "", "Media & Paths", "str",
     "Syllabus exports directory (blank = <exports_dir>/syllabus)"),
    ("exports_exams_dir", "", "Media & Paths", "str",
     "Exam PDF/XML exports directory (blank = <exports_dir>/exams)"),
    ("exports_facebook_dir", "", "Media & Paths", "str",
     "Facebook exports directory (blank = <exports_dir>/facebook)"),
    ("youtube_upload_chunk_mb", 8, "Media & Paths", "int",
     "YouTube resumable upload chunk size in MB (2-4 = smoother progress, 8+ = fewer API calls)"),
]

_DEFAULTS_MAP = {k: (val, cat, vtype, desc) for k, val, cat, vtype, desc in DEFAULT_SETTINGS}
_CACHE = {}
_INITIALIZED = False


def ensure_settings_table():
    """Create app_settings table if missing and seed any missing defaults."""
    global _INITIALIZED
    if _INITIALIZED:
        return
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS app_settings (
                setting_key VARCHAR(100) PRIMARY KEY,
                setting_value TEXT NOT NULL,
                category VARCHAR(60) NOT NULL DEFAULT 'General',
                value_type VARCHAR(20) NOT NULL DEFAULT 'str',
                description VARCHAR(255) DEFAULT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        for key, val, cat, vtype, desc in DEFAULT_SETTINGS:
            raw = json.dumps(val, ensure_ascii=False) if vtype == "json_list" else str(val)
            cur.execute("""
                INSERT IGNORE INTO app_settings (setting_key, setting_value, category, value_type, description)
                VALUES (%s, %s, %s, %s, %s)
            """, (key, raw, cat, vtype, desc))
        conn.commit()
        cur.close()
        conn.close()
        _INITIALIZED = True
    except Exception:
        pass


def _cast_value(raw, vtype):
    if vtype == "int":
        return int(raw)
    if vtype == "bool":
        return str(raw).strip().lower() in ("1", "true", "yes", "on")
    if vtype == "json_list":
        data = json.loads(raw) if isinstance(raw, str) else raw
        return list(data) if isinstance(data, list) else []
    return str(raw)


def reload_settings_cache():
    _CACHE.clear()


def get_setting(key, default=None):
    """Fetch a setting (cached) with automatic fallback to DEFAULT_SETTINGS."""
    if key in _CACHE:
        return _CACHE[key]

    meta = _DEFAULTS_MAP.get(key)
    fallback = meta[0] if meta else default
    vtype = meta[2] if meta else "str"

    try:
        ensure_settings_table()
        conn = get_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT setting_value, value_type FROM app_settings WHERE setting_key = %s", (key,))
        row = cur.fetchone()
        cur.close()
        conn.close()
        if row is not None:
            val = _cast_value(row["setting_value"], row.get("value_type") or vtype)
            _CACHE[key] = val
            return val
    except Exception:
        pass

    return fallback


def set_setting(key, value):
    """Persist a setting to MariaDB and update the in-memory cache."""
    ensure_settings_table()
    meta = _DEFAULTS_MAP.get(key)
    cat = meta[1] if meta else "General"
    vtype = meta[2] if meta else ("json_list" if isinstance(value, list) else "str")
    desc = meta[3] if meta else ""

    raw = json.dumps(value, ensure_ascii=False) if vtype == "json_list" else str(value)
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO app_settings (setting_key, setting_value, category, value_type, description)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)
    """, (key, raw, cat, vtype, desc))
    conn.commit()
    cur.close()
    conn.close()
    _CACHE[key] = _cast_value(raw, vtype)
    if key in (
        "root_dir", "trash_dir", "download_dir", "exports_dir", "backups_dir",
        "exports_study_timetable_dir", "exports_pomodoro_dir", "exports_questions_dir",
        "exports_lectures_dir", "exports_syllabus_dir", "exports_exams_dir",
        "exports_facebook_dir",
    ):
        try:
            from .utils import refresh_paths
            refresh_paths()
        except Exception:
            pass


def get_settings_grouped():
    """Return {category: [ {key, value, value_type, description}, ... ]}."""
    ensure_settings_table()
    grouped = {}
    for key, default_val, cat, vtype, desc in DEFAULT_SETTINGS:
        grouped.setdefault(cat, []).append({
            "key": key,
            "value": get_setting(key, default_val),
            "value_type": vtype,
            "description": desc,
        })
    return grouped


def _manage_list_setting(key, label):
    """Interactive editor for list settings (e.g. pomodoro_session_types)."""
    while True:
        items = list(get_setting(key, []))
        print("\n" + "─" * 50)
        print_colored(f"  📌 {label}", COLORS.CYAN, bold=True)
        print("─" * 50)
        for i, item in enumerate(items, 1):
            print(f"  {i}. {item}")
        print("\n  a. Add item   r. Remove item   u. Rename item   d. Reset default   0. Back")
        act = input(color_text("Choose: ", COLORS.MAGENTA)).strip().lower()

        if act == "0" or not act:
            break
        elif act == "a":
            new_val = input(color_text("New item name: ", COLORS.MAGENTA)).strip()
            if new_val and new_val not in items:
                items.append(new_val)
                set_setting(key, items)
                print_colored(f"[✓] Added '{new_val}'.", COLORS.GREEN)
        elif act == "r":
            idx = input(color_text("Number to remove: ", COLORS.MAGENTA)).strip()
            if idx.isdigit() and 1 <= int(idx) <= len(items):
                removed = items.pop(int(idx) - 1)
                set_setting(key, items)
                print_colored(f"[✓] Removed '{removed}'.", COLORS.GREEN)
        elif act == "u":
            idx = input(color_text("Number to rename: ", COLORS.MAGENTA)).strip()
            if idx.isdigit() and 1 <= int(idx) <= len(items):
                old = items[int(idx) - 1]
                new_val = input(color_text(f"New name for '{old}': ", COLORS.MAGENTA)).strip()
                if new_val:
                    items[int(idx) - 1] = new_val
                    set_setting(key, items)
                    print_colored(f"[✓] Renamed '{old}' → '{new_val}'.", COLORS.GREEN)
        elif act == "d":
            default_val = _DEFAULTS_MAP[key][0]
            set_setting(key, list(default_val))
            print_colored("[✓] Reset to default list.", COLORS.GREEN)


def config_menu():
    """Grouped CLI Configuration Manager."""
    while True:
        reload_settings_cache()
        grouped = get_settings_grouped()
        flat = []

        print("\n" + "═" * 60)
        print_colored("  🎛️  APP CONFIGURATION MANAGER", COLORS.CYAN, bold=True)
        print("═" * 60)

        idx = 1
        for cat, items in grouped.items():
            print_colored(f"\n  [{cat}]", COLORS.YELLOW, bold=True)
            for item in items:
                flat.append(item)
                val_str = ", ".join(item["value"]) if isinstance(item["value"], list) else str(item["value"])
                print(f"  {idx:>2}. {item['key']:<26} = {color_text(val_str or '(empty)', COLORS.GREEN)}")
                idx += 1

        print("\n  r. Reset ALL settings to defaults")
        print("  0. Back")
        choice = input(color_text("\nSelect setting number to edit (or 0): ", COLORS.MAGENTA)).strip().lower()

        if choice == "0" or not choice:
            break
        elif choice == "r":
            if input(color_text("Reset ALL settings to defaults? (y/n): ", COLORS.RED)).strip().lower() == "y":
                for k, v, *_ in DEFAULT_SETTINGS:
                    set_setting(k, list(v) if isinstance(v, list) else v)
                print_colored("[✓] All settings reset to defaults.", COLORS.GREEN)
        elif choice.isdigit() and 1 <= int(choice) <= len(flat):
            item = flat[int(choice) - 1]
            key = item["key"]
            vtype = item["value_type"]
            print(f"\n  {item['description']}")

            if vtype == "json_list":
                _manage_list_setting(key, key)
            elif vtype == "bool":
                cur_val = bool(item["value"])
                new_val = not cur_val
                set_setting(key, new_val)
                print_colored(f"[✓] {key} toggled to {new_val}.", COLORS.GREEN)
            elif vtype == "int":
                raw = input(color_text(f"New integer for {key} (current: {item['value']}): ", COLORS.MAGENTA)).strip()
                if raw:
                    try:
                        set_setting(key, int(raw))
                        print_colored(f"[✓] Updated {key}.", COLORS.GREEN)
                    except ValueError:
                        print_colored("[!] Invalid integer.", COLORS.RED)
            else:
                raw = input(color_text(f"New value for {key} (Enter to cancel, '-' to clear): ", COLORS.MAGENTA)).strip()
                if raw == "-":
                    set_setting(key, "")
                    print_colored(f"[✓] Cleared {key}.", COLORS.GREEN)
                elif raw:
                    set_setting(key, raw)
                    print_colored(f"[✓] Updated {key}.", COLORS.GREEN)
        else:
            print_colored("[!] Invalid choice.", COLORS.RED)
