import os
import subprocess
import mysql.connector
import glob
import re
from .db import get_connection, TABLE_NAME, get_record_by_video_id, get_record_by_any_id, get_any_media_record
from .youtube import extract_video_id, fetch_youtube_title, get_embed_link, _ensure_cookie_file
from .utils import clean_field, get_display_title, sanitize_filename, parse_lecture_title, color_text, print_colored, COLORS, normalize_syllabus_id, build_original_filename, DOWNLOAD_DIR, normalize_title_case, normalize_time_str
from .file_manager import organize_video, sync_record_files, detect_paper, get_target_path, ROOT_DIR, auto_detect_from_syllabus
from .facebook_manager import add_facebook_lecture
from .upload import upload_video_to_youtube, update_youtube_title
from .constants import DISPLAY_SEPARATOR
import urllib.request
import urllib.error
import json as _json


def check_youtube_video_exists(video_id, timeout=6):
    """Return (status, title) where status is 'exists', 'missing', 'private', or 'unknown'."""
    url = (
        "https://www.youtube.com/oembed"
        f"?url=https://www.youtube.com/watch?v={video_id}&format=json"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                data = _json.loads(resp.read().decode("utf-8", errors="replace"))
                return "exists", data.get("title")
            return "unknown", None
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            return "missing", None
        if e.code in (401, 403):
            return "private", None
        return "unknown", None
    except Exception:
        return "unknown", None

def _print_grouped_papers(subject_code=None):
    """
    Prints papers grouped by syllabus for interactive menus.
    If subject_code is provided, it filters to only papers containing that subject.
    Returns a flat list of (paper_key, display_name, folder_name) tuples
    matching the printed order, so the caller can use the index.
    """
    from . import syllabus_config as SC
    from .file_manager import _papers, _subject_lookup

    papers_data = _papers()
    if not papers_data:
        return []

    # --- NEW: Filter by subject_code if provided ---
    if subject_code:
        lookup = _subject_lookup()
        possible_papers = {pk for (pk, sc) in lookup.keys() if sc == subject_code}
        papers_data = {k: v for k, v in papers_data.items() if k in possible_papers}
        if not papers_data:
            return []

    syllabi = SC.get_syllabi(active_only=True)
    # Sort alphabetically to group providers
    syllabi.sort(key=lambda s: s['display_name'].lower())

    choices_flat = []
    idx = 1

    for syl in syllabi:
        syl_papers = [p for p in papers_data.values() if p.get('syllabus_id') == syl['id']]
        if not syl_papers:
            continue

        lvl = f"  (Level {syl['level']})" if syl.get('level') else ""
        print_colored(f"\n  📚 {syl['display_name']}{lvl}", COLORS.CYAN, bold=True)

        syl_papers.sort(key=lambda x: x.get('display_order', 0))
        for p in syl_papers:
            k = p['paper_key']
            name = p['display_name']
            print(f"    {idx:>2}. [{k}] {name}")
            choices_flat.append((k, name, p.get('folder_name', k)))
            idx += 1

    # Handle any papers without a syllabus
    orphans = [p for p in papers_data.values() if not p.get('syllabus_id')]
    if orphans:
        print_colored("\n  📚 Unassigned Papers", COLORS.YELLOW, bold=True)
        orphans.sort(key=lambda x: x.get('display_order', 0))
        for p in orphans:
            k = p['paper_key']
            name = p['display_name']
            print(f"    {idx:>2}. [{k}] {name}")
            choices_flat.append((k, name, p.get('folder_name', k)))
            idx += 1

    print()
    return choices_flat

def _paper_choices(subject_code=None):
    """
    Return a list of (paper_key, display_name, folder_name) tuples.
    If subject_code is provided, it filters to only papers that actually
    contain that subject in the syllabus.
    """
    from .file_manager import _papers, _subject_lookup
    papers = _papers()
    choices = [
        (k, p.get('display_name') or k, p.get('folder_name') or k)
        for k, p in papers.items()
    ]

    if subject_code:
        lookup = _subject_lookup()
        possible = {pk for (pk, sc) in lookup.keys() if sc == subject_code}
        if possible:
            choices = [c for c in choices if c[0] in possible]

    return choices

def _resolve_lecturer_alias(parsed_name):
    """
    Resolve partial names (e.g., 'Mahara Sir') to the full canonical name
    by checking the existing lecturer names in the database.
    """
    if not parsed_name:
        return parsed_name

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(f"SELECT DISTINCT lecturer FROM {TABLE_NAME} WHERE lecturer IS NOT NULL AND lecturer != ''")
    existing_names = [row[0] for row in cursor.fetchall()]
    cursor.close()
    conn.close()

    if not existing_names:
        return parsed_name

    parsed_lower = parsed_name.strip().lower()

    # 1. Exact match (case-insensitive)
    for name in existing_names:
        if name.strip().lower() == parsed_lower:
            return name

    # 2. Token/Substring match
    # Ignore common titles so "Mahara Sir" and "Tilak Mahara Sir" both just check "mahara" / "tilak"
    ignore_words = {"sir", "madam", "teacher", "prof", "dr", "mr", "mrs", "ms"}
    parsed_tokens = set(w for w in re.findall(r'\b\w+\b', parsed_lower) if w not in ignore_words)

    if not parsed_tokens:
        return parsed_name

    matches = []
    for name in existing_names:
        name_tokens = set(w for w in re.findall(r'\b\w+\b', name.lower()) if w not in ignore_words)
        # If all the words the parser found exist in the DB name, it's a match
        # e.g., parsed has {"mahara"}, DB has {"tilak", "mahara"} -> Match!
        if parsed_tokens.issubset(name_tokens):
            matches.append(name)

    # If exactly one existing lecturer matches the partial name, return the full name
    if len(matches) == 1:
        return matches[0]

    # If multiple matches or none, return what was parsed (to avoid incorrect auto-corrections)
    return parsed_name

def download_video(record, output_dir=DOWNLOAD_DIR, video_id_to_download=None, silent=False):
    """
    Download a video from YouTube.
    If silent=True, no prompts – uses YouTube title and auto-organises.
    If silent=False (default), prompts for filename and organisation.
    """
    if video_id_to_download is None:
        video_id_to_download = record['video_id']

    # --- Determine default filename: use video_title (sanitised) ---
    title = record.get('video_title', '')
    if not title:
        title = fetch_youtube_title(video_id_to_download) or ""

    if title:
        filename_base = sanitize_filename(title)
        if len(filename_base) > 200:
            filename_base = filename_base[:200]
    else:
        syllabus = clean_field(record.get('syllabus_id', ''))
        chapter = get_display_title(record)
        subject = clean_field(record.get('subject', ''))
        lecturer = clean_field(record.get('lecturer', ''))
        nepali_date = clean_field(record.get('nepali_date', ''))
        time_str = clean_field(record.get('time', ''))
        parts = [syllabus, chapter, subject, lecturer, nepali_date, time_str]
        display_name = DISPLAY_SEPARATOR.join(parts)
        filename_base = sanitize_filename(display_name)
        if len(filename_base) > 200:
            filename_base = filename_base[:200]

    if not silent:
        print(f"\nProposed filename: {color_text(filename_base + '.mp4', COLORS.CYAN)}")
        confirm = input(color_text("Download? (y/n, or custom name): ", COLORS.MAGENTA)).strip()
        if confirm.lower() == 'n':
            print_colored("Cancelled.", COLORS.YELLOW)
            return
        elif confirm and confirm.lower() != 'y':
            filename_base = sanitize_filename(confirm)

    os.makedirs(output_dir, exist_ok=True)
    url = f"https://www.youtube.com/watch?v={video_id_to_download}"
    _ensure_cookie_file()
    # Determine cookie option: use cookies.txt if exists
    if os.path.exists('cookies.txt'):
        cookie_opt = ['--cookies', 'cookies.txt']
    else:
        cookie_opt = ['--cookies-from-browser', 'edge']

    cmd = [
        'yt-dlp',
        # '-f', 'bestvideo+bestaudio/best',   # no height filter – robust
        # '-f', 'bestvideo[height<=720]+bestaudio/best[height<=720]/best',
        '-f', 'bestvideo[height<=720]+bestaudio/best[height<=720]/bestvideo[height<=480]+bestaudio/best[height<=480]/bestvideo+bestaudio',
        '-o', os.path.join(output_dir, f'{filename_base}.%(ext)s'),
        '--add-metadata',
        '--embed-thumbnail',
        '--sleep-requests', '1',
        '--remote-components', 'ejs:github',   # <-- essential for JS challenges
        '--verbose',
        *cookie_opt,
        url
    ]

    print_colored(f"[⏳] Downloading video ID: {video_id_to_download} ...", COLORS.BLUE)
    try:
        subprocess.run(cmd, check=True)
        print_colored(f"[✓] Downloaded to {output_dir}/{filename_base}.*", COLORS.GREEN)

        if not silent:
            print("\n[i] Do you want to organize this video into the syllabus folder now?")
            org_choice = input(color_text("Organize? (y/n): ", COLORS.MAGENTA)).strip().lower()
            if org_choice == 'y':
                downloaded_files = [f for f in os.listdir(output_dir) if f.startswith(filename_base)]
                if downloaded_files:
                    downloaded_file = os.path.join(output_dir, downloaded_files[0])
                    organize_video(record, downloaded_file)
                else:
                    print_colored("[!] Could not locate the downloaded file. Please organize manually.", COLORS.YELLOW)
        else:
            downloaded_files = [f for f in os.listdir(output_dir) if f.startswith(filename_base)]
            if downloaded_files:
                downloaded_file = os.path.join(output_dir, downloaded_files[0])
                organize_video(record, downloaded_file)
            else:
                print_colored("[!] Could not locate the downloaded file. Please organize manually.", COLORS.YELLOW)

    except subprocess.CalledProcessError as e:
        print_colored(f"[!] Download failed: {e}", COLORS.RED)
        print_colored("[i] If you get a 'Sign in to confirm you’re not a bot' error, try:", COLORS.YELLOW)
        print_colored("    1. Run option 23 to refresh YouTube cookies.", COLORS.YELLOW)
        print_colored("    2. Make sure you are logged into YouTube in your browser.", COLORS.YELLOW)

def _resolve_lecturer_name(parsed_lecturer):
    """
    Dynamically resolves a short name (e.g., 'Tilak Sir') to the most complete
    name found in the database (e.g., 'Tilak Mahara Sir') by matching the first name.
    """
    if not parsed_lecturer or parsed_lecturer == "Unknown":
        return parsed_lecturer

    from .utils import normalize_title_case

    # 1. Ignore obvious garbage words that aren't names
    garbage_words = ['pretest', 'morning class', 'youtube', 'economics', 'class']
    if any(g in parsed_lecturer.lower() for g in garbage_words):
        return "Unknown"

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(f"SELECT DISTINCT lecturer FROM {TABLE_NAME} WHERE lecturer IS NOT NULL AND lecturer != ''")
        existing = [row[0] for row in cursor.fetchall()]
    finally:
        cursor.close()
        conn.close()

    # 2. Extract the first name from what we parsed
    parsed_words = re.findall(r'\b\w+\b', parsed_lecturer.lower())
    if not parsed_words:
        return normalize_title_case(parsed_lecturer)

    first_name = parsed_words[0]

    # 3. Find ALL database entries that start with this first name
    matches = []
    for lec in existing:
        lec_words = re.findall(r'\b\w+\b', lec.lower())
        if lec_words and lec_words[0] == first_name:
            matches.append(lec)

    # 4. If we found matches, pick the LONGEST one (most complete name)
    if matches:
        # Sort by length descending. 'Khagendra Katwal Sir' beats 'KHAGENDRA SIR'
        matches.sort(key=len, reverse=True)
        best_match = matches[0]

        # Format it beautifully and return
        return normalize_title_case(best_match)

    # 5. If no match in DB, just return the parsed name formatted beautifully
    return normalize_title_case(parsed_lecturer)

def add_lecture():
    print("\n" + "═" * 50)
    print_colored("  ADD NEW LECTURE", COLORS.CYAN, bold=True)
    print("═" * 50)

    url_or_id = input(color_text("YouTube URL or Video ID (or press Enter to cancel): ", COLORS.MAGENTA)).strip()
    if not url_or_id:
        print_colored("Cancelled.", COLORS.YELLOW)
        return

    # --- Detect Facebook ---
    if 'facebook.com' in url_or_id or 'fb.watch' in url_or_id:
        add_facebook_lecture(url_or_id)
        return

    # ---- Continue with YouTube logic ----
    video_id = extract_video_id(url_or_id)
    if not video_id:
        print_colored("[!] Invalid YouTube URL or video ID.", COLORS.RED)
        return

    # ---- Duplicate check (primary or mirror) ----
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"""
        SELECT id, video_id, mirror_video_id, syllabus_id, subject,
               chapter, topic, lecturer, nepali_date, time, video_title
        FROM {TABLE_NAME}
        WHERE video_id = %s OR mirror_video_id = %s
    """, (video_id, video_id))
    existing = cursor.fetchall()
    cursor.close()
    conn.close()

    if existing:
        used_as_primary = any(row['video_id'] == video_id for row in existing)
        used_as_mirror = any(row['mirror_video_id'] == video_id for row in existing)
        if used_as_primary and used_as_mirror:
            msg = "as both primary and mirror"
        elif used_as_primary:
            msg = "as a primary video ID"
        else:
            msg = "as a mirror ID"
        print_colored(f"\n[!] Video ID {video_id} already exists {msg}. Use UPDATE to modify.", COLORS.YELLOW)
        for row in existing:
            print("  ────────────────────────────────────────────────")
            print(f"  DB ID    : {row['id']}")
            print(f"  Syllabus : {clean_field(row.get('syllabus_id'))}")
            print(f"  Subject  : {clean_field(row.get('subject'))}")
            print(f"  Chapter  : {clean_field(row.get('chapter')) or '(none)'}")
            if row.get('topic'):
                print(f"  Topic    : {clean_field(row.get('topic'))}")
            print(f"  Lecturer : {clean_field(row.get('lecturer'))}")
            print(f"  Date     : {clean_field(row.get('nepali_date'))}  |  Time: {clean_field(row.get('time'))}")
            if row.get('video_title'):
                print(f"  Title    : {row['video_title'][:80]}")
        print("  ────────────────────────────────────────────────")
        return

    # ---- Verify existence, fetch title and parse ----
    yt_status, oembed_title = check_youtube_video_exists(video_id)
    title = oembed_title or fetch_youtube_title(video_id) or ""

    if yt_status == "missing":
        print_colored(
            f"\n[!] YouTube video '{video_id}' does NOT exist (deleted, removed, or invalid ID).",
            COLORS.RED,
        )
        if input(color_text("Continue adding anyway? (y/N): ", COLORS.MAGENTA)).strip().lower() != 'y':
            print_colored("Cancelled.", COLORS.YELLOW)
            return
    elif yt_status == "private":
        print_colored(
            f"\n[!] Video '{video_id}' is private or restricted (cannot fetch title publicly).",
            COLORS.YELLOW,
        )
        if not title and input(color_text("Continue adding anyway? (y/N): ", COLORS.MAGENTA)).strip().lower() != 'y':
            print_colored("Cancelled.", COLORS.YELLOW)
            return
    elif not title:
        print_colored(
            f"\n[!] Could not verify/fetch title for '{video_id}' (network or cookie issue).",
            COLORS.YELLOW,
        )
        if input(color_text("Continue adding anyway? (y/N): ", COLORS.MAGENTA)).strip().lower() != 'y':
            print_colored("Cancelled.", COLORS.YELLOW)
            return

    parsed = parse_lecture_title(title)

    # ---- NEW: Upgrade partial names using DB knowledge ----
    if parsed and parsed.get('lecturer'):
        parsed['lecturer'] = _resolve_lecturer_alias(parsed['lecturer'])

    # --- NEW: Resolve short names to full names from DB ---
    if parsed and parsed.get('lecturer'):
        resolved_name = _resolve_lecturer_name(parsed['lecturer'])
        if resolved_name != parsed['lecturer']:
            print_colored(f"[i] Auto-resolved lecturer: '{parsed['lecturer']}' → '{resolved_name}'", COLORS.BLUE)
            parsed['lecturer'] = resolved_name

    syllabus_raw = input(color_text("Syllabus ID (or press Enter to cancel): ", COLORS.MAGENTA)).strip()
    if not syllabus_raw:
        print_colored("Cancelled.", COLORS.YELLOW)
        return
    syllabus_id = normalize_syllabus_id(syllabus_raw)

    # ---- NEW: Auto-detect paper, subject, chapter, group from syllabus code ----
    auto_info = auto_detect_from_syllabus(
        syllabus_id,
        title_text=title,
        title_subject=parsed['subject'] if parsed else None,
        interactive=True,
    )

    detected_paper = None
    auto_subject = None
    auto_chapter = None
    auto_group = None

    if auto_info['status'] == 'ok':
        detected_paper = auto_info['paper_key']
        auto_subject = auto_info['subject_name']
        auto_chapter = auto_info['chapter_name']
        auto_group = auto_info['group']

        print()
        print_colored("  ✓ Auto-detected from syllabus:", COLORS.GREEN, bold=True)
        if auto_info.get('syllabus_display'):
            _lvl = f" (Level {auto_info.get('syllabus_level')})" if auto_info.get('syllabus_level') else ""
            print(f"    Syllabus : {auto_info['syllabus_display']}{_lvl}")
        print(f"    Paper    : {auto_info['paper_display']}")
        print(f"    Code     : {syllabus_id}")
        if auto_subject:
            print(f"    Subject  : {auto_info['subject_code']} — {auto_subject}")
        if auto_chapter:
            print(f"    Chapter  : {auto_info['chapter_code']} — {auto_chapter}")
        if auto_group:
            print(f"    Group    : {auto_group}")
        print()

    # ---- Chapter (auto-detected from syllabus) ----
    if auto_chapter:
        chapter = input(color_text(
            f"Chapter [{auto_chapter}]: ", COLORS.MAGENTA
        )).strip() or auto_chapter
    else:
        chapter = input(color_text("Chapter: ", COLORS.MAGENTA)).strip()

    # ---- Topic (manual input) ----
    topic = input(color_text("Topic (optional): ", COLORS.MAGENTA)).strip() or None
    if topic:
        topic = normalize_title_case(topic)

    if parsed:
        # ---- Fall back to title-based detection only if needed ----
        if not detected_paper:
            detected_paper = detect_paper(parsed['subject'], syllabus_id, chapter, interactive=True)
        if not detected_paper:
            from .file_manager import parse_syllabus_id
            subj_code, _, _ = parse_syllabus_id(syllabus_id)
            choices = _paper_choices(subject_code=subj_code)
            if not choices:
                print_colored("[!] No papers configured. Please set up your syllabus first.", COLORS.RED)
                print_colored("   Use '📚 Syllabus Setup' from the main menu (option 9).", COLORS.YELLOW)
                return
            print_colored("[!] Could not auto-detect paper. Please select manually:", COLORS.YELLOW)

            # Use the new grouped display, filtered by the subject code
            choices = _print_grouped_papers(subject_code=subj_code)
            if not choices:
                print_colored("[!] No papers configured for this subject.", COLORS.RED)
                return

            print("  0. Cancel")
            paper_choice = input(color_text(f"Enter paper number (1-{len(choices)}, or 0 to cancel): ", COLORS.MAGENTA)).strip()

            if paper_choice.isdigit():
                idx = int(paper_choice)
                if 1 <= idx <= len(choices):
                    detected_paper = choices[idx - 1][0]
                elif idx == 0:
                    print_colored("Cancelled.", COLORS.YELLOW)
                    return
                else:
                    print_colored("Invalid choice.", COLORS.RED)
                    return
            else:
                print_colored("Cancelled.", COLORS.YELLOW)
                return

        print("\n" + "─" * 40)
        print_colored("  Detected information:", COLORS.BLUE)
        final_subject = auto_subject or parsed['subject']
        print(f"  Subject      : {final_subject}" + ("  (from syllabus)" if auto_subject else "  (from title)"))
        print(f"  Chapter      : {chapter}")
        if topic:
            print(f"  Topic        : {topic}")
        print(f"  Lecturer     : {parsed['lecturer']}")
        print(f"  Nepali Date  : {parsed['nepali_date']}")
        print(f"  Time         : {parsed['time']}")
        _paper_map = {k: name for k, name, _folder in _paper_choices()}
        paper_display = f"{detected_paper} ({_paper_map.get(detected_paper, 'unknown')})"
        print(f"  Paper        : {paper_display}")
        if auto_group:
            print(f"  Group        : {auto_group}")
        print("─" * 40)
        use = input(color_text("Use these values? (y/n, default y): ", COLORS.MAGENTA)).strip().lower()
        if use == 'n':
            fields = {
                'syllabus_id': syllabus_id,
                'chapter': chapter,
                'topic': topic or '',
                'subject': auto_subject or parsed['subject'],
                'lecturer': parsed['lecturer'],
                'nepali_date': parsed['nepali_date'],
                'time': parsed['time'],
                'paper': detected_paper
            }
            while True:
                    print("\n" + "─" * 40)
                    print_colored("  EDIT ALL FIELDS", COLORS.CYAN, bold=True)
                    print("─" * 40)
                    print(f"  1. Paper        : {fields['paper']}")
                    print(f"  2. Syllabus ID  : {fields['syllabus_id']}")
                    print(f"  3. Subject      : {fields['subject']}")
                    print(f"  4. Chapter      : {fields['chapter']}")
                    print(f"  5. Topic        : {fields['topic'] or '(none)'}")
                    print(f"  6. Lecturer     : {fields['lecturer']}")
                    print(f"  7. Nepali Date  : {fields['nepali_date']}")
                    print(f"  8. Time         : {fields['time']}")
                    print("  0. Done – proceed with these values")
                    print("  9. Cancel – abort adding this lecture")
                    print("─" * 40)
                    choice = input(color_text("Choose field to edit (1-8), 0 to proceed, or 9 to cancel: ", COLORS.MAGENTA)).strip()

                    if choice == '0':
                        break
                    elif choice == '9':
                        print_colored("Operation cancelled by user.", COLORS.YELLOW)
                        return

                    elif choice == '1': # Paper
                        choices_flat = _print_grouped_papers()
                        if not choices_flat:
                            print_colored("[!] No papers configured. Run Syllabus Setup first.", COLORS.RED)
                            continue

                        print("  0. Cancel (keep current)")
                        paper_choice = input(color_text(f"Choose paper (1-{len(choices_flat)}, or 0 to keep '{fields['paper']}'): ", COLORS.MAGENTA)).strip()

                        if paper_choice.isdigit():
                            idx = int(paper_choice)
                            if 1 <= idx <= len(choices_flat):
                                fields['paper'] = choices_flat[idx - 1][0]
                            elif idx == 0:
                                pass
                            else:
                                print_colored("[!] Invalid choice.", COLORS.RED)
                        else:
                            new_val = input(color_text(f"Paper key (or press Enter to keep '{fields['paper']}'): ", COLORS.MAGENTA)).strip()
                            if new_val:
                                valid_keys = {k for k, _n, _f in choices_flat}
                                if new_val in valid_keys:
                                    fields['paper'] = new_val
                                else:
                                    print_colored(f"[!] Unknown paper key. Valid keys: {', '.join(sorted(valid_keys))}", COLORS.RED)

                    elif choice == '2': # Syllabus ID
                        new_val = input(color_text(f"Syllabus ID [{fields['syllabus_id']}]: ", COLORS.MAGENTA)).strip()
                        if new_val:
                            fields['syllabus_id'] = normalize_syllabus_id(new_val)

                    elif choice == '3': # Subject
                        new_val = input(color_text(f"Subject [{fields['subject']}]: ", COLORS.MAGENTA)).strip()
                        if new_val:
                            fields['subject'] = new_val

                    elif choice == '4': # Chapter
                        new_val = input(color_text(f"Chapter [{fields['chapter']}]: ", COLORS.MAGENTA)).strip()
                        if new_val:
                            fields['chapter'] = new_val

                    elif choice == '5': # Topic
                        new_val = input(color_text(f"Topic [{fields['topic'] or ''}]: ", COLORS.MAGENTA)).strip()
                        if new_val:
                            fields['topic'] = normalize_title_case(new_val)
                            print_colored(f"[✓] Topic set to '{fields['topic']}'.", COLORS.GREEN)

                    elif choice == '6': # Lecturer
                        new_val = input(color_text(f"Lecturer [{fields['lecturer']}]: ", COLORS.MAGENTA)).strip()
                        if new_val:
                            fields['lecturer'] = new_val

                    elif choice == '7': # Nepali Date
                        new_val = input(color_text(f"Nepali Date [{fields['nepali_date']}]: ", COLORS.MAGENTA)).strip()
                        if new_val:
                            fields['nepali_date'] = new_val

                    elif choice == '8': # Time
                        new_val = input(color_text(f"Time [{fields['time']}]: ", COLORS.MAGENTA)).strip()
                        if new_val:
                            fields['time'] = normalize_time_str(new_val)

            syllabus_id = fields['syllabus_id']
            chapter = fields['chapter']
            topic = fields.get('topic') or None
            subject = fields['subject']
            lecturer = fields['lecturer']
            nepali_date = fields['nepali_date']
            time_str = fields['time']
            paper = fields['paper']
        else:
            # Use the syllabus auto-detect if available, otherwise fallback to title
            subject = auto_subject or parsed['subject']
            lecturer = parsed['lecturer']
            nepali_date = parsed['nepali_date']
            time_str = parsed['time']
            paper = detected_paper
    else:
        print_colored("[i] Could not auto-parse title. Please enter manually.", COLORS.YELLOW)
        default_subj = auto_subject or ''
        subj_prompt = f"Subject (course name) [{default_subj}]: " if default_subj else "Subject (course name): "
        subject = input(color_text(subj_prompt, COLORS.MAGENTA)).strip() or default_subj
        lecturer = input(color_text("Lecturer Name: ", COLORS.MAGENTA)).strip()
        nepali_date = input(color_text("Nepali Date (B.S.): ", COLORS.MAGENTA)).strip()
        time_str = input(color_text("Time (e.g., 06:30 AM): ", COLORS.MAGENTA)).strip()
        time_str = normalize_time_str(time_str)

        if detected_paper:
            paper = detected_paper
            _paper_map = {k: name for k, name, _folder in _paper_choices()}
            print_colored(f"[✓] Using auto-detected paper: {detected_paper} ({_paper_map.get(detected_paper, '')})", COLORS.GREEN)
        else:
            from .file_manager import parse_syllabus_id
            subj_code, _, _ = parse_syllabus_id(syllabus_id)
            choices = _paper_choices(subject_code=subj_code)
            if not choices:
                print_colored("[!] No papers configured. Please set up your syllabus first.", COLORS.RED)
                return
            print_colored("\n[!] Please select the paper manually:", COLORS.YELLOW)
            choices = _print_grouped_papers(subject_code=subj_code)
            if not choices:
                print_colored("[!] No papers configured for this subject.", COLORS.RED)
                return

            print("  0. Cancel")
            paper_choice = input(color_text(f"Paper number (1-{len(choices)}, default 1): ", COLORS.MAGENTA)).strip()

            if paper_choice.isdigit() and 1 <= int(paper_choice) <= len(choices):
                paper = choices[int(paper_choice) - 1][0]
            elif paper_choice == '0':
                print_colored("Cancelled.", COLORS.YELLOW)
                return
            else:
                paper = choices[0][0]

    # ---- Mirror ID ----
    mirror_id = input(color_text("Mirror Video ID (optional, press Enter to skip): ", COLORS.MAGENTA)).strip()
    if mirror_id:
        mirror_id = extract_video_id(mirror_id) or mirror_id
        if mirror_id and len(mirror_id) != 11:
            print_colored("[!] Invalid mirror ID, will be stored as-is.", COLORS.YELLOW)

        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT id FROM {TABLE_NAME}
            WHERE video_id = %s OR mirror_video_id = %s
        """, (mirror_id, mirror_id))
        if cursor.fetchone():
            print_colored("[!] This mirror ID is already used by another record.", COLORS.YELLOW)
            proceed = input(color_text("Do you still want to use it? (y/n): ", COLORS.MAGENTA)).strip().lower()
            if proceed != 'y':
                print_colored("Aborting. Please choose another mirror ID.", COLORS.RED)
                cursor.close()
                conn.close()
                return
        cursor.close()
        conn.close()
    else:
        mirror_id = None

    notes = input(color_text("Notes (optional, press Enter to skip): ", COLORS.MAGENTA)).strip() or None

    # ---- Insert record ----
    conn = get_connection()
    cursor = conn.cursor()
    try:
        # Build original_filename from fields
        original_filename = build_original_filename({
            'syllabus_id': syllabus_id,
            'chapter': chapter,
            'topic': topic,
            'subject': subject,
            'lecturer': lecturer,
            'nepali_date': nepali_date,
            'time': time_str,
        })
        cursor.execute(f"""
        INSERT INTO {TABLE_NAME}
        (video_id, mirror_video_id, video_title, syllabus_id, subject, chapter, topic, lecturer, nepali_date, time, notes, paper, original_filename)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (video_id, mirror_id, title, syllabus_id, subject, chapter, topic, lecturer, nepali_date, time_str, notes, paper, original_filename))
        conn.commit()
        new_id = cursor.lastrowid
        cursor.close()
        conn.close()

        # --- Print a receipt of the newly added record ---
        print_colored("[✓] Record added to database.", COLORS.GREEN)
        print("  ────────────────────────────────────────────────")
        print(f"  DB ID    : {new_id}")
        print(f"  Video ID : {video_id}")

        # Add YouTube Title (truncated for neatness)
        if title:
            _title_display = title[:70] + "..." if len(title) > 70 else title
            print(f"  Title    : {_title_display}")

        print(f"  Syllabus : {syllabus_id}")
        print(f"  Paper    : {paper}")
        print(f"  Subject  : {subject}")
        print(f"  Chapter  : {chapter}")
        if topic:
            print(f"  Topic    : {topic}")
        print(f"  Lecturer : {lecturer}")
        print(f"  Date     : {nepali_date}")
        print(f"  Time     : {time_str}")
        if mirror_id:
            print(f"  Mirror ID: {mirror_id}")
        if notes:
            _notes_display = notes[:70] + "..." if len(notes) > 70 else notes
            print(f"  Notes    : {_notes_display}")
        print("  ────────────────────────────────────────────────")
        print()
    except mysql.connector.IntegrityError as e:
        conn.rollback()
        cursor.close()
        conn.close()
        if "Duplicate entry" in str(e) and "mirror_video_id" in str(e):
            print_colored("[!] Mirror ID is already used by another record. Record not added.", COLORS.RED)
            print("   (The unique index on mirror_video_id prevented this duplicate.)")
        else:
            print_colored(f"[!] Database error: {e}", COLORS.RED)
        return

    # ---- Fetch the new record ----
    record = get_record_by_video_id(video_id)
    if not record:
        print_colored("[!] Record added but could not retrieve. Skipping further actions.", COLORS.RED)
        return

    # ---- Step 1: Choose media handling ----
    print()
    print_colored("  HOW TO HANDLE THE VIDEO FILE?", COLORS.CYAN, bold=True)
    print("  ────────────────────────────────────────────────")
    print("  l. Download to local disk")
    print("  c. Upload cloud-only           (no local copy kept)")
    print("  b. Both (download + upload)")
    print("  s. Skip media (record only)    (default)")
    print("  ────────────────────────────────────────────────")
    print_colored("  Cloud-only is ideal for large backlogs — the video",
                  COLORS.BLUE)
    print_colored("  is downloaded to a temp folder, uploaded, then the",
                  COLORS.BLUE)
    print_colored("  temp file is deleted automatically.", COLORS.BLUE)
    print("  ────────────────────────────────────────────────")
    media_choice = input(
        color_text("  Choose (l/c/b/s, Enter=s): ", COLORS.MAGENTA)
    ).strip().lower() or 's'

    if media_choice not in ('l', 'c', 'b', 's'):
        media_choice = 's'

    # ---- Step 2: Act on the choice ----
    if media_choice in ('l', 'b'):
        download_video(record, silent=True)
        record = get_record_by_video_id(video_id)
        if not record:
            print_colored("[!] Could not re-fetch record after download.", COLORS.RED)
            return

    if media_choice in ('c', 'b'):
        from .upload import upload_cloud_only, upload_video_to_youtube
        # If we already have a local file ('b' path), use the normal
        # upload (keeps the file). Otherwise cloud-only.
        if media_choice == 'b' and record.get('file_hash'):
            print_colored("[i] Uploading to YouTube (local file kept)…", COLORS.BLUE)
            success, msg, _ = upload_video_to_youtube(
                record, privacy_status="private", interactive=False)
        else:
            success, msg, _ = upload_cloud_only(
                record, privacy_status="private",
                interactive=False, auto_confirm=True)

        if success:
            print_colored(f"[✓] {msg}", COLORS.GREEN)

            # --- NEW: Print final receipt showing YouTube/Mirror data ---
            updated_record = get_record_by_video_id(video_id)
            if updated_record:
                print("\n  ────────────────────────────────────────────────")
                print_colored("  ✓ Final Database Record (Media Attached)", COLORS.CYAN, bold=True)
                print(f"  DB ID       : {updated_record['id']}")
                print(f"  Video ID    : {updated_record['video_id']}")
                print(f"  Mirror ID   : {updated_record.get('mirror_video_id') or '(none)'}")
                print(f"  Upload ID   : {updated_record.get('youtube_upload_id') or '(none)'}")
                print(f"  File Hash   : {updated_record.get('file_hash') or '(none - cloud only)'}")
                print(f"  Upload Stat : {updated_record.get('youtube_upload_status') or '(none)'}")
                print("  ────────────────────────────────────────────────\n")

        else:
            print_colored(f"[!] {msg}", COLORS.RED)

    if media_choice == 's':
        print_colored("[i] Skipped media handling. "
                      "Record saved without local file.", COLORS.BLUE)

def view_all():
    conn = get_connection()
    cursor = conn.cursor()

    sort_options = {
        '1': ('syllabus_id', 'ASC'),
        '2': ('subject', 'ASC'),
        '3': ('lecturer', 'ASC'),
        '4': ('nepali_date', 'ASC'),
        '5': ('time', 'ASC'),
        '6': ('chapter', 'ASC'),
        '0': ('nepali_date', 'ASC')   # changed default from DESC to ASC
    }

    print("\n" + "═" * 50)
    print_colored("  VIEW ALL LECTURES", COLORS.CYAN, bold=True)
    print("═" * 50)
    print("Sort by:")
    print("  1. Syllabus ID")
    print("  2. Subject")
    print("  3. Lecturer")
    print("  4. Nepali Date")
    print("  5. Time")
    print("  6. Chapter")
    print("  0. Default: Nepali Date, then time (ascending)")
    choice = input(color_text("Choose (0-6, default 0): ", COLORS.MAGENTA)).strip() or '0'
    if choice not in sort_options:
        choice = '0'

    col, default_order = sort_options[choice]

    if choice == '0':
        order = 'ASC'
    else:
        order_prompt = f"Order (a=ascending, d=descending, default {default_order}): "
        order_choice = input(color_text(order_prompt, COLORS.MAGENTA)).strip().lower()
        if order_choice == 'a':
            order = 'ASC'
        elif order_choice == 'd':
            order = 'DESC'
        else:
            order = default_order

    if choice == '0':
        order_clause = "ORDER BY nepali_date ASC, time ASC"
    elif choice == '4':
        order_clause = f"ORDER BY nepali_date {order}, time {order}"
    else:
        order_clause = f"ORDER BY {col} {order}"

    query = f"""
        SELECT syllabus_id, chapter, topic, subject, lecturer, nepali_date, time, video_id, mirror_video_id
        FROM {TABLE_NAME}
        {order_clause}
    """
    cursor.execute(query)
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    if not rows:
        print_colored("[i] No records.", COLORS.YELLOW)
        return

    sort_desc = f"{col} ({order.lower()})"
    print(f"\n--- ALL RECORDS (sorted by {sort_desc}) ---")
    for syllabus_id, chapter, topic, subject, lecturer, nepali_date, time_str, video_id, mirror_id in rows:
        syllabus = clean_field(syllabus_id)
        chapter_display = get_display_title({'chapter': chapter, 'topic': topic, 'subject': subject})
        subject = clean_field(subject)
        lecturer = clean_field(lecturer)
        nepali_date = clean_field(nepali_date)
        time_str = clean_field(time_str)

        # --- Determine bracket value based on sort column ---
        if col == 'syllabus_id':
            bracket_val = syllabus
        elif col == 'subject':
            bracket_val = subject
        elif col == 'lecturer':
            bracket_val = lecturer
        elif col == 'nepali_date':
            bracket_val = nepali_date
        elif col == 'time':
            bracket_val = time_str
        elif col == 'chapter':
            bracket_val = chapter_display   # use the display title
        else:
            bracket_val = nepali_date       # fallback (should not happen)

        bracket = color_text(f"[{bracket_val}] ", COLORS.CYAN, bold=True) if bracket_val else ""

        main = f"{syllabus} || {chapter_display} || {subject} || {lecturer} || {nepali_date} || {time_str}"
        id_part = f"(original: {video_id}"
        if mirror_id:
            id_part += f" | mirror: {mirror_id}"
        id_part += ")"
        print(f"{bracket}{main} {id_part}")

def view_one():
    raw = input(color_text("Enter DB ID, video ID, syllabus ID, mirror ID, or YouTube URL: ", COLORS.MAGENTA)).strip()
    if not raw:
        return

    # If it's a URL, extract the video ID; otherwise keep as-is
    identifier = extract_video_id(raw) or raw

    conn = get_connection()
    cursor = conn.cursor(dictionary=True, buffered=True)
    cursor.execute(f"""
        SELECT id, video_id, mirror_video_id, video_title, syllabus_id, subject,
               chapter, topic, lecturer, nepali_date, time, notes, original_filename, file_hash
        FROM {TABLE_NAME}
        WHERE video_id = %s
           OR syllabus_id = %s
           OR mirror_video_id = %s
           OR CAST(id AS CHAR) = %s
    """, (identifier, identifier, identifier, identifier))
    row = cursor.fetchone()
    cursor.close()
    conn.close()

    if not row:
        print_colored("[!] Not found.", COLORS.RED)
        return

    # ---- Locate the actual file on disk ----
    file_path = None
    file_hash = row.get('file_hash')
    if file_hash:
        target_dir, _ = get_target_path(row, interactive=False)
        if target_dir:
            import glob
            pattern = os.path.join(target_dir, file_hash + '.*')
            matches = glob.glob(pattern)
            if matches:
                file_path = matches[0]
        # If not found in expected dir, search entire ROOT_DIR
        if not file_path:
            for root, _, files in os.walk(ROOT_DIR):
                for f in files:
                    if f.startswith(file_hash) and f.lower().endswith(('.mp4', '.mkv', '.webm', '.avi', '.mov')):
                        file_path = os.path.join(root, f)
                        break
                if file_path:
                    break

    print("\n" + "═" * 50)
    print_colored("  RECORD DETAILS", COLORS.CYAN, bold=True)
    print("═" * 50)
    print(f"ID           : {row['id']}")
    print(f"Video ID     : {row['video_id']}")
    print(f"Syllabus ID  : {clean_field(row['syllabus_id'])}")
    print(f"Subject      : {clean_field(row['subject'])}")
    print(f"Chapter      : {clean_field(row['chapter']) or '(none)'}")
    print(f"Topic        : {clean_field(row['topic']) or '(none)'}")
    print(f"Lecturer     : {clean_field(row['lecturer'])}")
    print(f"Nepali Date  : {clean_field(row['nepali_date'])}")
    print(f"Time         : {clean_field(row['time'])}")
    print(f"Video Title  : {row['video_title']}")
    print(f"Mirror ID    : {row['mirror_video_id'] if row['mirror_video_id'] else '(none)'}")
    print(f"Notes        : {row['notes'] if row['notes'] else '(none)'}")
    print(f"Original Filename: {row.get('original_filename') or '(none)'}")
    if file_path:
        print_colored(f"File Location: {file_path}", COLORS.BLUE)
    else:
        print_colored("File Location: (not found on disk)", COLORS.RED)

    print(f"Embed URL (original): {get_embed_link(row['video_id'])}")
    if row['mirror_video_id']:
        print(f"Embed URL (mirror) : {get_embed_link(row['mirror_video_id'])}")

    # ---------- Cross-linked questions ----------
    try:
        from .file_manager import parse_syllabus_id
        from .question_bank import (
            resolve_question_syllabus,
            find_questions_for_chapter,
        )
        paper_key = row.get('paper')
        subj_code, chap_code, _ = parse_syllabus_id(row.get('syllabus_id'))
        if paper_key and subj_code and chap_code:
            qs = find_questions_for_chapter(paper_key, subj_code, chap_code)
            if qs:
                print("═" * 50)
                print_colored(
                    f"  📚  Questions in this chapter  ({len(qs)})",
                    COLORS.CYAN, bold=True
                )
                print("─" * 50)
                for q in sorted(qs, key=lambda x: (x.get('question_date') or '',
                                                    x.get('question_number') or '')):
                    qno = q.get('question_number') or ''
                    qtype = (q.get('type') or 'essay')[:10]
                    qdate = q.get('question_date') or ''
                    preview = (q.get('nepali_transcription')
                               or q.get('english_transcription')
                               or '')[:38].replace('\n', ' ')
                    print(f"  [ID {q['id']:>4}]  {qdate:<12}  {qno:<4}  "
                          f"{qtype:<10}  {preview}")
    except Exception as e:
        # Silently skip — questions are nice-to-have here
        pass

    print("═" * 50)

def update_lecture():
    while True:
        identifier = input(color_text("Enter DB ID, Video ID, or Mirror ID to update (or press Enter to return): ", COLORS.MAGENTA)).strip()
        if not identifier:
            print_colored("Returning to main menu.", COLORS.YELLOW)
            return

        record = get_record_by_any_id(identifier)
        if not record:
            print_colored("[!] Record not found.", COLORS.RED)
            continue

        video_id = record['video_id']
        old_record = record.copy()
        old_syllabus_id = record.get('syllabus_id')
        old_video_id = record.get('video_id')

        while True:
            conn = get_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE video_id = %s", (video_id,))
            row = cursor.fetchone()
            cursor.close()
            conn.close()

            if not row:
                print_colored("[!] Record not found. Exiting update for this ID.", COLORS.RED)
                break

            print("\n" + "═" * 50)
            print_colored("  UPDATE LECTURE", COLORS.CYAN, bold=True)
            print("═" * 50)
            print(f"1. Video ID     : {row['video_id']}")
            print(f"2. Syllabus ID  : {row['syllabus_id']}")
            print(f"3. Subject      : {row['subject']}")
            print(f"4. Chapter      : {row['chapter'] if row['chapter'] else '(auto)'}")
            print(f"5. Topic        : {row.get('topic') or '(none)'}")
            print(f"6. Lecturer     : {row['lecturer']}")
            print(f"7. Nepali Date  : {row['nepali_date']}")
            print(f"8. Time         : {row['time']}")
            print(f"9. Video Title  : {row['video_title']}")
            print(f"10. Mirror ID    : {row['mirror_video_id'] if row['mirror_video_id'] else '(none)'}")
            print("11. Notes        : " + (row['notes'] if row['notes'] else '(none)'))
            print("12. Paper        : " + (row['paper'] if row['paper'] else '(none)'))
            print("0. Finish / Exit update mode for this lecture")

            field_map = {
                '1': 'video_id',
                '2': 'syllabus_id',
                '3': 'subject',
                '4': 'chapter',
                '5': 'topic',
                '6': 'lecturer',
                '7': 'nepali_date',
                '8': 'time',
                '9': 'video_title',
                '10': 'mirror_video_id',
                '11': 'notes',
                '12': 'paper'
            }

            choice = input(color_text("Choose field to update (1-12) or 0 to exit: ", COLORS.MAGENTA)).strip()
            if choice == '0':
                print_colored("Exiting update mode for this lecture.", COLORS.YELLOW)
                break

            if choice not in field_map:
                print_colored("[!] Invalid choice.", COLORS.RED)
                continue

            field = field_map[choice]

            # --- Special handling for paper field (show options) ---
            if field == 'paper':
                choices_flat = _print_grouped_papers()
                if not choices_flat:
                    print_colored("[!] No papers configured. Run Syllabus Setup first.", COLORS.RED)
                    continue

                print("  0. Cancel (keep current)")
                paper_choice = input(color_text(f"Choose paper (1-{len(choices_flat)}, or 0 to keep '{row['paper'] if row['paper'] else 'none'}'): ", COLORS.MAGENTA)).strip()

                if paper_choice.isdigit():
                    idx = int(paper_choice)
                    if 1 <= idx <= len(choices_flat):
                        new_paper = choices_flat[idx - 1][0]
                    elif idx == 0:
                        new_paper = row['paper']  # keep existing
                    else:
                        print_colored("[!] Invalid choice.", COLORS.RED)
                        continue
                else:
                    new_paper = input(color_text(f"Paper key (or press Enter to keep '{row['paper'] if row['paper'] else 'none'}'): ", COLORS.MAGENTA)).strip()
                    valid_keys = {k for k, _n, _f in choices_flat}
                    if new_paper and new_paper not in valid_keys:
                        print_colored(f"[!] Unknown paper key. Valid keys: {', '.join(sorted(valid_keys))}", COLORS.RED)
                        continue

                # Now update
                if new_paper:
                    from .file_manager import describe_syllabus_id
                    current_syllabus = row.get('syllabus_id') or ''

                    # Check if the current syllabus_id exists in the new paper
                    desc = describe_syllabus_id(current_syllabus, new_paper)

                    update_subject = row.get('subject')
                    update_chapter = row.get('chapter')
                    apply_auto = False

                    if desc.get('subject_name') or desc.get('chapter_name'):
                        print()
                        print_colored("  ✓ Resolved current syllabus code for the new paper:", COLORS.GREEN, bold=True)
                        print(f"    Code     : {current_syllabus}")
                        if desc.get('subject_name'):
                            print(f"    Subject  : {desc['subject_code']} — {desc['subject_name']}")
                        if desc.get('chapter_name'):
                            print(f"    Chapter  : {desc['chapter_code']} — {desc['chapter_name']}")
                        print()

                        use_auto = input(color_text("Apply detected Subject and Chapter? (y/n, default y): ", COLORS.MAGENTA)).strip().lower()
                        if use_auto != 'n':
                            if desc.get('subject_name'):
                                update_subject = desc['subject_name']
                            if desc.get('chapter_name'):
                                update_chapter = desc['chapter_name']
                            apply_auto = True
                    else:
                        print_colored("\n  [!] WARNING: The current syllabus code does not exist in the new paper.", COLORS.YELLOW)
                        print_colored(f"      Code '{current_syllabus}' is not part of this paper.", COLORS.YELLOW)
                        print_colored("      You should update the Syllabus ID (Option 2) to fix this.", COLORS.YELLOW)

                    conn = get_connection()
                    cursor = conn.cursor()
                    try:
                        if apply_auto:
                            cursor.execute(f"""
                                UPDATE {TABLE_NAME}
                                SET paper = %s, subject = %s, chapter = %s
                                WHERE id = %s
                            """, (new_paper, update_subject, update_chapter, row['id']))
                            print_colored("[✓] Paper, Subject, and Chapter updated.", COLORS.GREEN)
                        else:
                            cursor.execute(f"UPDATE {TABLE_NAME} SET paper = %s WHERE id = %s", (new_paper, row['id']))
                            print_colored("[✓] Paper updated.", COLORS.GREEN)

                        conn.commit()

                        # Auto-regenerate original_filename
                        conn2 = get_connection()
                        cur2 = conn2.cursor(dictionary=True)
                        cur2.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (row['id'],))
                        updated_row = cur2.fetchone()
                        cur2.close()
                        conn2.close()

                        if updated_row:
                            new_original = build_original_filename(updated_row)
                            if new_original:
                                conn3 = get_connection()
                                cur3 = conn3.cursor()
                                cur3.execute(f"UPDATE {TABLE_NAME} SET original_filename = %s WHERE id = %s", (new_original, row['id']))
                                conn3.commit()
                                cur3.close()
                                conn3.close()
                                print_colored(f"[✓] Original filename auto-regenerated.", COLORS.GREEN)

                    except mysql.connector.Error as e:
                        conn.rollback()
                        print_colored(f"[!] Update failed: {e}", COLORS.RED)
                    finally:
                        cursor.close()
                        conn.close()

                    if new_paper != row['paper']:
                        updated_record = get_record_by_video_id(video_id)
                        if updated_record:
                            move_choice = input(color_text("Paper updated. Move the video file to the new location now? (y/n): ", COLORS.MAGENTA)).strip().lower()
                            if move_choice == 'y':
                                result = organize_video(updated_record, overwrite=False, interactive=False)
                                if result:
                                    print_colored("[✓] File moved to correct location.", COLORS.GREEN)
                                else:
                                    print_colored("[!] File move failed. You can manually move it later with option 12.", COLORS.YELLOW)
                else:
                    conn = get_connection()
                    cursor = conn.cursor()
                    cursor.execute(f"UPDATE {TABLE_NAME} SET paper = NULL WHERE id = %s", (row['id'],))
                    conn.commit()
                    cursor.close()
                    conn.close()
                    print_colored("[✓] Paper cleared.", COLORS.GREEN)
                continue

            # --- For other fields, get new value ---
            new_value = input(color_text(f"New value for {field}: ", COLORS.MAGENTA)).strip()

            # --- Handle special fields ---
            if field == 'video_id':
                extracted = extract_video_id(new_value)
                if not extracted:
                    print_colored("[!] Invalid ID.", COLORS.RED)
                    continue
                new_value = extracted
                conn = get_connection()
                cursor = conn.cursor(dictionary=True)
                cursor.execute(f"""
                    SELECT id, syllabus_id, subject, chapter, lecturer, nepali_date, time, video_title
                    FROM {TABLE_NAME}
                    WHERE video_id = %s AND id != %s
                """, (new_value, row['id']))
                dup = cursor.fetchone()
                cursor.close()
                conn.close()
                if dup:
                    print_colored(
                        f"[!] ID already used by DB #{dup['id']} | "
                        f"{clean_field(dup.get('syllabus_id'))} | "
                        f"{clean_field(dup.get('subject'))} | "
                        f"{clean_field(dup.get('lecturer'))} | "
                        f"{clean_field(dup.get('nepali_date'))} {clean_field(dup.get('time'))}",
                        COLORS.RED,
                    )
                    continue
                new_title = fetch_youtube_title(new_value)
                if not new_title:
                    print_colored(
                        f"[!] Could not fetch title for '{new_value}'. "
                        "The video may not exist, may be private/deleted, or cookies/network failed.",
                        COLORS.YELLOW,
                    )
                    if input(color_text("Update Video ID anyway? (y/N): ", COLORS.MAGENTA)).strip().lower() != 'y':
                        print_colored("Cancelled.", COLORS.YELLOW)
                        continue
                conn = get_connection()
                cursor = conn.cursor()
                if new_title:
                    cursor.execute(f"UPDATE {TABLE_NAME} SET video_id = %s, video_title = %s WHERE id = %s",
                                   (new_value, new_title, row['id']))
                else:
                    cursor.execute(f"UPDATE {TABLE_NAME} SET video_id = %s WHERE id = %s", (new_value, row['id']))
                conn.commit()
                cursor.close()
                conn.close()
                video_id = new_value
                print_colored("[✓] Video ID updated.", COLORS.GREEN)
                # Video ID doesn't affect original_filename, skip rebuild
                continue

            elif field == 'syllabus_id':
                if new_value:
                    new_value = normalize_syllabus_id(new_value)

                # --- Auto-detect Paper, Subject, and Chapter ---
                from .file_manager import auto_detect_from_syllabus
                print_colored("\n[i] Auto-detecting syllabus details...", COLORS.BLUE)
                auto_info = auto_detect_from_syllabus(
                    new_value,
                    title_text=row.get('video_title', ''),
                    interactive=True,
                    existing_paper=row.get('paper')
                )

                # If the user cancelled the auto-detect menu (e.g., chose option 0)
                if auto_info['status'] != 'ok':
                    print_colored("[i] Auto-detect cancelled or failed. Database remains unchanged.", COLORS.YELLOW)
                    continue

                print()
                print_colored("  ✓ Auto-detected from syllabus:", COLORS.GREEN, bold=True)
                if auto_info.get('syllabus_display'):
                    _lvl = f" (Level {auto_info.get('syllabus_level')})" if auto_info.get('syllabus_level') else ""
                    print(f"    Syllabus : {auto_info['syllabus_display']}{_lvl}")
                print(f"    Paper    : {auto_info['paper_display']}")
                print(f"    Code     : {new_value}")
                if auto_info.get('subject_name'):
                    print(f"    Subject  : {auto_info['subject_code']} — {auto_info['subject_name']}")
                if auto_info.get('chapter_name'):
                    print(f"    Chapter  : {auto_info['chapter_code']} — {auto_info['chapter_name']}")
                print()

                use_auto = input(color_text("Apply detected Paper, Subject, and Chapter? (y/n, default y): ", COLORS.MAGENTA)).strip().lower()

                # If user says NO, abort entirely. Touch nothing.
                if use_auto == 'n':
                    print_colored("[i] Cancelled. Database remains unchanged.", COLORS.YELLOW)
                    continue

                # If we reach here, the user pressed 'y' (or Enter). Apply everything.
                conn = get_connection()
                cursor = conn.cursor()
                try:
                    cursor.execute(f"""
                        UPDATE {TABLE_NAME}
                        SET syllabus_id = %s, paper = %s, subject = %s, chapter = %s
                        WHERE id = %s
                    """, (new_value, auto_info['paper_key'], auto_info['subject_name'], auto_info['chapter_name'], row['id']))
                    conn.commit()
                    cursor.close()
                    conn.close()

                    print_colored("[✓] Syllabus ID, Paper, Subject, and Chapter updated automatically.", COLORS.GREEN)
                    # ----- AUTO-REGENERATE original_filename -----
                    # Re-fetch updated record
                    conn2 = get_connection()
                    cur2 = conn2.cursor(dictionary=True)
                    cur2.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (row['id'],))
                    updated_row = cur2.fetchone()
                    cur2.close()
                    conn2.close()
                    if updated_row:
                        new_original = build_original_filename(updated_row)
                        if new_original:
                            conn3 = get_connection()
                            cur3 = conn3.cursor()
                            cur3.execute(f"UPDATE {TABLE_NAME} SET original_filename = %s WHERE id = %s", (new_original, row['id']))
                            conn3.commit()
                            cur3.close()
                            conn3.close()
                            print_colored(f"[✓] Original filename auto-regenerated to: {new_original}", COLORS.GREEN)
                except mysql.connector.Error as e:
                    conn.rollback()
                    cursor.close()
                    conn.close()
                    print_colored(f"[!] Update failed: {e}", COLORS.RED)
                    continue

                # ----- Offer to move the file to the new location -----
                # Changing syllabus_id changes the subject/chapter subfolder.
                # If we don't move the file, the DB and disk drift apart.
                updated_record = get_record_by_video_id(video_id)
                if updated_record:
                    move_choice = input(color_text(
                        "Syllabus ID updated. Move the video file to the new location now? (y/n): ",
                        COLORS.MAGENTA)).strip().lower()
                    if move_choice == 'y':
                        result = organize_video(updated_record, overwrite=False, interactive=False)
                        if result:
                            print_colored("[✓] File moved to correct location.", COLORS.GREEN)
                        else:
                            print_colored("[!] File move failed. Run Tally → option 10 later.", COLORS.YELLOW)
                continue

            elif field == 'mirror_video_id':
                if new_value:
                    new_value = extract_video_id(new_value) or new_value
                    if len(new_value) != 11:
                        print_colored("[!] Warning: ID length not 11, storing as-is.", COLORS.YELLOW)
                    # Duplicate mirror check
                    conn = get_connection()
                    cursor = conn.cursor()
                    cursor.execute(f"""
                        SELECT id FROM {TABLE_NAME}
                        WHERE (video_id = %s OR mirror_video_id = %s) AND id != %s
                    """, (new_value, new_value, row['id']))
                    if cursor.fetchone():
                        print_colored("[!] This mirror ID is already used by another record.", COLORS.YELLOW)
                        proceed = input(color_text("Do you still want to use it? (y/n): ", COLORS.MAGENTA)).strip().lower()
                        if proceed != 'y':
                            cursor.close()
                            conn.close()
                            print_colored("Aborted.", COLORS.YELLOW)
                            continue
                    cursor.close()
                    conn.close()
                else:
                    new_value = None
                conn = get_connection()
                cursor = conn.cursor()
                try:
                    cursor.execute(f"UPDATE {TABLE_NAME} SET mirror_video_id = %s WHERE id = %s", (new_value, row['id']))
                    conn.commit()
                    cursor.close()
                    conn.close()
                    print_colored("[✓] Mirror ID updated.", COLORS.GREEN)
                    # Mirror ID doesn't affect original_filename, skip rebuild
                except mysql.connector.IntegrityError as e:
                    conn.rollback()
                    cursor.close()
                    conn.close()
                    if "Duplicate entry" in str(e) and "mirror_video_id" in str(e):
                        print_colored("[!] Mirror ID is already used by another record. Update failed.", COLORS.RED)
                    else:
                        print_colored(f"[!] Database error: {e}", COLORS.RED)
                continue

            elif field == 'notes':
                if not new_value:
                    new_value = None
                conn = get_connection()
                cursor = conn.cursor()
                cursor.execute(f"UPDATE {TABLE_NAME} SET notes = %s WHERE id = %s", (new_value, row['id']))
                conn.commit()
                cursor.close()
                conn.close()
                print_colored("[✓] Notes updated.", COLORS.GREEN)
                # Notes don't affect original_filename, skip rebuild
                continue

            else:
                # Generic update for subject, chapter, lecturer, nepali_date, time, topic
                if field in ('time', 'topic', 'chapter'):
                    if field == 'time':
                        new_value = normalize_time_str(new_value)
                    else:
                        new_value = normalize_title_case(new_value)

                conn = get_connection()
                cursor = conn.cursor()
                try:
                    cursor.execute(f"UPDATE {TABLE_NAME} SET {field} = %s WHERE id = %s", (new_value, row['id']))
                    conn.commit()
                    cursor.close()
                    conn.close()
                    print_colored(f"[✓] {field.capitalize()} updated.", COLORS.GREEN)

                    # ----- AUTO-REGENERATE original_filename -----
                    # Re-fetch updated record
                    conn2 = get_connection()
                    cur2 = conn2.cursor(dictionary=True)
                    cur2.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (row['id'],))
                    updated_row = cur2.fetchone()
                    cur2.close()
                    conn2.close()
                    if updated_row:
                        new_original = build_original_filename(updated_row)
                        if new_original:
                            conn3 = get_connection()
                            cur3 = conn3.cursor()
                            cur3.execute(f"UPDATE {TABLE_NAME} SET original_filename = %s WHERE id = %s", (new_original, row['id']))
                            conn3.commit()
                            cur3.close()
                            conn3.close()
                            print_colored(f"[✓] Original filename auto-regenerated to: {new_original}", COLORS.GREEN)

                except mysql.connector.Error as e:
                    conn.rollback()
                    cursor.close()
                    conn.close()
                    print_colored(f"[!] Update failed: {e}", COLORS.RED)
                continue

        # ---- Auto-update YouTube title after edits ----
        # Only fires when a field that actually feeds the YouTube title has changed.
        # The title is built with build_youtube_title() — same builder used at
        # upload time — so the shape stays consistent, and update_youtube_title()
        # itself short-circuits if the new title already matches YouTube's.
        TITLE_FIELDS = ('subject', 'lecturer', 'nepali_date', 'time')

        try:
            conn2 = get_connection()
            cur2 = conn2.cursor(dictionary=True)
            cur2.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (row['id'],))
            updated_rec = cur2.fetchone()
            cur2.close()
            conn2.close()

            if (updated_rec
                    and updated_rec.get('youtube_upload_id')):

                # Has anything title-relevant changed since we fetched the record?
                title_changed = any(
                    (old_record.get(f) or '') != (updated_rec.get(f) or '')
                    for f in TITLE_FIELDS
                )

                if title_changed:
                    from .upload import update_youtube_title
                    from .utils import build_youtube_title

                    new_title = build_youtube_title(updated_rec)
                    if new_title and len(new_title) > 100:
                        new_title = new_title[:100]

                    if new_title:
                        ok, msg = update_youtube_title(
                            updated_rec['youtube_upload_id'], new_title
                        )
                        if ok:
                            print_colored(
                                f"[✓] YouTube title updated: {new_title[:60]}...",
                                COLORS.GREEN
                            )
                            conn3 = get_connection()
                            cur3 = conn3.cursor()
                            cur3.execute(
                                "UPDATE youtube_lectures "
                                "SET youtube_title_updated = 1, youtube_synced_title = %s "
                                "WHERE id = %s",
                                (new_title, updated_rec['id'])
                            )
                            conn3.commit()
                            cur3.close()
                            conn3.close()
                        else:
                            print_colored(
                                f"[!] YouTube title update failed: {msg}",
                                COLORS.YELLOW
                            )
                # else: title-relevant fields unchanged → silently skip
        except Exception as e:
            print_colored(f"[!] Auto-update YouTube title error: {e}", COLORS.RED)

        # After exiting inner loop, ask if user wants to continue updating another record
        if input(color_text("Update another lecture? (y/n): ", COLORS.MAGENTA)).strip().lower() != 'y':
            print_colored("Returning to main menu.", COLORS.YELLOW)
            return

def delete_lecture():
    raw = input(color_text("Enter DB ID, Video ID, Syllabus ID, or YouTube URL: ", COLORS.MAGENTA)).strip()
    if not raw:
        return

    identifier = extract_video_id(raw) or raw   # if URL -> video ID, else keep as is

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"""
        SELECT * FROM {TABLE_NAME}
        WHERE video_id = %s OR syllabus_id = %s OR CAST(id AS CHAR) = %s
    """, (identifier, identifier, identifier))
    records = cursor.fetchall()
    cursor.close()
    conn.close()

    if not records:
        print_colored("[!] No records found for that identifier.", COLORS.RED)
        return

    # Show what will be deleted
    print("\n" + "═" * 50)
    print_colored("  RECORDS TO BE DELETED", COLORS.CYAN, bold=True)
    print("═" * 50)
    for rec in records:
        print(f"  ID: {rec['id']} | Video: {rec['video_id']} | Syllabus: {rec['syllabus_id']} | Subject: {rec['subject']}")
    print("═" * 50)

    confirm = input(color_text(f"Delete {len(records)} record(s)? (y/n): ", COLORS.MAGENTA)).strip().lower()
    if confirm != 'y':
        print_colored("Cancelled.", COLORS.YELLOW)
        return

    # Delete them
    conn = get_connection()
    cursor = conn.cursor()
    # Use a loop or IN clause
    ids = [rec['id'] for rec in records]
    placeholders = ','.join(['%s'] * len(ids))
    cursor.execute(f"DELETE FROM {TABLE_NAME} WHERE id IN ({placeholders})", ids)
    conn.commit()
    deleted = cursor.rowcount
    cursor.close()
    conn.close()

    print_colored(f"[✓] Deleted {deleted} record(s).", COLORS.GREEN)

def download_existing():
    identifier = input(color_text("Enter video ID, mirror ID, Facebook ID, or URL: ", COLORS.MAGENTA)).strip()
    if not identifier:
        return

    # Try to get any media record (YouTube or Facebook)
    record = get_any_media_record(identifier)
    if not record:
        print_colored("[!] No record found for that identifier.", COLORS.RED)
        return

    if record.get('source') == 'youtube':
        vid_to_dl = extract_video_id(identifier) or record.get('video_id')
        if not vid_to_dl:
            print_colored("[!] Invalid video ID.", COLORS.RED)
            return
        download_video(record, video_id_to_download=vid_to_dl)

    elif record.get('source') == 'facebook':
        print_colored(f"[i] Re-downloading Facebook {record.get('type')}: {record.get('title', '')}", COLORS.BLUE)
        from .facebook_manager import re_download_facebook_entry
        re_download_facebook_entry(record)

    else:
        print_colored("[!] Unknown source type.", COLORS.RED)

def show_embed_link():
    raw = input(color_text("Enter DB ID, video ID, mirror ID, or YouTube URL: ", COLORS.MAGENTA)).strip()
    if not raw:
        return
    identifier = extract_video_id(raw) or raw

    conn = get_connection()
    cursor = conn.cursor(buffered=True)
    cursor.execute(f"""
        SELECT video_id, mirror_video_id FROM {TABLE_NAME}
        WHERE video_id = %s OR mirror_video_id = %s OR CAST(id AS CHAR) = %s
    """, (identifier, identifier, identifier))
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    if not row:
        print_colored("[!] Not found.", COLORS.RED)
        return
    print(f"\nEmbed URL (original): {get_embed_link(row[0])}")
    if row[1]:
        print(f"Embed URL (mirror) : {get_embed_link(row[1])}")
    print()

def _update_video_title_with_retry(conn, cursor, record_id, title):
    """Commit a single video_title update, retrying once on MariaDB errno 1020."""
    for attempt in range(2):
        try:
            cursor.execute(
                f"UPDATE {TABLE_NAME} SET video_title = %s WHERE id = %s",
                (title, record_id),
            )
            conn.commit()
            return
        except mysql.connector.errors.DatabaseError as e:
            if e.errno == 1020 and attempt == 0:
                conn.rollback()
                continue
            raise


def refresh_titles():
    print("\n" + "═" * 50)
    print_colored("  REFRESH VIDEO TITLES", COLORS.CYAN, bold=True)
    print("═" * 50)
    print("  1. All records")
    print("  2. Only NULL / empty titles")
    print("  3. Specific DB ID")
    print("  4. Specific YouTube video ID or URL")
    print("  0. Cancel")
    print("─" * 50)
    choice = input(color_text("Choose option (0-4): ", COLORS.MAGENTA)).strip()

    if choice == '0' or not choice:
        print_colored("Cancelled.", COLORS.YELLOW)
        return

    conn = get_connection()
    cursor = conn.cursor()
    try:
        if choice == '1':
            cursor.execute(f"SELECT id, video_id FROM {TABLE_NAME} ORDER BY id")
            rows = cursor.fetchall()
            conn.commit()  # release read snapshot before slow network calls
        elif choice == '2':
            cursor.execute(
                f"SELECT id, video_id FROM {TABLE_NAME} "
                f"WHERE video_title IS NULL OR TRIM(video_title) = '' "
                f"ORDER BY id"
            )
            rows = cursor.fetchall()
            conn.commit()
        elif choice == '3':
            raw_id = input(color_text("Enter DB ID: ", COLORS.MAGENTA)).strip()
            if not raw_id.isdigit():
                print_colored("[!] Invalid DB ID.", COLORS.RED)
                return
            cursor.execute(f"SELECT id, video_id FROM {TABLE_NAME} WHERE id = %s", (int(raw_id),))
            rows = cursor.fetchall()
            conn.commit()
        elif choice == '4':
            raw_vid = input(color_text("Enter YouTube Video ID or URL: ", COLORS.MAGENTA)).strip()
            video_id = extract_video_id(raw_vid)
            if not video_id:
                print_colored("[!] Invalid YouTube video ID or URL.", COLORS.RED)
                return
            cursor.execute(f"SELECT id, video_id FROM {TABLE_NAME} WHERE video_id = %s", (video_id,))
            rows = cursor.fetchall()
            conn.commit()
        else:
            print_colored("[!] Invalid option.", COLORS.RED)
            return

        if not rows:
            print_colored("[i] No matching records found.", COLORS.YELLOW)
            return

        print_colored(f"[i] Refreshing {len(rows)} record(s)...", COLORS.BLUE)
        updated = 0
        failed = 0
        for id_, vid in rows:
            if not vid:
                failed += 1
                continue
            title = fetch_youtube_title(vid)
            if title:
                _update_video_title_with_retry(conn, cursor, id_, title)
                updated += 1
                print(f"  [#{id_}] Updated {vid} -> '{title}'")
            else:
                failed += 1
                print_colored(f"  [#{id_}] Could not fetch title for {vid}", COLORS.YELLOW)

        print_colored(f"[✓] Updated {updated} record(s), failed/skipped {failed}.", COLORS.GREEN)
    finally:
        cursor.close()
        conn.close()

# ========== SEARCH ==========
def search_lectures():
    print("\n" + "═" * 50)
    print_colored("  SEARCH LECTURES", COLORS.CYAN, bold=True)
    print("═" * 50)
    query = input(color_text("Enter search term: ", COLORS.MAGENTA)).strip()
    if not query:
        print_colored("Cancelled.", COLORS.YELLOW)
        return

    like = f"%{query}%"
    norm_like = None
    if re.match(r'^\d{1,2}(?:\.\d{1,2})+(?:-\w+)?$', query):
        norm_q = normalize_syllabus_id(query)
        if norm_q and norm_q != query:
            norm_like = f"%{norm_q}%"

    extra_sql = " OR syllabus_id LIKE %s" if norm_like else ""
    extra_params = (norm_like,) if norm_like else ()

    conn = get_connection()
    cursor = conn.cursor()
    sql = f"""
    SELECT syllabus_id, chapter, subject, lecturer, nepali_date, time, video_id, mirror_video_id
    FROM {TABLE_NAME}
    WHERE syllabus_id LIKE %s
       OR subject LIKE %s
       OR chapter LIKE %s
       OR topic LIKE %s
       OR lecturer LIKE %s
       OR nepali_date LIKE %s
       OR time LIKE %s
       OR video_id LIKE %s
       OR mirror_video_id LIKE %s
       OR video_title LIKE %s
       OR notes LIKE %s
       OR file_hash LIKE %s{extra_sql}
    ORDER BY nepali_date DESC, time DESC
    """
    params = (like,) * 12 + extra_params

    try:
        cursor.execute(sql, params)
    except Exception as e:
        print_colored(f"[!] Search failed: {e}", COLORS.RED)
        cursor.close()
        conn.close()
        return

    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    if not rows:
        print_colored("[i] No matches found.", COLORS.YELLOW)
        return

    print(f"\n--- SEARCH RESULTS ({len(rows)} found, newest first) ---")
    for syllabus_id, chapter, subject, lecturer, nepali_date, time_str, video_id, mirror_id in rows:
        syllabus = clean_field(syllabus_id)
        chapter_display = get_display_title({'chapter': chapter, 'topic': topic, 'subject': subject})
        subject = clean_field(subject)
        lecturer = clean_field(lecturer)
        nepali_date = clean_field(nepali_date)
        time_str = clean_field(time_str)

        bracket = color_text(f"[{nepali_date}] ", COLORS.CYAN, bold=True) if nepali_date else ""
        main = f"{syllabus} || {chapter_display} || {subject} || {lecturer} || {nepali_date} || {time_str}"
        id_part = f"(original: {video_id}"
        if mirror_id:
            id_part += f" | mirror: {mirror_id}"
        id_part += ")"
        print(f"{bracket}{main} {id_part}")
    print()

def search_all():
    print("\n" + "═" * 50)
    print_colored("  SEARCH ALL MEDIA (YouTube + Facebook)", COLORS.CYAN, bold=True)
    print("═" * 50)
    query = input(color_text("Enter search term: ", COLORS.MAGENTA)).strip()
    if not query:
        print_colored("Cancelled.", COLORS.YELLOW)
        return

    like = f"%{query}%"
    norm_like = None
    if re.match(r'^\d{1,2}(?:\.\d{1,2})+(?:-\w+)?$', query):
        norm_q = normalize_syllabus_id(query)
        if norm_q and norm_q != query:
            norm_like = f"%{norm_q}%"

    extra_sql = " OR syllabus_id LIKE %s" if norm_like else ""
    extra_params = (norm_like,) if norm_like else ()

    # Search YouTube
    conn = get_connection()
    cursor = conn.cursor()
    sql_yt = f"""
    SELECT 'youtube' as source, syllabus_id, subject, chapter, lecturer, nepali_date, time, video_id, mirror_video_id, video_title
    FROM {TABLE_NAME}
    WHERE syllabus_id LIKE %s
       OR subject LIKE %s
       OR chapter LIKE %s
       OR topic LIKE %s
       OR lecturer LIKE %s
       OR nepali_date LIKE %s
       OR time LIKE %s
       OR video_id LIKE %s
       OR mirror_video_id LIKE %s
       OR video_title LIKE %s
       OR notes LIKE %s
       OR file_hash LIKE %s{extra_sql}
    """
    params = (like,) * 12 + extra_params
    cursor.execute(sql_yt, params)
    yt_rows = cursor.fetchall()

    # Search Facebook
    sql_fb = f"""
    SELECT 'facebook' as source, id as fb_id, type, title, uploader, facebook_id, url, file_hash, original_filename, notes, download_date
    FROM facebook_entries
    WHERE title LIKE %s
       OR uploader LIKE %s
       OR facebook_id LIKE %s
       OR url LIKE %s
       OR file_hash LIKE %s
       OR notes LIKE %s
    """
    params_fb = (like, like, like, like, like, like)
    cursor.execute(sql_fb, params_fb)
    fb_rows = cursor.fetchall()
    cursor.close()
    conn.close()

    if not yt_rows and not fb_rows:
        print_colored("[i] No matches found.", COLORS.YELLOW)
        return

    print(f"\n--- SEARCH RESULTS ({len(yt_rows)} YouTube, {len(fb_rows)} Facebook) ---")
    for row in yt_rows:
        syllabus = clean_field(row[1] or '')
        chapter_display = clean_field(row[2]) if row[2] else get_display_title({'chapter': row[2], 'video_title': row[10], 'subject': row[3]})
        subject = clean_field(row[3])
        lecturer = clean_field(row[4])
        nepali_date = clean_field(row[5])
        time_str = clean_field(row[6])
        bracket = color_text(f"[{nepali_date}] ", COLORS.CYAN, bold=True) if nepali_date else ""
        main = f"{syllabus} || {chapter_display} || {subject} || {lecturer} || {nepali_date} || {time_str}"
        id_part = f"(original: {row[7]}"
        if row[8]:
            id_part += f" | mirror: {row[8]}"
        id_part += ")"
        print(f"{bracket}{main} {id_part}")

    for row in fb_rows:
        # row: source, fb_id, type, title, uploader, facebook_id, url, file_hash, original_filename, notes, download_date
        fb_id = row[1]
        type_str = row[2]
        title = row[3] or ''
        uploader = row[4] or ''
        fb_hash = row[7] or ''
        bracket = color_text(f"[Facebook] ", COLORS.MAGENTA, bold=True)
        main = f"{type_str}: {title} (by {uploader})"
        id_part = f"(fb_id: {fb_id}, hash: {fb_hash})"
        print(f"{bracket}{main} {id_part}")
    print()
