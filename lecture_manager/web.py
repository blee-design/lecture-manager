import tempfile
import os
from werkzeug.utils import secure_filename
import os
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, jsonify, abort
from .db import get_connection, TABLE_NAME, get_record_by_video_id
from .file_manager import (
    get_target_path,
    organize_video,
    sync_record_files,
    get_tally_data,
    trash_video_by_record,
    collect_facebook_tally_data
)
from .facebook_manager import (
    list_facebook_entries,
    get_facebook_entry_by_id,
    delete_facebook_entry,
    get_facebook_file_path,
    get_facebook_embed_url,
)
from .youtube import fetch_youtube_title
from .file_manager import collect_tally_data
from .question_bank import (
    get_all_questions,
    get_question_by_id,
    get_questions_by_criteria,
    add_question,
    update_question,
    delete_question
)
from .question_converter import import_from_file, get_questions, export_to_file, create_tables
from .question_converter.exceptions import ConverterError
from .utils import print_colored, COLORS
from . import syllabus_config as SC
from functools import wraps
from .storage_manager import get_record_storage_state
from .app_config import get_setting, reload_settings_cache

# ===== PLAYBACK CONFIGURATION =====
PLAYBACK_SOURCE = 'mirror_only'   # Change this to your preference
# ==================================

# ===== PLAYER CONFIGURATION =====
# PRIMARY_PLAYER — how the primary (uploaded / mirror) video is played:
#   'auto'    → local file if present, else YouTube embed     ← recommended
#   'youtube' → always use a YouTube embed
#   'h5p'     → use H5P_EMBED_URL_TEMPLATE below
#   'local'   → always use local (warns if missing)
#
# SECONDARY_PLAYER — how the original video is played (or hidden):
#   'youtube' → normal YouTube embed                          ← default
#   'none'    → don't show the secondary player
PRIMARY_PLAYER   = 'auto'
SECONDARY_PLAYER = 'youtube'

# When PRIMARY_PLAYER == 'h5p', this template is used. {video_id} is
# replaced with the mirror / uploaded video ID.
# Example: 'https://your-h5p-server.com/h5p/embed/123?youtube={video_id}'
H5P_EMBED_URL_TEMPLATE = None
# ================================

# PRIMARY_PLAYER   = 'h5p'
# SECONDARY_PLAYER = 'youtube'
# H5P_EMBED_URL_TEMPLATE = 'https://your-h5p-server.com/h5p/embed/123?youtube={video_id}'


template_dir = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates'))
app = Flask(__name__, template_folder=template_dir)
app.secret_key = os.urandom(24)

# ============================================================
#  WEB READ-ONLY MODE
# ============================================================
#  When True, every route that writes to the database is blocked.
#  The web UI can still be used to *view* records. To modify data,
#  use the CLI: `lecture-manager` (or `python lecture.py`).
#
#  To re-enable web writes, set WEB_READ_ONLY = False and restart.
# ============================================================
WEB_READ_ONLY = True


def is_web_read_only():
    """Return live web_read_only flag from app_settings (fallback to WEB_READ_ONLY)."""
    try:
        reload_settings_cache()
        return bool(get_setting('web_read_only', WEB_READ_ONLY))
    except Exception:
        return WEB_READ_ONLY


_READONLY_MSG = (
    "This web interface is read-only. "
    "To modify data, open a terminal and run `lecture-manager` "
    "(or `python lecture.py`) to use the CLI."
)

def readonly_guard(f):
    """Block a write endpoint when web_read_only is enabled."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if is_web_read_only():
            if request.method == 'GET':
                flash(_READONLY_MSG, 'warning')
                return redirect(request.referrer or url_for('index'))
            abort(405, description=_READONLY_MSG)
        return f(*args, **kwargs)
    return wrapper

# ============================================================
#  XSS PROTECTION — sanitize user-supplied HTML before |safe render
# ============================================================
#  Replaces |safe in question templates with |safe_html.
#  Keeps formatting (<b>, <table>, <br>, <p>, <a>, …) intact.
#  Strips <script>, event handlers, javascript: URLs, <iframe>, <style>, etc.
# ============================================================
import bleach as _bleach
from bleach.css_sanitizer import CSSSanitizer as _CSSSanitizer

_SAFE_HTML_TAGS = [
    'b', 'i', 'em', 'strong', 'u', 's', 'sub', 'sup',
    'p', 'br', 'div', 'span',
    'ul', 'ol', 'li',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'hr', 'blockquote', 'pre', 'code',
    'a', 'img',
]

_SAFE_HTML_ATTRS = {
    'a':   ['href', 'title'],
    'img': ['src', 'alt', 'width', 'height'],
    '*':   ['class'],
}

_SAFE_HTML_CSS = _CSSSanitizer(
    allowed_css_properties=[
        'color', 'background-color',
        'font-weight', 'font-style', 'font-size', 'text-decoration',
        'text-align', 'width', 'height', 'border',
        'border-collapse', 'padding', 'margin',
    ]
)

def _safe_html_filter(value):
    if value is None:
        return ''
    return _bleach.clean(
        str(value),
        tags=_SAFE_HTML_TAGS,
        attributes=_SAFE_HTML_ATTRS,
        protocols=['http', 'https', 'mailto'],
        strip=True,
        css_sanitizer=_SAFE_HTML_CSS,
    )

app.add_template_filter(_safe_html_filter, 'safe_html')


@app.template_filter('marks_display')
def _marks_display_filter(q):
    from .question_bank import _format_marks_display
    try:
        return _format_marks_display(q)
    except Exception:
        return ''

def get_tally_data():
    """Return tally data using hash‑based matching (same as CLI)."""
    from .file_manager import collect_tally_data
    data = collect_tally_data()

    # Convert to the format expected by the web template
    return {
        'total_records': len(data['records']),
        'matched': len(data['correctly_placed']),
        'missing': len(data['missing']),
        'missing_list': data['missing'],
        'orphan': len(data['orphan']),
        'orphan_list': data['orphan'],
        'mismatched': len(data['mismatched']),
        'mismatched_list': [
            {'record': rec, 'files': [fp for fp, v in data['file_to_vid'].items() if v == rec['video_id']]}
            for rec in data['mismatched']
        ],
    }

def _syllabus_parts(sid):
    """Parse a syllabus_id into a tuple of zero-padded string parts.
    '4.2.5-1' → ('04','02','05'). Empty/None → ()."""
    if not sid:
        return ()
    base = str(sid).strip().split('-')[0]
    return tuple(p.zfill(2) for p in base.split('.') if p)


def _syllabus_matches(record_sid, filter_sid):
    """True if filter_sid is a prefix of record_sid when both are parsed
    into parts. Compares '04.02' against '4.2.5' correctly."""
    f = _syllabus_parts(filter_sid)
    if not f:
        return True
    r = _syllabus_parts(record_sid)
    return r[:len(f)] == f

def _build_syllabus_tree():
    """
    Return a nested tree for the syllabus browser:
      [ { syllabus_id, syllabus_key, display_name, level,
          lecture_count, papers: [
              { paper_key, display_name, folder_name, lecture_count,
                subjects: [ { code, name, lecture_count,
                              chapters: [ { code, name, description,
                                            lecture_count, question_count } ] } ] } ] } ]
    """
    from . import syllabus_config as SC
    from .file_manager import _papers

    # ---- Lecture counts (same as before) ----
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT paper, syllabus_id FROM {TABLE_NAME}")
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    lecture_counts = {}
    subject_totals = {}
    paper_totals = {}

    for r in rows:
        paper = r.get('paper')
        sid = (r.get('syllabus_id') or '').strip()
        if not paper:
            continue
        paper_totals[paper] = paper_totals.get(paper, 0) + 1
        if not sid:
            continue
        base = sid.split('-')[0]
        parts = [p for p in base.split('.') if p]
        if not parts:
            continue
        subj = parts[0].zfill(2)
        subject_totals[(paper, subj)] = subject_totals.get((paper, subj), 0) + 1
        if len(parts) >= 2:
            chap = parts[1].zfill(2)
            lecture_counts[(paper, subj, chap)] = lecture_counts.get((paper, subj, chap), 0) + 1

    # ---- Question counts (via question_links junction table) ----
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT paper_key, subject_code, chapter_code
        FROM question_links
        WHERE chapter_code IS NOT NULL
    """)
    question_counts = {}
    for row in cursor.fetchall():
        k = (row['paper_key'], row['subject_code'], row['chapter_code'])
        question_counts[k] = question_counts.get(k, 0) + 1
    cursor.close()
    conn.close()

    # ---- Build tree ----
    tree = []
    for syllabus in SC.get_syllabi(active_only=True):
        papers_list = []
        for paper in SC.get_papers(active_only=True,
                                   syllabus_id=syllabus['id']):
            paper_key = paper['paper_key']
            subjects_list = []
            for subj in SC.get_subjects(paper_key=paper_key, active_only=True):
                subj_code = str(subj.get('chapter') or '').zfill(2)
                chapters_list = []
                for ch in SC.get_chapters(subject_id=subj['id'],
                                          active_only=True):
                    ch_code = str(ch.get('chapter_code') or '').zfill(2)
                    chapters_list.append({
                        'code': ch_code,
                        'name': ch['name'],
                        'description': ch.get('description') or '',
                        'lecture_count': lecture_counts.get(
                            (paper_key, subj_code, ch_code), 0),
                        'question_count': question_counts.get(
                            (paper_key, subj_code, ch_code), 0),
                    })
                subjects_list.append({
                    'code': subj_code,
                    'name': subj['name'],
                    'group': subj.get('group') or '',
                    'chapters': chapters_list,
                    'lecture_count': subject_totals.get(
                        (paper_key, subj_code), 0),
                })
            papers_list.append({
                'paper_key': paper_key,
                'display_name': paper['display_name'],
                'folder_name': paper['folder_name'],
                'subjects': subjects_list,
                'lecture_count': paper_totals.get(paper_key, 0),
            })

        tree.append({
            'syllabus_id': syllabus['id'],
            'syllabus_key': syllabus['syllabus_key'],
            'display_name': syllabus['display_name'],
            'level': syllabus.get('level'),
            'papers': papers_list,
            'lecture_count': sum(p['lecture_count'] for p in papers_list),
        })

    return tree

def get_all_youtube_records():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} ORDER BY nepali_date DESC, time DESC")
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows

@app.context_processor
def _inject_readonly_flag():
    return {'config_web_read_only': is_web_read_only()}

@app.context_processor
def _inject_syllabus_helpers():
    from . import syllabus_config as SC
    from .question_bank import get_passage

    # ---- Fetch once per request ----
    try:
        papers_list = SC.get_papers(active_only=False)
        syllabi_list = SC.get_syllabi(active_only=False)
    except Exception:
        papers_list = []
        syllabi_list = []

    syllabi_by_id = {s['id']: s for s in syllabi_list}
    papers_by_key = {p['paper_key']: p for p in papers_list}

    def lookup_paper(paper_key):
        if not paper_key:
            return None
        p = papers_by_key.get(paper_key)
        if not p:
            return None
        s = None
        if p.get('syllabus_id'):
            s = syllabi_by_id.get(p['syllabus_id'])
        return {'paper': p, 'syllabus': s}

    return {
        'lookup_paper': lookup_paper,
        'get_passage': get_passage,
    }

@app.route('/instapaper')
def instapaper_list():
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id, title, author, saved_at FROM instapaper_articles ORDER BY saved_at DESC")
    articles = cursor.fetchall()
    cursor.close()
    conn.close()
    return render_template('instapaper_list.html', articles=articles)

@app.route('/instapaper/<int:id>')
def instapaper_read(id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM instapaper_articles WHERE id = %s", (id,))
    article = cursor.fetchone()
    cursor.close()
    conn.close()
    if not article:
        flash('Article not found', 'danger')
        return redirect(url_for('instapaper_list'))
    return render_template('instapaper_read.html', article=article)

@app.route('/lecture/upload/<int:id>', methods=['POST'])
@readonly_guard
def upload_to_youtube_web(id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (id,))
    record = cursor.fetchone()
    cursor.close()
    conn.close()
    if not record:
        flash('Record not found', 'danger')
        return redirect(url_for('lecture_detail', id=id))

    from .upload import upload_video_to_youtube
    success, msg, vid = upload_video_to_youtube(record)
    if success:
        flash(msg, 'success')
    else:
        flash(msg, 'danger')
    return redirect(url_for('lecture_detail', id=id))

# ---------- YouTube routes ----------
@app.route('/')
def index():
    papers = SC.get_papers()

    # Get YouTube tally using hash-based matching
    yt_tally = collect_tally_data()
    total_yt = len(yt_tally['records'])
    missing_yt = len(yt_tally['missing'])
    orphan_yt = len(yt_tally['orphan'])

    # Get Facebook stats
    fb_stats = collect_facebook_tally_data()
    total_fb = fb_stats['total_entries']
    missing_fb = len(fb_stats['missing'])
    orphan_fb = len(fb_stats['orphan'])

    return render_template('index.html',
                           total_yt=total_yt,
                           missing_yt=missing_yt,
                           total_fb=total_fb,
                           missing_fb=missing_fb,
                           orphan_fb=orphan_fb,
                           orphan_yt=orphan_yt,
                           tally=yt_tally,
                           papers=papers,
                           syllabi=_build_syllabus_tree(),
                           playback_config=PLAYBACK_SOURCE)

@app.route('/syllabus')
def syllabus_browser():
    tree = _build_syllabus_tree()
    return render_template('syllabus_browser.html', tree=tree)

@app.route('/lectures')
def lectures():
    # --- NEW: Enrich and group papers by syllabus ---
    papers_raw = SC.get_papers()
    papers = papers_raw
    syllabi = SC.get_syllabi()
    syll_map = {s['id']: s['display_name'] for s in syllabi}

    papers_by_syllabus = {}
    paper_names = {}

    for p in papers_raw:
        s_name = syll_map.get(p.get('syllabus_id'), 'Unknown Institution')

        if s_name not in papers_by_syllabus:
            papers_by_syllabus[s_name] = []

        p_copy = p.copy()
        p_copy['syllabus_name'] = s_name
        papers_by_syllabus[s_name].append(p_copy)

        paper_names[p['paper_key']] = f"[{s_name}] {p['display_name']}"

    # Sort institutions alphabetically
    papers_by_syllabus = dict(sorted(papers_by_syllabus.items()))

    # Group subjects by paper for the dropdown
    subjects_raw = SC.get_subjects()
    subjects_by_paper = {}
    for s in subjects_raw:
        pk = s.get('paper')
        if pk not in subjects_by_paper:
            subjects_by_paper[pk] = []
        subjects_by_paper[pk].append(s)
    # -----------------------------------------------

    # Get all filter parameters from the query string
    search = request.args.get('search', '')
    sort_by = request.args.get('sort', 'nepali_date')
    order = request.args.get('order', 'desc')
    paper_filter = request.args.get('paper', '')
    lecturer = request.args.get('lecturer', '')
    subject = request.args.get('subject', '')
    syllabus = request.args.get('syllabus', '')
    chapter = request.args.get('chapter', '')
    topic = request.args.get('topic', '')
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    notes = request.args.get('notes', '')
    video_id = request.args.get('video_id', '')
    mirror_id = request.args.get('mirror_id', '')
    exact = request.args.get('exact', 'false') == 'true'

    records = get_all_youtube_records()

    # ---- Apply filters ----
    if paper_filter:
        records = [r for r in records if r.get('paper') == paper_filter]
    if lecturer:
        records = [r for r in records if lecturer.lower() in (r.get('lecturer') or '').lower()]
    if subject:
        records = [r for r in records if subject.lower() in (r.get('subject') or '').lower()]
    if syllabus:
        records = [r for r in records if _syllabus_matches(r.get('syllabus_id'), syllabus)]
    if chapter:
        records = [r for r in records if chapter.lower() in (r.get('chapter') or '').lower()]
    if topic:
        records = [r for r in records if topic.lower() in (r.get('topic') or '').lower()]
    if notes:
        records = [r for r in records if notes.lower() in (r.get('notes') or '').lower()]
    if video_id:
        records = [r for r in records if video_id.lower() in (r.get('video_id') or '').lower()]
    if mirror_id:
        records = [r for r in records if mirror_id.lower() in (r.get('mirror_video_id') or '').lower()]
    if date_from:
        records = [r for r in records if (r.get('nepali_date') or '') >= date_from]
    if date_to:
        records = [r for r in records if (r.get('nepali_date') or '') <= date_to]

    # ---- Text search (main search box) ----
    if search:
        search_lower = search.lower()
        if exact:
            # Exact match (substring still, but we could make it exact using ==)
            # For simplicity, we'll keep as substring but user can use quotes in future
            records = [r for r in records if
                       search_lower in (r.get('syllabus_id') or '').lower() or
                       search_lower in (r.get('subject') or '').lower() or
                       search_lower in (r.get('chapter') or '').lower() or
                       search_lower in (r.get('topic') or '').lower() or
                       search_lower in (r.get('lecturer') or '').lower() or
                       search_lower in (r.get('video_id') or '').lower() or
                       search_lower in (r.get('mirror_video_id') or '').lower() or
                       search_lower in (r.get('notes') or '').lower()]
        else:
            # Default: search across all fields (already handled above)
            # But we also want to search in video_title if available
            records = [r for r in records if
                       search_lower in (r.get('syllabus_id') or '').lower() or
                       search_lower in (r.get('subject') or '').lower() or
                       search_lower in (r.get('chapter') or '').lower() or
                       search_lower in (r.get('topic') or '').lower() or
                       search_lower in (r.get('lecturer') or '').lower() or
                       search_lower in (r.get('video_id') or '').lower() or
                       search_lower in (r.get('mirror_video_id') or '').lower() or
                       search_lower in (r.get('notes') or '').lower() or
                       search_lower in (r.get('video_title') or '').lower()]

    # ---- Sorting (same as before) ----
    reverse = (order == 'desc')
    if sort_by == 'syllabus_id':
        records.sort(key=lambda x: x.get('syllabus_id') or '', reverse=reverse)
    elif sort_by == 'subject':
        records.sort(key=lambda x: x.get('subject') or '', reverse=reverse)
    elif sort_by == 'lecturer':
        records.sort(key=lambda x: x.get('lecturer') or '', reverse=reverse)
    elif sort_by == 'nepali_date':
        records.sort(key=lambda x: x.get('nepali_date') or '', reverse=reverse)
    elif sort_by == 'time':
        records.sort(key=lambda x: x.get('time') or '', reverse=reverse)
    else:
        records.sort(key=lambda x: x.get('nepali_date') or '', reverse=True)

    return render_template('lectures.html', records=records, search=search,
                           sort_by=sort_by, order=order, paper_filter=paper_filter,
                           lecturer=lecturer, subject=subject, syllabus=syllabus,
                           chapter=chapter, topic=topic, date_from=date_from, date_to=date_to,
                           notes=notes, video_id=video_id, mirror_id=mirror_id,
                           exact=exact, papers=papers,
                           papers_by_syllabus=papers_by_syllabus,
                           subjects_by_paper=subjects_by_paper,
                           paper_names=paper_names)

@app.route('/lecture/<int:id>')
def lecture_detail(id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (id,))
    record = cursor.fetchone()
    cursor.close()
    conn.close()
    if not record:
        flash('Record not found', 'danger')
        return redirect(url_for('lectures'))

    # -------- Determine what's actually available --------
    has_local    = bool(record.get('file_hash'))
    has_mirror   = bool(record.get('mirror_video_id'))
    has_original = bool(record.get('video_id'))

    # Locate the local file if hash is set
    local_file_path = None
    if has_local:
        from .storage_manager import _locate_local_file
        local_file_path = _locate_local_file(record)
        if not local_file_path:
            has_local = False    # hash in DB but file gone — treat as cloud

    # Mirror (private, uploaded) vs original (public)
    mirror_id   = record.get('mirror_video_id')
    original_id = record.get('video_id')

    # -------- Decide what each player should show --------
    # Primary source: prefer local → mirror → original
    primary_kind = None      # 'local' | 'youtube' | 'h5p' | None
    primary_vid  = None
    primary_url  = None

    if PRIMARY_PLAYER == 'local':
        if local_file_path:
            primary_kind = 'local'
        elif mirror_id:
            primary_kind, primary_vid = 'youtube', mirror_id
        elif original_id:
            primary_kind, primary_vid = 'youtube', original_id
    elif PRIMARY_PLAYER == 'youtube':
        primary_vid = mirror_id or original_id
        primary_kind = 'youtube' if primary_vid else None
    elif PRIMARY_PLAYER == 'h5p':
        primary_vid = mirror_id or original_id
        if primary_vid and H5P_EMBED_URL_TEMPLATE:
            primary_kind = 'h5p'
            primary_url = H5P_EMBED_URL_TEMPLATE.replace('{video_id}', primary_vid)
        elif primary_vid:
            # fall back to YouTube if template not set
            primary_kind = 'youtube'
    else:  # 'auto'
        if local_file_path:
            primary_kind = 'local'
        elif mirror_id:
            primary_kind, primary_vid = 'youtube', mirror_id
        elif original_id:
            primary_kind, primary_vid = 'youtube', original_id

    if primary_kind == 'youtube' and primary_vid:
        primary_url = f"https://www.youtube.com/embed/{primary_vid}"

    # Secondary source: the original video, unless it's already the primary
    secondary_url = None
    if (SECONDARY_PLAYER != 'none'
            and original_id
            and original_id != primary_vid
            and not (primary_kind == 'local' and has_mirror is False and
                     original_id == primary_vid)):
        secondary_url = f"https://www.youtube.com/embed/{original_id}"

    # Legacy config_status — still shown in the template
    config_status = None
    if not (has_local or has_mirror or has_original):
        config_status = 'no_media'
    elif PLAYBACK_SOURCE == 'mirror_only' and not has_mirror:
        config_status = 'missing_mirror'

    # Cross-linked questions
    from .file_manager import parse_syllabus_id
    from .question_bank import find_questions_for_chapter
    questions = []
    paper_key = record.get('paper')
    subj_code, chap_code, _ = parse_syllabus_id(record.get('syllabus_id'))
    if paper_key and subj_code and chap_code:
        questions = find_questions_for_chapter(paper_key, subj_code, chap_code)

    return render_template(
        'detail.html',
        record=record,
        # Primary
        primary_kind=primary_kind,
        primary_vid=primary_vid,
        primary_url=primary_url,
        # Secondary
        secondary_url=secondary_url,
        # Availability flags
        has_local=has_local,
        has_mirror=has_mirror,
        has_original=has_original,
        local_file_path=local_file_path,
        # Legacy / template compat
        embed_url=primary_url if primary_kind == 'youtube' else None,
        embed_vid=primary_vid,
        using_mirror=(primary_vid == mirror_id and bool(mirror_id)),
        config_status=config_status,
        playback_config=PLAYBACK_SOURCE,
        primary_player=PRIMARY_PLAYER,
        secondary_player=SECONDARY_PLAYER,
        questions=questions,
    )

@app.route('/lecture/<int:id>/download', methods=['POST'])
def download_from_cloud(id):
    """
    Download the video for this record back to local disk.
    Safe operation — allowed even in read-only mode because it only
    ADDS a local file; it doesn't modify existing data.
    """
    from .crud import download_video
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (id,))
    record = cursor.fetchone()
    cursor.close()
    conn.close()

    if not record:
        flash('Record not found', 'danger')
        return redirect(url_for('lectures'))

    if record.get('file_hash'):
        flash('Local file already exists — nothing to download.', 'info')
        return redirect(url_for('lecture_detail', id=id))

    # Prefer the private mirror copy if it exists, else the original
    vid_to_dl = record.get('mirror_video_id') or record.get('video_id')
    try:
        download_video(record, video_id_to_download=vid_to_dl, silent=True)
        flash('Video downloaded and organised locally.', 'success')
    except Exception as e:
        flash(f'Download failed: {e}', 'danger')
    return redirect(url_for('lecture_detail', id=id))

@app.route('/lecture/add-guided', methods=['GET', 'POST'])
@readonly_guard
def add_lecture_guided():
    from . import syllabus_config as SC

    if request.method == 'POST':
        video_id = request.form.get('video_id', '').strip()
        if not video_id:
            flash('Video ID is required.', 'danger')
            return redirect(url_for('add_lecture_guided'))

        # --- Build syllabus_id from dropdowns ---
        subj_code = (request.form.get('subject_code') or '').strip()
        chap_code = (request.form.get('chapter_code') or '').strip()
        lecture_no = (request.form.get('lecture_no') or '').strip()
        suffix = (request.form.get('suffix') or '').strip().lstrip('-')

        if not (subj_code and chap_code):
            flash('Please pick a subject and a chapter.', 'danger')
            return redirect(url_for('add_lecture_guided'))

        # zero-pad numeric parts
        def _pad(x):
            return str(x).zfill(2) if str(x).strip().isdigit() else str(x).strip()

        parts = [_pad(subj_code), _pad(chap_code)]
        if lecture_no:
            parts.append(_pad(lecture_no))
        syllabus_id = ".".join(parts)
        if suffix:
            syllabus_id += f"-{suffix}"

        paper_key = (request.form.get('paper_key') or '').strip()

        # --- Resolve subject name from syllabus_config ---
        subj_row = SC.get_subject_by_paper_and_code(paper_key, subj_code)
        subject_name = subj_row['name'] if subj_row else ''

        # --- Fetch YouTube title ---
        title = fetch_youtube_title(video_id) or ''

        # --- Build record + insert ---
        conn = get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                INSERT INTO {TABLE_NAME}
                (video_id, mirror_video_id, video_title, syllabus_id, subject,
                 chapter, topic, lecturer, nepali_date, time, notes, paper,
                 original_filename)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                video_id,
                request.form.get('mirror_id') or None,
                title,
                syllabus_id,
                subject_name,
                request.form.get('chapter_title') or '',
                request.form.get('topic') or None,
                request.form.get('lecturer') or '',
                request.form.get('nepali_date') or '',
                request.form.get('time') or '',
                request.form.get('notes') or None,
                paper_key,
                None,
            ))
            conn.commit()
            new_id = cursor.lastrowid
            flash(f'Lecture added! Syllabus ID: {syllabus_id}', 'success')
        except Exception as e:
            flash(f'Error: {e}', 'danger')
            new_id = None
        finally:
            cursor.close()
            conn.close()

        if new_id:
            return redirect(url_for('lecture_detail', id=new_id))
        return redirect(url_for('add_lecture_guided'))

    # ---- GET: build tree for cascading dropdowns ----
    tree = _build_syllabus_tree()
    # Flatten to JSON for the JS cascade
    import json as _json
    payload = []
    for p in tree:
        payload.append({
            'paper_key': p['paper_key'],
            'display_name': p['display_name'],
            'subjects': [
                {
                    'code': s['code'],
                    'name': s['name'],
                    'chapters': [
                        {'code': c['code'], 'name': c['name'],
                         'lecture_count': c['lecture_count']}
                        for c in s['chapters']
                    ],
                }
                for s in p['subjects']
            ],
        })
    tree_json = _json.dumps(payload, ensure_ascii=False)
    return render_template('add_lecture_guided.html', tree_json=tree_json)

@app.route('/lecture/add', methods=['GET', 'POST'])
@readonly_guard
def add_lecture_web():
    if request.method == 'POST':
        video_id = (request.form.get('video_id') or '').strip()
        if not video_id:
            flash('Video ID is required', 'danger')
            return redirect(url_for('add_lecture_web'))
        title = (request.form.get('video_title') or '').strip() or (fetch_youtube_title(video_id) or '')
        paper = request.form.get('paper') or None
        syllabus_id = request.form.get('syllabus_id')
        subject = request.form.get('subject')
        chapter = request.form.get('chapter')
        topic = request.form.get('topic') or None
        lecturer = request.form.get('lecturer')
        nepali_date = request.form.get('nepali_date')
        time_str = request.form.get('time')
        mirror_id = request.form.get('mirror_id') or None
        source = request.form.get('source') or None
        notes = request.form.get('notes') or None

        conn = get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                INSERT INTO {TABLE_NAME}
                (video_id, mirror_video_id, video_title, paper, syllabus_id, subject, chapter, topic, lecturer, nepali_date, time, source, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (video_id, mirror_id, title, paper, syllabus_id, subject, chapter, topic, lecturer, nepali_date, time_str, source, notes))
            conn.commit()
            flash('Lecture added successfully!', 'success')
        except Exception as e:
            flash(f'Error: {e}', 'danger')
        finally:
            cursor.close()
            conn.close()
        return redirect(url_for('lectures'))
    return render_template('add_edit.html', record=None, title='Add Lecture', papers=SC.get_papers())

@app.route('/lecture/edit/<int:id>', methods=['GET', 'POST'])
@readonly_guard
def edit_lecture_web(id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (id,))
    record = cursor.fetchone()
    cursor.close()
    conn.close()
    if not record:
        flash('Record not found', 'danger')
        return redirect(url_for('lectures'))
    if request.method == 'POST':
        video_id = (request.form.get('video_id') or '').strip()
        if not video_id:
            flash('Video ID is required', 'danger')
            return redirect(url_for('edit_lecture_web', id=id))
        paper = request.form.get('paper') or None
        syllabus_id = request.form.get('syllabus_id')
        subject = request.form.get('subject')
        chapter = request.form.get('chapter')
        topic = request.form.get('topic') or None
        lecturer = request.form.get('lecturer')
        nepali_date = request.form.get('nepali_date')
        time_str = request.form.get('time')
        mirror_id = request.form.get('mirror_id') or None
        source = request.form.get('source') or None
        notes = request.form.get('notes') or None

        submitted_title = (request.form.get('video_title') or '').strip()
        if video_id != record['video_id'] and (not submitted_title or submitted_title == (record.get('video_title') or '').strip()):
            new_title = fetch_youtube_title(video_id) or ''
        else:
            new_title = submitted_title or record.get('video_title')

        conn = get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                UPDATE {TABLE_NAME}
                SET video_id = %s, mirror_video_id = %s, video_title = %s, paper = %s,
                    syllabus_id = %s, subject = %s, chapter = %s, topic = %s,
                    lecturer = %s, nepali_date = %s, time = %s, source = %s, notes = %s
                WHERE id = %s
            """, (video_id, mirror_id, new_title, paper, syllabus_id, subject, chapter, topic,
                  lecturer, nepali_date, time_str, source, notes, id))
            conn.commit()
            flash('Lecture updated successfully!', 'success')
            updated_record = get_record_by_video_id(video_id)
            if updated_record:
                sync_record_files(updated_record, record.get('syllabus_id'), record.get('video_id'), record)
        except Exception as e:
            flash(f'Error: {e}', 'danger')
        finally:
            cursor.close()
            conn.close()
        return redirect(url_for('lecture_detail', id=id))
    return render_template('add_edit.html', record=record, title='Edit Lecture', papers=SC.get_papers())

@app.route('/lecture/delete/<int:id>', methods=['POST'])
@readonly_guard
def delete_lecture_web(id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (id,))
    record = cursor.fetchone()
    cursor.close()
    if not record:
        flash('Record not found', 'danger')
        return redirect(url_for('lectures'))
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(f"DELETE FROM {TABLE_NAME} WHERE id = %s", (id,))
        conn.commit()
        flash('Record deleted successfully', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'danger')
    finally:
        cursor.close()
        conn.close()
    return redirect(url_for('lectures'))

@app.route('/organize/<int:id>', methods=['POST'])
@readonly_guard
def organize_lecture(id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (id,))
    record = cursor.fetchone()
    cursor.close()
    conn.close()
    if not record:
        flash('Record not found', 'danger')
        return redirect(url_for('lectures'))
    result = organize_video(record)
    if result:
        flash(f'Video organized to {result}', 'success')
    else:
        flash('Failed to organize video. Check if file exists.', 'warning')
    return redirect(url_for('lecture_detail', id=id))

@app.route('/trash/<int:id>', methods=['POST'])
@readonly_guard
def trash_lecture(id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (id,))
    record = cursor.fetchone()
    cursor.close()
    conn.close()
    if not record:
        flash('Record not found', 'danger')
        return redirect(url_for('lectures'))
    result = trash_video_by_record(record)
    if result:
        flash('Video moved to trash', 'success')
    else:
        flash('Failed to move video to trash', 'warning')
    return redirect(url_for('lecture_detail', id=id))

@app.route('/tally')
def tally():
    tally_data = collect_tally_data()
    tally_data = get_tally_data()
    return render_template('tally.html', tally=tally_data)

@app.route('/stream/<int:id>')
def stream_video(id):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM {TABLE_NAME} WHERE id = %s", (id,))
    record = cursor.fetchone()
    cursor.close()
    conn.close()

    if not record:
        flash('Record not found', 'danger')
        return redirect(url_for('index'))

    # Determine which video to use (original or mirror)
    mirror_id = record.get('mirror_video_id')
    original_id = record['video_id']

    # Check if mirror is available and should be used
    use_mirror = False
    video_id_to_play = original_id

    if PLAYBACK_SOURCE == 'mirror_only' and mirror_id:
        video_id_to_play = mirror_id
        use_mirror = True
    elif PLAYBACK_SOURCE == 'prefer_mirror' and mirror_id:
        video_id_to_play = mirror_id
        use_mirror = True
    elif PLAYBACK_SOURCE == 'original_only':
        video_id_to_play = original_id

    # ---- Locate the file using the chosen video ID ----
    # We need to find the file based on the video ID we want to play.
    # Since files are stored by hash, we need to look up the file_hash for that video ID.
    # If we're using the mirror, but the mirror hasn't been downloaded, fallback to original.
    target_dir, filename_base = get_target_path(record, interactive=False)

    # Try to find the file using the record's file_hash (original)
    file_path = None
    file_hash = record.get('file_hash')
    if file_hash and target_dir:
        import glob
        pattern = os.path.join(target_dir, file_hash + '.*')
        matches = glob.glob(pattern)
        if matches:
            file_path = matches[0]

    # If using mirror and file not found, try original
    if use_mirror and not file_path:
        # Try to find the original video
        original_file_hash = record.get('file_hash')  # This is the original's hash
        if original_file_hash and target_dir:
            pattern = os.path.join(target_dir, original_file_hash + '.*')
            matches = glob.glob(pattern)
            if matches:
                file_path = matches[0]
                print(f"[INFO] Mirror file not found, falling back to original for {record['video_id']}")

    # If still not found, search entire ROOT_DIR
    if not file_path:
        from .file_manager import ROOT_DIR
        for root, _, files in os.walk(ROOT_DIR):
            for f in files:
                if f.startswith(file_hash) and f.lower().endswith(('.mp4', '.mkv', '.webm', '.avi', '.mov')):
                    file_path = os.path.join(root, f)
                    break
            if file_path:
                break

    if not file_path or not os.path.exists(file_path):
        # Cloud-only record — send the user back to the detail page where
        # they'll see the embedded YouTube / H5P player.
        if record.get('youtube_upload_id') or record.get('mirror_video_id'):
            flash('No local file — playing from cloud instead.', 'info')
        else:
            flash('Video file not found on disk.', 'warning')
        return redirect(url_for('lecture_detail', id=id))

    return send_file(file_path, as_attachment=False)

@app.route('/stream_facebook_file/<int:id>')
def stream_facebook_file(id):
    """Serve a Facebook file (video or photo) by its entry ID."""
    record = get_facebook_entry_by_id(id)
    if not record:
        flash('Entry not found', 'danger')
        return redirect(url_for('facebook_entries'))
    file_path = get_facebook_file_path(record)
    if not file_path or not os.path.exists(file_path):
        flash('File not found on disk.', 'warning')
        return redirect(url_for('facebook_detail', id=id))
    return send_file(file_path, as_attachment=False)

# ---------- Facebook routes ----------
@app.route('/facebook')
def facebook_entries():
    search = request.args.get('search', '')
    sort_by = request.args.get('sort', 'download_date')
    order = request.args.get('order', 'desc')
    records = list_facebook_entries()
    if search:
        search_lower = search.lower()
        records = [r for r in records if
                   search_lower in (r.get('title') or '').lower() or
                   search_lower in (r.get('uploader') or '').lower() or
                   search_lower in (r.get('facebook_id') or '').lower()]
    reverse = (order == 'desc')
    if sort_by == 'title':
        records.sort(key=lambda x: x.get('title') or '', reverse=reverse)
    elif sort_by == 'uploader':
        records.sort(key=lambda x: x.get('uploader') or '', reverse=reverse)
    elif sort_by == 'type':
        records.sort(key=lambda x: x.get('type') or '', reverse=reverse)
    elif sort_by == 'download_date':
        records.sort(key=lambda x: x.get('download_date') or '', reverse=reverse)
    else:
        records.sort(key=lambda x: x.get('download_date') or '', reverse=True)
    return render_template('facebook_entries.html', records=records, search=search, sort_by=sort_by, order=order)

@app.route('/facebook/<int:id>')
def facebook_detail(id):
    record = get_facebook_entry_by_id(id)
    if not record:
        flash('Entry not found', 'danger')
        return redirect(url_for('facebook_entries'))
    file_path = get_facebook_file_path(record)
    embed_info = get_facebook_embed_url(record)
    embed_url = embed_info[0] if embed_info else None
    embed_width = embed_info[1] if embed_info else None
    embed_height = embed_info[2] if embed_info else None
    return render_template('facebook_detail.html',
                           record=record,
                           file_path=file_path,
                           embed_url=embed_url,
                           embed_width=embed_width,
                           embed_height=embed_height)

@app.route('/facebook/delete/<int:id>', methods=['POST'])
@readonly_guard
def facebook_delete(id):
    record = get_facebook_entry_by_id(id)
    if not record:
        flash('Entry not found', 'danger')
        return redirect(url_for('facebook_entries'))
    # Delete file if exists
    file_path = get_facebook_file_path(record)
    if file_path and os.path.exists(file_path):
        try:
            os.remove(file_path)
            flash(f'File {os.path.basename(file_path)} deleted', 'success')
        except Exception as e:
            flash(f'Failed to delete file: {e}', 'danger')
    if delete_facebook_entry(id):
        flash('Entry deleted successfully', 'success')
    else:
        flash('Failed to delete entry', 'danger')
    return redirect(url_for('facebook_entries'))

# ---------- Question Bank Routes ----------
@app.route('/questions')
def question_list():
    search = request.args.get('search', '')
    sort_by = request.args.get('sort', 'question_date')
    order = request.args.get('order', 'desc')
    source_filter = request.args.get('source', '')

    try:
        page = max(1, int(request.args.get('page', 1)))
    except (ValueError, TypeError):
        page = 1

    try:
        per_page = int(request.args.get('per_page', 50))
        if per_page not in (25, 50, 100, 200):
            per_page = 50
    except (ValueError, TypeError):
        per_page = 50

    # ---- Build WHERE clause ----
    where_clauses = []
    params = []

    if search:
        like = f"%{search}%"
        where_clauses.append("""
            (subject LIKE %s OR institution LIKE %s OR chapter LIKE %s
             OR nepali_transcription LIKE %s OR english_transcription LIKE %s
             OR notes LIKE %s OR paper LIKE %s OR source LIKE %s
             OR syllabus_code LIKE %s OR level LIKE %s)
        """)
        params.extend([like] * 10)

    if source_filter:
        if source_filter == '__untagged__':
            where_clauses.append("(source IS NULL OR source = '')")
        else:
            where_clauses.append("source = %s")
            params.append(source_filter)

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    # ---- Validate sort column (prevent SQL injection) ----
    allowed_sort = {
        'id', 'question_date', 'institution', 'level', 'subject',
        'paper', 'syllabus_code', 'source', 'question_number',
        'marks', 'type',
    }
    if sort_by not in allowed_sort:
        sort_by = 'question_date'
    order_sql = 'DESC' if order.lower() == 'desc' else 'ASC'

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)

    # ---- Total count for pagination ----
    cursor.execute(f"SELECT COUNT(*) AS n FROM questions {where_sql}", params)
    total = cursor.fetchone()['n']

    total_pages = max(1, (total + per_page - 1) // per_page)
    if page > total_pages:
        page = total_pages
    offset = (page - 1) * per_page

    # ---- Fetch just this page ----
    cursor.execute(
        f"SELECT * FROM questions {where_sql} "
        f"ORDER BY {sort_by} {order_sql} "
        f"LIMIT %s OFFSET %s",
        params + [per_page, offset],
    )
    rows = cursor.fetchall()

    # ---- Distinct sources for the dropdown (cached list) ----
    cursor.execute("""
        SELECT DISTINCT source FROM questions
        WHERE source IS NOT NULL AND source != ''
        ORDER BY source
    """)
    sources = [row['source'] for row in cursor.fetchall()]

    cursor.close()
    conn.close()

    return render_template(
        'questions.html',
        questions=rows,
        search=search,
        sort_by=sort_by,
        order=order,
        sources=sources,
        source_filter=source_filter,
        page=page,
        per_page=per_page,
        total=total,
        total_pages=total_pages,
    )

@app.route('/question/<int:id>')
def question_detail(id):
    q = get_question_by_id(id)
    if not q:
        flash('Question not found', 'danger')
        return redirect(url_for('question_list'))

    # Cross-linked lectures
    from .question_bank import resolve_question_syllabus, find_lectures_for_chapter
    info = resolve_question_syllabus(q)
    lectures = []
    if info['paper_key'] and info['subject_code'] and info['chapter_code']:
        lectures = find_lectures_for_chapter(
            info['paper_key'], info['subject_code'], info['chapter_code']
        )

    return render_template('question_detail.html',
                           question=q,
                           syllabus_info=info,
                           lectures=lectures)

@app.route('/question/edit/<int:id>', methods=['GET', 'POST'])
@readonly_guard
def edit_question_web(id):
    q = get_question_by_id(id)
    if not q:
        flash('Question not found', 'danger')
        return redirect(url_for('question_list'))

    if request.method == 'POST':
        fields = [
            'question_date', 'institution', 'level', 'alias',
            'paper', 'syllabus_code', 'subject', 'chapter', 'group',
            'question_number', 'marks_breakdown', 'exam_type', 'source',
            'nepali_transcription', 'english_transcription',
            'notes', 'general_feedback', 'grader_info',
        ]
        updates = {}
        for f in fields:
            val = request.form.get(f, '').strip()
            old_val = '' if q.get(f) is None else str(q.get(f)).strip()
            if val != old_val:
                updates[f] = val or None

        marks_raw = request.form.get('marks', '').strip()
        old_marks = '' if q.get('marks') is None else str(q.get('marks')).strip()
        if marks_raw != old_marks:
            try:
                updates['marks'] = float(marks_raw) if marks_raw else None
            except ValueError:
                flash('Marks must be a valid number.', 'danger')
                return render_template('question_edit.html', question=q, papers=SC.get_papers())

        if not updates:
            flash('No changes made.', 'info')
            return redirect(url_for('question_detail', id=id))

        try:
            update_question(id, **updates)
            flash('Question updated successfully!', 'success')
            return redirect(url_for('question_detail', id=id))
        except Exception as e:
            flash(f'Error updating question: {e}', 'danger')

    return render_template('question_edit.html', question=q, papers=SC.get_papers())

@app.route('/question/delete/<int:id>', methods=['POST'])
@readonly_guard
def delete_question_web(id):
    q = get_question_by_id(id)
    if not q:
        flash('Question not found', 'danger')
        return redirect(url_for('question_list'))
    try:
        delete_question(id)
        flash('Question deleted successfully.', 'success')
    except Exception as e:
        flash(f'Error deleting question: {e}', 'danger')
    return redirect(url_for('question_list'))

@app.route('/question/paper')
def question_paper():
    date = request.args.get('date', '')
    institution = request.args.get('institution', '')
    level = request.args.get('level', '')
    alias = request.args.get('alias', '')
    paper = request.args.get('paper', '')

    # If no explicit alias was requested, derive it from the first result
    # so the header can show 'Level 6 (Business Officer)'.

    if not any([date, institution, level, paper]):
        return render_template('paper_form.html')

    results = get_questions_by_criteria(date=date, institution=institution,
                                        level=level, paper=paper)
    if not results:
        flash('No questions found for this paper.', 'warning')
        return render_template('paper_form.html', date=date, institution=institution,
                               level=level, paper=paper)

    from collections import defaultdict
    from .question_bank import _resolve_against_paper

    # When a specific paper is requested, group each question under THAT
    # paper's subject/chapter (not its primary's). Otherwise fall back
    # to the question's own subject field.
    context_paper = paper or None
    grouped = defaultdict(lambda: defaultdict(list))
    for q in results:
        if context_paper:
            info = _resolve_against_paper(q, context_paper)
            subj = info.get('subject_name') or q.get('subject') or ''
        else:
            subj = q.get('subject') or ''
        grp = q.get('group', 'General')
        grouped[grp][subj].append(q)

    first_q = results[0] if results else {}
    display_alias = alias or (first_q.get('alias') or '')
    display_level = level or (first_q.get('level') or '')

    # ---- Summary stats for the paper footer ----
    from collections import Counter as _Counter
    total_questions = len(results)
    total_marks = sum(
        int(q['marks']) for q in results
        if q.get('marks') and str(q.get('marks')).isdigit()
    )
    type_breakdown = _Counter(
        (q.get('type') or 'essay') for q in results
    ).most_common()
    sources_in_paper = sorted({
        (q.get('source') or '').strip()
        for q in results
        if (q.get('source') or '').strip()
    })
    # Resolve paper → display name for the header
    from .file_manager import _papers as _get_papers
    _pk = paper or (first_q.get('paper') or '')
    _paper_obj = _get_papers().get(_pk) if _pk else None

    return render_template('question_paper.html',
                           grouped=grouped,
                           date=date,
                           institution=institution,
                           level=display_level,
                           alias=display_alias,
                           paper=paper,
                           total_questions=total_questions,
                           total_marks=total_marks,
                           type_breakdown=type_breakdown,
                           sources_in_paper=sources_in_paper,
                           paper_obj=_paper_obj)

@app.route('/question/suggestions')
def question_suggestions():
    query = request.args.get('q', '').strip()
    field = request.args.get('field', '')
    if len(query) < 2:
        return jsonify([])

    if field:
        from .question_bank import get_distinct_values
        values = get_distinct_values(field, query)
        return jsonify(values)

    # fallback for main search (unchanged)
    rows = get_all_questions(search=query)
    suggestions_set = set()
    for row in rows:
        if row.get('question_date'):
            suggestions_set.add(str(row['question_date']))
        for f in ['institution', 'subject', 'paper', 'level', 'chapter', 'question_number']:
            val = row.get(f)
            if val:
                suggestions_set.add(str(val))
    suggestions = sorted(suggestions_set, key=lambda s: s.lower())[:10]
    return jsonify(suggestions)

@app.route('/questions/browse')
def browse_chapters():
    """List all chapters with question counts."""
    from .question_bank import get_distinct_chapters, get_questions_by_chapter
    chapters = get_distinct_chapters()
    chapter_data = []
    for ch in chapters:
        qs = get_questions_by_chapter(ch)
        chapter_data.append({
            'name': ch,
            'count': len(qs),
            'subject': qs[0]['subject'] if qs else '',
            'paper': qs[0]['paper'] if qs else '',
            'group': qs[0]['group'] if qs else '',
        })
    return render_template('browse_chapters.html', chapters=chapter_data)

@app.route('/questions/chapter/<path:chapter_code>')
def questions_by_chapter(chapter_code):
    """Show all questions for a specific chapter."""
    from .question_bank import get_questions_by_chapter
    questions = get_questions_by_chapter(chapter_code)
    if not questions:
        flash('No questions found for this chapter.', 'warning')
        return redirect(url_for('browse_chapters'))
    # Group by subject -> group
    grouped = {}
    for q in questions:
        subject = q.get('subject', 'Unknown')
        group = q.get('group', 'General')
        grouped.setdefault(subject, {}).setdefault(group, []).append(q)
    return render_template('questions_by_chapter.html',
                           questions=questions,
                           grouped=grouped,
                           chapter_code=chapter_code)

@app.route('/question/chapter/suggestions')
def chapter_suggestions():
    """Return JSON suggestions for chapter autocomplete."""
    query = request.args.get('q', '').strip()
    if len(query) < 2:
        return jsonify([])
    from .question_bank import get_distinct_chapters_like
    suggestions = get_distinct_chapters_like(query)
    return jsonify(suggestions)

@app.route('/converter', methods=['GET'])
@readonly_guard
def converter_home():
    return render_template('converter.html')

@app.route('/converter/import', methods=['POST'])
@readonly_guard
def converter_import():
    if 'file' not in request.files:
        flash('No file uploaded', 'danger')
        return redirect(url_for('converter_home'))
    file = request.files['file']
    if file.filename == '':
        flash('No file selected', 'danger')
        return redirect(url_for('converter_home'))

    filename = secure_filename(file.filename)
    ext = os.path.splitext(filename)[1].lower().lstrip('.')
    with tempfile.NamedTemporaryFile(delete=False, suffix='.'+ext) as tmp:
        file.save(tmp.name)
        tmp_path = tmp.name

    try:
        if ext in ('txt', 'text'):
            fmt = 'txt'
        elif ext == 'xml':
            fmt = 'xml'
        elif ext == 'json':
            fmt = 'json'
        else:
            flash(f'Unsupported file extension: {ext}', 'danger')
            os.unlink(tmp_path)
            return redirect(url_for('converter_home'))

        source = request.form.get('source', '').strip()
        if not source:
            flash('Source name is required to separate exam sets.', 'danger')
            os.unlink(tmp_path)
            return redirect(url_for('converter_home'))

        args = type('Args', (), {'verbose': True, 'bypass_duplicate': False, 'bypass_option': False, 'questions': None})()
        count, errors = import_from_file(tmp_path, fmt, source=source, args=args)
        flash(f'✅ Successfully imported {count} questions.', 'success')
        if errors:
            flash(f'⚠️ {len(errors)} errors occurred.', 'warning')
    except ConverterError as e:
        flash(f'❌ Import failed: {e}', 'danger')
    finally:
        os.unlink(tmp_path)
    return redirect(url_for('converter_home'))

@app.route('/converter/export', methods=['POST'])
@readonly_guard
def converter_export():
    fmt = request.form.get('format', 'xml')
    source = request.form.get('source_filter', '').strip()
    group = request.form.get('group_filter', '').strip()
    qtype = request.form.get('type_filter', '').strip()

    filters = {}
    if source:
        filters['source'] = source
    if group:
        filters['group_name'] = group
    if qtype:
        filters['type'] = qtype

    questions = get_questions(filters)
    if not questions:
        flash('No questions found matching the criteria.', 'warning')
        return redirect(url_for('converter_home'))

    with tempfile.NamedTemporaryFile(delete=False, suffix='.'+fmt) as tmp:
        tmp_path = tmp.name
    try:
        args = type('Args', (), {'verbose': False})()
        export_to_file(questions, tmp_path, fmt, args)
        return send_file(tmp_path, as_attachment=True, download_name=f'export.{fmt}')
    except Exception as e:
        flash(f'Export failed: {e}', 'danger')
        return redirect(url_for('converter_home'))
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)

def run_web_server(host='127.0.0.1', port=5000, debug=False):
    try:
        print_colored(f"[i] Starting web server on {host}:{port} (debug={debug})", COLORS.BLUE)
        app.run(host=host, port=port, debug=debug, use_reloader=False, threaded=True)
    except OSError as e:
        if "Address already in use" in str(e):
            print_colored(f"[!] Port {port} is already in use.", COLORS.RED)
            print_colored("[i] You can stop the other server or use a different port.", COLORS.YELLOW)
            print_colored("[i] To find and kill the process, run: fuser -k 5000/tcp", COLORS.BLUE)
        else:
            print_colored(f"[!] Failed to start server: {e}", COLORS.RED)
    except Exception as e:
        print_colored(f"[!] Web server crashed: {e}", COLORS.RED)
        print_colored("[i] Check the log above for details.", COLORS.YELLOW)
        print_colored("[i] You can restart the server from the menu.", COLORS.BLUE)

def search_questions_all_fields(search_term):
    """Return question IDs that match search_term in main table or options/pairs."""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    like = f"%{search_term}%"

    # Search main table
    sql_main = """
        SELECT id FROM questions
        WHERE subject LIKE %s OR institution LIKE %s OR chapter LIKE %s
           OR nepali_transcription LIKE %s OR english_transcription LIKE %s
           OR notes LIKE %s
    """
    cursor.execute(sql_main, (like, like, like, like, like, like))
    main_ids = [row['id'] for row in cursor.fetchall()]

    # Search options
    sql_options = """
        SELECT DISTINCT question_id FROM question_options
        WHERE text LIKE %s
    """
    cursor.execute(sql_options, (like,))
    option_ids = [row['question_id'] for row in cursor.fetchall()]

    # Search matching pairs (subquestion and answer)
    sql_pairs = """
        SELECT DISTINCT question_id FROM question_matching_pairs
        WHERE subquestion LIKE %s OR answer LIKE %s
    """
    cursor.execute(sql_pairs, (like, like))
    pair_ids = [row['question_id'] for row in cursor.fetchall()]

    # Union all IDs
    all_ids = set(main_ids + option_ids + pair_ids)

    cursor.close()
    conn.close()

    if not all_ids:
        return []

    # Fetch full question rows
    placeholders = ','.join(['%s'] * len(all_ids))
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"SELECT * FROM questions WHERE id IN ({placeholders})", list(all_ids))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows
