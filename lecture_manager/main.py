import signal
import subprocess
import sys
import os
from datetime import datetime
from .config import load_or_create_config, edit_config
from .db import create_table, migrate_table, ensure_subjects_populated
from .crud import (
    add_lecture, view_all, view_one, update_lecture, delete_lecture,
    download_existing, show_embed_link, refresh_titles, search_lectures
)
from .dashboard import show_dashboard
from .export import export_csv, export_json, import_csv, import_json
from .file_manager import (
    move_video_interactive,
    delete_video_to_trash, restore_from_trash, empty_trash,
    tally_db_with_files, scan_duplicates, resolve_duplicates,
    play_video,
    show_paper_breakdown
)
from .web import run_web_server
from .utils import print_colored, color_text, COLORS
from .youtube import refresh_cookies
from .facebook_manager import facebook_menu
from .upload import batch_upload_missing_mirrors
from .question_bank import unified_question_menu
from .instapaper import instapaper_menu
from .question_converter import create_tables, import_from_file, get_questions, delete_question, export_to_file, run_conversion
from .question_converter.exceptions import ConverterError
from .storage_manager import (
    stats_summary, list_cloud_only_records, list_both_records,
    list_local_only_records, list_no_media_records,
    purge_local_file_for_record,
)
from .pomodoro_io import pomodoro_io_menu
from .sim_manager import sim_menu
from .email_manager import email_menu


web_server_process = None
pomodoro_process = None

#==============================================================================
# Toggle for Flask debug mode True/False
WEB_DEBUG = False
#==============================================================================

def show_banner():
    from . import __version__
    from .app_config import get_setting
    width = 60
    title = f"LECTURE MANAGER  v{__version__}"
    subtitle = get_setting("app_subtitle", "Manage your lecture library with style")
    user_name = get_setting("user_name", "Udaya Raj Joshi")
    owner = f"By {user_name}" if user_name else ""

    # Build box with fixed width
    top = "╔" + "═" * width + "╗"
    mid1 = "║" + color_text(title.center(width), COLORS.CYAN, bold=True) + "║"
    mid2 = "║" + color_text(subtitle.center(width), COLORS.BLUE) + "║"
    mid3 = "║" + color_text(owner.center(width), COLORS.BLUE) + "║"
    bottom = "╚" + "═" * width + "╝"
    print("\n" + top)
    print(mid1)
    print(mid2)
    print(mid3)
    print(bottom)
    print()

def export_import_submenu():
    """Sub‑menu for all import/export operations (main menu)."""
    while True:
        print("\n" + "═" * 50)
        print_colored("  📤 EXPORT / IMPORT  ·  LECTURES", COLORS.CYAN, bold=True)
        print("═" * 50)
        print("  1. Export to CSV")
        print("  2. Export to JSON")
        print("  3. Import from CSV")
        print("  4. Import from JSON")
        print("  0. Return to main menu")
        print("═" * 50)

        choice = input(color_text("Choose an option (0-4): ", COLORS.MAGENTA)).strip()

        if choice == '1':
            from .export import export_csv
            export_csv()
        elif choice == '2':
            from .export import export_json
            export_json()
        elif choice == '3':
            from .export import import_csv
            import_csv()
        elif choice == '4':
            from .export import import_json
            import_json()
        elif choice == '0':
            print_colored("Returning to main menu.", COLORS.YELLOW)
            break
        else:
            print_colored("[!] Invalid option.", COLORS.RED)

        input("\nPress Enter to continue...")

def _first_run_setup():
    from . import syllabus_config as SC
    from .file_manager import reload_paper_cache

    if SC.is_configured():
        return

    print("\n" + "═" * 60)
    print_colored("  👋 Welcome! Let's set up your syllabus.", COLORS.CYAN, bold=True)
    print("═" * 60)
    print("  No papers or subjects are configured yet.\n")
    print("  1. Start empty (recommended — you'll add your own)")
    print("  2. Import a syllabus from a JSON file")
    choice = input(color_text("Choose (1/2, default 1): ", COLORS.MAGENTA)).strip() or "1"

    if choice == "2":
        path = input("Path to syllabus JSON file: ").strip()
        if path:
            SC.import_syllabus(path, merge=False)
            reload_paper_cache()
    else:
        print_colored("[i] OK — use '📚 Syllabus Setup' in the main menu (option 9) to add papers and subjects.", COLORS.BLUE)

def syllabus_menu():
    from . import syllabus_config as SC
    from .file_manager import reload_paper_cache

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _load_syllabus(sid):
        if sid is None:
            return None
        for s in SC.get_syllabi(active_only=False):
            if s['id'] == sid:
                return s
        return None

    def _pick_syllabus(prompt="Choose syllabus"):
        syllabi = SC.get_syllabi(active_only=False)
        if not syllabi:
            print_colored("[i] No syllabi yet. Add one from 'sy' first.", COLORS.YELLOW)
            return None
        print()
        for i, s in enumerate(syllabi, 1):
            n_papers = len(SC.get_papers(active_only=False, syllabus_id=s['id']))
            lvl = f"  (Level {s['level']})" if s.get('level') else ""
            print(f"  {i}. {s['display_name']}{lvl}  —  {n_papers} paper(s)")
        print("  0. Cancel")
        c = input(color_text(f"{prompt} (1-{len(syllabi)}, 0=cancel): ",
                             COLORS.MAGENTA)).strip()
        if not c.isdigit():
            return None
        idx = int(c)
        if idx == 0 or idx > len(syllabi):
            return None
        return syllabi[idx - 1]

    def _syllabus_stats(syllabus):
        """Return (n_papers, n_subjects, n_chapters) scoped to a syllabus."""
        papers = SC.get_papers(active_only=False, syllabus_id=syllabus['id'])
        keys = {p['paper_key'] for p in papers}
        subjects = [s for s in SC.get_subjects(active_only=False)
                    if s.get('paper') in keys]
        n_chapters = sum(
            len(SC.get_chapters(subject_id=s['id'], active_only=False))
            for s in subjects
        )
        return len(papers), len(subjects), n_chapters

    # Seed the current syllabus with the first one (if any)
    current_id = None
    all_syll = SC.get_syllabi(active_only=False)
    if all_syll:
        current_id = all_syll[0]['id']

    # ------------------------------------------------------------------
    # Main menu loop
    # ------------------------------------------------------------------
    while True:
        current = _load_syllabus(current_id)

        print()
        print_colored("  📚  SYLLABUS SETUP", COLORS.CYAN, bold=True)
        print_colored("  " + "─" * 62, COLORS.CYAN)

        if current:
            n_p, n_s, n_c = _syllabus_stats(current)
            lvl = f"  •  Level {current['level']}" if current.get('level') else ""
            print(f"  Current: {color_text(current['display_name'], COLORS.GREEN, bold=True)}{lvl}")
            print(f"           {n_p} paper(s)  •  {n_s} subject(s)  •  {n_c} chapter(s)")
        else:
            print_colored("  No syllabus selected.", COLORS.YELLOW)

        print_colored("  " + "─" * 62, COLORS.CYAN)
        print("  sy. " + color_text("Manage syllabi", COLORS.YELLOW) +
              "       (add / edit / delete / reassign papers)")
        print("  sw. " + color_text("Switch current syllabus", COLORS.YELLOW))
        print("  " + "─" * 62)
        print("   1. Add paper")
        print("   2. Add subject")
        print("   3. Edit paper")
        print("   4. Edit subject")
        print("   5. Delete paper")
        print("   6. Delete subject")
        print("   7. Export current syllabus to JSON")
        print("   8. Import syllabus from JSON")
        print("   9. Clear current syllabus (papers & subjects)")
        print("   c. Manage chapters (add / edit / delete)")
        print("   0. Back to main menu")
        print_colored("  " + "─" * 62, COLORS.CYAN)

        choice = input(color_text("Choose: ", COLORS.MAGENTA)).strip().lower()

        # ---------- sy: manage syllabi ----------
        if choice == 'sy':
            new_id = _manage_syllabi_submenu(SC, current_id)
            if new_id is not None:
                current_id = new_id
                reload_paper_cache()
            # If the current was deleted, _manage_syllabi_submenu returns None
            # → fall back to first available
            if _load_syllabus(current_id) is None:
                remaining = SC.get_syllabi(active_only=False)
                current_id = remaining[0]['id'] if remaining else None
            continue

        # ---------- sw: switch current ----------
        if choice == 'sw':
            picked = _pick_syllabus("Switch to")
            if picked:
                current_id = picked['id']
                reload_paper_cache()
                print_colored(f"[✓] Switched to '{picked['display_name']}'.", COLORS.GREEN)
            continue

        # ---------- Everything else needs a current syllabus ----------
        if choice in ('1','2','3','4','5','6','7','8','9','c') and not current:
            print_colored("[!] Pick a syllabus first ('sw') or add one ('sy').",
                          COLORS.RED)
            input("\nPress Enter to continue...")
            continue

        # ==============================================================
        # 1. Add paper
        # ==============================================================
        if choice == "1":
            key = input("Paper key (lowercase, no spaces, e.g. l6_pretest): ").strip()
            if not key:
                continue
            if not key.replace("_", "").isalnum():
                print_colored("[!] Key must be alphanumeric (underscores ok).", COLORS.RED)
                continue
            if key in {p['paper_key'] for p in SC.get_papers(active_only=False)}:
                print_colored(f"[!] Paper key '{key}' already exists.", COLORS.RED)
                continue
            name = input("Display name: ").strip()
            if not name:
                print_colored("[!] Display name required.", COLORS.RED)
                continue
            folder = input(f"Folder name [{name}]: ").strip() or name
            kws = input("Auto-detect keywords (comma-separated, optional): ").strip()
            if SC.add_paper(key, name, folder, kws, syllabus_id=current['id']):
                print_colored(f"[✓] Paper '{name}' added to '{current['display_name']}'.",
                              COLORS.GREEN)
                reload_paper_cache()
            else:
                print_colored("[!] Could not add paper.", COLORS.RED)

        # ==============================================================
        # 2. Add subject
        # ==============================================================
        elif choice == "2":
            papers = SC.get_papers(active_only=False, syllabus_id=current['id'])
            if not papers:
                print_colored("Add a paper first.", COLORS.YELLOW)
                continue
            for i, p in enumerate(papers, 1):
                print(f"  {i}. {p['display_name']}")
            pi = input("Paper number: ").strip()
            if not pi.isdigit() or not (1 <= int(pi) <= len(papers)):
                print_colored("[!] Invalid paper number.", COLORS.RED)
                continue
            paper = papers[int(pi) - 1]
            name = input("Subject name: ").strip()
            if not name:
                print_colored("[!] Subject name required.", COLORS.RED)
                continue
            code = input("Subject code (e.g. 01, 02 — blank to auto-assign): ").strip()
            grp = input("Group (e.g. A, B, C, D — optional): ").strip() or None
            if SC.add_subject(name, paper['paper_key'], chapter=code or None, group=grp):
                print_colored(f"[✓] Subject '{name}' added under {paper['display_name']}.",
                              COLORS.GREEN)
                reload_paper_cache()
            else:
                print_colored("[!] Could not add (name may already exist).", COLORS.RED)

        # ==============================================================
        # 3. Edit paper
        # ==============================================================
        elif choice == "3":
            papers = SC.get_papers(active_only=False, syllabus_id=current['id'])
            if not papers:
                print_colored("No papers to edit.", COLORS.YELLOW)
                continue
            for i, p in enumerate(papers, 1):
                print(f"  {i}. [{p['paper_key']}] {p['display_name']}")
            pi = input("Edit which paper? number (blank to cancel): ").strip()
            if not pi.isdigit() or not (1 <= int(pi) <= len(papers)):
                continue
            p = papers[int(pi) - 1]
            print(f"\n  Display name : {p['display_name']}")
            print(f"  Folder name  : {p['folder_name']}")
            print(f"  Keywords     : {p.get('keywords') or '(none)'}")
            new_name = input("New display name (blank to keep): ").strip()
            new_folder = input("New folder name (blank to keep): ").strip()
            new_kws = input("New keywords (blank to keep): ").strip()
            updates = {}
            if new_name:   updates['display_name'] = new_name
            if new_folder: updates['folder_name'] = new_folder
            if new_kws:    updates['keywords'] = new_kws
            if not updates:
                print_colored("No changes made.", COLORS.YELLOW)
                continue
            if SC.update_paper(p['id'], **updates):
                print_colored("[✓] Paper updated.", COLORS.GREEN)
                reload_paper_cache()

        # ==============================================================
        # 4. Edit subject
        # ==============================================================
        elif choice == "4":
            papers = SC.get_papers(active_only=False, syllabus_id=current['id'])
            keys = {p['paper_key'] for p in papers}
            subs = [s for s in SC.get_subjects(active_only=False)
                    if s.get('paper') in keys]
            if not subs:
                print_colored("No subjects to edit.", COLORS.YELLOW)
                continue
            for i, s in enumerate(subs, 1):
                print(f"  {i}. [{s['paper']}] {s['name']}  (code: {s['chapter']})")
            si = input("Edit which subject? number (blank to cancel): ").strip()
            if not si.isdigit() or not (1 <= int(si) <= len(subs)):
                continue
            s = subs[int(si) - 1]
            print(f"\n  Current name : {s['name']}")
            print(f"  Current code : {s['chapter']}")
            print(f"  Current group: {s.get('group') or '(none)'}")
            new_name = input("New name (blank to keep): ").strip()
            new_code = input("New code (blank to keep): ").strip()
            new_grp  = input("New group (blank to keep, 'clear' to blank): ").strip()
            updates = {}
            if new_name: updates['name'] = new_name
            if new_code: updates['chapter'] = new_code
            if new_grp:
                updates['group'] = None if new_grp.lower() == 'clear' else new_grp
            if not updates:
                print_colored("No changes made.", COLORS.YELLOW)
                continue
            if SC.update_subject(s['id'], **updates):
                print_colored("[✓] Subject updated.", COLORS.GREEN)
                reload_paper_cache()

        # ==============================================================
        # 5. Delete paper
        # ==============================================================
        elif choice == "5":
            papers = SC.get_papers(active_only=False, syllabus_id=current['id'])
            if not papers:
                print_colored("No papers to delete.", COLORS.YELLOW)
                continue
            for i, p in enumerate(papers, 1):
                n_sub = len(SC.get_subjects(paper_key=p['paper_key'], active_only=False))
                print(f"  {i}. [{p['paper_key']}] {p['display_name']}  ({n_sub} subjects)")
            pi = input("Delete which paper? number (blank to cancel): ").strip()
            if not pi.isdigit() or not (1 <= int(pi) <= len(papers)):
                continue
            p = papers[int(pi) - 1]
            n_sub = len(SC.get_subjects(paper_key=p['paper_key'], active_only=False))
            print_colored(f"[!] Deleting '{p['display_name']}' will affect {n_sub} subject(s).",
                          COLORS.YELLOW)
            cascade = False
            if n_sub > 0:
                cascade = input("Also delete its subjects? (y/n): ").strip().lower() == 'y'
            if input("Type 'yes' to confirm: ").strip().lower() != 'yes':
                print_colored("Cancelled.", COLORS.YELLOW)
                continue
            if SC.delete_paper(p['id'], cascade_subjects=cascade):
                print_colored("[✓] Paper deleted.", COLORS.GREEN)
                reload_paper_cache()

        # ==============================================================
        # 6. Delete subject
        # ==============================================================
        elif choice == "6":
            papers = SC.get_papers(active_only=False, syllabus_id=current['id'])
            keys = {p['paper_key'] for p in papers}
            subs = [s for s in SC.get_subjects(active_only=False)
                    if s.get('paper') in keys]
            if not subs:
                print_colored("No subjects to delete.", COLORS.YELLOW)
                continue
            for i, s in enumerate(subs, 1):
                print(f"  {i}. [{s['paper']}] {s['name']}  (code: {s['chapter']})")
            si = input("Delete which subject? number (blank to cancel): ").strip()
            if not si.isdigit() or not (1 <= int(si) <= len(subs)):
                continue
            s = subs[int(si) - 1]
            if input(f"Delete '{s['name']}'? (y/n): ").strip().lower() != 'y':
                print_colored("Cancelled.", COLORS.YELLOW)
                continue
            if SC.delete_subject(s['id']):
                print_colored("[✓] Subject deleted.", COLORS.GREEN)
                reload_paper_cache()

        # ==============================================================
        # 7. Export current syllabus to JSON
        # ==============================================================
        elif choice == "7":
            from datetime import datetime
            print()
            print("Export scope:")
            print("  1. Current syllabus only")
            print("  2. All syllabi (full backup)")
            scope = input("Choose (1/2, default 1): ").strip() or "1"

            ts = datetime.now().strftime('%Y%m%d_%H%M%S')
            if scope == "2":
                default_name = f"syllabus_ALL_{ts}.json"
            else:
                default_name = f"syllabus_{current['syllabus_key']}_{ts}.json"

            from .utils import resolve_export_path, export_default_hint
            hint = export_default_hint('syllabus', default_name)
            path = input(f"Output path [{hint}]: ").strip() or default_name
            path = resolve_export_path(path, 'syllabus')

            try:
                if scope == "2":
                    SC.export_syllabus(path)          # no syllabus_id → all
                    print_colored(f"[✓] All syllabi exported to {path}", COLORS.GREEN)
                else:
                    SC.export_syllabus(path, syllabus_id=current['id'])
            except Exception as e:
                print_colored(f"[!] Export failed: {e}", COLORS.RED)

        # ==============================================================
        # 8. Import syllabus from JSON
        # ==============================================================
        elif choice == "8":
            from .utils import resolve_import_path
            raw = input("Path to syllabus JSON file (bare name searches exports/syllabus/): ").strip()
            if not raw:
                continue
            path = resolve_import_path(raw, 'syllabus')
            # Ask what to do with the file
            print()
            print("Import into:")
            print("  1. Merge   — add new, skip existing")
            print("  2. Update  — add new, overwrite existing (matched by key)")
            print("  3. New     — create fresh from the file")
            print("  0. Cancel")
            mode = input("Choose (1/2/3/0): ").strip()
            if mode == '0' or not mode:
                continue

            target_id = None
            update_existing = False

            if mode == '1':
                target_id = current['id']
            elif mode == '2':
                target_id = current['id']
                update_existing = True
            elif mode == '3':
                target_id = None
            else:
                print_colored("[!] Invalid choice.", COLORS.RED)
                continue

            try:
                result = SC.import_syllabus(
                    path,
                    target_syllabus_id=target_id,
                    update_existing=update_existing,
                )
                if isinstance(result, tuple) and len(result) == 3:
                    p, s, c = result
                    print_colored(
                        f"[✓] Import complete: {p} new papers, "
                        f"{s} new subjects, {c} new chapters.",
                        COLORS.GREEN,
                    )
                reload_paper_cache()
            except Exception as e:
                print_colored(f"[!] Import failed: {e}", COLORS.RED)

        # ==============================================================
        # 9. Clear current syllabus
        # ==============================================================
        elif choice == "9":
            print_colored(
                f"[!] This will delete all papers and subjects under "
                f"'{current['display_name']}'.",
                COLORS.YELLOW
            )
            print_colored(
                "[!] Questions already linked to those papers stay in the DB "
                "but become 'unknown paper'.",
                COLORS.YELLOW
            )
            if input("Type 'yes' to confirm: ").strip().lower() != 'yes':
                print_colored("Cancelled.", COLORS.YELLOW)
                continue
            SC.clear_syllabus(current['id'])
            reload_paper_cache()
            print_colored("[✓] Syllabus cleared.", COLORS.GREEN)

        # ==============================================================
        # c. Chapters submenu
        # ==============================================================
        elif choice == "c":
            papers = SC.get_papers(active_only=False, syllabus_id=current['id'])
            chapters_submenu(SC, reload_paper_cache, papers)

        # ==============================================================
        # 0. Back
        # ==============================================================
        elif choice == "0":
            return

        else:
            print_colored("[!] Invalid option.", COLORS.RED)

def _manage_syllabi_submenu(SC, current_id):
    """
    Sub-submenu for CRUD on the syllabi themselves.
    Returns the id of the syllabus that should become 'current', or None.
    """
    from .file_manager import reload_paper_cache

    while True:
        syllabi = SC.get_syllabi(active_only=False)

        print()
        print_colored("  🗂️   MANAGE SYLLABI", COLORS.CYAN, bold=True)
        print_colored("  " + "─" * 62, COLORS.CYAN)

        if syllabi:
            for i, s in enumerate(syllabi, 1):
                n_papers = len(SC.get_papers(active_only=False, syllabus_id=s['id']))
                n_all    = len(SC.get_papers(active_only=False))
                lvl = f"  (L{s['level']})" if s.get('level') else ""
                marker = "  ← current" if s['id'] == current_id else ""
                print(f"  {i}. {s['display_name']}{lvl}  "
                      f"— {n_papers} paper(s){marker}")
        else:
            print_colored("  No syllabi yet.", COLORS.YELLOW)

        print_colored("  " + "─" * 62, COLORS.CYAN)
        print("   1. Add syllabus")
        print("   2. Edit syllabus")
        print("   3. Delete syllabus")
        print("   4. Reassign orphan papers to a syllabus")
        print("   5. " + color_text("Move a paper between syllabi", COLORS.GREEN))
        print("   0. Back")
        print_colored("  " + "─" * 62, COLORS.CYAN)

        choice = input(color_text("Choose: ", COLORS.MAGENTA)).strip()

        # ---------- 1. Add ----------
        if choice == "1":
            key = input("Syllabus key (lowercase, no spaces, e.g. l4_psc_kharidar): ").strip()
            if not key:
                continue
            if not key.replace("_", "").isalnum():
                print_colored("[!] Key must be alphanumeric.", COLORS.RED)
                continue
            if key in {s['syllabus_key'] for s in syllabi}:
                print_colored(f"[!] Key '{key}' already exists.", COLORS.RED)
                continue
            name = input("Display name (e.g. 'PSC Kharidar Level 4'): ").strip()
            if not name:
                print_colored("[!] Display name required.", COLORS.RED)
                continue
            level = input("Level (e.g. 4, 6, pretest — optional): ").strip() or None
            alias = input("Alias (optional, blank to auto-detect from DB/name): ").strip() or None
            if not alias:
                try:
                    conn_a = SC.get_connection()
                    cur_a = conn_a.cursor()
                    if level:
                        cur_a.execute(
                            """
                            SELECT alias, COUNT(*) AS cnt
                            FROM syllabi
                            WHERE CAST(level AS CHAR) = %s
                              AND alias IS NOT NULL
                              AND TRIM(alias) != ''
                            GROUP BY alias
                            ORDER BY cnt DESC, id DESC
                            LIMIT 1
                            """,
                            (str(level).strip(),),
                        )
                        row_a = cur_a.fetchone()
                        if row_a and row_a[0]:
                            alias = str(row_a[0]).strip()
                        else:
                            cur_a.execute(
                                """
                                SELECT alias, COUNT(*) AS cnt
                                FROM questions
                                WHERE CAST(level AS CHAR) = %s
                                  AND alias IS NOT NULL
                                  AND TRIM(alias) != ''
                                  AND LOWER(TRIM(alias)) != 'clear'
                                GROUP BY alias
                                ORDER BY cnt DESC, MAX(id) DESC
                                LIMIT 1
                                """,
                                (str(level).strip(),),
                            )
                            row_q = cur_q = cur_a.fetchone()
                            if row_q and row_q[0]:
                                alias = str(row_q[0]).strip()
                    cur_a.close()
                    conn_a.close()
                except Exception:
                    pass
            if not alias and " - " in name:
                tail = name.split(" - ")[-1].strip()
                if tail and tail.lower() != name.lower():
                    alias = tail
            institution = input("Institution (optional, e.g. 'Nepal Rastra Bank'): ").strip() or None
            inst_abbr = input("Institution abbreviation (optional, e.g. 'NRB'): ").strip() or None
            desc = input("Description (optional): ").strip() or None
            if SC.add_syllabus(key, name, level, desc, alias=alias, institution=institution, institution_abbr=inst_abbr):
                print_colored(f"[✓] Syllabus '{name}' added.", COLORS.GREEN)

        # ---------- 2. Edit ----------
        elif choice == "2":
            if not syllabi:
                print_colored("No syllabi to edit.", COLORS.YELLOW)
                continue
            for i, s in enumerate(syllabi, 1):
                lvl = f"  (L{s['level']})" if s.get('level') else ""
                al = f"  [{s['alias']}]" if s.get('alias') else ""
                inst = f"  — {s['institution']}" if s.get('institution') else ""
                print(f"  {i}. {s['display_name']}{lvl}{al}{inst}")
            si = input("Edit which? number (blank to cancel): ").strip()
            if not si.isdigit() or not (1 <= int(si) <= len(syllabi)):
                continue
            s = syllabi[int(si) - 1]
            print(f"\n  Current display name : {s['display_name']}")
            print(f"  Current level        : {s.get('level') or '(none)'}")
            print(f"  Current alias        : {s.get('alias') or '(none)'}")
            print(f"  Current institution  : {s.get('institution') or '(none)'}")
            print(f"  Current inst. abbr   : {s.get('institution_abbr') or '(none)'}")
            print(f"  Current description  : {s.get('description') or '(none)'}")
            new_name  = input("New display name (blank to keep): ").strip()
            new_lvl   = input("New level (blank to keep, 'clear' to blank): ").strip()
            new_alias = input("New alias (blank to keep, 'clear' to blank): ").strip()
            new_inst  = input("New institution (blank to keep, 'clear' to blank): ").strip()
            new_abbr  = input("New institution abbr (blank to keep, 'clear' to blank): ").strip()
            new_desc  = input("New description (blank to keep): ").strip()
            updates = {}
            if new_name: updates['display_name'] = new_name
            if new_lvl:
                updates['level'] = None if new_lvl.lower() == 'clear' else new_lvl
            if new_alias:
                updates['alias'] = None if new_alias.lower() == 'clear' else new_alias
            if new_inst:
                updates['institution'] = None if new_inst.lower() == 'clear' else new_inst
            if new_abbr:
                updates['institution_abbr'] = None if new_abbr.lower() == 'clear' else new_abbr
            if new_desc: updates['description'] = new_desc
            if not updates:
                print_colored("No changes.", COLORS.YELLOW)
                continue
            if SC.update_syllabus(s['id'], **updates):
                print_colored("[✓] Syllabus updated.", COLORS.GREEN)

        # ---------- 3. Delete ----------
        elif choice == "3":
            if not syllabi:
                print_colored("No syllabi to delete.", COLORS.YELLOW)
                continue
            for i, s in enumerate(syllabi, 1):
                n_papers = len(SC.get_papers(active_only=False, syllabus_id=s['id']))
                lvl = f"  (L{s['level']})" if s.get('level') else ""
                print(f"  {i}. {s['display_name']}{lvl}  ({n_papers} papers)")
            si = input("Delete which? number (blank to cancel): ").strip()
            if not si.isdigit() or not (1 <= int(si) <= len(syllabi)):
                continue
            s = syllabi[int(si) - 1]
            n_papers = len(SC.get_papers(active_only=False, syllabus_id=s['id']))
            print_colored(
                f"[!] Deleting '{s['display_name']}' will also delete its "
                f"{n_papers} paper(s), subjects, and chapters.",
                COLORS.YELLOW,
            )
            print_colored(
                "[!] Questions stay in the DB but become 'unknown paper'.",
                COLORS.YELLOW,
            )
            if input("Type 'yes' to confirm: ").strip().lower() != 'yes':
                print_colored("Cancelled.", COLORS.YELLOW)
                continue
            try:
                if SC.delete_syllabus(s['id'], cascade_papers=True):
                    print_colored("[✓] Syllabus deleted.", COLORS.GREEN)
                    if s['id'] == current_id:
                        current_id = None
            except Exception as e:
                print_colored(f"[!] Delete failed: {e}", COLORS.RED)

        # ---------- 4. Reassign orphans ----------
        elif choice == "4":
            orphans = [p for p in SC.get_papers(active_only=False)
                       if p.get('syllabus_id') is None]
            if not orphans:
                print_colored("[i] No orphan papers — all papers have a syllabus.",
                              COLORS.GREEN)
                continue
            print()
            print_colored(f"  {len(orphans)} paper(s) with no syllabus:",
                          COLORS.YELLOW)
            for i, p in enumerate(orphans, 1):
                print(f"  {i}. [{p['paper_key']}] {p['display_name']}")

            if not syllabi:
                print_colored("[!] No syllabi exist yet. Add one first.", COLORS.RED)
                continue
            print()
            print("  Assign all of them to which syllabus?")
            for i, s in enumerate(syllabi, 1):
                lvl = f"  (L{s['level']})" if s.get('level') else ""
                print(f"  {i}. {s['display_name']}{lvl}")
            print("  0. Cancel")
            ti = input("Choose: ").strip()
            if not ti.isdigit() or int(ti) == 0 or int(ti) > len(syllabi):
                continue
            target = syllabi[int(ti) - 1]
            if input(f"Assign {len(orphans)} paper(s) to '{target['display_name']}'? (y/n): "
                     ).strip().lower() != 'y':
                print_colored("Cancelled.", COLORS.YELLOW)
                continue
            for p in orphans:
                SC.update_paper(p['id'], syllabus_id=target['id'])
            print_colored(f"[✓] Reassigned {len(orphans)} paper(s).", COLORS.GREEN)
            reload_paper_cache()

                # ---------- 5. Move a paper between syllabi ----------
        elif choice == "5":
            if not syllabi:
                print_colored("No syllabi to move from.", COLORS.YELLOW)
                continue

            # --- Show all papers grouped by syllabus ---
            from .file_manager import _papers
            all_papers = list(_papers().values())
            if not all_papers:
                print_colored("No papers configured.", COLORS.YELLOW)
                continue

            syll_by_id = {s['id']: s for s in syllabi}

            print()
            print_colored("  📄  Papers by syllabus:", COLORS.CYAN, bold=True)
            flat = []   # (paper_key, paper_display, syllabus_id)
            for s in syllabi:
                lvl = f"  (L{s['level']})" if s.get('level') else ""
                print(f"\n    📚 {s['display_name']}{lvl}")
                papers_here = [p for p in all_papers
                               if p.get('syllabus_id') == s['id']]
                if not papers_here:
                    print("       (no papers)")
                    continue
                for p in papers_here:
                    idx = len(flat) + 1
                    flat.append((p['paper_key'], p['display_name'], s['id']))
                    print(f"      {idx:>2}. [{p['paper_key']}]  {p['display_name']}")
            print("       0. Cancel")

            pi = input(color_text(
                f"\n  Move which paper? (1-{len(flat)}, 0=cancel): ",
                COLORS.MAGENTA)).strip()
            if not pi.isdigit():
                continue
            pidx = int(pi)
            if pidx == 0 or pidx > len(flat):
                continue
            pkey, pdisplay, current_syllabus_id = flat[pidx - 1]

            # --- Show destination syllabi (excluding current) ---
            print()
            print_colored("  📚  Move to which syllabus?", COLORS.CYAN, bold=True)
            destinations = [s for s in syllabi if s['id'] != current_syllabus_id]
            if not destinations:
                print_colored("  Only one syllabus exists — nothing to move to.",
                              COLORS.YELLOW)
                continue
            for i, s in enumerate(destinations, 1):
                lvl = f"  (Level {s['level']})" if s.get('level') else ""
                n_here = sum(1 for p in all_papers
                             if p.get('syllabus_id') == s['id'])
                print(f"    {i:>2}. {s['display_name']}{lvl}  —  "
                      f"{n_here} paper(s)")
            print("     0. Cancel")

            di = input(color_text(
                f"\n  Choose destination (1-{len(destinations)}, 0=cancel): ",
                COLORS.MAGENTA)).strip()
            if not di.isdigit():
                continue
            didx = int(di)
            if didx == 0 or didx > len(destinations):
                continue
            target = destinations[didx - 1]

            # --- Level-mismatch awareness ---
            src = syll_by_id[current_syllabus_id]
            src_lvl = (src.get('level') or '').strip()
            tgt_lvl = (target.get('level') or '').strip()
            if src_lvl and tgt_lvl and src_lvl != tgt_lvl:
                print()
                print_colored(
                    f"  ⚠  Level mismatch: paper is on Level {src_lvl}, "
                    f"destination is Level {tgt_lvl}.",
                    COLORS.YELLOW,
                )
                print_colored(
                    "     This is allowed — but be aware the questions "
                    "and lectures will now appear under a different exam programme.",
                    COLORS.YELLOW,
                )

            # --- Show what's actually moving ---
            n_subjects = len([s for s in SC.get_subjects(
                paper_key=pkey, active_only=False)])
            n_chapters = 0
            for subj in SC.get_subjects(paper_key=pkey, active_only=False):
                n_chapters += len(SC.get_chapters(
                    subject_id=subj['id'], active_only=False))

            from .db import get_connection as _get_conn
            conn = _get_conn()
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM questions WHERE paper = %s",
                           (pkey,))
            n_questions = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM youtube_lectures WHERE paper = %s",
                           (pkey,))
            n_lectures = cursor.fetchone()[0]
            cursor.close()
            conn.close()

            print()
            print_colored("  Move summary:", COLORS.CYAN, bold=True)
            print(f"    Paper     : [{pkey}]  {pdisplay}")
            print(f"    From      : {src['display_name']}")
            print(f"    To        : {target['display_name']}")
            print(f"    Subjects  : {n_subjects}")
            print(f"    Chapters  : {n_chapters}")
            print(f"    Questions : {n_questions}")
            print(f"    Lectures  : {n_lectures}")

            confirm = input(color_text(
                "\n  Confirm move? (y/n): ", COLORS.MAGENTA)).strip().lower()
            if confirm != 'y':
                print_colored("Cancelled.", COLORS.YELLOW)
                continue

            if SC.move_paper_to_syllabus(pkey, target['id']):
                print_colored(
                    f"[✓] Moved '{pdisplay}' from {src['display_name']} "
                    f"to {target['display_name']}.",
                    COLORS.GREEN,
                )
                reload_paper_cache()
            else:
                print_colored("[!] Move failed.", COLORS.RED)

        # ---------- 0. Back ----------
        elif choice == "0":
            return current_id

        else:
            print_colored("[!] Invalid option.", COLORS.RED)

def chapters_submenu(SC, reload_paper_cache, papers):
    """Nested menu for managing chapters under subjects (scoped to one syllabus)."""
    while True:
        print()
        print_colored("  📖 CHAPTER MANAGEMENT", COLORS.CYAN, bold=True)
        print_colored("  " + "─" * 46, COLORS.CYAN)
        print("   1. List chapters of a subject")
        print("   2. Add a chapter")
        print("   3. Edit a chapter")
        print("   4. Delete a chapter")
        print("   0. Back")
        choice = input(color_text("Choose: ", COLORS.MAGENTA)).strip()

        if choice == "0":
            return

        if not papers and choice in ("1", "2", "3", "4"):
            print_colored("No papers in this syllabus. Add a paper first.",
                          COLORS.YELLOW)
            continue

        # Common helper: pick paper → pick subject → return (paper, subject)
        def _pick_paper_and_subject():
            for i, p in enumerate(papers, 1):
                print(f"  {i}. {p['display_name']}")
            pi = input("Paper number (blank to cancel): ").strip()
            if not pi.isdigit() or not (1 <= int(pi) <= len(papers)):
                return None, None
            paper = papers[int(pi) - 1]
            subj_list = SC.get_subjects(paper_key=paper['paper_key'], active_only=False)
            if not subj_list:
                print_colored("No subjects in that paper.", COLORS.YELLOW)
                return None, None
            for i, s in enumerate(subj_list, 1):
                print(f"  {i}. [{s['chapter']}] {s['name']}")
            si = input("Subject number (blank to cancel): ").strip()
            if not si.isdigit() or not (1 <= int(si) <= len(subj_list)):
                return None, None
            return paper, subj_list[int(si) - 1]

        # ---------- 1. List ----------
        if choice == "1":
            _, subj = _pick_paper_and_subject()
            if not subj:
                continue
            chs = SC.get_chapters(subject_id=subj["id"], active_only=False)
            print(f"\n  Chapters of [{subj['chapter']}] {subj['name']}:")
            if not chs:
                print("    (none)")
            for c in chs:
                print(f"    [{c['chapter_code']}] {c['name']}")

        # ---------- 2. Add ----------
        elif choice == "2":
            _, subj = _pick_paper_and_subject()
            if not subj:
                continue
            name = input("Chapter name: ").strip()
            if not name:
                continue
            code = input("Chapter code (e.g. 01, 02 — blank to auto-assign): ").strip()
            desc = input("Description (optional): ").strip() or None
            if SC.add_chapter(subj["id"], code or None, name, description=desc):
                print_colored("[✓] Chapter added.", COLORS.GREEN)
                reload_paper_cache()

        # ---------- 3. Edit ----------
        elif choice == "3":
            _, subj = _pick_paper_and_subject()
            if not subj:
                continue
            chs = SC.get_chapters(subject_id=subj["id"], active_only=False)
            if not chs:
                print_colored("No chapters.", COLORS.YELLOW)
                continue
            for i, c in enumerate(chs, 1):
                print(f"  {i}. [{c['chapter_code']}] {c['name']}")
            ci = input("Chapter number (blank to cancel): ").strip()
            if not ci.isdigit() or not (1 <= int(ci) <= len(chs)):
                continue
            c = chs[int(ci) - 1]
            print(f"\n  Current name       : {c['name']}")
            print(f"  Current description: {c.get('description') or '(none)'}")
            new_name = input("New name (blank to keep): ").strip()
            new_desc = input("New description (blank to keep): ").strip()
            updates = {}
            if new_name: updates['name'] = new_name
            if new_desc: updates['description'] = new_desc
            if not updates:
                print_colored("No changes.", COLORS.YELLOW)
                continue
            if SC.update_chapter(c['id'], **updates):
                print_colored("[✓] Chapter updated.", COLORS.GREEN)
                reload_paper_cache()

        # ---------- 4. Delete ----------
        elif choice == "4":
            _, subj = _pick_paper_and_subject()
            if not subj:
                continue
            chs = SC.get_chapters(subject_id=subj["id"], active_only=False)
            if not chs:
                print_colored("No chapters.", COLORS.YELLOW)
                continue
            for i, c in enumerate(chs, 1):
                print(f"  {i}. [{c['chapter_code']}] {c['name']}")
            ci = input("Delete which chapter? number: ").strip()
            if not ci.isdigit() or not (1 <= int(ci) <= len(chs)):
                continue
            c = chs[int(ci) - 1]
            if input(f"Delete '{c['name']}'? (y/n): ").strip().lower() == 'y':
                if SC.delete_chapter(c['id']):
                    print_colored("[✓] Chapter deleted.", COLORS.GREEN)
                    reload_paper_cache()

        else:
            print_colored("[!] Invalid option.", COLORS.RED)

def storage_manager_menu():
    """
    Manage local vs cloud-only storage.
    Safe by design: purging requires a cloud backup.
    """
    while True:
        stats = stats_summary()
        print()
        print_colored("  ☁️   STORAGE MANAGER", COLORS.CYAN, bold=True)
        print_colored("  " + "─" * 58, COLORS.CYAN)

        print(f"  📊 Current state")
        print(f"     Total records            : {stats.get('total', 0)}")
        print(f"     With local file          : {stats.get('with_local', 0)}")
        print(f"     With cloud upload        : {stats.get('with_cloud', 0)}")
        print_colored(
            f"     Both (safe to purge)     : {stats.get('both_count', 0)}",
            COLORS.GREEN)
        print_colored(
            f"     Cloud-only               : {stats.get('cloud_only_count', 0)}",
            COLORS.BLUE)
        print_colored(
            f"     No media (record only)   : {stats.get('no_media_count', 0)}",
            COLORS.YELLOW)
        print_colored("  " + "─" * 58, COLORS.CYAN)

        print("   1. Show cloud-only records")
        print("   2. Show records with both local + cloud")
        print("   3. Show local-only records")
        print("   4. Show records with no media")
        print("   5. " + color_text("Purge local files (keep cloud copies)",
                                    COLORS.RED))
        print("   6. Bulk cloud-only upload (batch, e.g. 15/day)")
        print("   7. Download one record from cloud back to local")
        print("   0. Back to previous menu")
        print_colored("  " + "─" * 58, COLORS.CYAN)

        choice = input(color_text("  Choose (0-7): ", COLORS.MAGENTA)).strip()

        if choice == '0':
            return

        elif choice in ('1', '2', '3', '4'):
            if choice == '1':
                rows = list_cloud_only_records()
                label = "CLOUD-ONLY"
                colour = COLORS.BLUE
            elif choice == '2':
                rows = list_both_records()
                label = "BOTH (local + cloud)"
                colour = COLORS.GREEN
            elif choice == '3':
                rows = list_local_only_records()
                label = "LOCAL-ONLY"
                colour = COLORS.YELLOW
            else:
                rows = list_no_media_records()
                label = "NO MEDIA"
                colour = COLORS.RED

            print(f"\n  ── {label}: {len(rows)} record(s) ──")
            if not rows:
                print_colored("  (none)", COLORS.YELLOW)
            for r in rows[:30]:
                print(f"    {r.get('syllabus_id', ''):<16}  "
                      f"{(r.get('subject') or '')[:28]:<30}  "
                      f"{r['video_id']}")
            if len(rows) > 30:
                print(f"    … and {len(rows) - 30} more")
            input("\nPress Enter to continue...")

        elif choice == '5':
            # Purge local files for records with both
            rows = list_both_records()
            if not rows:
                print_colored("\n  [i] No records with both local + cloud.",
                              COLORS.YELLOW)
                input("Press Enter to continue...")
                continue

            print()
            print_colored(f"  {len(rows)} record(s) have both local + cloud.",
                          COLORS.CYAN)
            print("  Purging removes the local file, keeps the DB row and the")
            print("  cloud copy. You can re-download any of them later.")
            print()
            print("   1. Dry run (show what would be deleted, no changes)")
            print("   2. Purge ALL")
            print("   3. Review one by one")
            print("   0. Cancel")
            sub = input(color_text("  Choose (0-3): ", COLORS.MAGENTA)).strip()

            if sub == '0':
                continue

            if sub == '1':
                total_mb = 0
                for r in rows:
                    ok, msg = purge_local_file_for_record(r, dry_run=True)
                    print(f"    {r.get('syllabus_id', ''):<16}  {msg}")
                print_colored("\n  [i] Dry run complete — nothing was deleted.",
                              COLORS.BLUE)
                input("\nPress Enter to continue...")
                continue

            if sub == '2':
                confirm = input(color_text(
                    f"\n  Type 'yes' to purge {len(rows)} local files: ",
                    COLORS.RED)).strip().lower()
                if confirm != 'yes':
                    print_colored("  Cancelled.", COLORS.YELLOW)
                    continue
                ok_count = fail_count = 0
                for r in rows:
                    ok, msg = purge_local_file_for_record(r)
                    if ok:
                        ok_count += 1
                    else:
                        fail_count += 1
                        print_colored(f"  [!] {r.get('syllabus_id','')}: {msg}",
                                      COLORS.RED)
                print_colored(f"\n[✓] Purged {ok_count} files. "
                              f"{fail_count} failed.", COLORS.GREEN)
                input("\nPress Enter to continue...")
                continue

            if sub == '3':
                for i, r in enumerate(rows, 1):
                    print(f"\n  [{i}/{len(rows)}] {r.get('syllabus_id', '')} "
                          f"— {r.get('subject', '')}")
                    ans = input(color_text(
                        "    Purge? (y / n / q to quit): ",
                        COLORS.MAGENTA)).strip().lower()
                    if ans == 'q':
                        break
                    if ans == 'y':
                        ok, msg = purge_local_file_for_record(r)
                        if ok:
                            print_colored(f"    [✓] {msg}", COLORS.GREEN)
                        else:
                            print_colored(f"    [!] {msg}", COLORS.RED)
                input("\nPress Enter to continue...")

        elif choice == '6':
            from .upload import bulk_cloud_upload
            print()
            try:
                limit = int(input(color_text(
                    "How many records to upload this batch? (default 15): ",
                    COLORS.MAGENTA)).strip() or '15')
            except ValueError:
                limit = 15
            bulk_cloud_upload(limit=limit, privacy="private")
            input("\nPress Enter to continue...")

        elif choice == '7':
            ident = input(color_text(
                "Enter video ID / syllabus ID / DB ID: ",
                COLORS.MAGENTA)).strip()
            if not ident:
                continue
            from .db import get_record_by_any_id
            rec = get_record_by_any_id(ident)
            if not rec:
                print_colored("[!] Record not found.", COLORS.RED)
                continue
            if rec.get('file_hash'):
                print_colored("[i] Local file already exists.", COLORS.YELLOW)
                continue
            from .crud import download_video
            vid = rec.get('mirror_video_id') or rec['video_id']
            try:
                download_video(rec, video_id_to_download=vid, silent=True)
                print_colored("[✓] Downloaded and organised.", COLORS.GREEN)
            except Exception as e:
                print_colored(f"[!] Download failed: {e}", COLORS.RED)
            input("\nPress Enter to continue...")

        else:
            print_colored("[!] Invalid option.", COLORS.RED)

def main():
    load_or_create_config()
    create_table()
    migrate_table()
    ensure_subjects_populated()
    from .question_converter import create_tables
    create_tables()
    _first_run_setup()

    # ----- Helper wrappers (must be defined before menus) -----
    def upload_single_video():
        identifier = input(color_text("Enter Video ID, Syllabus ID, or mirror ID: ", COLORS.MAGENTA)).strip()
        if not identifier:
            return
        from .db import get_record_by_any_id
        record = get_record_by_any_id(identifier)
        if not record:
            print_colored("[!] Record not found.", COLORS.RED)
        else:
            from .upload import upload_video_to_youtube
            print_colored(f"[i] Uploading video for record {record['video_id']} ...", COLORS.BLUE)
            success, msg, vid = upload_video_to_youtube(record)
            if success:
                print_colored(f"[✓] {msg}", COLORS.GREEN)
            else:
                print_colored(f"[!] {msg}", COLORS.RED)

    def sync_oauth_token():
        print_colored("[i] Syncing YouTube OAuth token to database...", COLORS.BLUE)
        import pickle
        from .upload import _save_oauth_to_db
        try:
            with open('youtube_token.pickle', 'rb') as f:
                token_data = pickle.load(f)
            with open('client_secrets.json', 'r') as f:
                secrets = f.read()
            _save_oauth_to_db(pickle.dumps(token_data), secrets)
            print_colored("[✓] Token and client secrets saved to database.", COLORS.GREEN)
        except FileNotFoundError as e:
            print_colored(f"[!] File not found: {e}. Please run option 28 first to generate the token.", COLORS.YELLOW)
        except Exception as e:
            print_colored(f"[!] Sync failed: {e}", COLORS.RED)

    def refresh_youtube_token_wrapper():
        from .upload import refresh_youtube_token
        refresh_youtube_token()

    def batch_update_youtube_titles():
        from .upload import (
            _get_authenticated_service,
            fetch_youtube_videos_metadata,
            update_youtube_video_title_from_item,
            QuotaExceededError,
        )
        from .db import get_connection
        from .utils import build_youtube_title
        import time

        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT id, youtube_upload_id, syllabus_id, subject, chapter, topic,
                   lecturer, nepali_date, time, video_title, youtube_synced_title
            FROM youtube_lectures
            WHERE youtube_upload_id IS NOT NULL
        """)
        all_rows = cursor.fetchall()
        cursor.close()
        conn.close()

        to_check = []
        skipped_local = 0
        skipped_empty = 0

        for r in all_rows:
            expected_title = (build_youtube_title(r) or '')[:100]
            if not expected_title:
                skipped_empty += 1
                continue
            if r.get('youtube_synced_title') == expected_title:
                skipped_local += 1
                continue
            to_check.append((r, expected_title))

        if not to_check:
            print_colored(
                f"✅ All YouTube titles are already in sync (skipped locally: {skipped_local}).",
                COLORS.GREEN,
            )
            return

        print_colored(
            f"📌 Checking {len(to_check)} video(s) against YouTube "
            f"(skipped {skipped_local} already-synced locally)...",
            COLORS.BLUE,
        )

        youtube = _get_authenticated_service()
        if not youtube:
            print_colored("[!] YouTube authentication failed.", COLORS.RED)
            return

        try:
            yt_items = fetch_youtube_videos_metadata(
                [r['youtube_upload_id'] for r, _ in to_check],
                youtube=youtube,
            )
        except QuotaExceededError:
            print_colored("❌ Quota exceeded while fetching YouTube titles. Please run again tomorrow.", COLORS.RED)
            return
        except Exception as e:
            print_colored(f"❌ Failed to fetch YouTube metadata: {e}", COLORS.RED)
            return

        total = len(to_check)
        updated = 0
        backfilled = 0
        failed = 0
        quota_exceeded = False

        conn2 = get_connection()
        cur2 = conn2.cursor()

        try:
            for idx, (rec, expected_title) in enumerate(to_check, 1):
                vid = rec['youtube_upload_id']
                yt_item = yt_items.get(vid)

                if not yt_item:
                    print_colored(f"[{idx}/{total}] ⚠️ {vid} not found on YouTube (skipped)", COLORS.YELLOW)
                    failed += 1
                    continue

                live_title = yt_item['snippet'].get('title', '')
                if live_title == expected_title:
                    cur2.execute(
                        "UPDATE youtube_lectures SET youtube_title_updated = 1, youtube_synced_title = %s WHERE id = %s",
                        (expected_title, rec['id']),
                    )
                    conn2.commit()
                    print_colored(f"[{idx}/{total}] ⏭️ {vid} already matches YouTube (saved locally)", COLORS.BLUE)
                    backfilled += 1
                    continue

                print(f"[{idx}/{total}] Updating {vid} → '{expected_title[:60]}...'", end=" ", flush=True)
                try:
                    ok, msg = update_youtube_video_title_from_item(
                        yt_item, expected_title, youtube=youtube
                    )
                    if ok:
                        cur2.execute(
                            "UPDATE youtube_lectures SET youtube_title_updated = 1, youtube_synced_title = %s WHERE id = %s",
                            (expected_title, rec['id']),
                        )
                        conn2.commit()
                        print_colored("✅", COLORS.GREEN)
                        updated += 1
                    else:
                        print_colored(f"❌ {msg}", COLORS.RED)
                        failed += 1
                except QuotaExceededError:
                    print_colored("❌ Quota exceeded. Stopping batch. Please run again tomorrow.", COLORS.RED)
                    quota_exceeded = True
                    break
                except Exception as e:
                    print_colored(f"❌ Unexpected error: {e}", COLORS.RED)
                    failed += 1

                time.sleep(0.5)
        finally:
            cur2.close()
            conn2.close()

        print_colored(
            f"\n✅ Updated on YouTube: {updated} | "
            f"⏭️ Already matched (backfilled): {backfilled} | "
            f"⏭️ Skipped locally: {skipped_local} | "
            f"❌ Failed/missing: {failed + skipped_empty}",
            COLORS.CYAN,
        )
        if quota_exceeded:
            remaining = total - (updated + backfilled + failed)
            print_colored(f"[i] {remaining} video(s) remain. Run again tomorrow.", COLORS.YELLOW)

    def pomodoro_launcher():
        import subprocess
        import sys
        global pomodoro_process

        try:
            pomodoro_process = subprocess.Popen(
                [sys.executable, "-m", "lecture_manager.pomodoro"],
                stdout=None,
                stderr=None,
                stdin=None
            )
            print_colored("[✓] Pomodoro timer launched.", COLORS.GREEN)
            print_colored("[i] Pomodoro will survive Ctrl+C on the web server.", COLORS.BLUE)
        except Exception as e:
            print_colored(f"[!] Failed to launch Pomodoro: {e}", COLORS.RED)

    def study_timetable_menu():
        from . import study_planner as sp
        from .app_config import get_setting, set_setting
        from .syllabus_config import get_syllabi
        from .db import get_connection

        def _prompt_day_or_date(default_label=None, allow_keep=False):
            from datetime import date as _date, timedelta as _td
            today = _date.today()
            tomorrow = today + _td(days=1)
            options = [
                ("today",    f"Today ({today})"),
                ("tomorrow", f"Tomorrow ({tomorrow})"),
                ("daily",    "Daily (every day)"),
                ("0",        "Sunday"),
                ("1",        "Monday"),
                ("2",        "Tuesday"),
                ("3",        "Wednesday"),
                ("4",        "Thursday"),
                ("5",        "Friday"),
                ("6",        "Saturday"),
            ]
            print("\nDay/Date:")
            for i, (_, label) in enumerate(options, 1):
                print(f"  {i:>2}. {label}")
            hint = f"[{default_label}]" if default_label else f"[today ({today})]"
            extra = " (blank=keep, or YYYY-MM-DD)" if allow_keep else " (blank=today, or YYYY-MM-DD)"
            while True:
                raw = input(f"Pick # {hint}{extra}: ").strip()
                if not raw:
                    return None if allow_keep else "today"
                if raw.isdigit():
                    idx = int(raw)
                    if 1 <= idx <= len(options):
                        return options[idx - 1][0]
                    print_colored(f"  [!] Enter 1–{len(options)} or YYYY-MM-DD.", COLORS.YELLOW)
                    continue
                return raw

        while True:
            enabled = sp.is_timetable_enabled()
            plan = sp.get_active_plan()
            status_badge = color_text("ON", COLORS.GREEN) if enabled else color_text("OFF", COLORS.YELLOW)
            print("\n" + "─" * 58)
            print_colored(f"  📅 STUDY TIMETABLE  [Autoload: {status_badge} | Plan: {plan}]", COLORS.CYAN, bold=True)
            print("─" * 58)
            print("  1. 📅 View today's schedule")
            print("  2. 📆 View weekly timetable (Sun–Sat)")
            print("  3. ➕ Add timetable slot (date/today/tomorrow/weekly)")
            print("  4. 📋 Copy day routine (to weekdays or today/tomorrow/date)")
            print("  5. ✏️ Edit / Toggle / Delete slot")
            print("  6. 🔧 Toggle autoload ON/OFF or switch plan")
            print("  7. 📤 Export timetable / Full backup (JSON)")
            print("  8. 📥 Import timetable / Restore backup (JSON)")
            print("  0. 🔙 Back")
            print("─" * 58)
            ch = input(color_text("Choose an option: ", COLORS.MAGENTA)).strip()

            if ch == '0':
                return

            def _format_slot_meta(s):
                parts = [x for x in (s.get("syllabus_display"), s.get("paper_display"), s.get("subject_display") or s.get("title")) if x]
                meta = " · ".join(parts) or "(no subject)"
                code_part = f" [{s['syllabus_code']}]" if s.get("syllabus_code") else ""
                chap_part = f" ({s['chapter_display']})" if s.get("chapter_display") else ""
                task_part = f" | Task: {s['task_display']}" if s.get("task_display") else ""
                brk_part = ""
                if s.get("long_break_min"):
                    nxt = sp.fmt_time(sp.compute_end_time(s["end_time"], int(s["long_break_min"])))
                    brk_part = f" | +{int(s['long_break_min'])}m LB → {nxt}"
                elif s.get("short_break_min"):
                    nxt = sp.fmt_time(sp.compute_end_time(s["end_time"], int(s["short_break_min"])))
                    brk_part = f" | +{int(s['short_break_min'])}m SB → {nxt}"
                return f"{meta}{code_part}{chap_part}{task_part}{brk_part}"

            def _pick_paper_for_syllabus(skey):
                conn = get_connection()
                cur = conn.cursor(dictionary=True)
                cur.execute("""
                    SELECT p.paper_key, p.display_name AS paper_name
                    FROM papers p
                    JOIN syllabi sy ON sy.id = p.syllabus_id
                    WHERE p.active = 1 AND sy.syllabus_key = %s
                    ORDER BY p.display_order, p.display_name
                """, (skey,))
                papers = cur.fetchall()
                cur.close()
                conn.close()
                if not papers:
                    return None
                print("\nPapers:")
                for i, p in enumerate(papers, 1):
                    print(f"  {i}. {p['paper_name']}")
                p_in = input("Pick paper # (blank to keep/auto): ").strip()
                if p_in.isdigit() and 1 <= int(p_in) <= len(papers):
                    return papers[int(p_in) - 1]
                return None

            def _pick_subject_for_syllabus(skey, paper_key=None):
                conn = get_connection()
                cur = conn.cursor(dictionary=True)
                if paper_key:
                    cur.execute("""
                        SELECT s.id, s.name, s.chapter AS subject_code, p.paper_key, p.display_name AS paper_name
                        FROM subjects s
                        JOIN papers p ON p.paper_key = s.paper
                        JOIN syllabi sy ON sy.id = p.syllabus_id
                        WHERE s.active = 1 AND sy.syllabus_key = %s AND p.paper_key = %s
                        ORDER BY s.chapter, s.name
                    """, (skey, paper_key))
                else:
                    cur.execute("""
                        SELECT s.id, s.name, s.chapter AS subject_code, p.paper_key, p.display_name AS paper_name
                        FROM subjects s
                        JOIN papers p ON p.paper_key = s.paper
                        JOIN syllabi sy ON sy.id = p.syllabus_id
                        WHERE s.active = 1 AND sy.syllabus_key = %s
                        ORDER BY p.display_order, s.chapter, s.name
                    """, (skey,))
                subs = cur.fetchall()
                cur.close()
                conn.close()
                if not subs:
                    print_colored("  [i] No active subjects found.", COLORS.YELLOW)
                    return None
                print("\nSubjects:")
                for i, sub in enumerate(subs, 1):
                    print(f"  {i}. [{sub['paper_name']}] {sub['name']}")
                sub_in = input("Pick subject # (blank to skip): ").strip()
                if sub_in.isdigit() and 1 <= int(sub_in) <= len(subs):
                    return subs[int(sub_in) - 1]
                return None

            def _pick_chapter_for_subject(subject_id, subject_code=None):
                conn = get_connection()
                cur = conn.cursor(dictionary=True)
                cur.execute("""
                    SELECT id, chapter_code, name
                    FROM chapters
                    WHERE subject_id = %s AND active = 1
                    ORDER BY chapter_code, name
                """, (subject_id,))
                chaps = cur.fetchall()
                cur.close()
                conn.close()
                if not chaps:
                    return None, None, subject_code
                print("\nChapters:")
                for i, c in enumerate(chaps, 1):
                    code_lbl = f"[{c['chapter_code']}] " if c.get("chapter_code") else ""
                    print(f"  {i}. {code_lbl}{c['name']}")
                ch_in = input("Pick chapter # (blank to skip): ").strip()
                if ch_in.isdigit() and 1 <= int(ch_in) <= len(chaps):
                    chosen = chaps[int(ch_in) - 1]
                    c_code = str(chosen["chapter_code"]).strip() if chosen.get("chapter_code") else ""
                    s_code = str(subject_code).strip() if subject_code else ""
                    gen_code = f"{s_code}.{c_code}" if (s_code and c_code) else (s_code or c_code or None)
                    return chosen["id"], chosen["name"], gen_code
                return None, None, (str(subject_code).strip() if subject_code else None)

            def _build_task_cache(skey):
                cache = {}
                if not skey:
                    return cache
                conn = get_connection()
                cur = conn.cursor(dictionary=True)
                cur.execute("""
                    SELECT p.paper_key FROM papers p
                    JOIN syllabi sy ON p.syllabus_id = sy.id
                    WHERE sy.syllabus_key = %s
                    ORDER BY p.display_order, p.display_name
                """, (skey,))
                paper_map = {}
                pretest_paper = None
                for i, p in enumerate(cur.fetchall(), 1):
                    pk = p["paper_key"]
                    if "pretest" in pk.lower():
                        pretest_paper = pk
                    else:
                        paper_map[i] = pk
                cur.execute("""
                    SELECT s.paper, s.chapter AS subj, c.chapter_code AS chap,
                           s.name AS subj_name, c.name AS chap_name
                    FROM chapters c
                    JOIN subjects s ON c.subject_id = s.id
                    JOIN papers p ON p.paper_key = s.paper
                    JOIN syllabi sy ON p.syllabus_id = sy.id
                    WHERE sy.syllabus_key = %s
                """, (skey,))
                for r in cur.fetchall():
                    subj_i = str(int(r["subj"]))
                    chap_i = str(int(r["chap"]))
                    lbl = f"({r['subj_name']} - {r['chap_name']})"
                    if r["paper"] == pretest_paper:
                        cache[f"Pretest {subj_i}.{chap_i}"] = lbl
                    else:
                        for p_num, pk in paper_map.items():
                            if pk == r["paper"]:
                                cache[f"P{p_num}-{subj_i}.{chap_i}"] = lbl
                                break
                cur.close()
                conn.close()
                return cache

            def _resolve_task_display(text, cache):
                import re
                t = (text or "").strip()
                if not t or not cache:
                    return text
                m = re.match(r'^P(\d+)-([A-Za-z]*)(\d+)\.(\d+)$', t, re.IGNORECASE)
                if m:
                    key = f"P{m.group(1)}-{int(m.group(3))}.{int(m.group(4))}"
                    return f"{text} {cache[key]}" if key in cache else text
                pm = re.match(r'^[Pp]retest[\s-]+(\d+)\.(\d+)$', t, re.IGNORECASE)
                if pm:
                    key = f"Pretest {int(pm.group(1))}.{int(pm.group(2))}"
                    return f"{text} {cache[key]}" if key in cache else text
                return text

            def _find_matching_task(syllabus_key, syllabus_code, paper_key=None, subject_name=None):
                """Return (task_row, display_text) matching paper + syllabus_code like '01.01', or (None, '')."""
                import re
                if not syllabus_code:
                    return None, ""
                m_code = re.match(r'^(\d{1,2})\.(\d{1,2})$', str(syllabus_code).strip())
                if not m_code:
                    return None, ""
                target_s, target_c = int(m_code.group(1)), int(m_code.group(2))

                target_p_num = None
                is_pretest = bool(syllabus_key and "pretest" in syllabus_key.lower())
                if paper_key and "pretest" in paper_key.lower():
                    is_pretest = True

                conn = get_connection()
                cur = conn.cursor(dictionary=True)
                if paper_key and syllabus_key and not is_pretest:
                    cur.execute("""
                        SELECT p.paper_key FROM papers p
                        JOIN syllabi sy ON p.syllabus_id = sy.id
                        WHERE sy.syllabus_key = %s
                        ORDER BY p.display_order, p.display_name
                    """, (syllabus_key,))
                    non_pre = [
                        r["paper_key"] for r in cur.fetchall()
                        if "pretest" not in r["paper_key"].lower()
                    ]
                    if paper_key in non_pre:
                        target_p_num = non_pre.index(paper_key) + 1

                cur.execute("""
                    SELECT id, task_text, priority FROM pomodoro_tasks
                    WHERE completed = 0
                    ORDER BY CASE priority WHEN 1 THEN 0 WHEN 0 THEN 2 ELSE 1 END, priority, task_text ASC
                """)
                all_tasks = cur.fetchall()
                cur.close()
                conn.close()

                cache = _build_task_cache(syllabus_key)
                for tk_row in all_tasks:
                    raw = (tk_row["task_text"] or "").strip()
                    disp = _resolve_task_display(raw, cache)
                    if subject_name and subject_name not in disp:
                        continue
                    mp = re.match(r'^P(\d+)-([A-Za-z]*)(\d+)\.(\d+)$', raw, re.IGNORECASE)
                    if mp and not is_pretest:
                        if target_p_num is not None and int(mp.group(1)) != target_p_num:
                            continue
                        if int(mp.group(3)) == target_s and int(mp.group(4)) == target_c:
                            return tk_row, disp
                    mpt = re.match(r'^[Pp]retest[\s-]+(\d+)\.(\d+)$', raw, re.IGNORECASE)
                    if mpt and is_pretest and int(mpt.group(1)) == target_s and int(mpt.group(2)) == target_c:
                        return tk_row, disp
                return None, ""

            def _prompt_task(current_display="", syllabus_key=None, subject_name=None, syllabus_code=None, paper_key=None):
                import re
                auto_row, auto_disp = (None, "")
                if not current_display and syllabus_code:
                    auto_row, auto_disp = _find_matching_task(
                        syllabus_key, syllabus_code, paper_key=paper_key, subject_name=subject_name
                    )

                if auto_row:
                    val = input(f"Task [{auto_disp}] (Enter=use, 'clear'=skip, '?'=pick): ").strip()
                    if not val:
                        return auto_row["id"], auto_row["task_text"], True
                    if val.lower() == "clear":
                        return None, None, False
                else:
                    hint = f" [{current_display}]" if current_display else ""
                    prompt_extra = " (blank=keep, 'clear'=remove, '?'=pick)" if current_display else " (blank=skip, '?'=pick)"
                    val = input(f"Task{hint}{prompt_extra}: ").strip()
                    if not val:
                        return None, None, False
                if current_display and val.lower() == "clear":
                    return None, None, True
                if val == "?":
                    conn = get_connection()
                    cur = conn.cursor(dictionary=True)
                    cur.execute("""
                        SELECT id, task_text, priority FROM pomodoro_tasks
                        WHERE completed = 0
                        ORDER BY CASE priority WHEN 1 THEN 0 WHEN 0 THEN 2 ELSE 1 END, priority, task_text ASC
                    """)
                    all_tasks = cur.fetchall()
                    cur.close()
                    conn.close()
                    cache = _build_task_cache(syllabus_key)
                    filtered = []
                    for tk_row in all_tasks:
                        raw = tk_row["task_text"]
                        disp = _resolve_task_display(raw, cache)
                        is_syll_task = raw.startswith("Pretest") or bool(re.match(r'^P\d+-', raw))
                        if subject_name and is_syll_task and subject_name not in disp:
                            continue
                        filtered.append((tk_row, disp, is_syll_task))
                    filtered.sort(key=lambda x: (0 if x[2] else 1))
                    if not filtered:
                        print_colored("  [i] No matching Pomodoro tasks. Type custom task text instead.", COLORS.YELLOW)
                        txt = input("Task text (blank to skip): ").strip()
                        return (None, txt, True) if txt else (None, None, False)
                    header = f"\nActive Pomodoro Tasks ({subject_name} + general):" if subject_name else "\nActive Pomodoro Tasks:"
                    print(header)
                    for i, (tk_row, disp, _) in enumerate(filtered, 1):
                        print(f"  {i}. [P{tk_row['priority']}] {disp}")
                    pick = input("Pick task # (blank to cancel): ").strip()
                    if pick.isdigit() and 1 <= int(pick) <= len(filtered):
                        chosen = filtered[int(pick) - 1][0]
                        return chosen["id"], chosen["task_text"], True
                    return None, None, False
                return None, val, True

            def _pick_session_type(current_type=None, allow_keep=False):
                stypes = list(get_setting(
                    "pomodoro_session_types",
                    ["study", "class", "revision", "pretest", "exam", "quiz", "newspaper"],
                ))
                default_val = current_type or stypes[0]
                while True:
                    print("\nSession types:")
                    for i, t in enumerate(stypes, 1):
                        mark = " (current)" if (allow_keep and t == current_type) else ""
                        print(f"  {i}. {t}{mark}")
                    add_idx = len(stypes) + 1
                    print(f"  {add_idx}. + Add new session type")
                    raw = input(f"Pick session type # [{default_val}]: ").strip()
                    if not raw:
                        return default_val
                    if raw.isdigit():
                        idx = int(raw)
                        if 1 <= idx <= len(stypes):
                            return stypes[idx - 1]
                        if idx == add_idx:
                            new_t = input("New session type name (blank to cancel): ").strip().lower()
                            if new_t:
                                if new_t not in stypes:
                                    stypes.append(new_t)
                                    set_setting("pomodoro_session_types", stypes)
                                    print_colored(f"  [✓] Saved session type '{new_t}'.", COLORS.GREEN)
                                return new_t
                            continue
                    lower = raw.lower()
                    if lower in [s.lower() for s in stypes]:
                        return next(s for s in stypes if s.lower() == lower)
                    print_colored(f"  [!] Invalid choice '{raw}'. Enter 1–{add_idx} or an existing name.", COLORS.YELLOW)

            def _print_timetable_summary(slot_list, label):
                from collections import defaultdict
                active_slots = [s for s in slot_list if s.get("is_active")]
                paused_cnt = len(slot_list) - len(active_slots)
                total_min = sum(int(s.get("duration_min") or 0) for s in active_slots)
                total_pom = sum(int(s.get("est_pomodoros") or 0) for s in active_slots)
                hrs, mins = divmod(total_min, 60)
                by_type = defaultdict(int)
                for s in active_slots:
                    by_type[s.get("session_type") or "study"] += int(s.get("duration_min") or 0)
                type_parts = []
                for stype, m in sorted(by_type.items(), key=lambda x: -x[1]):
                    th, tm = divmod(m, 60)
                    dur_s = f"{th}h {tm}m" if th else f"{tm}m"
                    type_parts.append(f"{stype}: {dur_s}")
                paused_s = f" (+{paused_cnt} paused)" if paused_cnt else ""
                type_s = f"  |  {', '.join(type_parts)}" if type_parts else ""
                print_colored(
                    f"\n  📊 {label}: {len(active_slots)} active slot(s){paused_s} • "
                    f"{hrs}h {mins}m (~{total_pom} pom){type_s}",
                    COLORS.CYAN,
                )

            if ch == '1':
                from datetime import date as _date
                info = sp.get_current_and_next_slot(plan_name=plan)
                today_date = _date.today()
                dow = sp.today_dow()
                slots, is_override = sp.get_effective_slots_for_date(
                    today_date, plan_name=plan, include_inactive=True
                )
                mode_lbl = "Custom Date Override" if is_override else "Weekly Routine"
                print_colored(
                    f"\nToday: {sp.DAY_NAMES[dow]} ({today_date})  [{mode_lbl} | Plan: {plan}]",
                    COLORS.CYAN, bold=True
                )
                if info["current"]:
                    c = info["current"]
                    print_colored(
                        f"  ▶ Active now: {c['start_str']}–{c['end_str']} | "
                        f"{c['session_type']} | {_format_slot_meta(c)} "
                        f"({c['duration_min']}m, ~{c['est_pomodoros']} pom)",
                        COLORS.GREEN,
                    )
                else:
                    print_colored("  ▶ Active now: (none)", COLORS.YELLOW)
                if info["next"]:
                    n = info["next"]
                    print_colored(
                        f"  ⏳ Up next:   {n['start_str']}–{n['end_str']} | "
                        f"{n['session_type']} | {_format_slot_meta(n)}",
                        COLORS.BLUE,
                    )

                if not slots:
                    print("  (No slots scheduled for today.)")
                else:
                    cur_id = info["current"]["id"] if info["current"] else None
                    next_id = info["next"]["id"] if info["next"] else None
                    print()
                    for s in slots:
                        flag = "✓" if s["is_active"] else "⏸"
                        line = (
                            f"  [{flag}] #{s['id']:<3} {s['start_str']}–{s['end_str']} "
                            f"({s['duration_min']:>3}m, ~{s['est_pomodoros']}p) | "
                            f"{s['session_type']:<9} | {_format_slot_meta(s)}"
                        )
                        if cur_id is not None and s["id"] == cur_id:
                            print_colored(f"▶ {line.lstrip()}", COLORS.GREEN, bold=True)
                        elif next_id is not None and s["id"] == next_id:
                            print_colored(f"⏳ {line.lstrip()}", COLORS.BLUE)
                        elif not s["is_active"]:
                            print_colored(line, COLORS.YELLOW)
                        else:
                            print(line)
                    _print_timetable_summary(slots, "Today Total")

            elif ch == '2':
                slots = sp.list_slots(plan_name=plan, include_inactive=True)
                if not slots:
                    print_colored("\n  (No slots in this plan yet.)", COLORS.YELLOW)
                else:
                    info = sp.get_current_and_next_slot(plan_name=plan)
                    cur_id = info["current"]["id"] if info["current"] else None
                    next_id = info["next"]["id"] if info["next"] else None
                    last_day = object()
                    for s in slots:
                        if s["day_label"] != last_day:
                            last_day = s["day_label"]
                            print_colored(f"\n  ── {last_day} ──", COLORS.CYAN, bold=True)
                        flag = "✓" if s["is_active"] else "⏸"
                        line = (
                            f"    [{flag}] #{s['id']:<3} {s['start_str']}–{s['end_str']} "
                            f"({s['duration_min']:>3}m, ~{s['est_pomodoros']}p) | "
                            f"{s['session_type']:<9} | {_format_slot_meta(s)}"
                        )
                        if cur_id is not None and s["id"] == cur_id:
                            print_colored(f"  ▶ {line.lstrip()}", COLORS.GREEN, bold=True)
                        elif next_id is not None and s["id"] == next_id:
                            print_colored(f"  ⏳ {line.lstrip()}", COLORS.BLUE)
                        elif not s["is_active"]:
                            print_colored(line, COLORS.YELLOW)
                        else:
                            print(line)
                    _print_timetable_summary(slots, "Weekly Total")

            elif ch == '3':
                day_raw = _prompt_day_or_date()
                try:
                    dow, sdate = sp.parse_day_or_date(day_raw)
                except ValueError as e:
                    print_colored(f"[!] {e}", COLORS.RED)
                    continue

                default_start = sp.fmt_time(sp.get_next_start_time(plan, dow, sdate))
                start_in = input(f"Start time HH:MM [{default_start}]: ").strip() or default_start
                stype = _pick_session_type()
                brk_info = sp.get_next_break_info(plan, dow, sdate)
                default_dur = str(brk_info["work_min"])
                dur_in = input(f"Duration in minutes [{default_dur}]: ").strip() or default_dur
                try:
                    dur_min = int(dur_in)
                    sp.parse_time_val(start_in)
                except ValueError as e:
                    print_colored(f"[!] {e}", COLORS.RED)
                    continue

                brk_label = "Long break" if brk_info["break_kind"] == "long" else "Short break"
                print_colored(
                    f"  [Cycle {brk_info['cycle_pos']}/{brk_info['cycles_before_long']} → {brk_label}]",
                    COLORS.CYAN,
                )
                brk_in = input(
                    f"{brk_label} minutes [{brk_info['default_min']}] (0=none): "
                ).strip()
                try:
                    brk_val = int(brk_in) if brk_in else int(brk_info["default_min"])
                    if brk_val < 0:
                        raise ValueError("Break minutes cannot be negative.")
                except ValueError as e:
                    print_colored(f"[!] {e}", COLORS.RED)
                    continue
                short_brk_val = brk_val if (brk_info["break_kind"] == "short" and brk_val > 0) else None
                long_brk_val = brk_val if (brk_info["break_kind"] == "long" and brk_val > 0) else None

                syllabi = get_syllabi(active_only=True)
                syllabus_key = None
                paper_key = None
                paper_name = None
                subject_id = None
                subject_name = None
                resolved = {}
                if syllabi:
                    print("\nSyllabi:")
                    for i, sy in enumerate(syllabi, 1):
                        print(f"  {i}. {sy['display_name']} ({sy['syllabus_key']})")
                    sy_in = input("Pick syllabus # (blank to skip): ").strip()
                    if sy_in.isdigit() and 1 <= int(sy_in) <= len(syllabi):
                        syllabus_key = syllabi[int(sy_in) - 1]["syllabus_key"]
                        picked_paper = _pick_paper_for_syllabus(syllabus_key)
                        if picked_paper:
                            paper_key = picked_paper["paper_key"]
                            paper_name = picked_paper["paper_name"]
                        code_in = input("Syllabus code (e.g. P1-01.04 or 01.04, blank to pick subject): ").strip()
                        resolved = sp.resolve_syllabus_code(syllabus_key, code_in, paper_key=paper_key) if code_in else {}
                        if resolved:
                            print_colored(
                                f"  [✓] Resolved: {resolved.get('paper_name', '')} · "
                                f"{resolved.get('subject_name', '')} "
                                f"[{resolved.get('syllabus_code', '')} {resolved.get('chapter_name') or ''}]",
                                COLORS.GREEN,
                            )
                            paper_key = resolved.get("paper_key")
                            paper_name = resolved.get("paper_name")
                            subject_id = resolved.get("subject_id")
                            subject_name = resolved.get("subject_name")
                        else:
                            if code_in:
                                print_colored(f"  [!] Code '{code_in}' not found — pick a subject manually:", COLORS.YELLOW)
                            picked_sub = _pick_subject_for_syllabus(syllabus_key, paper_key=paper_key)
                            if picked_sub:
                                paper_key = picked_sub["paper_key"]
                                paper_name = picked_sub["paper_name"]
                                subject_id = picked_sub["id"]
                                subject_name = picked_sub["name"]
                                ch_id, ch_name, gen_code = _pick_chapter_for_subject(
                                    subject_id,
                                    subject_code=picked_sub.get("subject_code"),
                                )
                                resolved = {
                                    "paper_key": paper_key,
                                    "paper_name": paper_name,
                                    "subject_id": subject_id,
                                    "subject_name": subject_name,
                                    "chapter_id": ch_id,
                                    "chapter_name": ch_name,
                                    "syllabus_code": gen_code,
                                }
                                if gen_code:
                                    chap_lbl = f" {ch_name}" if ch_name else ""
                                    print_colored(
                                        f"  [✓] Generated: {paper_name} · {subject_name} [{gen_code}{chap_lbl}]",
                                        COLORS.GREEN,
                                    )

                default_title = resolved.get("chapter_name") or subject_name or ""
                title = input(f"Optional label/title [{default_title or 'none'}]: ").strip() or (default_title or None)
                task_id, task_title, _ = _prompt_task(
                    syllabus_key=syllabus_key,
                    subject_name=subject_name,
                    syllabus_code=resolved.get("syllabus_code"),
                    paper_key=paper_key,
                )
                try:
                    new_id = sp.add_slot(
                        duration_min=dur_min,
                        start_time=start_in,
                        plan_name=plan,
                        day_of_week=dow,
                        specific_date=sdate,
                        title=title,
                        session_type=stype,
                        syllabus_key=syllabus_key,
                        paper_key=paper_key,
                        paper_name=paper_name,
                        syllabus_code=resolved.get("syllabus_code"),
                        subject_id=subject_id,
                        subject_name=subject_name,
                        chapter_id=resolved.get("chapter_id"),
                        chapter_name=resolved.get("chapter_name"),
                        task_id=task_id,
                        task_title=task_title,
                        short_break_min=short_brk_val,
                        long_break_min=long_brk_val,
                    )
                    end_t = sp.compute_end_time(start_in, dur_min)
                    end_s = sp.fmt_time(end_t)
                    print_colored(f"\n[✓] Added slot #{new_id}: {start_in}–{end_s} ({dur_min}m)", COLORS.GREEN, bold=True)
                    added_slot = next((s for s in sp.list_slots(plan_name=plan, include_inactive=True) if s["id"] == new_id), None)
                    if added_slot:
                        print(f"    Plan     : {added_slot.get('plan_name') or plan}")
                        print(f"    Day      : {added_slot.get('day_label')}")
                        print(f"    Type     : {added_slot.get('session_type')} (~{added_slot.get('est_pomodoros')}p)")
                        if added_slot.get("long_break_min"):
                            nxt_s = sp.fmt_time(sp.compute_end_time(end_t, int(added_slot["long_break_min"])))
                            print(f"    Break    : {int(added_slot['long_break_min'])}m long break (next slot starts {nxt_s})")
                        elif added_slot.get("short_break_min"):
                            nxt_s = sp.fmt_time(sp.compute_end_time(end_t, int(added_slot["short_break_min"])))
                            print(f"    Break    : {int(added_slot['short_break_min'])}m short break (next slot starts {nxt_s})")
                        if added_slot.get('syllabus_display'):
                            print(f"    Syllabus : {added_slot['syllabus_display']}")
                        if added_slot.get('paper_display'):
                            print(f"    Paper    : {added_slot['paper_display']}")
                        if added_slot.get('subject_display'):
                            print(f"    Subject  : {added_slot['subject_display']}")
                        if added_slot.get('syllabus_code'):
                            chap_s = f" ({added_slot['chapter_display']})" if added_slot.get('chapter_display') else ""
                            print(f"    Code     : {added_slot['syllabus_code']}{chap_s}")
                        if added_slot.get('title'):
                            print(f"    Title    : {added_slot['title']}")
                        if added_slot.get('task_display'):
                            print(f"    Task     : {added_slot['task_display']}")
                except ValueError as e:
                    print_colored(f"[!] {e}", COLORS.RED)

            elif ch == '4':
                src_raw = input("Copy FROM (0=Sun..6=Sat, 'daily', 'today', 'tomorrow', YYYY-MM-DD) [0]: ").strip() or "0"
                dst_raw = input("Copy TO (comma-separated: e.g. tomorrow, 2026-12-27, or 1,2,3,4,5) [tomorrow]: ").strip() or "tomorrow"
                ov = input("Overwrite existing slots on target(s)? (y/N): ").strip().lower() == 'y'
                try:
                    src_dow, src_date = sp.parse_day_or_date(src_raw)
                    targets = [x.strip() for x in dst_raw.split(",") if x.strip()]
                    dst_days = []
                    dst_dates = []
                    for t in targets:
                        td, ts = sp.parse_day_or_date(t)
                        if ts is not None:
                            dst_dates.append(ts)
                        else:
                            dst_days.append(td)
                    cnt = 0
                    if dst_days and src_date is None:
                        cnt += sp.copy_day(src_dow, dst_days, plan_name=plan, overwrite=ov)
                    elif dst_days and src_date is not None:
                        print_colored("[!] Copying from a specific date to weekdays is not supported; use a target date.", COLORS.YELLOW)
                    for target_dt in dst_dates:
                        cnt += sp.copy_to_date(src_raw, target_dt, plan_name=plan, overwrite=ov)
                    print_colored(f"[✓] Copied {cnt} slot(s).", COLORS.GREEN)
                except ValueError as e:
                    print_colored(f"[!] {e}", COLORS.RED)

            elif ch == '5':
                sid_in = input("Enter slot ID #: ").strip()
                if not sid_in.isdigit():
                    continue
                sid = int(sid_in)
                act = input("1. Edit slot   2. Toggle active/paused   3. Delete   [1]: ").strip() or "1"
                if act == '3':
                    if sp.delete_slot(sid):
                        print_colored(f"[✓] Deleted slot #{sid}.", COLORS.GREEN)
                    else:
                        print_colored("[!] Slot not found.", COLORS.RED)
                elif act == '2':
                    sp.toggle_slot(sid)
                    print_colored(f"[✓] Toggled slot #{sid}.", COLORS.GREEN)
                else:
                    cur_slot = next((s for s in sp.list_slots(plan_name=plan, include_inactive=True) if s["id"] == sid), None)
                    if not cur_slot:
                        print_colored("[!] Slot not found.", COLORS.RED)
                        continue
                    print_colored(f"\nEditing Slot #{sid}: {_format_slot_meta(cur_slot)}", COLORS.CYAN)
                    print(f"  Syllabus : {cur_slot.get('syllabus_display') or '(none)'}")
                    print(f"  Paper    : {cur_slot.get('paper_display') or '(none)'}")
                    print(f"  Subject  : {cur_slot.get('subject_display') or '(none)'}")
                    print(f"  Code     : {cur_slot.get('syllabus_code') or '(none)'}")
                    print(f"  Chapter  : {cur_slot.get('chapter_display') or '(none)'}")
                    print(f"  Task     : {cur_slot.get('task_display') or '(none)'}")
                    if cur_slot.get("long_break_min"):
                        print(f"  Break    : {int(cur_slot['long_break_min'])}m long break")
                    elif cur_slot.get("short_break_min"):
                        print(f"  Break    : {int(cur_slot['short_break_min'])}m short break")
                    else:
                        print("  Break    : (none)")
                    print("\nLeave blank to keep current value:")

                    fields = {}
                    d_in = _prompt_day_or_date(default_label=cur_slot['day_label'], allow_keep=True)
                    if d_in:
                        try:
                            new_dow, new_sdate = sp.parse_day_or_date(d_in)
                            fields["day_of_week"] = new_dow
                            fields["specific_date"] = new_sdate
                        except ValueError as e:
                            print_colored(f"[!] {e}", COLORS.RED)
                            continue
                    st_in = input(f"Start HH:MM [{cur_slot['start_str']}]: ").strip()
                    if st_in:
                        fields["start_time"] = st_in
                    dur_in = input(f"Duration min [{cur_slot['duration_min']}]: ").strip()
                    if dur_in.isdigit():
                        fields["duration_min"] = int(dur_in)
                    picked_type = _pick_session_type(current_type=cur_slot['session_type'], allow_keep=True)
                    if picked_type != cur_slot['session_type']:
                        fields["session_type"] = picked_type

                    is_long_cur = bool(cur_slot.get("long_break_min"))
                    cur_brk_val = cur_slot.get("long_break_min") if is_long_cur else cur_slot.get("short_break_min")
                    brk_lbl = "Long break" if is_long_cur else "Short break"
                    brk_in = input(f"{brk_lbl} min [{cur_brk_val or 0}] (0=none, blank=keep): ").strip()
                    if brk_in.isdigit():
                        bv = int(brk_in)
                        if is_long_cur:
                            fields["long_break_min"] = bv if bv > 0 else None
                            fields["short_break_min"] = None
                        else:
                            fields["short_break_min"] = bv if bv > 0 else None
                            fields["long_break_min"] = None

                    syllabi = get_syllabi(active_only=True)
                    target_skey = cur_slot.get("syllabus_key")
                    if syllabi:
                        cur_s_disp = cur_slot.get("syllabus_display") or "(none)"
                        if input(f"Change syllabus? [{cur_s_disp}] (y/N): ").strip().lower() == 'y':
                            for i, sy in enumerate(syllabi, 1):
                                print(f"  {i}. {sy['display_name']} ({sy['syllabus_key']})")
                            sy_in = input("Pick syllabus # (blank to keep): ").strip()
                            if sy_in.isdigit() and 1 <= int(sy_in) <= len(syllabi):
                                target_skey = syllabi[int(sy_in) - 1]["syllabus_key"]
                                fields["syllabus_key"] = target_skey

                    if target_skey:
                        cur_p_lbl = cur_slot.get("paper_display") or "(none)"
                        if input(f"Change paper? [{cur_p_lbl}] (y/N): ").strip().lower() == 'y':
                            picked_paper = _pick_paper_for_syllabus(target_skey)
                            if picked_paper:
                                fields.update({
                                    "paper_key": picked_paper["paper_key"],
                                    "paper_name": picked_paper["paper_name"],
                                })

                    code_in = input(f"Syllabus code [{cur_slot.get('syllabus_code') or ''}] ('clear' to remove): ").strip()
                    resolved_ok = False
                    if code_in.lower() == "clear":
                        fields.update({"syllabus_code": None, "chapter_id": None, "chapter_name": None})
                    elif code_in and target_skey:
                        cur_pkey = fields.get("paper_key", cur_slot.get("paper_key"))
                        res = sp.resolve_syllabus_code(target_skey, code_in, paper_key=cur_pkey)
                        if not res and cur_pkey:
                            res = sp.resolve_syllabus_code(target_skey, code_in)
                        if res:
                            fields.update({
                                "paper_key": res.get("paper_key"),
                                "paper_name": res.get("paper_name"),
                                "syllabus_code": res.get("syllabus_code"),
                                "subject_id": res.get("subject_id"),
                                "subject_name": res.get("subject_name"),
                                "chapter_id": res.get("chapter_id"),
                                "chapter_name": res.get("chapter_name"),
                            })
                            resolved_ok = True
                            print_colored(
                                f"  [✓] Resolved: {res.get('paper_name')} · {res.get('subject_name')} "
                                f"[{res.get('syllabus_code')} {res.get('chapter_name') or ''}]",
                                COLORS.GREEN,
                            )
                        else:
                            print_colored(f"  [!] Code '{code_in}' not found in syllabus '{target_skey}'.", COLORS.YELLOW)

                    if not resolved_ok and target_skey and code_in.lower() != "clear":
                        cur_sub_lbl = cur_slot.get("subject_display") or "(none)"
                        if input(f"Change subject manually? [{cur_sub_lbl}] (y/N): ").strip().lower() == 'y':
                            cur_pkey = fields.get("paper_key", cur_slot.get("paper_key"))
                            picked_sub = _pick_subject_for_syllabus(target_skey, paper_key=cur_pkey)
                            if picked_sub:
                                ch_id, ch_name, gen_code = _pick_chapter_for_subject(
                                    picked_sub["id"],
                                    subject_code=picked_sub.get("subject_code"),
                                )
                                fields.update({
                                    "paper_key": picked_sub["paper_key"],
                                    "paper_name": picked_sub["paper_name"],
                                    "subject_id": picked_sub["id"],
                                    "subject_name": picked_sub["name"],
                                    "syllabus_code": gen_code,
                                    "chapter_id": ch_id,
                                    "chapter_name": ch_name,
                                })
                                if gen_code:
                                    chap_lbl = f" {ch_name}" if ch_name else ""
                                    print_colored(
                                        f"  [✓] Generated: {picked_sub['paper_name']} · {picked_sub['name']} [{gen_code}{chap_lbl}]",
                                        COLORS.GREEN,
                                    )
                        elif cur_slot.get("subject_id"):
                            cur_ch_lbl = cur_slot.get("chapter_display") or "(none)"
                            if input(f"Change chapter? [{cur_ch_lbl}] (y/N): ").strip().lower() == 'y':
                                conn = get_connection()
                                cur = conn.cursor(dictionary=True)
                                cur.execute("SELECT chapter FROM subjects WHERE id = %s", (cur_slot["subject_id"],))
                                srow = cur.fetchone()
                                cur.close()
                                conn.close()
                                s_code = srow["chapter"] if srow else None
                                ch_id, ch_name, gen_code = _pick_chapter_for_subject(
                                    cur_slot["subject_id"],
                                    subject_code=s_code,
                                )
                                if ch_id is not None or gen_code:
                                    fields.update({
                                        "chapter_id": ch_id,
                                        "chapter_name": ch_name,
                                        "syllabus_code": gen_code,
                                    })
                                    if gen_code:
                                        chap_lbl = f" {ch_name}" if ch_name else ""
                                        print_colored(
                                            f"  [✓] Generated: {cur_sub_lbl} [{gen_code}{chap_lbl}]",
                                            COLORS.GREEN,
                                        )

                    auto_title = (
                        fields.get("chapter_name")
                        or cur_slot.get("chapter_display")
                        or fields.get("subject_name")
                        or cur_slot.get("subject_display")
                        or ""
                    )
                    default_title = cur_slot.get("title") or auto_title
                    t_in = input(f"Title [{default_title or 'none'}] ('clear' to reset from syllabus): ").strip()
                    if t_in.lower() == "clear":
                        fields["title"] = auto_title or None
                    elif t_in:
                        fields["title"] = t_in
                    elif not cur_slot.get("title") and auto_title:
                        fields["title"] = auto_title

                    cur_subj = fields.get("subject_name", cur_slot.get("subject_display"))
                    tk_id, tk_title, tk_changed = _prompt_task(
                        cur_slot.get("task_display") or "",
                        syllabus_key=target_skey,
                        subject_name=cur_subj,
                    )
                    if tk_changed:
                        fields["task_id"] = tk_id
                        fields["task_title"] = tk_title

                    if fields:
                        cascade_shifts = []
                        time_or_day_changed = any(
                            k in fields for k in ("start_time", "duration_min", "day_of_week", "specific_date")
                        )
                        if time_or_day_changed:
                            target_start = fields.get("start_time", cur_slot["start_str"])
                            target_dur = int(fields.get("duration_min", cur_slot["duration_min"]))
                            target_dow = fields["day_of_week"] if "day_of_week" in fields else cur_slot.get("day_of_week")
                            target_sdate = fields["specific_date"] if "specific_date" in fields else cur_slot.get("specific_date")
                            cplan = sp.plan_cascade_shift(
                                sid,
                                target_start,
                                target_dur,
                                plan_name=plan,
                                day_of_week=target_dow,
                                specific_date=target_sdate,
                            )
                            if cplan["shifts"]:
                                print_colored(
                                    f"\n[!] Time change overlaps {len(cplan['shifts'])} following slot(s):",
                                    COLORS.YELLOW,
                                    bold=True,
                                )
                                for sh in cplan["shifts"]:
                                    tag = " [FIXED]" if sh["is_fixed"] else ""
                                    gap_s = f" (keeps {sh['gap_min']}m gap)" if sh["gap_min"] else ""
                                    print(
                                        f"  #{sh['id']:<3} {sh['session_type']:<8} "
                                        f"{sh['old_start']}–{sh['old_end']} → {sh['new_start']}–{sh['new_end']}"
                                        f"{gap_s}{tag}"
                                    )
                                for b in cplan["blockers"]:
                                    print_colored(f"  ⚠ {b}", COLORS.RED)
                                if input("Apply smart cascade shift? (y/N): ").strip().lower() != "y":
                                    print_colored("[i] Update cancelled (no slots changed).", COLORS.YELLOW)
                                    continue
                                cascade_shifts = cplan["shifts"]

                        try:
                            if cascade_shifts:
                                sp.update_slot(sid, allow_overlap=True, **fields)
                                moved = sp.apply_cascade_shift(cascade_shifts)
                                print_colored(f"[✓] Cascaded {moved} slot(s).", COLORS.CYAN)
                            else:
                                sp.update_slot(sid, **fields)
                            new_slot = next(
                                (s for s in sp.list_slots(plan_name=plan, include_inactive=True) if s["id"] == sid),
                                None,
                            )
                            if new_slot:
                                diff_fields = [
                                    ("Day", "day_label"),
                                    ("Start", "start_str"),
                                    ("Duration", "duration_min"),
                                    ("End", "end_str"),
                                    ("Type", "session_type"),
                                    ("ShortBrk", "short_break_min"),
                                    ("LongBrk", "long_break_min"),
                                    ("Syllabus", "syllabus_display"),
                                    ("Paper", "paper_display"),
                                    ("Subject", "subject_display"),
                                    ("Code", "syllabus_code"),
                                    ("Chapter", "chapter_display"),
                                    ("Title", "title"),
                                    ("Task", "task_display"),
                                ]
                                min_keys = {"duration_min", "short_break_min", "long_break_min"}
                                changes = []
                                for label, key in diff_fields:
                                    old_val = cur_slot.get(key)
                                    new_val = new_slot.get(key)
                                    if old_val != new_val:
                                        old_s = f"{old_val}m" if key in min_keys and old_val is not None else (old_val or "(none)")
                                        new_s = f"{new_val}m" if key in min_keys and new_val is not None else (new_val or "(none)")
                                        changes.append(f"  {label:<9}: {old_s} → {new_s}")
                                if changes:
                                    print_colored(f"[✓] Updated slot #{sid}:", COLORS.GREEN)
                                    for line in changes:
                                        print_colored(line, COLORS.CYAN)
                                else:
                                    print_colored(f"[i] No changes made to slot #{sid} (values unchanged).", COLORS.YELLOW)
                            else:
                                print_colored(f"[✓] Updated slot #{sid}.", COLORS.GREEN)
                        except ValueError as e:
                            print_colored(f"[!] {e}", COLORS.RED)
                    else:
                        print_colored("[i] No changes made.", COLORS.YELLOW)

            elif ch == '6':
                print(f"\n1. Toggle Autoload (currently {'ON' if enabled else 'OFF'})")
                print(f"2. Switch/create plan (currently '{plan}', available: {', '.join(sp.list_plans())})")
                sub = input("Choose [1/2]: ").strip()
                if sub == '1':
                    set_setting("pomodoro_timetable_enabled", not enabled)
                    print_colored(f"[✓] Timetable autoload is now {'ON' if not enabled else 'OFF'}.", COLORS.GREEN)
                elif sub == '2':
                    new_p = input("Plan name: ").strip()
                    if new_p:
                        set_setting("pomodoro_timetable_plan", new_p)
                        print_colored(f"[✓] Active plan set to '{new_p}'.", COLORS.GREEN)

            elif ch == '7':
                mode = input(f"1. Full backup (ALL plans)   2. Current plan ('{plan}')  [1]: ").strip() or "1"
                target = None if mode == "1" else plan
                default_path = sp.get_default_export_path(plan_name=target)
                path = input(f"Save to file [{default_path}]: ").strip() or default_path
                try:
                    cnt = sp.export_timetable(path, plan_name=target)
                    print_colored(f"[✓] Exported {cnt} slot(s) to {path}", COLORS.GREEN)
                except Exception as e:
                    print_colored(f"[!] Export failed: {e}", COLORS.RED)

            elif ch == '8':
                path = input("JSON path (bare name searches exports/study_timetable/): ").strip()
                if not path:
                    continue
                replace = input("Replace existing slots in imported plan(s)? (y/N): ").strip().lower() == 'y'
                try:
                    res = sp.import_timetable(path, replace=replace)
                    for it in res.get("imported_items", []):
                        parts = [x for x in (it.get("paper_name"), it.get("subject_name")) if x]
                        code_s = f" [{it['syllabus_code']}]" if it.get("syllabus_code") else ""
                        task_s = f" | Task: {it['task_title']}" if it.get("task_title") else ""
                        brk_s = ""
                        if it.get("long_break_min"):
                            brk_s = f" | +{int(it['long_break_min'])}m LB"
                        elif it.get("short_break_min"):
                            brk_s = f" | +{int(it['short_break_min'])}m SB"
                        print(f"  + #{it['id']:<3} [{it['plan_name']}] {it['day']:<9} {it['start_time']} ({it['duration_min']}m) | {' · '.join(parts)}{code_s}{task_s}{brk_s}")
                    for sk in res.get("skipped_items", []):
                        print_colored(f"  - [SKIP] [{sk['plan_name']}] {sk['day']} {sk['start_time']} ({sk['subject_name']}): {sk['reason']}", COLORS.YELLOW)
                    print_colored(
                        f"[✓] Imported {res['imported']} slot(s) across {', '.join(res['plans'])} "
                        f"(skipped {res['skipped']} overlapping).",
                        COLORS.GREEN,
                    )
                except Exception as e:
                    print_colored(f"[!] Import failed: {e}", COLORS.RED)

    def launch_web_server_with_signals():
        global web_server_process

        # Start web server as a subprocess (inherit stdout/stderr)
        web_server_process = subprocess.Popen(
            [sys.executable, "-m", "lecture_manager.web"],
            stdout=None,
            stderr=None,
            stdin=subprocess.DEVNULL
        )

        print_colored(f"[i] Web server started (PID {web_server_process.pid})", COLORS.GREEN)
        print_colored("[i] Press Ctrl+C to stop the web server only.", COLORS.BLUE)

        # Define a custom SIGINT handler
        def sigint_handler(sig, frame):
            global web_server_process
            if web_server_process and web_server_process.poll() is None:
                print_colored("\n[!] Stopping web server...", COLORS.YELLOW)
                web_server_process.terminate()
                web_server_process.wait()
                web_server_process = None
                print_colored("[✓] Web server stopped. Returning to menu.", COLORS.GREEN)
                # Raise KeyboardInterrupt to break out of the wait loop
                raise KeyboardInterrupt

        # Set the handler
        original_handler = signal.signal(signal.SIGINT, sigint_handler)

        try:
            # Wait for the web server to exit (normally or by our handler)
            web_server_process.wait()
        except KeyboardInterrupt:
            # Our handler raised this to break out of wait
            pass
        finally:
            # Restore original handler
            signal.signal(signal.SIGINT, original_handler)
            # If web server is still running (shouldn't happen), kill it
            if web_server_process and web_server_process.poll() is None:
                web_server_process.terminate()
                web_server_process.wait()
            web_server_process = None

    def kill_pomodoro():
        global pomodoro_process
        if pomodoro_process and pomodoro_process.poll() is None:
            print_colored("[i] Stopping Pomodoro...", COLORS.BLUE)
            pomodoro_process.terminate()
            pomodoro_process.wait()
            pomodoro_process = None

    # Zoom link extractor
    def zoom_extractor_launcher():
        from .zoom_utils import interactive_zoom_extractor
        interactive_zoom_extractor()

    # ----- Define all sub‑menus with icons -----
    menus = {
        '1': [
            ("➕ Add new lecture", add_lecture),
            ("👁️ View all lectures", view_all),
            ("🔍 View a single lecture", view_one),
            ("✏️ Update a lecture", update_lecture),
            ("🗑️ Delete a lecture", delete_lecture),
            ("🔎 Search lectures", search_lectures),
            ("📤 Export / Import lectures (CSV, JSON)", export_import_submenu),
        ],
        '2': [
            ("⬇️ Download a video (from existing record)", download_existing),
            ("🔗 Show YouTube embed link", show_embed_link),
            ("🔄 Refresh video titles from YouTube", refresh_titles),
            ("▶️ Play a video (local file)", play_video),
            ("🍪 Refresh YouTube cookies", refresh_cookies),
        ],
        '3': [
            ("📂 Move/rename a video manually", move_video_interactive),
            ("🗑️ Delete a video (move to trash)", delete_video_to_trash),
            ("↩️ Restore from trash", restore_from_trash),
            ("🧹 Empty trash", empty_trash),
            ("📊 Tally database with video files", tally_db_with_files),
            ("🔎 Scan for duplicate video files", scan_duplicates),
            ("✅ Auto-resolve duplicate video files", resolve_duplicates),
            ("☁️ Storage Manager (local / cloud-only)", storage_manager_menu),
        ],
        '4': [
            ("⚙️ Edit database configuration", edit_config),
            ("🎛️ App Configuration Manager (Identity, Pomodoro, Defaults)", lambda: __import__('lecture_manager.app_config', fromlist=['config_menu']).config_menu()),
        ],
        '5': [
            ("🌐 Start web interface", lambda: run_web_server(
                host=__import__('lecture_manager.app_config', fromlist=['get_setting']).get_setting('web_host', '0.0.0.0'),
                port=__import__('lecture_manager.app_config', fromlist=['get_setting']).get_setting('web_port', 5000),
                debug=__import__('lecture_manager.app_config', fromlist=['get_setting']).get_setting('web_debug', WEB_DEBUG),
            )),
            ("📈 Show library dashboard", show_dashboard),
        ],
        '6': [
            ("📘 Facebook", facebook_menu),
        ],
        '7': [
            ("☁️ Upload video to YouTube (unlisted)", upload_single_video),
            ("🔐 Sync YouTube OAuth token to database", sync_oauth_token),
            ("🔄 Refresh YouTube OAuth token (full scopes)", refresh_youtube_token_wrapper),
            ("📦 Batch upload missing mirrors", lambda: batch_upload_missing_mirrors(auto_confirm=True)),
            ("🔄 Update YouTube titles", batch_update_youtube_titles),
        ],
        '8': [
            ("❓ Question Bank", unified_question_menu),
            ("📰 Instapaper", instapaper_menu),
            ("⏱️ Pomodoro Timer", pomodoro_launcher),
            ("📅 Study Timetable", study_timetable_menu),
            ("📦 Pomodoro Import/Export (CLI)", pomodoro_io_menu),
            ("🔗 Zoom Link Extractor", zoom_extractor_launcher),
        ],
        '9': [
            ("📚 Syllabus Setup (papers & subjects)", syllabus_menu),
        ],
        '10': [
            ("📱 SIM Details Manager", sim_menu),
            ("✉️ Email Manager", email_menu),
        ],
    }

    # ----- Helper to display a sub‑menu -----
    def show_submenu(category_key):
        items = menus[category_key]
        category_names = {
            '1': "📚 LECTURE MANAGEMENT",
            '2': "🎬 YOUTUBE LOCAL OPERATIONS",
            '3': "📁 FILE SYSTEM & MAINTENANCE",
            '4': "⚙️ SYSTEM CONFIGURATION",
            '5': "🌐 WEB & DASHBOARD",
            '6': "📘 FACEBOOK",
            '7': "☁️ YOUTUBE UPLOAD & MIRROR MANAGEMENT",
            '8': "🧰 EXTERNAL TOOLS",
            '9': "📚 SYLLABUS SETUP",
            '10': "📱 SIM & EMAIL MANAGEMENT",
        }

        # Single-item category → invoke directly, skip the pointless submenu
        if len(items) == 1:
            items[0][1]()
            input("\nPress Enter to continue...")
            return

        while True:
            print("\n" + "─" * 50)
            print_colored(f"  {category_names[category_key]}", COLORS.CYAN, bold=True)
            print("─" * 50)
            for i, (label, _) in enumerate(items, start=1):
                print(f"  {i}. {label}")
            print("  0. 🔙 Back to main menu")
            print("─" * 50)

            choice = input(color_text("Choose an option: ", COLORS.MAGENTA)).strip()
            if choice == '0':
                return
            if choice.isdigit():
                idx = int(choice) - 1
                if 0 <= idx < len(items):
                    items[idx][1]()
                    if items[idx][1] is not pomodoro_launcher:
                        input("\nPress Enter to continue...")
                else:
                    print_colored("[!] Invalid option.", COLORS.RED)
                    input("\nPress Enter to continue...")
            else:
                print_colored("[!] Please enter a number.", COLORS.RED)
                input("\nPress Enter to continue...")

    # ----- Main loop (with Ctrl+C handling) -----
    while True:
        show_banner()
        print("  " + color_text("MAIN MENU", COLORS.YELLOW, bold=True))
        print("  " + "─" * 40)
        print("  1. 📚 Lecture Management")
        print("  2. 🎬 YouTube Local Operations")
        print("  3. 📁 File System & Maintenance")
        print("  4. ⚙️ System Configuration")
        print("  5. 🌐 Web & Dashboard")
        print("  6. 📘 Facebook")
        print("  7. ☁️ YouTube Upload & Mirror Management")
        print("  8. 🧰 External Tools")
        print("  9. 📚 Syllabus Setup (papers & subjects)")
        print(" 10. 📱 SIM & Email Management")
        print("  0. 🚪 Exit")
        print("  " + "─" * 40)

        try:
            choice = input(color_text("Choose a category (0-10): ", COLORS.MAGENTA)).strip()
            if choice == '0':
                kill_pomodoro()
                print_colored("\nGoodbye! Have a great day! 👋", COLORS.CYAN)
                break
            if choice in menus:
                show_submenu(choice)
            else:
                print_colored("[!] Invalid category.", COLORS.RED)
                input("\nPress Enter to continue...")
        except KeyboardInterrupt:
            # Ctrl+C pressed at the main menu – exit everything
            print_colored("\n[!] Exiting...", COLORS.YELLOW)
            kill_pomodoro()
            break

if __name__ == "__main__":
    main()
