import os
import pickle
import sys
import re
import time
from datetime import datetime
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError
from .db import get_connection, TABLE_NAME
from .utils import print_colored, COLORS, get_file_path_for_record, color_text
from .constants import DISPLAY_SEPARATOR

try:
    from tqdm import tqdm
    HAS_TQDM = True
except ImportError:
    HAS_TQDM = False
    print_colored("[i] Install 'tqdm' for a better progress bar: pip install tqdm", COLORS.YELLOW)

SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl"
 ]
TOKEN_PICKLE = "youtube_token.pickle"
CLIENT_SECRETS = "client_secrets.json"

def normalize_syllabus_for_matching(syllabus):
    """
    Remove leading zeros from each dot-separated part.
    Example: '09.02.12-2' -> '9.2.12-2'
    Also handles cases without suffix.
    """
    if not syllabus:
        return syllabus
    parts = syllabus.split('.')
    normalized_parts = []
    suffix = ''
    for part in parts:
        if '-' in part:
            main, dash = part.split('-', 1)
            main_stripped = main.lstrip('0') or '0'
            normalized_parts.append(main_stripped)
            suffix = '-' + dash
        else:
            main_stripped = part.lstrip('0') or '0'
            normalized_parts.append(main_stripped)
    return '.'.join(normalized_parts) + suffix

# ---------- Database helpers for OAuth credentials ----------
def _get_oauth_from_db():
    """Retrieve token_data and client_secrets from DB."""
    try:
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT token_data, client_secrets FROM oauth_credentials WHERE id = 1")
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        if row:
            return row['token_data'], row['client_secrets']
    except Exception as e:
        print_colored(f"[!] Failed to read OAuth credentials from DB: {e}", COLORS.RED)
    return None, None

def _save_oauth_to_db(token_data, client_secrets=None):
    """Save token_data and optionally client_secrets to DB."""
    try:
        conn = get_connection()
        cursor = conn.cursor()
        if client_secrets is not None:
            cursor.execute("""
                REPLACE INTO oauth_credentials (id, token_data, client_secrets, last_refresh)
                VALUES (1, %s, %s, NOW())
            """, (token_data, client_secrets))
        else:
            cursor.execute("""
                REPLACE INTO oauth_credentials (id, token_data, last_refresh)
                VALUES (1, %s, NOW())
            """, (token_data,))
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print_colored(f"[!] Failed to save OAuth credentials to DB: {e}", COLORS.RED)
        return False

# ---------- OAuth service ----------
def _get_authenticated_service(force=False):
    """
    Get authenticated YouTube service.
    Tries local token file, then DB, then runs OAuth flow.
    Always saves to DB after loading/creating.
    """
    credentials = None
    token_loaded_from = None

    # Ensure client_secrets.json exists (same as before)
    if not os.path.exists(CLIENT_SECRETS):
        # ... (keep your existing code to restore from DB) ...
        pass

    # -------- Load token from local file --------
    if not force and os.path.exists(TOKEN_PICKLE):
        try:
            with open(TOKEN_PICKLE, "rb") as token:
                credentials = pickle.load(token)
            token_loaded_from = "local file"
            print_colored("[i] Loaded token from local file.", COLORS.BLUE)
        except Exception as e:
            print_colored(f"[i] Failed to load local token: {e}", COLORS.YELLOW)

    # -------- If no valid credentials, try DB --------
    if not force and (not credentials or not credentials.valid):
        token_data_from_db, _ = _get_oauth_from_db()
        if token_data_from_db:
            try:
                credentials = pickle.loads(token_data_from_db)
                token_loaded_from = "database"
                print_colored("[i] Loaded token from database.", COLORS.BLUE)
                # Write to local file for next time
                with open(TOKEN_PICKLE, "wb") as token:
                    pickle.dump(credentials, token)
            except Exception as e:
                print_colored(f"[i] Failed to load token from DB: {e}", COLORS.YELLOW)

    # -------- Auto‑refresh if expired --------
    if credentials and not credentials.valid and credentials.refresh_token:
        try:
            from google.auth.transport.requests import Request
            print_colored("[i] Token expired – refreshing automatically...", COLORS.BLUE)
            credentials.refresh(Request())
            token_loaded_from = "refreshed"
            # Save refreshed token to file and DB
            with open(TOKEN_PICKLE, "wb") as token:
                pickle.dump(credentials, token)
            token_data = pickle.dumps(credentials)
            secrets_content = None
            if os.path.exists(CLIENT_SECRETS):
                with open(CLIENT_SECRETS, 'r') as f:
                    secrets_content = f.read()
            _save_oauth_to_db(token_data, secrets_content)
            print_colored("[✓] Token refreshed and saved.", COLORS.GREEN)
        except Exception as e:
            print_colored(f"[i] Refresh failed: {e}", COLORS.YELLOW)
            credentials = None   # fall back to OAuth flow

    # -------- If still no valid credentials, run OAuth flow --------
    if force or not credentials or not credentials.valid:
        print_colored("[i] Running OAuth flow... (browser will open)", COLORS.BLUE)
        flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRETS, SCOPES)
        # Ensure offline access to get a refresh token
        flow.oauth2session.scope = SCOPES
        credentials = flow.run_local_server(port=0)
        token_loaded_from = "OAuth flow"
        # Save to local file
        with open(TOKEN_PICKLE, "wb") as token:
            pickle.dump(credentials, token)
        print_colored(f"[✓] Token saved to {TOKEN_PICKLE}", COLORS.GREEN)

    # -------- Always save to database --------
    if credentials and credentials.valid:
        token_data = pickle.dumps(credentials)
        secrets_content = None
        if os.path.exists(CLIENT_SECRETS):
            with open(CLIENT_SECRETS, 'r') as f:
                secrets_content = f.read()
        if token_loaded_from != "database":
            _save_oauth_to_db(token_data, secrets_content)
            print_colored("[✓] Token saved to database.", COLORS.GREEN)
        else:
            if secrets_content:
                _save_oauth_to_db(token_data, secrets_content)

    return build("youtube", "v3", credentials=credentials)

def refresh_youtube_token():
    """
    Force‑refresh YouTube OAuth token with full scopes.
    Deletes local and database tokens, runs OAuth flow, saves new token.
    """
    import os
    import pickle
    from google_auth_oauthlib.flow import InstalledAppFlow
    from .db import get_connection

    print_colored("[i] Refreshing YouTube OAuth token...", COLORS.BLUE)

    # 1. Delete local token file
    token_file = "youtube_token.pickle"
    if os.path.exists(token_file):
        os.remove(token_file)
        print_colored("[✓] Deleted local token file.", COLORS.GREEN)

    # 2. Delete database token
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM oauth_credentials WHERE id = 1")
        conn.commit()
        cursor.close()
        conn.close()
        print_colored("[✓] Deleted database token.", COLORS.GREEN)
    except Exception as e:
        print_colored(f"[!] Could not delete database token: {e}", COLORS.RED)

    # 3. Run OAuth flow with full scopes
    SCOPES = [
        "https://www.googleapis.com/auth/youtube",
        "https://www.googleapis.com/auth/youtube.force-ssl"
    ]
    try:
        flow = InstalledAppFlow.from_client_secrets_file("client_secrets.json", SCOPES)
        credentials = flow.run_local_server(port=0)
        print_colored("[✓] OAuth flow completed.", COLORS.GREEN)
    except FileNotFoundError:
        print_colored("[!] client_secrets.json not found. Please run option 28 first.", COLORS.RED)
        return
    except Exception as e:
        print_colored(f"[!] OAuth flow failed: {e}", COLORS.RED)
        return

    # 4. Save new token to local file
    try:
        with open(token_file, "wb") as f:
            pickle.dump(credentials, f)
        print_colored(f"[✓] New token saved to {token_file}", COLORS.GREEN)
    except Exception as e:
        print_colored(f"[!] Failed to save local token: {e}", COLORS.RED)

    # 5. Save to database
    try:
        token_data = pickle.dumps(credentials)
        secrets_content = None
        if os.path.exists("client_secrets.json"):
            with open("client_secrets.json", "r") as f:
                secrets_content = f.read()
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            REPLACE INTO oauth_credentials (id, token_data, client_secrets, last_refresh)
            VALUES (1, %s, %s, NOW())
        """, (token_data, secrets_content))
        conn.commit()
        cursor.close()
        conn.close()
        print_colored("[✓] New token saved to database.", COLORS.GREEN)
    except Exception as e:
        print_colored(f"[!] Failed to save database token: {e}", COLORS.RED)

    # 6. Test token
    try:
        from googleapiclient.discovery import build
        youtube = build("youtube", "v3", credentials=credentials)
        # Simple test: list channels
        youtube.channels().list(part="id", mine=True).execute()
        print_colored("[✓] Token is valid and working.", COLORS.GREEN)
    except Exception as e:
        print_colored(f"[!] Token test failed: {e}", COLORS.RED)

    print_colored("[i] Token refresh complete. You can now run batch updates or uploads.", COLORS.BLUE)

def extract_syllabus_from_title(title):
    pattern = r'\b(\d{1,2}\.\d{1,2}\.\d{1,2}(?:-\d+)?)\b'
    match = re.search(pattern, title)
    if match:
        return match.group(1)
    return None

def display_comparison(db_record, youtube_video):
    print("\n" + "═" * 70)
    print_colored("  COMPARISON: Database Record vs YouTube Video", COLORS.CYAN, bold=True)
    print("═" * 70)

    print(f"\n{color_text('📚 DATABASE RECORD:', COLORS.BLUE, bold=True)}")
    print(f"  Syllabus ID : {db_record.get('syllabus_id', 'N/A')}")
    print(f"  Subject     : {db_record.get('subject', 'N/A')}")
    print(f"  Chapter     : {db_record.get('chapter', 'N/A')[:50]}...")
    print(f"  Lecturer    : {db_record.get('lecturer', 'N/A')}")
    print(f"  Date        : {db_record.get('nepali_date', 'N/A')} {db_record.get('time', '')}")
    print(f"  Video ID    : {db_record.get('video_id', 'N/A')}")

    print(f"\n{color_text('▶️  YOUTUBE VIDEO:', COLORS.GREEN, bold=True)}")
    print(f"  Video ID    : {youtube_video['id']}")
    print(f"  Title       : {youtube_video['title'][:80]}...")
    print(f"  Published   : {youtube_video.get('publishedAt', 'N/A')}")
    print(f"  URL         : https://youtu.be/{youtube_video['id']}")

    print("\n" + "─" * 70)
    print_colored("  MATCH ANALYSIS", COLORS.YELLOW, bold=True)
    print("─" * 70)

    db_syllabus = db_record.get('syllabus_id', '')
    db_subject = db_record.get('subject', '')
    db_chapter = db_record.get('chapter', '')
    video_title = youtube_video['title'].lower()
    video_syllabus = extract_syllabus_from_title(youtube_video['title']) or ''

    matches = []

    # ---- Flexible syllabus match ----
    if db_syllabus:
        if db_syllabus in youtube_video['title']:
            matches.append(f"✅ Syllabus ID '{db_syllabus}' found in title")
        elif normalize_syllabus_for_matching(db_syllabus) == normalize_syllabus_for_matching(video_syllabus):
            matches.append(f"✅ Syllabus ID '{db_syllabus}' matches (normalized) in title")
        else:
            matches.append(f"⚠️  Syllabus ID '{db_syllabus}' NOT found in title")

    if db_subject and db_subject.lower() in video_title:
        matches.append(f"✅ Subject '{db_subject}' found in title")
    elif db_subject:
        matches.append(f"⚠️  Subject '{db_subject}' NOT found in title")

    if db_chapter and db_chapter.lower() in video_title:
        matches.append(f"✅ Chapter found in title")
    elif db_chapter:
        matches.append(f"⚠️  Chapter NOT found in title")

    for match in matches:
        print(f"  {match}")

    score = sum(10 for m in matches if m.startswith('✅'))
    print(f"\n  {color_text(f'Match Score: {score}/30', COLORS.CYAN, bold=True)}")

    if score >= 20:
        print_colored("  → High confidence match (likely correct)", COLORS.GREEN)
    elif score >= 10:
        print_colored("  → Medium confidence match (check carefully)", COLORS.YELLOW)
    else:
        print_colored("  → Low confidence match (probably wrong)", COLORS.RED)

def scan_and_match_youtube_videos(interactive=True):
    youtube = _get_authenticated_service(force=False)
    if not youtube:
        print_colored("[!] Authentication failed.", COLORS.RED)
        return

    print_colored("[i] Fetching your uploaded videos via playlist...", COLORS.BLUE)

    # 1. Get the "uploads" playlist ID for the authenticated user
    channels_response = youtube.channels().list(
        part="contentDetails",
        mine=True
    ).execute()
    try:
        uploads_playlist_id = channels_response['items'][0]['contentDetails']['relatedPlaylists']['uploads']
    except (KeyError, IndexError):
        print_colored("[!] Could not retrieve uploads playlist ID.", COLORS.RED)
        return

    # 2. List all videos in that playlist (max 50 per page, but you can increase)
    videos = []
    next_page_token = None
    while True:
        request = youtube.playlistItems().list(
            part="snippet",
            playlistId=uploads_playlist_id,
            maxResults=50,
            pageToken=next_page_token
        )
        response = request.execute()
        for item in response.get('items', []):
            snippet = item['snippet']
            title = snippet['title']
            video_id = snippet['resourceId']['videoId']
            published_at = snippet['publishedAt']
            # Extract syllabus and date using your existing helper functions
            syllabus = extract_syllabus_from_title(title)
            date_match = re.search(r'(\d{4}-\d{2}-\d{2})', title)
            date = date_match.group(1) if date_match else None

            videos.append({
                'id': video_id,
                'title': title,
                'description': snippet.get('description', ''),
                'publishedAt': published_at,
                'syllabus': syllabus,
                'date': date
            })
        next_page_token = response.get('nextPageToken')
        if not next_page_token:
            break

    print_colored(f"[i] Found {len(videos)} videos in your channel.", COLORS.BLUE)

    # Build an index by normalized syllabus (and also original for display)
    videos_by_norm_syllabus = {}
    for vid in videos:
        if vid['syllabus']:
            norm = normalize_syllabus_for_matching(vid['syllabus'])
            videos_by_norm_syllabus.setdefault(norm, []).append(vid)

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE mirror_video_id IS NULL OR mirror_video_id = ''")
    records = cursor.fetchall()
    cursor.close()
    conn.close()

    if not records:
        print_colored("[i] No records without a mirror ID. All linked!", COLORS.GREEN)
        return

    print_colored(f"[i] Found {len(records)} records without a mirror ID.", COLORS.BLUE)

    auto_matched = 0
    manual_review = []

    # First pass: exact or normalized syllabus match + date
    for rec in records:
        syllabus = rec.get('syllabus_id', '').strip()
        if not syllabus:
            continue

        norm_syll = normalize_syllabus_for_matching(syllabus)
        # Try to find videos with same normalized syllabus
        candidate_vids = videos_by_norm_syllabus.get(norm_syll, [])
        if candidate_vids:
            best_vid = None
            best_score = 0
            rec_date = rec.get('nepali_date', '').strip()
            for vid in candidate_vids:
                score = 10  # base for normalized syllabus match
                # Date bonus
                if rec_date and vid.get('date') == rec_date:
                    score += 20
                elif rec_date and vid.get('date') and rec_date in vid.get('date', ''):
                    score += 10
                if score > best_score:
                    best_score = score
                    best_vid = vid

            if best_vid:
                vid_id = best_vid['id']
                # Check if already used as mirror
                conn = get_connection()
                cursor = conn.cursor(dictionary=True)
                cursor.execute("""
                    SELECT id FROM youtube_lectures
                    WHERE mirror_video_id = %s AND video_id != %s
                """, (vid_id, rec['video_id']))
                existing = cursor.fetchone()
                cursor.close()
                conn.close()

                if existing:
                    print_colored(f"  ⚠️ Skipping {syllabus} → {vid_id} (already used by another record)", COLORS.YELLOW)
                    continue

                print_colored(f"  ✅ Auto-matched: {syllabus} → {vid_id} (date: {best_vid.get('date', 'unknown')})", COLORS.GREEN)
                conn = get_connection()
                cursor = conn.cursor()
                cursor.execute(f"""
                    UPDATE {TABLE_NAME}
                    SET mirror_video_id = %s, youtube_upload_id = %s, youtube_upload_status = 'uploaded'
                    WHERE video_id = %s
                """, (vid_id, vid_id, rec['video_id']))
                conn.commit()
                cursor.close()
                conn.close()
                auto_matched += 1
            else:
                manual_review.append(rec)
        else:
            manual_review.append(rec)

    print_colored(f"\n✅ Auto-matched {auto_matched} records by syllabus ID + date (with normalization).", COLORS.GREEN)

    # Second pass: manual review with ranked candidates (date-aware + normalized syllabus)
    if manual_review and interactive:
        print_colored(f"\n[i] {len(manual_review)} records need manual review.", COLORS.YELLOW)
        print_colored("[i] Candidates are scored by: syllabus ID (10pts), date match (20pts), subject (5pts), lecturer (3pts).", COLORS.BLUE)
        print_colored("[i] Syllabus matching is now flexible (leading zeros ignored).\n", COLORS.BLUE)

        for rec in manual_review:
            syllabus = rec.get('syllabus_id', '')
            subject = rec.get('subject', '')
            lecturer = rec.get('lecturer', '')
            chapter = rec.get('chapter', '')
            rec_date = rec.get('nepali_date', '')

            # Score candidates
            scored = []
            for vid in videos:
                title_lower = vid['title'].lower()
                score = 0
                # Check syllabus with normalization
                vid_syll = vid.get('syllabus', '')
                if syllabus:
                    if syllabus in vid['title']:
                        score += 10
                    elif normalize_syllabus_for_matching(syllabus) == normalize_syllabus_for_matching(vid_syll):
                        score += 10  # same as exact match
                # Date match
                if rec_date and vid.get('date') == rec_date:
                    score += 20
                elif rec_date and vid.get('date') and rec_date in vid.get('date', ''):
                    score += 10
                if subject and subject.lower() in title_lower:
                    score += 5
                if lecturer and lecturer.lower() in title_lower:
                    score += 3
                if chapter and chapter.lower() in title_lower:
                    score += 2
                if score > 0:
                    scored.append((score, vid))

            if not scored:
                print_colored(f"\n📌 No candidates found for {syllabus} - {subject}", COLORS.YELLOW)
                continue

            scored.sort(reverse=True, key=lambda x: x[0])
            top_candidates = scored[:5]

            print("\n" + "═" * 70)
            print_colored(f"  RECORD: {syllabus} - {subject}", COLORS.CYAN, bold=True)
            print(f"  Lecturer: {lecturer}")
            print(f"  Chapter : {chapter[:60]}...")
            print(f"  Date    : {rec_date}")
            print("─" * 70)
            print_colored("  TOP CANDIDATES:", COLORS.YELLOW, bold=True)
            for i, (score, vid) in enumerate(top_candidates, 1):
                date_info = f" | Date: {vid.get('date', 'unknown')}"
                print(f"  {i}. Score: {score:2d}  |  {vid['title'][:65]}...{date_info[:20]}")
                print(f"     ID: {vid['id']}  |  Published: {vid['publishedAt'][:10]}")
            print("─" * 70)
            print("  Options: (1-5) to pick, 's' to skip, 'a' to abort all")
            choice = input(color_text("  Your choice: ", COLORS.MAGENTA)).strip().lower()

            if choice == 'a':
                print_colored("Aborting scan.", COLORS.YELLOW)
                break
            if choice == 's':
                continue
            if choice.isdigit() and 1 <= int(choice) <= len(top_candidates):
                idx = int(choice) - 1
                vid = top_candidates[idx][1]
                print_colored("\n[i] Final confirmation:", COLORS.BLUE)
                display_comparison(rec, vid)
                confirm = input(color_text("  Link to this video? (y/n): ", COLORS.MAGENTA)).strip().lower()
                if confirm == 'y':
                    conn = get_connection()
                    cursor = conn.cursor()
                    cursor.execute(f"""
                        UPDATE {TABLE_NAME}
                        SET mirror_video_id = %s, youtube_upload_id = %s, youtube_upload_status = 'uploaded'
                        WHERE video_id = %s
                    """, (vid['id'], vid['id'], rec['video_id']))
                    conn.commit()
                    cursor.close()
                    conn.close()
                    print_colored("  ✅ Updated.", COLORS.GREEN)
                    auto_matched += 1
                else:
                    print_colored("  Skipped.", COLORS.YELLOW)
            else:
                print_colored("Invalid choice. Skipping.", COLORS.YELLOW)

    print_colored(f"\n✅ Total matched: {auto_matched} records.", COLORS.GREEN)


def batch_upload_missing_mirrors(privacy="private", dry_run=False, delay=3, auto_confirm=False):
    """
    Upload all records with empty mirror_video_id.
    If auto_confirm=True, skip per-video prompts (only ask once at start).
    """
    from .db import get_connection, TABLE_NAME
    from .utils import print_colored, COLORS, get_file_path_for_record
    import time

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"""
        SELECT * FROM {TABLE_NAME}
        WHERE (mirror_video_id IS NULL OR mirror_video_id = '')
          AND (youtube_upload_status IS NULL OR youtube_upload_status != 'uploaded')
        ORDER BY id
    """)
    records = cursor.fetchall()
    cursor.close()
    conn.close()

    if not records:
        print_colored("✅ No records without a mirror ID.", COLORS.GREEN)
        return

    print_colored(f"📌 Found {len(records)} records to process.", COLORS.BLUE)

    if dry_run:
        print("\n🔍 DRY RUN – these records would be processed:")
        for rec in records:
            print(f"  ID: {rec['id']} | Syllabus: {rec['syllabus_id']} | Video: {rec['video_id']}")
        return

    # ---- Ask once if not auto_confirm ----
    if not auto_confirm:
        confirm = input(color_text(f"Upload {len(records)} videos without further prompts? (y/n): ", COLORS.MAGENTA)).strip().lower()
        if confirm != 'y':
            print_colored("Cancelled.", COLORS.YELLOW)
            return

    success = 0
    failed = 0
    skipped = 0

    for idx, rec in enumerate(records, 1):
        print(f"\n[{idx}/{len(records)}] Processing {rec['syllabus_id']} (video: {rec['video_id']})")

        file_path = get_file_path_for_record(rec)
        if not file_path or not os.path.exists(file_path):
            print_colored("  ⚠️ File not found – skipping", COLORS.YELLOW)
            skipped += 1
            continue

        print_colored(f"  📁 File: {os.path.basename(file_path)}", COLORS.BLUE)
        print_colored(f"  ⏳ Uploading... (privacy: {privacy})", COLORS.BLUE)

        try:
            # Pass interactive=False to skip prompts
            success_flag, msg, vid = upload_video_to_youtube(
                rec,
                privacy_status=privacy,
                interactive=False          # No per-video prompt
            )
            if success_flag:
                print_colored(f"  ✅ {msg}", COLORS.GREEN)
                success += 1
            else:
                print_colored(f"  ❌ {msg}", COLORS.RED)
                failed += 1
        except Exception as e:
            print_colored(f"  ❌ Exception: {e}", COLORS.RED)
            failed += 1

        time.sleep(delay)

    print("\n" + "═" * 50)
    print_colored("  BATCH UPLOAD COMPLETE", COLORS.CYAN, bold=True)
    print(f"  ✅ Success: {success}")
    print(f"  ❌ Failed : {failed}")
    print(f"  ⏭️ Skipped: {skipped}")
    print("═" * 50)

import json
from googleapiclient.errors import HttpError

class QuotaExceededError(Exception):
    pass

def update_youtube_title(youtube_upload_id, new_title, retries=3):
    """
    Update the title of an existing YouTube video.
    Raises QuotaExceededError if daily quota is exhausted.
    Returns (success, message).
    """
    youtube = _get_authenticated_service()
    if not youtube:
        return False, "Authentication failed."

    for attempt in range(retries):
        try:
            # 1. Get current video metadata
            request = youtube.videos().list(part="snippet,status", id=youtube_upload_id)
            response = request.execute()
            if not response.get('items'):
                return False, f"Video {youtube_upload_id} not found."

            video = response['items'][0]
            current_title = video['snippet']['title']

            # 2. Skip if title already matches
            if current_title == new_title:
                return True, "Title already up-to-date."

            # 3. Update title
            video['snippet']['title'] = new_title
            update_request = youtube.videos().update(part="snippet,status", body=video)
            update_request.execute()
            return True, "Title updated successfully."

        except HttpError as e:
            # Check for quota exceeded
            if e.resp.status == 403:
                error_content = e.content.decode()
                if 'quotaExceeded' in error_content:
                    raise QuotaExceededError("YouTube quota exceeded. Stop processing.")

            # Retry other errors
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            else:
                return False, f"Failed after {retries} attempts: {e}"

        except Exception as e:
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            else:
                return False, f"Failed after {retries} attempts: {e}"


def fetch_youtube_videos_metadata(video_ids, youtube=None):
    """
    Batch-fetch YouTube video items (snippet, status) in chunks of 50.
    Costs only 1 quota unit per 50 videos.
    Returns dict {video_id: video_item}. Raises QuotaExceededError on quota exhaustion.
    """
    if not video_ids:
        return {}
    if youtube is None:
        youtube = _get_authenticated_service()
    if not youtube:
        raise RuntimeError("YouTube authentication failed.")

    unique_ids = list(dict.fromkeys(v for v in video_ids if v))
    results = {}

    for i in range(0, len(unique_ids), 50):
        chunk = unique_ids[i:i + 50]
        try:
            response = youtube.videos().list(
                part="snippet,status",
                id=",".join(chunk)
            ).execute()
            for item in response.get('items', []):
                results[item['id']] = item
        except HttpError as e:
            if e.resp.status == 403 and 'quotaExceeded' in e.content.decode(errors='ignore'):
                raise QuotaExceededError("YouTube quota exceeded. Stop processing.")
            raise

    return results


def update_youtube_video_title_from_item(video_item, new_title, youtube=None, retries=3):
    """
    Update a YouTube video's title using an already-fetched video item
    (avoids an extra videos().list call).
    Raises QuotaExceededError if daily quota is exhausted.
    """
    if youtube is None:
        youtube = _get_authenticated_service()
    if not youtube:
        return False, "Authentication failed."

    if video_item['snippet'].get('title') == new_title:
        return True, "Title already up-to-date."

    video_item['snippet']['title'] = new_title

    for attempt in range(retries):
        try:
            youtube.videos().update(part="snippet,status", body=video_item).execute()
            return True, "Title updated successfully."
        except HttpError as e:
            if e.resp.status == 403 and 'quotaExceeded' in e.content.decode(errors='ignore'):
                raise QuotaExceededError("YouTube quota exceeded. Stop processing.")
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            return False, f"Failed after {retries} attempts: {e}"
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            return False, f"Failed after {retries} attempts: {e}"


def upload_video_to_youtube(record, title=None, description=None, privacy_status="private", interactive=True):
    """Upload a video, check existing, use original_filename as title, rich description."""

    youtube = _get_authenticated_service()
    if not youtube:
        return False, "Authentication failed.", None

    # ---- DEBUG: Print what the record contains ----
    print_colored(f"[DEBUG] original_filename: {record.get('original_filename')}", COLORS.BLUE)
    print_colored(f"[DEBUG] video_title      : {record.get('video_title')}", COLORS.BLUE)

    # ---- Step 2: Prepare metadata ----
    # ---- FORCE USE original_filename as title ----
    from .utils import build_youtube_title, build_original_filename
    title = build_youtube_title(record)
    # If the builder returns empty, fallback to original_filename or video_id
    if not title:
        title = build_original_filename(record) or record.get('video_title') or f"Lecture {record['video_id']}"
        if len(title) > 100:
            title = title[:100]
            print_colored(f"[i] Title truncated to 100 chars: {title}", COLORS.YELLOW)

    # Build rich description
    if not description:
        description_lines = [
            f"Syllabus ID  : {record.get('syllabus_id', 'N/A')}",
            f"Subject      : {record.get('subject', 'N/A')}",
            f"Chapter      : {record.get('chapter', 'N/A')}",
            f"Lecturer     : {record.get('lecturer', 'N/A')}",
            f"Nepali Date  : {record.get('nepali_date', 'N/A')}",
            f"Time         : {record.get('time', 'N/A')}",
            f"Video Title  : {record.get('video_title', 'N/A')}",
            "",
            "📚 Uploaded via Lecture Manager",
            f"🔗 Original Video ID: {record.get('video_id', 'N/A')}",
        ]
        description = "\n".join(description_lines)

    # ---- Step 3: Check file and upload ----
    file_path = get_file_path_for_record(record)
    if not file_path or not os.path.exists(file_path):
        return False, f"Video file not found: {file_path}", None

    file_size = os.path.getsize(file_path) / (1024 * 1024)
    print_colored(f"[i] Found file: {file_path} ({file_size:.1f} MB)", COLORS.BLUE)

    print("\n" + "─" * 60)
    print_colored("  VIDEO TO UPLOAD", COLORS.CYAN, bold=True)
    print("─" * 60)
    print(f"  Title       : {title[:100]}")
    print(f"  Syllabus    : {record.get('syllabus_id', 'N/A')}")
    print(f"  Subject     : {record.get('subject', 'N/A')}")
    print(f"  Lecturer    : {record.get('lecturer', 'N/A')}")
    print(f"  Privacy     : {privacy_status}")
    print(f"  Made for Kids: False")
    print("─" * 60)

    if interactive:
        confirm = input(color_text("\nUpload this video? (y/n): ", COLORS.MAGENTA)).strip().lower()
        if confirm != 'y':
            return False, "Upload cancelled by user.", None
    else:
        print_colored("[i] Auto‑uploading (no confirmation).", COLORS.BLUE)

    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": ["lecture", "education", record.get('subject', '')[:30]],
        },
        "status": {
            "privacyStatus": privacy_status,
            "madeForKids": False,
            "selfDeclaredMadeForKids": False,
        }
    }

    from .app_config import get_setting
    chunk_mb = max(1, int(get_setting("youtube_upload_chunk_mb", 8) or 8))
    file_bytes = os.path.getsize(file_path)
    media = MediaFileUpload(file_path, chunksize=chunk_mb * 1024 * 1024, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    print_colored(f"[⏳] Uploading with privacy = {privacy_status} ({chunk_mb} MB chunks)...", COLORS.BLUE)

    try:
        response = None
        if HAS_TQDM:
            with tqdm(
                total=file_bytes,
                unit='B',
                unit_scale=True,
                unit_divisor=1024,
                desc="  Uploading",
                dynamic_ncols=True,
                colour='cyan',
                bar_format='{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}, {rate_fmt}]',
                leave=True,
            ) as pbar:
                while response is None:
                    status, response = request.next_chunk()
                    if status:
                        pbar.update(status.resumable_progress - pbar.n)
                pbar.update(file_bytes - pbar.n)
            print()
        else:
            sys.stdout.write("  Uploading")
            sys.stdout.flush()
            last_percent = 0
            while response is None:
                status, response = request.next_chunk()
                if status:
                    percent = int(status.progress() * 100)
                    if percent > last_percent:
                        sys.stdout.write(f" {percent}%")
                        sys.stdout.flush()
                        last_percent = percent
            print()

        video_id = response['id']

        # Update DB – keep existing mirror if present, else set new
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT mirror_video_id FROM youtube_lectures WHERE video_id = %s", (record['video_id'],))
        row = cursor.fetchone()
        existing_mirror = row['mirror_video_id'] if row else None

        if existing_mirror:
            cursor.execute("""
                UPDATE youtube_lectures
                SET youtube_upload_id = %s, youtube_upload_status = 'uploaded'
                WHERE video_id = %s
            """, (video_id, record['video_id']))
            print_colored(f"[i] Kept existing mirror ID: {existing_mirror}", COLORS.BLUE)
        else:
            cursor.execute("""
                UPDATE youtube_lectures
                SET mirror_video_id = %s, youtube_upload_id = %s, youtube_upload_status = 'uploaded',
                    youtube_title_updated = 1, youtube_synced_title = %s
                WHERE video_id = %s
            """, (video_id, video_id, title[:100], record['video_id']))
            print_colored(f"[i] Set mirror ID to: {video_id}", COLORS.GREEN)

        conn.commit()
        cursor.close()
        conn.close()

        return True, f"✅ Uploaded! URL: https://youtu.be/{video_id}", video_id

    except Exception as e:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE youtube_lectures SET youtube_upload_status = 'failed' WHERE video_id = %s", (record['video_id'],))
        conn.commit()
        cursor.close()
        conn.close()
        return False, f"❌ Upload failed: {e}", None

# ---------------------------------------------------------------------------
# Cloud-only upload — download to temp, push to YouTube, delete temp.
# ---------------------------------------------------------------------------
def upload_cloud_only(record, privacy_status="private",
                      interactive=True, auto_confirm=False):
    """
    Download a video to a temp directory, upload it to YouTube (private),
    then delete the temp file. No local copy is kept.

    Returns (success, message, new_video_id_or_None).
    """
    import tempfile
    import shutil
    from .youtube import _ensure_cookie_file
    import yt_dlp

    youtube = _get_authenticated_service()
    if not youtube:
        return False, "Authentication failed.", None

    source_video_id = record.get('video_id')
    if not source_video_id:
        return False, "No video_id in record.", None

    # Refuse if the record already has a local file — we don't want to
    # orphan it by clearing file_hash behind the user's back.
    if record.get('file_hash'):
        return (False,
                "Record already has a local file. Use 'Batch upload missing "
                "mirrors' (Menu 7 → 5) for STATE_LOCAL records.",
                None)

    # ----- Build title + description (same shape as normal upload) -----
    from .utils import build_youtube_title
    title = build_youtube_title(record) or f"Lecture {source_video_id}"
    if len(title) > 100:
        title = title[:100]

    desc_lines = [
        f"Syllabus ID  : {record.get('syllabus_id', 'N/A')}",
        f"Subject      : {record.get('subject', 'N/A')}",
        f"Chapter      : {record.get('chapter', 'N/A')}",
        f"Lecturer     : {record.get('lecturer', 'N/A')}",
        f"Nepali Date  : {record.get('nepali_date', 'N/A')}",
        f"Time         : {record.get('time', 'N/A')}",
        f"Video Title  : {record.get('video_title', 'N/A')}",
        "",
        "📚 Uploaded via Lecture Manager (cloud-only)",
        f"🔗 Original Video ID: {source_video_id}",
    ]
    description = "\n".join(desc_lines)

    # ----- Confirm -----
    if interactive and not auto_confirm:
        print()
        print("─" * 60)
        print_colored("  CLOUD-ONLY UPLOAD (no local copy kept)", COLORS.CYAN, bold=True)
        print("─" * 60)
        print(f"  Source    : {source_video_id}")
        print(f"  Title     : {title[:80]}")
        print(f"  Syllabus  : {record.get('syllabus_id', '')}")
        print(f"  Subject   : {record.get('subject', '')}")
        print(f"  Privacy   : {privacy_status}")
        print("─" * 60)
        print_colored("  The video is downloaded to a temp folder, uploaded,",
                      COLORS.BLUE)
        print_colored("  and the temp file is deleted immediately after.",
                      COLORS.BLUE)
        if input(color_text("Proceed? (y/n): ", COLORS.MAGENTA)).strip().lower() != 'y':
            return False, "Cancelled by user.", None

    # ----- Download to temp -----
    _ensure_cookie_file()
    cookie_opt = ({'cookiefile': 'cookies.txt'}
                  if os.path.exists('cookies.txt')
                  else {'cookiesfrombrowser': ('edge',)})

    temp_dir = tempfile.mkdtemp(prefix="lm_cloud_upload_")
    try:
        ydl_opts = {
            'outtmpl': os.path.join(temp_dir, '%(id)s.%(ext)s'),
            'format': ('bestvideo[height<=720]+bestaudio/'
                       'best[height<=720]/bestvideo+bestaudio/best'),
            'quiet': False,
            'no_warnings': True,
            'ignoreerrors': False,          # Force error if audio/video fails
            'merge_output_format': 'mp4',   # Force merge to a single mp4 file
            **cookie_opt,
        }
        print_colored("[⏳] Downloading to temp…", COLORS.BLUE)

        downloaded = None
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                # extract_info returns the exact final path of the merged file
                info_dict = ydl.extract_info(f"https://www.youtube.com/watch?v={source_video_id}", download=True)
                if 'requested_downloads' in info_dict and info_dict['requested_downloads']:
                    downloaded = info_dict['requested_downloads'][0].get('filepath')
                elif 'filepath' in info_dict:
                    downloaded = info_dict['filepath']
        except yt_dlp.utils.DownloadError as e:
             return False, f"Download failed (possibly network timeout): {e}", None

        # Fallback if filepath wasn't returned (rare)
        if not downloaded or not os.path.exists(downloaded):
            for root, _, files in os.walk(temp_dir):
                for f in files:
                    # Only accept actual output files, not intermediate .fXXX files
                    if '.f' not in f and f.startswith(source_video_id):
                        downloaded = os.path.join(root, f)
                        break
                if downloaded:
                    break

        if not downloaded or not os.path.exists(downloaded):
            return False, "Download produced no valid merged file.", None

        # --- NEW: FINAL VERIFICATION ---
        # Use ffprobe to ensure the file actually contains an audio stream
        import subprocess
        try:
            result = subprocess.run(
                ['ffprobe', '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=codec_type', '-of', 'csv=p=0', downloaded],
                capture_output=True, text=True
            )
            if 'audio' not in result.stdout:
                return False, "Downloaded file has no audio track. Aborting upload to prevent silent video.", None
        except Exception:
            pass # If ffprobe isn't installed, skip check but rely on yt-dlp success

        size_mb = os.path.getsize(downloaded) / (1024 * 1024)
        print_colored(f"[✓] Downloaded: {os.path.basename(downloaded)} "
                      f"({size_mb:.1f} MB)", COLORS.GREEN)

        # ----- Upload -----
        body = {
            "snippet": {
                "title": title[:100],
                "description": description[:5000],
                "tags": ["lecture", "education",
                         (record.get('subject') or '')[:30]],
            },
            "status": {
                "privacyStatus": privacy_status,
                "madeForKids": False,
                "selfDeclaredMadeForKids": False,
            },
        }

        # ---- Always-on upload summary (works in bulk mode too) ----
        print()
        print_colored("  ── Uploading to YouTube ──", COLORS.CYAN, bold=True)
        print(f"    Title      : {title[:90]}")
        print(f"    Privacy    : {privacy_status}")
        print(f"    File size  : {size_mb:.1f} MB")
        if record.get('subject'):
            print(f"    Subject    : {record.get('subject')}")
        if record.get('lecturer'):
            print(f"    Lecturer   : {record.get('lecturer')}")
        if record.get('syllabus_id'):
            print(f"    Syllabus   : {record.get('syllabus_id')}")
        if record.get('nepali_date'):
            print(f"    Date       : {record.get('nepali_date')} "
                  f"{record.get('time') or ''}")
        print()

        from .app_config import get_setting
        chunk_mb = max(1, int(get_setting("youtube_upload_chunk_mb", 8) or 8))
        file_bytes = os.path.getsize(downloaded)
        media = MediaFileUpload(downloaded, chunksize=chunk_mb * 1024 * 1024,
                                resumable=True)
        request = youtube.videos().insert(part="snippet,status",
                                          body=body, media_body=media)

        response = None
        if HAS_TQDM:
            with tqdm(
                total=file_bytes,
                unit='B',
                unit_scale=True,
                unit_divisor=1024,
                desc="    Uploading",
                dynamic_ncols=True,
                colour='cyan',
                bar_format='{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}, {rate_fmt}]',
                leave=True,
            ) as pbar:
                while response is None:
                    status, response = request.next_chunk()
                    if status:
                        pbar.update(status.resumable_progress - pbar.n)
                pbar.update(file_bytes - pbar.n)
            print()
        else:
            # Fallback progress when tqdm isn't installed
            last_pct = -5
            print("    Uploading...", end="", flush=True)
            while response is None:
                status, response = request.next_chunk()
                if status:
                    pct = int(status.progress() * 100)
                    if pct - last_pct >= 5:
                        print(f" {pct}%", end="", flush=True)
                        last_pct = pct
            print(" 100%")

        new_video_id = response['id']
        print_colored(f"[✓] Uploaded successfully", COLORS.GREEN)
        print(f"    Video ID   : {new_video_id}")
        print(f"    URL        : https://youtu.be/{new_video_id}")
        print(f"    Privacy    : {privacy_status}")
        print(f"    Channel    : https://studio.youtube.com/video/{new_video_id}/edit")
        print()

    except Exception as e:
        _mark_upload_failed(source_video_id)
        return False, f"Upload failed: {e}", None
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
        print_colored("[✓] Temp directory cleaned.", COLORS.GREEN)

    # ----- Record in DB; clear local refs (cloud-only) -----
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(f"""
            UPDATE {TABLE_NAME}
            SET mirror_video_id      = COALESCE(mirror_video_id, %s),
                youtube_upload_id    = %s,
                youtube_upload_status = 'uploaded',
                youtube_title_updated = 1,
                youtube_synced_title = %s,
                file_hash            = NULL,
                original_filename    = NULL
            WHERE video_id = %s
        """, (new_video_id, new_video_id, title[:100], source_video_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        print_colored(f"[!] DB update failed: {e}", COLORS.RED)
    finally:
        cursor.close()
        conn.close()

    return True, f"Uploaded (cloud-only): https://youtu.be/{new_video_id}", new_video_id


def _mark_upload_failed(video_id):
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            UPDATE {TABLE_NAME}
            SET youtube_upload_status = 'failed'
            WHERE video_id = %s
        """, (video_id,))
        conn.commit()
        cursor.close()
        conn.close()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Bulk cloud-only upload — process N records, one at a time.
# Ideal for the "10-15 videos per day" workflow.
# ---------------------------------------------------------------------------
def bulk_cloud_upload(limit=15, privacy="private"):
    """Upload up to `limit` pending records in cloud-only mode."""
    from .db import get_connection, TABLE_NAME

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"""
        SELECT * FROM {TABLE_NAME}
        WHERE youtube_upload_id IS NULL
          AND mirror_video_id   IS NULL
          AND (file_hash IS NULL OR file_hash = '')
        ORDER BY id ASC
        LIMIT %s
    """, (limit,))
    records = cursor.fetchall()
    cursor.close()
    conn.close()

    if not records:
        print_colored("[i] No pending uploads.", COLORS.YELLOW)
        return

    print_colored(f"[i] {len(records)} records queued for cloud-only upload.",
                  COLORS.BLUE)
    if input(color_text("Proceed? (y/n): ", COLORS.MAGENTA)).strip().lower() != 'y':
        return

    ok_count = fail_count = 0
    for i, rec in enumerate(records, 1):
        print(f"\n[{i}/{len(records)}] {rec['video_id']} — "
              f"{(rec.get('subject') or '')[:40]}")
        try:
            success, msg, _ = upload_cloud_only(rec, privacy_status=privacy,
                                                interactive=False,
                                                auto_confirm=True)
            if success:
                ok_count += 1
                print_colored(f"  ✓ {msg}", COLORS.GREEN)
            else:
                fail_count += 1
                print_colored(f"  ✗ {msg}", COLORS.RED)
        except Exception as e:
            fail_count += 1
            print_colored(f"  ✗ Exception: {e}", COLORS.RED)

    print_colored(
        f"\n[✓] Cloud-only batch complete: {ok_count} uploaded, "
        f"{fail_count} failed.", COLORS.GREEN)
