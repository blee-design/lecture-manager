"""
Question Bank Module – Student‑friendly Quick Lookup
- Type: "YYYY-MM-DD Institution Level [QNo]" to view a single question or whole paper.
- Also supports interactive forms for advanced search.
- Displays questions with marks, chapter (if any), and both transcriptions.
- Import from human‑readable .txt files (blocks separated by ---).
- Import/Export from JSON.
"""

import os
import csv
import json
import re
import shutil
import hashlib
from datetime import date, datetime
from collections import defaultdict
from decimal import Decimal
from types import SimpleNamespace
from .db import get_connection
from .utils import (
    print_colored, color_text, COLORS, clean_field, html_to_terminal,
    sanitize_for_json, resolve_export_path, resolve_import_path,
    export_default_hint,
)
from .question_converter.exceptions import (
    ConverterError,
    ValidationError,
    ParseError,
    DuplicateQuestionError,
    IOError,
    MissingCorrectOptionError,
    MultipleCorrectOptionsError,
    InsufficientOptionsError,
    MatchingPairError,
    UnknownQuestionTypeError,
)

_last_filtered_questions = None

TABLE_NAME = 'questions'

# Exam-type vocabulary. Store the short key; show the friendly label.
EXAM_TYPES = [
    ('open',        'Open Competition'),
    ('internal',    'Internal Competition'),
    ('promotional', 'Promotional'),
    ('other',       'Other'),
]

EXAM_TYPE_LABELS = {k: v for k, v in EXAM_TYPES}

# ============================================================
# Display helpers (ANSI-aware) + syllabus linking
# ============================================================
_QB_WIDTH = 76
_ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')


def _vlen(s):
    """Visible width of a string (strips ANSI)."""
    return len(_ANSI_RE.sub('', s))


def _rule():
    return "─" * _QB_WIDTH


def _title_rule(text):
    """Centered text with side rules."""
    padded = f"  {text}  "
    vis = _vlen(padded)
    side = max(0, (_QB_WIDTH - vis) // 2)
    left = "─" * side
    right = "─" * max(0, _QB_WIDTH - side - vis)
    return left + padded + right


def _section_header(text):
    return color_text(f"  {text}", COLORS.CYAN, bold=True)


# ---------- Syllabus resolver ----------
_SYLLABUS_CODE_RE = re.compile(r'\b(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?(?:-\d+)?)\b')


def resolve_question_syllabus(q):
    """
    Return a dict describing the question's syllabus context:
      {paper_key, paper_display, subject_code, subject_name,
       chapter_code, chapter_name, code_display, reason}

    'reason' is a short string explaining how we resolved it
    ('code match', 'chapter name match', 'raw code', 'none').
    """
    from .file_manager import _papers, describe_syllabus_id, _chapter_lookup, _subject_lookup

    out = {
        'paper_key': q.get('paper'),
        'paper_display': None,
        'subject_code': None,
        'subject_name': None,
        'chapter_code': None,
        'chapter_name': None,
        'code_display': None,
        'reason': 'none',
    }

    paper_key = out['paper_key']

    # ---- Prefer the P-prefix inside the chapter text when present ----
    # When the `paper` field and the code prefix disagree, the code prefix
    # wins — the paper field records which *exam paper* the question came
    # from, but the code tells us where in the syllabus tree it belongs.
    # Example: 'Paper: Paper I' + 'Chapter: X (P3-C3.1)' → use paper_iii.
    chapter_text = q.get('chapter') or ''
    prefix_match = re.search(r'\(P(\d)-', chapter_text)
    if prefix_match:
        inferred = {'1': 'paper_i', '2': 'paper_ii', '3': 'paper_iii'}.get(prefix_match.group(1))
        if inferred and inferred in _papers():
            paper_key = inferred
            out['paper_key'] = inferred
            out['reason'] = 'inferred from chapter code prefix'

    # Paper display
    if paper_key:
        papers = _papers()
        if paper_key in papers:
            out['paper_display'] = papers[paper_key]['display_name']
        else:
            out['paper_display'] = paper_key

    # Try to extract a numeric code from syllabus_code, then chapter
    candidate = None
    for source in (q.get('syllabus_code') or '', q.get('chapter') or ''):
        m = _SYLLABUS_CODE_RE.search(str(source))
        if m:
            candidate = m.group(1)
            break

    if not paper_key:
        # No paper at all → can't resolve a code against anything
        out['code_display'] = candidate or (q.get('syllabus_code') or '').strip() or None
        return out

    if candidate:
        out['code_display'] = candidate
        desc = describe_syllabus_id(candidate, paper_key)
        out['subject_code'] = desc.get('subject_code')
        out['subject_name'] = desc.get('subject_name')
        out['chapter_code'] = desc.get('chapter_code')
        out['chapter_name'] = desc.get('chapter_name')
        if out['chapter_name'] or out['subject_name']:
            out['reason'] = 'code match'
            return out

    # Fallback: raw text
    out['code_display'] = (q.get('syllabus_code') or '').strip() or None

    # Fallback: match chapter name text
    chapter_text = (q.get('chapter') or '').strip().lower()
    if chapter_text and paper_key:
        lookup = _chapter_lookup()
        for (p, s, c), name in lookup.items():
            if p == paper_key and name.lower() in chapter_text:
                out['subject_code'] = s
                out['chapter_code'] = c
                out['chapter_name'] = name
                out['subject_name'] = _subject_lookup().get((paper_key, s))
                out['reason'] = 'chapter name match'
                return out

    if out['code_display']:
        out['reason'] = 'raw code'
    return out


def detect_subject_chapter_from_syllabus(paper_key, syllabus_code):
    """
    Auto-detect (subject_name, chapter_name, group, normalized_code)
    from `paper_key` and a syllabus code such as '1.2', '01.02', or even
    a 3-part lecture code '1.2.3' (where the 3rd part is ignored).
    """
    if not paper_key or not syllabus_code:
        return None, None, None, None

    raw = str(syllabus_code).strip()
    m = re.search(r'(\d{1,2})\.(\d{1,2})', raw)
    if not m:
        return None, None, None, None

    subj_code = f"{int(m.group(1)):02d}"
    chap_code = f"{int(m.group(2)):02d}"
    norm_code = f"{subj_code}.{chap_code}"

    subject_name = None
    chapter_name = None
    group_val = None

    try:
        from . import syllabus_config as SC
        subjects = SC.get_subjects(paper_key=paper_key, active_only=False)
        matched_subj = None
        for s in subjects:
            s_code = str(s.get('chapter') or '').strip().zfill(2)
            if s_code == subj_code:
                matched_subj = s
                subject_name = (s.get('name') or '').strip() or None
                group_val = (s.get('group') or '').strip() or None
                break

        if matched_subj:
            chapters = SC.get_chapters(subject_id=matched_subj['id'], active_only=False)
            for ch in chapters:
                c_code = str(ch.get('chapter_code') or '').strip().zfill(2)
                if c_code == chap_code:
                    c_name = (ch.get('name') or '').strip()
                    if c_name:
                        chapter_name = f"{c_name} ({norm_code})"
                    break
    except Exception:
        pass

    if not subject_name or not chapter_name or not group_val:
        try:
            conn = get_connection()
            cur = conn.cursor(dictionary=True)
            cur.execute(
                "SELECT id, name, `group` FROM subjects WHERE paper = %s AND LPAD(TRIM(chapter), 2, '0') = %s LIMIT 1",
                (paper_key, subj_code),
            )
            s_row = cur.fetchone()
            subj_id = None
            if s_row:
                subj_id = s_row['id']
                if not subject_name and s_row.get('name'):
                    subject_name = s_row['name'].strip()
                if not group_val and s_row.get('group'):
                    group_val = s_row['group'].strip()

            if not chapter_name and subj_id:
                cur.execute(
                    "SELECT name FROM chapters WHERE subject_id = %s AND LPAD(TRIM(chapter_code), 2, '0') = %s LIMIT 1",
                    (subj_id, chap_code),
                )
                c_row = cur.fetchone()
                if c_row and c_row.get('name'):
                    chapter_name = f"{c_row['name'].strip()} ({norm_code})"
            cur.close()
            conn.close()
        except Exception:
            pass

    if not chapter_name:
        chapter_name = f"Chapter {chap_code} ({norm_code})"

    return subject_name, chapter_name, group_val, norm_code


def detect_syllabus_defaults(paper_key, syllabus_code=None):
    """
    Resolve all common question fields from `paper_key` (via papers -> syllabi)
    and optional `syllabus_code`:
      institution, level, alias, subject, chapter, group, syllabus_code.
    """
    result = {
        'institution': None,
        'institution_abbr': None,
        'level': None,
        'alias': None,
        'subject': None,
        'chapter': None,
        'group': None,
        'syllabus_code': None,
    }
    if not paper_key:
        return result

    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT s.institution, s.institution_abbr, s.level, s.alias
            FROM papers p
            JOIN syllabi s ON p.syllabus_id = s.id
            WHERE p.paper_key = %s
            LIMIT 1
            """,
            (paper_key,),
        )
        row = cur.fetchone()
        cur.close()
        conn.close()
        if row:
            if row[0] and str(row[0]).strip():
                result['institution'] = str(row[0]).strip()
            if row[1] and str(row[1]).strip():
                result['institution_abbr'] = str(row[1]).strip()
            if row[2] is not None and str(row[2]).strip():
                raw_lvl = str(row[2]).strip()
                lvl_num, lvl_alias = split_level_and_alias(raw_lvl)
                result['level'] = lvl_num or raw_lvl
                if lvl_alias:
                    result['alias'] = lvl_alias
            if row[3] and str(row[3]).strip():
                result['alias'] = str(row[3]).strip()
    except Exception:
        pass

    if not result['level']:
        m_lvl = re.search(r'(?:^|[_-])l(\d+)(?:$|[_-])', str(paper_key).lower())
        if m_lvl:
            result['level'] = m_lvl.group(1)

    if syllabus_code:
        det_subj, det_chap, det_grp, norm_code = detect_subject_chapter_from_syllabus(
            paper_key, syllabus_code
        )
        result['subject'] = det_subj
        result['chapter'] = det_chap
        result['group'] = det_grp
        result['syllabus_code'] = norm_code

    return result


def _pick_paper_interactive(current_paper=None, allow_clear=False, prompt_label="Choose paper"):
    """
    Display configured papers from syllabus_config so the user can select
    by number instead of typing raw paper_key strings like 'nrb_l6_paper_i'.
    Returns:
      - paper_key (str) if selected
      - None if cleared or cancelled
      - '__SKIP__' if user pressed Enter to keep current value
    """
    from . import syllabus_config as SC

    papers = SC.get_papers(active_only=False) or []
    syllabi = {s['id']: s for s in (SC.get_syllabi(active_only=False) or [])}

    if not papers:
        raw = input(color_text(
            f"  Paper key [{current_paper or ''}]: ", COLORS.MAGENTA
        )).strip()
        if not raw:
            return '__SKIP__'
        if allow_clear and raw.lower() in ('clear', 'none', 'null'):
            return None
        return raw

    from collections import defaultdict

    grouped = defaultdict(list)
    ordered_syl_ids = []
    for p in papers:
        sid = p.get('syllabus_id')
        if sid not in grouped:
            ordered_syl_ids.append(sid)
        grouped[sid].append(p)

    indexed_papers = []
    print()
    print_colored("  " + _title_rule("📄 SELECT SYLLABUS PAPER"), COLORS.CYAN)

    for sid in ordered_syl_ids:
        syl = syllabi.get(sid)
        if syl:
            lvl_str = f"  ·  Level {syl['level']}" if syl.get('level') else ""
            syl_header = f"{syl.get('display_name') or 'Syllabus'}{lvl_str}"
        else:
            syl_header = "Other / Unassigned Syllabus"

        print()
        print_colored(f"  📚  {syl_header}", COLORS.CYAN, bold=True)
        print("  " + "─" * (_QB_WIDTH - 6))

        for p in grouped[sid]:
            indexed_papers.append(p)
            idx_num = len(indexed_papers)
            pk = p.get('paper_key') or ''
            disp = p.get('display_name') or pk
            cur_badge = (
                f"  {color_text('★ current', COLORS.GREEN, bold=True)}"
                if current_paper and pk == current_paper else ""
            )
            print(f"     {color_text(f'{idx_num:2}.', COLORS.WHITE, bold=True)} "
                  f"{disp:<38} {color_text(f'[{pk}]', COLORS.BLUE)}{cur_badge}")

    custom_idx = len(indexed_papers) + 1
    print()
    print("  " + "─" * (_QB_WIDTH - 4))
    print(f"     {custom_idx:2}. {color_text('Type custom paper key manually', COLORS.WHITE)}")
    if allow_clear:
        print(f"      c. {color_text('Clear paper (set to None)', COLORS.YELLOW)}")
    print(f"      0. {color_text('Cancel / keep current', COLORS.WHITE)}")
    print_colored("  " + "─" * (_QB_WIDTH - 4), COLORS.CYAN)

    raw = input(color_text(f"\n  {prompt_label}: ", COLORS.MAGENTA)).strip().lower()
    if raw == '' or raw == '0':
        return '__SKIP__'
    if allow_clear and raw == 'c':
        return None
    if raw.isdigit():
        idx = int(raw)
        if 1 <= idx <= len(indexed_papers):
            return indexed_papers[idx - 1].get('paper_key')
        if idx == custom_idx:
            manual = input(color_text("  Enter paper_key: ", COLORS.MAGENTA)).strip()
            return manual if manual else '__SKIP__'

    print_colored("[!] Invalid selection.", COLORS.RED)
    return '__SKIP__'

    raw = input(color_text(f"  {prompt_label}: ", COLORS.MAGENTA)).strip().lower()
    if raw == '' or raw == '0':
        return '__SKIP__'
    if allow_clear and raw == 'c':
        return None
    if raw.isdigit():
        idx = int(raw)
        if 1 <= idx <= len(papers):
            return papers[idx - 1].get('paper_key')
        if idx == custom_idx:
            manual = input(color_text("  Enter paper_key: ", COLORS.MAGENTA)).strip()
            return manual if manual else '__SKIP__'

    print_colored("[!] Invalid selection.", COLORS.RED)
    return '__SKIP__'

def get_question_links(qid):
    """
    Return every link row for a question, primary first.
    Returns [] on older DBs where the table doesn't exist yet.
    """
    try:
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT * FROM question_links
            WHERE question_id = %s
            ORDER BY is_primary DESC, id
        """, (qid,))
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
        return rows
    except Exception:
        return []


def resolve_question_all_syllabi(q):
    """
    Return a list of fully-resolved link dicts — one per syllabus this
    question appears in. The primary link is first. If the junction
    table is empty for this question, falls back to the legacy single
    resolver (so nothing breaks on un-migrated data).
    """
    from .file_manager import describe_syllabus_id, _papers
    from . import syllabus_config as SC

    links = get_question_links(q.get('id'))
    if not links:
        return [resolve_question_syllabus(q)]

    papers  = {p['paper_key']: p for p in SC.get_papers(active_only=False)}
    syllabi = {s['id']: s for s in SC.get_syllabi(active_only=False)}

    out = []
    for link in links:
        paper = papers.get(link['paper_key'])
        if not paper:
            continue
        desc = describe_syllabus_id(link['syllabus_code'], link['paper_key'])
        syll = syllabi.get(paper.get('syllabus_id')) if paper else None

        out.append({
            'link_id':          link['id'],
            'is_primary':       bool(link['is_primary']),
            'paper_key':        link['paper_key'],
            'paper_display':    paper['display_name'],
            'syllabus_id':      syll['id']      if syll else None,
            'syllabus_display': syll['display_name'] if syll else None,
            'syllabus_level':   syll.get('level')   if syll else None,
            'subject_code':     desc.get('subject_code'),
            'subject_name':     desc.get('subject_name'),
            'chapter_code':     desc.get('chapter_code'),
            'chapter_name':     desc.get('chapter_name'),
            'code_display':     link['syllabus_code'],
        })
    return out

def _resolve_against_paper(q, paper_key):
    """Return the link dict for `paper_key` if the question is linked to it,
    otherwise fall back to the primary link."""
    if not paper_key:
        return resolve_question_syllabus(q)
    for info in resolve_question_all_syllabi(q):
        if info.get('paper_key') == paper_key:
            return info
    return resolve_question_syllabus(q)

# ---------- Database ----------
def create_question_table():
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(f"""
        CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
            id INT AUTO_INCREMENT PRIMARY KEY,
            source VARCHAR(255) NULL,
            question_date VARCHAR(20),
            institution VARCHAR(255),
            institution_abbr VARCHAR(50),
            subject VARCHAR(255),
            paper VARCHAR(100),
            `group` VARCHAR(100),
            marks DECIMAL(10,2) NULL,
            marks_breakdown VARCHAR(100) NULL,
            chapter VARCHAR(255),
            question_number VARCHAR(50),
            nepali_transcription TEXT,
            english_transcription TEXT,
            level VARCHAR(100),
            notes TEXT NULL,
            general_feedback TEXT NULL,
            fraction_correct DECIMAL(10,2) DEFAULT 100.00,
            fraction_wrong DECIMAL(10,2) DEFAULT -20.00,
            shuffle_answers BOOLEAN DEFAULT TRUE,
            show_num_correct BOOLEAN DEFAULT FALSE,
            correct_feedback TEXT NULL,
            partially_correct_feedback TEXT NULL,
            incorrect_feedback TEXT NULL,
            response_lines INT DEFAULT 15,
            attachments INT DEFAULT 0,
            filetypes VARCHAR(255) DEFAULT '.doc,.docx,.pdf,.png,.jpg,.jpeg',
            maxbytes INT DEFAULT 2097152,
            grader_info TEXT NULL,
            penalty DECIMAL(10,2) DEFAULT 0.00,
            feedback_true TEXT NULL,
            feedback_false TEXT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            INDEX idx_subject (subject),
            INDEX idx_institution (institution),
            INDEX idx_institution_abbr (institution_abbr),
            INDEX idx_paper (paper),
            INDEX idx_level (level)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """)
    conn.commit()
    cursor.close()
    conn.close()
    print_colored("[✓] Question table ready.", COLORS.GREEN)

def search_questions_by_chapter(chapter_pattern):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM questions WHERE chapter LIKE %s", (f"%{chapter_pattern}%",))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return _attach_children_to_questions(rows)

def _should_clear_english(nepali, english):
    """Return True if english is non‑empty and identical to nepali (ignoring case/trim)."""
    if not english or not nepali:
        return False
    return nepali.strip().lower() == english.strip().lower()

def normalize_question_number(qno):
    """
    Clean a question number for storage.

    - Trim whitespace
    - Strip an optional 'Q' / 'Q.' / 'Question ' prefix
    - Reject empty → None (so it becomes NULL, not '00')
    - Leave everything else as typed:  '1', '01', '1a', '1(a)', '1.5', '10a'

    Display-side: whatever comes out of this is what the user sees.
    Comparison/sort use the helpers below.
    """
    if qno is None:
        return None
    s = str(qno).strip()
    if not s:
        return None
    # Strip common prefixes
    s = re.sub(r'^(?:Q\.?\s*|Question\s+)', '', s, flags=re.IGNORECASE).strip()
    if not s:
        return None
    if len(s) > 50:
        s = s[:50]
    return s


def canonical_qno(qno):
    """
    Canonical form for comparison only (dup detection, equality).
    '01', '1', 'Q1', 'Q.1'  →  '1'
    '1A'                    →  '1a'
    '1a'                    →  '1a'
    '1.5', '1(a)'           →  unchanged (structure preserved)
    """
    if qno is None:
        return None
    s = str(qno).strip()
    if not s:
        return None
    s = re.sub(r'^(?:Q\.?\s*|Question\s+)', '', s, flags=re.IGNORECASE).strip()
    # Strip leading zeros from the numeric prefix only
    m = re.match(r'^0*(\d+)(.*)$', s)
    if m:
        return f"{int(m.group(1))}{m.group(2).lower()}"
    return s.lower()


def sort_key_qno(qno):
    """
    Python-side sort key: numeric prefix, then remainder.
    '1' < '1a' < '1b' < '2' < '10' < '10a' < '10b' < '11'
    Non-numeric labels sort after numeric ones.
    """
    if not qno:
        return (999999, '', '')
    s = canonical_qno(qno) or ''
    m = re.match(r'^(\d+)(.*)$', s)
    if m:
        return (int(m.group(1)), m.group(2), '')
    return (999998, s, '')

def format_bilingual_text(nepali, english):
    """Display Nepali and English combined.
    - Both present: 'Nepali (English)'
    - Only one present: just that one, no brackets
    - Neither: empty string
    """
    nepali = (nepali or '').strip()
    english = (english or '').strip()
    if nepali and english:
        return f"{nepali} ({english})"
    return nepali or english

def split_level_and_alias(raw):
    """
    Split a combined 'level' string into (level_number, alias).

    Handles these patterns:
      'Level 6 (Business Officer)'  → ('6', 'Business Officer')
      'Level 6 - Business Officer'  → ('6', 'Business Officer')
      'Level 6 Business Officer'    → ('6', 'Business Officer')
      'Level 6'                     → ('6', None)
      'Officer Level 6'             → ('6', 'Officer')
      'Business Officer Level 6'    → ('6', 'Business Officer')
      '6 Business Officer'          → ('6', 'Business Officer')
      'Business Officer 6'          → ('6', 'Business Officer')
      '6'                           → ('6', None)
      '6/7'                         → ('6/7', None)
      'Business Officer'            → (None, 'Business Officer')
      'Credit Officer - Technical'  → (None, 'Credit Officer - Technical')

    Returns (level_or_None, alias_or_None).
    """
    if raw is None:
        return None, None
    s = str(raw).strip()
    if not s:
        return None, None

    s = re.sub(r'\s+', ' ', s)

    # Case 1: pure number, or '6/7', '6,7', '6-7' → level only
    if re.fullmatch(r'\d{1,2}(?:[/,\-]\d{1,2})*', s):
        return s, None

    # Case 2: 'Level N ...' — Level at the start
    m = re.match(r'^Level\s+(\d{1,2}(?:[/,\-]\d{1,2})*)\s*(.*)$', s, re.IGNORECASE)
    if m:
        level_num = m.group(1)
        rest = _clean_alias(m.group(2))
        return level_num, rest

    # Case 3: '<prefix> Level N [suffix]' — Level in the middle/end,
    # optional parenthesised suffix after the number.
    m = re.match(r'^(.+?)\s+Level\s+(\d{1,2}(?:[/,\-]\d{1,2})*)\s*(.*)$',
                 s, re.IGNORECASE)
    if m:
        prefix    = _clean_alias(m.group(1))
        level_num = m.group(2)
        suffix    = m.group(3).strip()
        if suffix:
            suffix = suffix.strip().strip('()').strip()
            suffix = re.sub(r'^[\-–—:]\s*', '', suffix).strip()
            alias_text = f"{prefix} ({suffix})" if prefix else suffix
        else:
            alias_text = prefix
        return level_num, _clean_alias(alias_text)

    # Case 4: 'N <rest>' — number first, alias after
    m = re.match(r'^(\d{1,2}(?:[/,\-]\d{1,2})*)\s+(.+)$', s)
    if m:
        return m.group(1), _clean_alias(m.group(2))

    # Case 5: '<rest> N' — trailing 1-2 digit number as level
    m = re.match(r'^(.+?)\s+(\d{1,2}(?:[/,\-]\d{1,2})*)$', s)
    if m:
        return m.group(2), _clean_alias(m.group(1))

    # Case 6: no number → whole thing is alias
    return None, s

def _clean_alias(text):
    """Trim, strip wrapping parens, drop leading/trailing dashes/colons."""
    if not text:
        return None
    t = text.strip().strip('()').strip()
    t = re.sub(r'^[\-–—:]\s*', '', t).strip()
    t = re.sub(r'[\-–—:]\s*$', '', t).strip()
    t = re.sub(r'\s+', ' ', t)
    return t or None

def format_level_alias(level, alias):
    """
    Recombine level + alias for display.
      ('6',  'Business Officer') → 'Level 6 (Business Officer)'
      ('6',  None)               → 'Level 6'
      (None, 'Business Officer') → 'Business Officer'
      (None, None)               → ''
    """
    level = (level or '').strip()
    alias = (alias or '').strip()
    level_is_numeric = bool(re.fullmatch(r'\d{1,2}(?:[/,\-]\d{1,2})*', level))
    if level and alias:
        prefix = f"Level {level}" if level_is_numeric else level
        return f"{prefix} ({alias})"
    if level:
        return f"Level {level}" if level_is_numeric else level
    return alias

def _fmt_marks(val):
    """Format a marks value for display: 10 → '10', 7.5 → '7.5'."""
    if val is None or val == '':
        return ''
    try:
        f = float(val)
        if f.is_integer():
            return str(int(f))
        return f"{f:g}"
    except (ValueError, TypeError):
        return str(val)


def _format_marks_display(q):
    """
    Return the marks string for a question:
      - total only        → '10'
      - breakdown + total → '2+4+4=10'
      - breakdown only    → '2+4+4'
      - neither           → ''
    """
    marks     = q.get('marks')
    breakdown = (q.get('marks_breakdown') or '').strip()

    if breakdown and marks not in (None, ''):
        return f"{breakdown}={_fmt_marks(marks)}"
    if marks not in (None, ''):
        return _fmt_marks(marks)
    return breakdown

def _short_preview(text, max_len=50):
    """Truncate text at a word boundary with '…' if longer than max_len."""
    if not text:
        return ''
    text = re.sub(r'\s+', ' ', str(text)).strip()
    if len(text) <= max_len:
        return text
    cut = text[:max_len]
    sp = cut.rfind(' ')
    if sp > max_len * 0.6:
        cut = cut[:sp]
    return cut.rstrip(' ,;:') + '…'


def get_or_create_passage(content, title=None):
    """
    Return the passage id for the given content, creating it if new.
    Deduplicates by md5 of normalized content, so importing the same
    passage from multiple files reuses one row.
    """
    if not content or not content.strip():
        return None
    normalized = content.strip().replace('\r\n', '\n').replace('\r', '\n')
    h = hashlib.md5(normalized.encode('utf-8')).hexdigest()

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id FROM passages WHERE content_hash = %s", (h,))
        row = cursor.fetchone()
        if row:
            return row['id']
        cursor.execute(
            "INSERT INTO passages (content_hash, title, content) VALUES (%s, %s, %s)",
            (h, title, normalized),
        )
        conn.commit()
        return cursor.lastrowid
    except Exception as e:
        print_colored(f"[!] get_or_create_passage failed: {e}", COLORS.RED)
        return None
    finally:
        cursor.close()
        conn.close()


def get_passage(passage_id):
    """Fetch a passage row by id, or None."""
    if not passage_id:
        return None
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM passages WHERE id = %s", (passage_id,))
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    return row


def _list_question_sources(questions):
    """
    Return a sorted list of distinct source tags from a set of questions.
    Empty sources appear as '(untagged)' and always sort last.
    """
    seen = set()
    has_untagged = False
    for q in questions:
        s = (q.get('source') or '').strip()
        if s:
            seen.add(s)
        else:
            has_untagged = True
    result = sorted(seen, key=str.lower)
    if has_untagged:
        result.append('(untagged)')
    return result


def _filter_by_source(questions, source_filter):
    """
    Filter questions by source. `source_filter` can be:
      - None              : no filtering (return all)
      - '(untagged)'      : questions with no source
      - '<source string>' : case-insensitive exact match on source
    """
    if source_filter is None:
        return questions
    if source_filter == '(untagged)':
        return [q for q in questions if not (q.get('source') or '').strip()]
    target = source_filter.strip().lower()
    return [q for q in questions
            if (q.get('source') or '').strip().lower() == target]


def _pick_source_filter(all_questions, current_filter):
    """
    Show a menu of source tags and return the chosen filter value.

    Returns:
      None              → "All sources" was chosen
      '(untagged)'      → "Untagged only" was chosen
      '<source string>' → a specific source was chosen
      '__SKIP__'        → cancel, keep the current filter unchanged
    """
    sources = _list_question_sources(all_questions)
    if not sources:
        print_colored("[i] No source tags exist on any question yet.",
                      COLORS.YELLOW)
        input("Press Enter to continue...")
        return '__SKIP__'

    # Pre-compute counts so the menu shows impact
    counts = {None: len(all_questions)}
    for s in sources:
        counts[s] = len(_filter_by_source(all_questions, s))

    print()
    print_colored("  🗂  FILTER BY SOURCE", COLORS.CYAN, bold=True)
    print_colored("  " + "─" * 60, COLORS.CYAN)

    marker_all = color_text("  ← active", COLORS.GREEN) if current_filter is None else ""
    print(f"   1. All sources  {color_text(f'({counts[None]})', COLORS.WHITE)}{marker_all}")

    for i, s in enumerate(sources, 2):
        marker = color_text("  ← active", COLORS.GREEN) if s == current_filter else ""
        label = s if s != '(untagged)' else color_text('(untagged)', COLORS.YELLOW)
        print(f"   {i}. {label}  {color_text(f'({counts[s]})', COLORS.WHITE)}{marker}")

    print("   0. Cancel (keep current filter)")
    print_colored("  " + "─" * 60, COLORS.CYAN)

    choice = input(color_text(f"Choose (0-{len(sources)+1}): ", COLORS.MAGENTA)).strip()
    if not choice or choice == '0' or not choice.isdigit():
        return '__SKIP__'
    idx = int(choice)
    if idx == 1:
        return None
    if 2 <= idx <= len(sources) + 1:
        return sources[idx - 2]
    return '__SKIP__'

def _render_block(html_content, indent="     "):
    """
    Render HTML content to terminal text with a uniform left margin.

    Every non-empty line of the rendered output gets `indent` prepended,
    so multi-line output from html_to_terminal (headings, lists, tables,
    blockquotes) stays visually aligned with the surrounding CLI prompt.
    """
    if not html_content:
        return ""
    text = html_to_terminal(html_content)
    if not text:
        return ""
    return "\n".join(
        (indent + line) if line.strip() else ""
        for line in text.split("\n")
    )


def _print_labeled(label, html_content, indent="     ", cont_indent=None):
    """
    Print `label` followed by rendered HTML content.

    • Single-line content → printed inline: "<indent><label> <text>"
    • Multi-line content  → label on its own line, then the block is
                            printed with every line indented to
                            `cont_indent` (defaults to `indent`).

    Skips printing entirely if the rendered content is empty.
    """
    if not html_content:
        return
    text = html_to_terminal(html_content)
    if not text:
        return
    if "\n" not in text:
        print(f"{indent}{label} {text}")
    else:
        if cont_indent is None:
            cont_indent = indent
        print(f"{indent}{label}")
        for line in text.split("\n"):
            print(f"{cont_indent}{line}" if line.strip() else "")

def _parse_id_list(text):
    """
    Parse an ID filter string into (include_set, exclude_set).

    A leading '!' marks exclusion. Both '..' and '...' work for ranges.

    Examples:
        5                → ({5}, {})
        5,10,20          → ({5,10,20}, {})
        !5               → ({}, {5})
        5..10            → ({5,...,10}, {})
        !5..10,!20       → ({}, {5,...,10,20})
        5,10..15,!20     → ({5,10,...,15}, {20})

    Malformed parts are silently ignored. Returns (set(), set()) if
    nothing valid was parsed.
    """
    include = set()
    exclude = set()
    if not text:
        return include, exclude
    for part in str(text).split(','):
        part = part.strip()
        if not part:
            continue
        negate = part.startswith('!')
        if negate:
            part = part[1:].strip()
            if not part:
                continue
        part = part.replace('...', '..')
        target = exclude if negate else include
        if '..' in part:
            a_str, _, b_str = part.partition('..')
            try:
                a, b = int(a_str.strip()), int(b_str.strip())
                if a > b:
                    a, b = b, a
                target.update(range(a, b + 1))
            except ValueError:
                continue
        else:
            try:
                target.add(int(part))
            except ValueError:
                continue
    return include, exclude

def _get_filtered_questions_interactive():
    """
    Interactive filter menu. Shows live counts via SQL COUNT, but only
    fetches rows when the user hits Execute. Never loads the full bank.
    """
    from .question_converter.db_handler import get_questions, count_questions

    filters = {
        'id': '', 'date': '', 'institution': '', 'level': '', 'alias': '',
        'paper': '', 'source': '', 'group': '', 'subject': '',
        'chapter': '', 'type': '',
    }

    display_labels = {
        'id': 'Question IDs  (e.g. 5,10..15,20)',
        'date': 'Question Date',
        'institution': 'Institution',
        'level': 'Level',
        'alias': 'Alias (role)',
        'paper': 'Paper',
        'source': 'Source  (e.g. NRB L6 Paper I)',
        'group': 'Group',
        'subject': 'Subject',
        'chapter': 'Chapter',
        'type': 'Type',
    }

    def _filters_to_query(f):
        """Translate the interactive filters dict to db_handler filter keys."""
        q = {}
        if f.get('id'):
            inc, exc = _parse_id_list(f['id'])
            if inc:
                q['id_list'] = inc
            if exc:
                q['id_exclude'] = exc
        for k in ('date', 'institution', 'level', 'alias',
                  'paper', 'source', 'group', 'subject', 'chapter', 'type'):
            if f.get(k):
                q[k] = f[k]
        return q

    def show_filters():
        print("\n" + "─" * 60)
        print_colored("  CURRENT FILTERS", COLORS.YELLOW, bold=True)
        print("─" * 60)
        for i, (key, value) in enumerate(filters.items(), 1):
            display = value if value else color_text("(not set)", COLORS.RED)
            label = display_labels.get(key, key.replace('_', ' ').title())
            print(f"  {i:2}. {label:28}: {display}")
        print("─" * 60)

    while True:
        show_filters()

        query = _filters_to_query(filters)

        # ---- Fast SQL count (no rows fetched) ----
        try:
            total = count_questions(query)
        except Exception as e:
            print_colored(f"[!] Query failed: {e}", COLORS.RED)
            total = 0

        print_colored(f"[i] {total} question(s) match current filters.", COLORS.BLUE)

        # Small preview — only fetch if the result set is tiny
        if 0 < total <= 5:
            try:
                preview = get_questions(query)
            except Exception:
                preview = []
            if preview:
                print(f"\n  {color_text('Preview:', COLORS.CYAN)}")
                for q in preview:
                    qid = q.get('id', '?')
                    date = q.get('question_date', '')
                    inst = (q.get('institution') or '')[:22]
                    subj = (q.get('subject') or '')[:22]
                    qno = q.get('question_number', '')
                    print(f"  {qid:>5} | {date} | {inst:<22} | {subj:<22} | Q{qno}")

        print("\n  " + color_text("OPTIONS:", COLORS.WHITE, bold=True))
        print(f"  1-{len(filters)}. Edit filter (by number)")
        print("        Values: comma list · '..' for range · '!' to exclude")
        print("  90.  " + color_text("Execute with current filters", COLORS.GREEN, bold=True))
        print("   0.  " + color_text("Cancel", COLORS.RED))
        print("   c.  " + color_text("Clear all filters", COLORS.YELLOW))
        print("─" * 60)

        choice = input(color_text("Choose an option: ", COLORS.MAGENTA)).strip().lower()

        if choice == '90':
            # Fetch only now — on demand
            try:
                filtered = get_questions(query)
            except Exception as e:
                print_colored(f"[!] Fetch failed: {e}", COLORS.RED)
                return [], True
            return filtered, False

        if choice == '0':
            return [], True

        if choice == 'c':
            for key in filters:
                filters[key] = ''
            print_colored("[✓] All filters cleared.", COLORS.GREEN)
            continue

        if choice.isdigit() and 1 <= int(choice) <= len(filters):
            idx = int(choice) - 1
            key = list(filters.keys())[idx]
            current = filters[key]
            label = display_labels.get(key, key.replace('_', ' ').title())
            MULTI = {'id', 'date', 'paper', 'source', 'level',
                     'type', 'group', 'institution', 'subject'}
            RANGE_OK = {'id', 'date'}
            if key in MULTI:
                hint = " (comma list"
                if key in RANGE_OK:
                    hint += ", '..' for range"
                hint += ", '!' to exclude)"
            elif key in ('alias', 'chapter'):
                hint = " (* = has value, - = empty)"
            else:
                hint = ""
            type_choices = []
            if key == 'type':
                try:
                    conn_t = get_connection()
                    cur_t = conn_t.cursor()
                    cur_t.execute(
                        "SELECT COALESCE(NULLIF(TRIM(type), ''), 'essay') AS t, COUNT(*) "
                        "FROM questions GROUP BY t ORDER BY COUNT(*) DESC"
                    )
                    type_rows = cur_t.fetchall()
                    cur_t.close()
                    conn_t.close()
                except Exception:
                    type_rows = []
                if not type_rows:
                    type_rows = [('essay', 0), ('multichoice', 0), ('truefalse', 0), ('matching', 0)]
                type_choices = [r[0] for r in type_rows]
                print("\n  Available types (e.g. 1,2 · !1 to exclude · a for all):")
                for ti, (tname, tcnt) in enumerate(type_rows, 1):
                    cnt_str = f" ({tcnt})" if tcnt else ""
                    print(f"    {ti}. {tname}{cnt_str}")
                print("    a. All types (clear filter)")

            new_val = input(color_text(
                f"New value for {label}{hint} ('clear' to reset) [{current}]: ",
                COLORS.MAGENTA)).strip()

            if not new_val:
                print_colored("[i] No change.", COLORS.YELLOW)
            elif new_val.lower() in ('clear', 'none', 'null') or (
                key == 'type' and new_val.lower() in ('a', 'all')
            ):
                filters[key] = ''
                print_colored(f"[✓] {label} cleared (all types).", COLORS.GREEN)
            else:
                if key == 'type' and type_choices:
                    mapped = []
                    for part in new_val.split(','):
                        p = part.strip()
                        if not p:
                            continue
                        neg = p.startswith('!')
                        core = p[1:].strip() if neg else p
                        if core.isdigit() and 1 <= int(core) <= len(type_choices):
                            tname = type_choices[int(core) - 1]
                            mapped.append(f"!{tname}" if neg else tname)
                        else:
                            mapped.append(p)
                    new_val = ','.join(mapped)
                filters[key] = new_val
                print_colored(f"[✓] {label} set to: {new_val}", COLORS.GREEN)
            continue

        print_colored("[!] Invalid choice.", COLORS.RED)

def _get_export_questions(verbose=True):
    """
    Shared entry point for every export option.

    Returns a list of question dicts, or None if the user cancelled.
    An empty filter (user just presses 90 with nothing set) returns all.
    """
    from .question_converter.db_handler import get_questions

    print()
    print_colored("  📤  EXPORT SCOPE", COLORS.CYAN, bold=True)
    print("  " + "─" * 56, COLORS.CYAN)
    print("    1. All questions  (no filter)")
    print("    2. Filter by fields  (date, paper, source, subject, …)")
    print("    0. Cancel")
    print("  " + "─" * 56, COLORS.CYAN)

    c = input(color_text("  Choose (1/2/0, default 1): ",
                         COLORS.MAGENTA)).strip() or '1'

    if c == '0':
        return None

    if c == '1':
        try:
            return get_questions({}) or []
        except Exception as e:
            print_colored(f"[!] Fetch failed: {e}", COLORS.RED)
            return []

    if c == '2':
        filtered, cancelled = _get_filtered_questions_interactive()
        if cancelled:
            return None
        return filtered or []

    print_colored("[!] Invalid choice.", COLORS.RED)
    return None

def add_question(date, institution, subject, paper, group, marks, chapter,
                 question_number, nepali, english, level, notes=None,
                 force=False, options=None, pairs=None, hints=None,
                 general_feedback=None, fraction_correct=100, fraction_wrong=-20,
                 shuffle_answers=True, show_num_correct=False,
                 correct_feedback=None, partially_correct_feedback=None,
                 incorrect_feedback=None,
                 response_lines=15, attachments=0,
                 filetypes='.doc,.docx,.pdf,.png,.jpg,.jpeg',
                 maxbytes=2097152, grader_info=None,
                 syllabus_code=None, q_type='essay',
                 feedback_true=None, feedback_false=None,
                 penalty=0, exam_type='open', alias=None, source=None,
                 passage_id=None, marks_breakdown=None, institution_abbr=None):
    # Convert empty strings to None for nullable fields
    if paper == '':
        paper = None
    if group == '':
        group = None
    if notes == '':
        notes = None

    # Apply student-friendly default feedback when omitted (CLI + all imports)
    qt = (q_type or 'essay').strip().lower()
    if qt == 'multichoice':
        if not correct_feedback:
            correct_feedback = "✅ Correct! Great job."
        if not partially_correct_feedback:
            partially_correct_feedback = "🟡 Partially correct — review the key points and try again."
        if not incorrect_feedback:
            incorrect_feedback = "❌ Incorrect. Review the explanation below and keep practicing!"
    elif qt == 'matching':
        if not correct_feedback:
            correct_feedback = "✅ Correct! All pairs matched accurately."
        if not partially_correct_feedback:
            partially_correct_feedback = "🟡 Partially correct — some pairs need another look."
        if not incorrect_feedback:
            incorrect_feedback = "❌ Incorrect. Review the explanation below and try matching again!"
    elif qt == 'truefalse':
        is_true = True
        if options:
            for o in options:
                if str(o.get('text', '')).strip().lower() == 'true':
                    is_true = bool(o.get('correct')) or float(o.get('fraction') or 0) > 0
                    break
        if not feedback_true:
            feedback_true = (
                "✅ Correct! Well done — this statement is true."
                if is_true else
                "❌ Not quite. This statement is false — review the explanation below."
            )
        if not feedback_false:
            feedback_false = (
                "❌ Not quite. This statement is actually true — review the explanation below."
                if is_true else
                "✅ Correct! Well done — this statement is indeed false."
            )

    # Auto-detect institution, level, alias, subject, chapter, and group from paper + syllabus_code
    if paper:
        syl_def = detect_syllabus_defaults(paper, syllabus_code)
        if not institution and syl_def['institution']:
            institution = syl_def['institution']
        if not institution_abbr and syl_def['institution_abbr']:
            institution_abbr = syl_def['institution_abbr']
        if not level and syl_def['level']:
            level = syl_def['level']
        if alias is None and syl_def['alias']:
            alias = syl_def['alias']
        if syllabus_code:
            if syl_def['syllabus_code']:
                syllabus_code = syl_def['syllabus_code']
            if syl_def['subject'] and not subject:
                subject = syl_def['subject']
            if syl_def['chapter'] and not chapter:
                chapter = syl_def['chapter']
            if not group:
                group = syl_def['group'] or None

    # Normalise the question number centrally so every caller behaves the same
    question_number = normalize_question_number(question_number)

    # Auto-split a combined level string into level + alias.
    # If the caller already passed 'alias' explicitly, trust that and only
    # normalise the level. Otherwise split whatever's in 'level'.
    if alias is None and level:
        level, alias = split_level_and_alias(level)

    # Check duplicate
    if not force:
        existing = check_duplicate(date, institution, level, paper, group, question_number)
        if existing:
            print_colored(f"[!] Duplicate found! Question already exists with ID: {existing}", COLORS.YELLOW)
            overwrite = input(color_text("Overwrite existing question? (y/n): ", COLORS.MAGENTA)).strip().lower()
            if overwrite == 'y':
                # Update existing
                updates = {
                    'institution': institution,
                    'institution_abbr': institution_abbr,
                    'level': level,
                    'alias': alias,
                    'syllabus_code': syllabus_code,
                    'subject': subject,
                    'paper': paper,
                    'group': group,
                    'marks': marks,
                    'chapter': chapter,
                    'nepali_transcription': nepali,
                    'english_transcription': english,
                    'notes': notes,
                    'general_feedback': general_feedback,
                    'fraction_correct': fraction_correct,
                    'fraction_wrong': fraction_wrong,
                    'shuffle_answers': shuffle_answers,
                    'show_num_correct': show_num_correct,
                    'correct_feedback': correct_feedback,
                    'partially_correct_feedback': partially_correct_feedback,
                    'incorrect_feedback': incorrect_feedback,
                    'response_lines': response_lines,
                    'attachments': attachments,
                    'filetypes': filetypes,
                    'maxbytes': maxbytes,
                    'grader_info': grader_info,
                    'type': q_type,
                    'feedback_true': feedback_true,
                    'feedback_false': feedback_false,
                    'penalty': penalty,
                }
                # Remove None values
                updates = {k: v for k, v in updates.items() if v is not None}
                if update_question(existing, **updates, options=options, pairs=pairs, hints=hints):
                    print_colored(f"[✓] Question {existing} updated.", COLORS.GREEN)
                    return existing
                else:
                    print_colored("[!] Update failed.", COLORS.RED)
                    return None
            else:
                print_colored("[i] Keeping existing question. No changes made.", COLORS.YELLOW)
                return existing

    # Insert new question
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(f"""
        INSERT INTO questions
        (question_date, institution, institution_abbr, subject, paper, `group`, marks,
         marks_breakdown, chapter,
         question_number, nepali_transcription, english_transcription, level, notes,
         general_feedback, fraction_correct, fraction_wrong, shuffle_answers,
         show_num_correct, correct_feedback, partially_correct_feedback,
         incorrect_feedback, response_lines, attachments, filetypes, maxbytes,
         grader_info, type, syllabus_code,
         penalty, feedback_true, feedback_false, exam_type, alias, source, passage_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s,
                %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s)
    """, (date, institution, institution_abbr, subject, paper, group, marks,
          marks_breakdown, chapter,
          question_number, nepali, english, level, notes,
          general_feedback, fraction_correct, fraction_wrong,
          shuffle_answers, show_num_correct,
          correct_feedback, partially_correct_feedback, incorrect_feedback,
          response_lines, attachments, filetypes, maxbytes, grader_info,
          q_type, syllabus_code,
          penalty, feedback_true, feedback_false, exam_type or 'open', alias,
          source if source and source.strip() else None,
          passage_id))
    conn.commit()
    qid = cursor.lastrowid

    # Insert options
    if options:
        for idx, opt in enumerate(options):
            # Derive fraction from 'correct' if not explicitly provided
            if 'fraction' in opt and opt['fraction'] is not None:
                fraction = opt['fraction']
            else:
                fraction = fraction_correct if opt.get('correct', False) else fraction_wrong
            cursor.execute("""
                INSERT INTO question_options (question_id, text, fraction, feedback, display_order)
                VALUES (%s, %s, %s, %s, %s)
            """, (qid, opt['text'], fraction, opt.get('feedback', ''), idx))

    # Insert matching pairs
    if pairs:
        for idx, pair in enumerate(pairs):
            cursor.execute("""
                INSERT INTO question_matching_pairs (question_id, subquestion, answer, display_order)
                VALUES (%s, %s, %s, %s)
            """, (qid, pair['subquestion'], pair['answer'], idx))

    # Insert hints
    if hints:
        for idx, hint in enumerate(hints, 1):
            cursor.execute("""
                INSERT INTO question_hints (question_id, hint_text, clear_incorrect, show_num_correct, hint_number)
                VALUES (%s, %s, %s, %s, %s)
            """, (qid, hint['text'], hint.get('clear_incorrect', False),
                  hint.get('show_num_correct', False), idx))

    # ---- Create the PRIMARY question_links row ----
    # Every new question needs at least one row in question_links so
    # the browse/tree views can find it. Without this, questions only
    # appear via their `Also in:` extras (or not at all).
    if paper and syllabus_code:
        m = re.match(r'^(\d{1,2})\.(\d{1,2})', str(syllabus_code).strip())
        if m:
            subj = f"{int(m.group(1)):02d}"
            chap = f"{int(m.group(2)):02d}"
            norm = f"{subj}.{chap}"
            cursor.execute("""
                INSERT IGNORE INTO question_links
                    (question_id, paper_key, syllabus_code,
                     subject_code, chapter_code, is_primary)
                VALUES (%s, %s, %s, %s, %s, 1)
            """, (qid, paper, norm, subj, chap))

    conn.commit()
    cursor.close()
    conn.close()
    print_colored(f"[✓] Question added with ID: {qid}", COLORS.GREEN)
    return qid

def _attach_children_to_questions(rows):
    """
    Enrich bare question rows with their options, pairs, and hints in a
    single batched query per child table. Mutates and returns `rows`.
    """
    if not rows:
        return rows

    ids = [r['id'] for r in rows]
    placeholders = ','.join(['%s'] * len(ids))

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)

    cursor.execute(
        f"SELECT * FROM question_options "
        f"WHERE question_id IN ({placeholders}) "
        f"ORDER BY question_id, display_order", ids)
    opts_by_qid = {}
    for o in cursor.fetchall():
        try:
            o['correct'] = float(o.get('fraction') or 0) > 0
        except (TypeError, ValueError):
            o['correct'] = False
        opts_by_qid.setdefault(o['question_id'], []).append(o)

    cursor.execute(
        f"SELECT * FROM question_matching_pairs "
        f"WHERE question_id IN ({placeholders}) "
        f"ORDER BY question_id, display_order", ids)
    pairs_by_qid = {}
    for p in cursor.fetchall():
        pairs_by_qid.setdefault(p['question_id'], []).append(p)

    cursor.execute(
        f"SELECT * FROM question_hints "
        f"WHERE question_id IN ({placeholders}) "
        f"ORDER BY question_id, hint_number", ids)
    hints_by_qid = {}
    for h in cursor.fetchall():
        hints_by_qid.setdefault(h['question_id'], []).append(h)

    cursor.close()
    conn.close()

    for r in rows:
        qid = r['id']
        r['options'] = opts_by_qid.get(qid, [])
        r['pairs']   = pairs_by_qid.get(qid, [])
        r['hints']   = hints_by_qid.get(qid, [])

    return rows

def get_question_by_id(qid):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM questions WHERE id = %s", (qid,))
    q = cursor.fetchone()
    if q:
        cursor.execute("SELECT * FROM question_options WHERE question_id = %s ORDER BY display_order", (qid,))
        opts = cursor.fetchall()
        # Derive 'correct' from fraction (> 0 means correct — Moodle convention)
        for opt in opts:
            try:
                opt['correct'] = float(opt.get('fraction') or 0) > 0
            except (TypeError, ValueError):
                opt['correct'] = False
        q['options'] = opts

        cursor.execute("SELECT * FROM question_matching_pairs WHERE question_id = %s ORDER BY display_order", (qid,))
        q['pairs'] = cursor.fetchall()

        cursor.execute("SELECT * FROM question_hints WHERE question_id = %s ORDER BY hint_number", (qid,))
        q['hints'] = cursor.fetchall()
    cursor.close()
    conn.close()
    return q

def get_questions_by_criteria(date=None, institution=None, level=None, alias=None, paper=None, group=None, subject=None, question_number=None, chapter=None, syllabus_code=None, source=None):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    conditions = []
    params = []

    if date:
        conditions.append("question_date = %s")
        params.append(date)
    if institution:
        conditions.append("(institution LIKE %s OR institution_abbr LIKE %s)")
        params.extend([f"{institution}%", f"{institution}%"])
    if level:
        conditions.append("level LIKE %s")
        params.append(f"{level}%")
    if alias:
        conditions.append("alias LIKE %s")
        params.append(f"%{alias}%")
    if source:
        conditions.append("source LIKE %s")
        params.append(f"%{source}%")
    if paper:
        # Match either the question's PRIMARY paper, or any paper it's
        # linked to via question_links.
        conditions.append("""
            (paper = %s
             OR id IN (SELECT question_id FROM question_links
                       WHERE paper_key = %s))
        """)
        params.append(paper)
        params.append(paper)
    if group:
        conditions.append("`group` LIKE %s")
        params.append(f"{group}%")
    if subject:
        conditions.append("subject LIKE %s")
        params.append(f"{subject}%")
    if question_number:
        # Normalise to two-digit form so '1' and '01' both work.
        qn = str(question_number).strip()
        if qn.isdigit():
            qn = qn.zfill(2)
        # Exact match so '1' doesn't also match '10'..'19'.
        conditions.append("question_number = %s")
        params.append(qn)
    if chapter:
        conditions.append("LOWER(chapter) LIKE LOWER(%s)")
        params.append(f"%{chapter}%")
    if syllabus_code:
        # Rough pre-filter in SQL (fast), then exact boundary check in Python.
        conditions.append("syllabus_code LIKE %s")
        params.append(f"%{syllabus_code}%")

    sql = f"SELECT * FROM {TABLE_NAME}"
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += (" ORDER BY question_date DESC, institution, level, `group`, subject, "
            # numeric prefix first, then the rest of the string
            "CAST(question_number AS UNSIGNED), question_number")
    cursor.execute(sql, params)
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    # ---- Post-filter: syllabus_code must match as a whole segment ----
    # Prevents '1.5' from matching '1.15', '11.5', '1.50', etc.
    if syllabus_code:
        pattern = re.compile(
            r'(?<![0-9])' + re.escape(syllabus_code.strip()) + r'(?![0-9])'
        )
        rows = [r for r in rows
                if pattern.search(r.get('syllabus_code') or '')]

    return _attach_children_to_questions(rows)

def get_all_questions(sort_by='question_date', order='DESC', search=None):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    if search:
        sql = """
            SELECT *, MATCH(subject, institution, paper, `group`, chapter,
                            nepali_transcription, english_transcription, notes)
                   AGAINST (%s IN NATURAL LANGUAGE MODE) AS relevance
            FROM questions
            WHERE MATCH(subject, institution, paper, `group`, chapter,
                        nepali_transcription, english_transcription, notes)
                  AGAINST (%s IN NATURAL LANGUAGE MODE)
            ORDER BY relevance DESC
        """
        cursor.execute(sql, (search, search))
    else:
        if sort_by == 'question_number':
            cursor.execute(
                f"SELECT * FROM questions "
                f"ORDER BY CAST(question_number AS UNSIGNED) {order}, question_number {order}"
            )
        else:
            cursor.execute(f"SELECT * FROM questions ORDER BY {sort_by} {order}")
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows

def search_questions_all_fields(search_term):
    """
    Return question rows (full data) that match search_term in main table
    or in options/pairs.
    This is the same function used by the web interface.
    """
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    like = f"%{search_term}%"

    sql_main = """
        SELECT id FROM questions
        WHERE subject LIKE %s OR institution LIKE %s OR institution_abbr LIKE %s
           OR chapter LIKE %s OR alias LIKE %s
           OR nepali_transcription LIKE %s OR english_transcription LIKE %s
           OR notes LIKE %s
    """
    cursor.execute(sql_main, (like, like, like, like, like, like, like, like))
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
    return _attach_children_to_questions(rows)

# ---------- Change-detection helpers for update_question ----------

def _scalar_fields_differ(cursor, qid, updates):
    """
    Return True if any of the scalar fields in `updates` differs from the
    current DB values. `updates` is a dict {column: new_value}. Columns
    that can't be read (e.g. not in the table) are skipped.
    """
    if not updates:
        return False
    cols = list(updates.keys())
    # Backtick reserved words
    select_cols = ", ".join(f"`{c}`" if c in ("group", "type") else c
                            for c in cols)
    cursor.execute(f"SELECT {select_cols} FROM questions WHERE id = %s", (qid,))
    row = cursor.fetchone()
    if row is None:
        return True
    for i, col in enumerate(cols):
        cur = row[i]
        new = updates[col]
        # Normalise: empty string and NULL are considered equivalent here,
        # so an export→import round-trip doesn't falsely report a change.
        cur_norm = '' if cur is None else cur
        new_norm = '' if new is None else new
        if cur_norm != new_norm:
            return True
    return False


def _options_differ(cursor, qid, new_options, frac_correct, frac_wrong):
    """True if the stored options differ from new_options."""
    cursor.execute("""
        SELECT text, fraction, feedback FROM question_options
        WHERE question_id = %s ORDER BY display_order
    """, (qid,))
    current = cursor.fetchall()
    if len(current) != len(new_options):
        return True
    for (c_text, c_frac, c_fb), opt in zip(current, new_options):
        if 'fraction' in opt and opt['fraction'] is not None:
            n_frac = float(opt['fraction'])
        else:
            n_frac = float(frac_correct if opt.get('correct', False) else frac_wrong)
        if (c_text or '') != (opt.get('text') or ''):
            return True
        try:
            if abs(float(c_frac or 0) - n_frac) > 1e-6:
                return True
        except (TypeError, ValueError):
            return True
        if (c_fb or '') != (opt.get('feedback') or ''):
            return True
    return False


def _pairs_differ(cursor, qid, new_pairs):
    cursor.execute("""
        SELECT subquestion, answer FROM question_matching_pairs
        WHERE question_id = %s ORDER BY display_order
    """, (qid,))
    current = cursor.fetchall()
    if len(current) != len(new_pairs):
        return True
    for (c_sub, c_ans), p in zip(current, new_pairs):
        if (c_sub or '') != (p.get('subquestion') or ''):
            return True
        if (c_ans or '') != (p.get('answer') or ''):
            return True
    return False


def _hints_differ(cursor, qid, new_hints):
    cursor.execute("""
        SELECT hint_text, clear_incorrect, show_num_correct FROM question_hints
        WHERE question_id = %s ORDER BY hint_number
    """, (qid,))
    current = cursor.fetchall()
    if len(current) != len(new_hints):
        return True
    for (c_text, c_clr, c_shw), h in zip(current, new_hints):
        if (c_text or '') != (h.get('text') or ''):
            return True
        if bool(c_clr) != bool(h.get('clear_incorrect', False)):
            return True
        if bool(c_shw) != bool(h.get('show_num_correct', False)):
            return True
    return False

def update_question(qid, **kwargs):
    options = kwargs.pop('options', None)
    pairs = kwargs.pop('pairs', None)
    hints = kwargs.pop('hints', None)

    # Build the {column: new_value} dict for scalar fields only.
    # 'group' is a reserved word, but stored under that key.
    _SENTINEL_NONE_OK = {'passage_id'}
    scalar_updates = {
        k: v for k, v in kwargs.items()
        if v is not None or k in _SENTINEL_NONE_OK
    }

    has_related = (options is not None or pairs is not None or hints is not None)

    if not scalar_updates and not has_related:
        return 'no_fields'

    conn = get_connection()
    cursor = conn.cursor()
    try:
        # ---- 1. Compare scalar fields against the DB first ----
        scalars_changed = False
        if 'paper' not in scalar_updates and 'syllabus_code' not in scalar_updates:
            scalars_changed = _scalar_fields_differ(cursor, qid, scalar_updates) \
                              if scalar_updates else False

        if 'paper' in scalar_updates or 'syllabus_code' in scalar_updates:
            cursor.execute(
                "SELECT paper, syllabus_code, subject, chapter, `group` FROM questions WHERE id = %s",
                (qid,),
            )
            cur_q = cursor.fetchone()
            if cur_q:
                eff_paper = scalar_updates.get('paper') if 'paper' in scalar_updates else cur_q[0]
                eff_code = scalar_updates.get('syllabus_code') if 'syllabus_code' in scalar_updates else cur_q[1]
                syl_def = detect_syllabus_defaults(eff_paper, eff_code)
                if syl_def['syllabus_code'] and 'syllabus_code' in scalar_updates:
                    scalar_updates['syllabus_code'] = syl_def['syllabus_code']
                if syl_def['subject'] and 'subject' not in scalar_updates:
                    scalar_updates['subject'] = syl_def['subject']
                if syl_def['chapter'] and 'chapter' not in scalar_updates:
                    scalar_updates['chapter'] = syl_def['chapter']
                if 'group' not in scalar_updates:
                    scalar_updates['group'] = syl_def['group'] or None
                if 'paper' in scalar_updates:
                    if syl_def['institution'] and 'institution' not in scalar_updates:
                        scalar_updates['institution'] = syl_def['institution']
                    if syl_def['institution_abbr'] and 'institution_abbr' not in scalar_updates:
                        scalar_updates['institution_abbr'] = syl_def['institution_abbr']
                    if syl_def['level'] and 'level' not in scalar_updates:
                        scalar_updates['level'] = syl_def['level']
                    if syl_def['alias'] and 'alias' not in scalar_updates:
                        scalar_updates['alias'] = syl_def['alias']
            scalars_changed = _scalar_fields_differ(cursor, qid, scalar_updates)

        if scalars_changed:
            cols = list(scalar_updates.keys())
            set_clause = ", ".join(
                (f"`{c}` = %s" if c == 'group' else f"{c} = %s")
                for c in cols
            )
            values = [scalar_updates[c] for c in cols]
            values.append(qid)
            cursor.execute(
                f"UPDATE questions SET {set_clause} WHERE id = %s", values)

            # Keep the PRIMARY question_links row in sync when paper or
            # syllabus_code changed.
            if 'paper' in scalar_updates or 'syllabus_code' in scalar_updates:
                cursor.execute(
                    "SELECT paper, syllabus_code FROM questions WHERE id = %s",
                    (qid,))
                r = cursor.fetchone()
                if r:
                    pk = r[0]
                    code = (r[1] or '').strip()
                    m = re.match(r'^(\d{1,2})\.(\d{1,2})', code)
                    if pk and m:
                        subj = f"{int(m.group(1)):02d}"
                        chap = f"{int(m.group(2)):02d}"
                        norm = f"{subj}.{chap}"
                        cursor.execute("""
                            DELETE FROM question_links
                            WHERE question_id = %s
                              AND paper_key = %s
                              AND syllabus_code = %s
                              AND is_primary = 0
                        """, (qid, pk, norm))
                        cursor.execute("""
                            UPDATE question_links
                            SET paper_key     = %s,
                                syllabus_code = %s,
                                subject_code  = %s,
                                chapter_code  = %s
                            WHERE question_id = %s AND is_primary = 1
                        """, (pk, norm, subj, chap, qid))

        # ---- 2. Compare & rewrite children only when they actually differ ----
        children_changed = False

        if options is not None:
            q_frac_correct = kwargs.get('fraction_correct', 100)
            q_frac_wrong   = kwargs.get('fraction_wrong', -20)
            if _options_differ(cursor, qid, options,
                               q_frac_correct, q_frac_wrong):
                cursor.execute(
                    "DELETE FROM question_options WHERE question_id = %s",
                    (qid,))
                for idx, opt in enumerate(options):
                    if 'fraction' in opt and opt['fraction'] is not None:
                        fraction = opt['fraction']
                    else:
                        fraction = (q_frac_correct if opt.get('correct', False)
                                    else q_frac_wrong)
                    cursor.execute("""
                        INSERT INTO question_options
                            (question_id, text, fraction, feedback, display_order)
                        VALUES (%s, %s, %s, %s, %s)
                    """, (qid, opt['text'], fraction,
                          opt.get('feedback', ''), idx))
                children_changed = True

        if pairs is not None and _pairs_differ(cursor, qid, pairs):
            cursor.execute(
                "DELETE FROM question_matching_pairs WHERE question_id = %s",
                (qid,))
            for idx, pair in enumerate(pairs):
                cursor.execute("""
                    INSERT INTO question_matching_pairs
                        (question_id, subquestion, answer, display_order)
                    VALUES (%s, %s, %s, %s)
                """, (qid, pair['subquestion'], pair['answer'], idx))
            children_changed = True

        if hints is not None and _hints_differ(cursor, qid, hints):
            cursor.execute(
                "DELETE FROM question_hints WHERE question_id = %s", (qid,))
            for idx, hint in enumerate(hints, 1):
                cursor.execute("""
                    INSERT INTO question_hints
                        (question_id, hint_text, clear_incorrect,
                         show_num_correct, hint_number)
                    VALUES (%s, %s, %s, %s, %s)
                """, (qid, hint['text'],
                      hint.get('clear_incorrect', False),
                      hint.get('show_num_correct', False), idx))
            children_changed = True

        conn.commit()
        cursor.close()
        conn.close()

        if scalars_changed or children_changed:
            return 'updated'
        return 'no_change'

    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        try:
            cursor.close()
            conn.close()
        except Exception:
            pass
        return f'error: {e}'

def delete_question(qid):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(f"DELETE FROM {TABLE_NAME} WHERE id = %s", (qid,))
    conn.commit()
    affected = cursor.rowcount
    cursor.close()
    conn.close()
    return affected > 0

def check_duplicate(date, institution, level, paper, group, question_number, exclude_id=None):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        conditions = []
        params = []

        def add_condition(field, value):
            if value is None:
                conditions.append(f"{field} IS NULL")
            else:
                conditions.append(f"{field} = %s")
                params.append(value)

        # Paper, group, level, date, institution — exact DB values are fine
        add_condition("question_date", date)
        add_condition("institution", institution)
        add_condition("level", level)
        add_condition("paper", paper)
        add_condition("`group`", group)

        # Question number — compare canonical forms so '1' and '01' collide
        want = canonical_qno(question_number)
        if want is None:
            conditions.append("(question_number IS NULL OR question_number = '')")
        else:
            # Fetch candidates with the same numeric prefix, then filter in Python
            conditions.append("question_number IS NOT NULL AND question_number != ''")
            # We'll do the canonical comparison after fetching.

        sql = "SELECT id, question_number FROM questions WHERE " + " AND ".join(conditions)
        if exclude_id:
            sql += " AND id != %s"
            params.append(exclude_id)

        cursor.execute(sql, params)
        for row in cursor.fetchall():
            if canonical_qno(row['question_number']) == want:
                return row['id']
        return None
    finally:
        cursor.close()
        conn.close()

# ---------- Display helpers ----------
def _display_single_question(q, context_paper=None):
    qid = q.get('id', '?')
    qno = normalize_question_number(q.get('question_number'))
    qtype = q.get('type', 'essay')

    print()
    print_colored("  " + _title_rule(f"📄 QUESTION DETAILS   ID: {qid}"), COLORS.CYAN)

    # ---------- Institution / Level / Date ----------
    inst = q.get('institution') or '(unknown institution)'
    level = q.get('level') or ''
    date_str = q.get('question_date') or ''
    group = q.get('group') or ''
    subject = q.get('subject') or ''

    print(f"  {'Institution':<14}: {color_text(inst, COLORS.BLUE, bold=True)}")
    if level or q.get('alias'):
        print(f"  {'Level':<14}: {format_level_alias(level, q.get('alias'))}")
    if date_str:
        print(f"  {'Date':<14}: {date_str}")
    if group:
        print(f"  {'Group':<14}: {group}")
    if subject:
        print(f"  {'Subject':<14}: {subject}")

    exam_type = q.get('exam_type') or 'open'
    exam_label = EXAM_TYPE_LABELS.get(exam_type, exam_type)
    print(f"  {'Exam type':<14}: {color_text(exam_label, COLORS.YELLOW)}")

    # NEW — show source tag
    source_val = (q.get('source') or '').strip()
    if source_val:
        print(f"  {'Source':<14}: {color_text(source_val, COLORS.CYAN)}")

    # ---------- Syllabus context ----------
    # When the caller passes context_paper (the paper the user is
    # currently browsing), resolve against that instead of the primary
    # link. Otherwise fall back to the primary — which is the normal
    # behaviour when opening a question from search / direct ID lookup.
    if context_paper:
        info = _resolve_against_paper(q, context_paper)
    else:
        info = resolve_question_syllabus(q)

    if info['paper_display'] or info['subject_name'] or info['chapter_name'] or info['code_display']:
        print()
        print_colored("  📖  Syllabus Link", COLORS.CYAN, bold=True)
        print("  " + "─" * (_QB_WIDTH - 4))

        # --- NEW: syllabus name above the paper ---
        if info['paper_key']:
            from . import syllabus_config as SC
            paper = next((p for p in SC.get_papers(active_only=False)
                          if p['paper_key'] == info['paper_key']), None)
            if paper and paper.get('syllabus_id'):
                syll = next((s for s in SC.get_syllabi(active_only=False)
                             if s['id'] == paper['syllabus_id']), None)
                if syll:
                    lvl = f"  (Level {syll['level']})" if syll.get('level') else ""
                    print(f"     {'Syllabus':<10}: {syll['display_name']}{lvl}")

        if info['paper_display']:
            print(f"     {'Paper':<10}: {info['paper_display']}")
        if info['subject_name']:
            code = info['subject_code'] or ''
            print(f"     {'Subject':<10}: {code} — {info['subject_name']}")
        elif info['subject_code']:
            print(f"     {'Subject':<10}: {info['subject_code']}  (name not in syllabus)")
        if info['chapter_name']:
            code = info['chapter_code'] or ''
            print(f"     {'Chapter':<10}: {code} — {info['chapter_name']}")
        if info['code_display']:
            _reason = info.get('reason')
            _suffix = (f"   {color_text('(' + _reason + ')', COLORS.YELLOW)}"
                       if _reason else "")
            print(f"     {'Code':<10}: {info['code_display']}{_suffix}")
        if not (info['subject_name'] or info['chapter_name']):
            print_colored("     [i] No matching subject/chapter found in your syllabus.", COLORS.YELLOW)

    # ---------- Cross-linked lectures ----------
    if info['paper_key'] and info['subject_code'] and info['chapter_code']:
        lectures = find_lectures_for_chapter(
            info['paper_key'], info['subject_code'], info['chapter_code']
        )
        if lectures:
            print()
            print_colored(
                f"  📼  Lectures in this chapter  ({len(lectures)})",
                COLORS.CYAN, bold=True
            )
            print("  " + "─" * (_QB_WIDTH - 4))
            for lec in lectures:
                sid = lec.get('syllabus_id') or ''
                date_str = lec.get('nepali_date') or ''
                lecturer = (lec.get('lecturer') or '')[:22]
                title = (lec.get('chapter') or lec.get('subject') or '')[:36]
                line = f"     {sid:<14}  {date_str:<12}  {lecturer:<22}  {title}"
                print(line)

    # ---------- Question text ----------
    nepali = html_to_terminal(q.get('nepali_transcription') or '').strip()
    english = html_to_terminal(q.get('english_transcription') or '').strip()
    marks = q.get('marks')
    notes = q.get('notes')

    # ---------- Passage (if linked) ----------
    if q.get('passage_id'):
        _p = get_passage(q['passage_id'])
        if _p:
            print()
            print_colored("  📖  Reading Passage", COLORS.CYAN, bold=True)
            print("  " + "─" * (_QB_WIDTH - 4))
            for _line in _p['content'].split('\n'):
                print(f"     {_line}" if _line.strip() else "")

    print()
    print_colored("  📝  Question", COLORS.CYAN, bold=True)
    print("  " + "─" * (_QB_WIDTH - 4))

    line = f"     {color_text(f'Q.No. {qno}.', COLORS.CYAN, bold=True)}"
    marks_display = _format_marks_display(q)
    if marks_display:
        line += f"  {color_text(f'[{marks_display} marks]', COLORS.YELLOW)}"
    line += f"  {color_text(f'Type: {qtype}', COLORS.BLUE)}"
    print(line)

    if nepali and english and nepali.strip().lower() == english.strip().lower():
        # Identical → show once
        print()
        print(_render_block(nepali, "     "))
    else:
        if nepali:
            print()
            print(_render_block(nepali, "     "))
        if english:
            if nepali:
                # Preserve the historical "(translation)" style. For multi-line
                # English, wrap the outermost lines instead of colouring the
                # whole block — that keeps internal ANSI codes from the
                # renderer intact.
                if "\n" in english:
                    eng_lines = english.split("\n")
                    eng_lines[0] = f"({eng_lines[0]}"
                    eng_lines[-1] = f"{eng_lines[-1]})"
                    english = "\n".join(eng_lines)
                else:
                    english = color_text(f"({english})", COLORS.WHITE)
            print(_render_block(english, "     "))

    if notes:
        print()
        print(f"     {color_text('📝 Note:', COLORS.YELLOW)} {notes}")

    # ---------- Type-specific details ----------
    if qtype == 'multichoice':
        options = q.get('options', [])
        if options:
            print()
            print_colored("  🔘  Options", COLORS.CYAN, bold=True)
            print("  " + "─" * (_QB_WIDTH - 4))
            for idx, opt in enumerate(options):
                letter = chr(ord('A') + idx)
                mark = color_text("✓", COLORS.GREEN, bold=True) if opt.get('correct') else " "
                text = opt.get('text', '')
                print(f"     {mark}  {letter}. {text}")
        fc = q.get('fraction_correct')
        fw = q.get('fraction_wrong')
        if fc is not None or fw is not None:
            print(f"     {color_text('Scoring:', COLORS.WHITE)} correct {fc or 100}% · wrong {fw if fw is not None else -20}%")

    elif qtype == 'truefalse':
        options = q.get('options', [])
        print()
        print_colored("  ✅  Correct answer", COLORS.CYAN, bold=True)
        print("  " + "─" * (_QB_WIDTH - 4))
        for opt in options:
            if opt.get('correct'):
                print(f"     {color_text('✓', COLORS.GREEN, bold=True)}  {opt.get('text', '')}")
                break
        _print_labeled("• If True :", q.get('feedback_true'), indent="     ")
        _print_labeled("• If False:", q.get('feedback_false'), indent="     ")

    elif qtype == 'matching':
        pairs = q.get('pairs', [])
        if pairs:
            print()
            print_colored("  🔗  Matching pairs", COLORS.CYAN, bold=True)
            print("  " + "─" * (_QB_WIDTH - 4))
            for pair in pairs:
                sub = pair.get('subquestion', '')
                ans = pair.get('answer', '')
                print(f"     {sub}  {color_text('↔', COLORS.CYAN)}  {ans}")
        hints = q.get('hints', [])
        if hints:
            print()
            print_colored("  💡  Hints", COLORS.CYAN, bold=True)
            print("  " + "─" * (_QB_WIDTH - 4))
            for i, h in enumerate(hints, 1):
                extra = []
                if h.get('clear_incorrect'): extra.append("clears incorrect")
                if h.get('show_num_correct'): extra.append("shows count")
                suffix = f"  ({', '.join(extra)})" if extra else ""
                print(f"     Hint {i}: {h.get('text', '')}{suffix}")

    else:  # essay
        print()
        print_colored("  📄  Essay settings", COLORS.CYAN, bold=True)
        print("  " + "─" * (_QB_WIDTH - 4))
        print(f"     Response lines : {q.get('response_lines', 15)}")
        print(f"     Attachments    : {q.get('attachments', 0)}")
        if q.get('filetypes'):
            print(f"     File types     : {q['filetypes']}")
        _print_labeled("Grader notes   :", q.get('grader_info'), indent="     ")

    # ---------- Answer / explanation ----------
    # Each entry is (label, content, is_html). Plain-text answers print inline;
    # HTML answers (currently just general_feedback) get the multi-line renderer.
    answer_items = []

    if qtype == 'multichoice':
        correct = next((o.get('text', '') for o in q.get('options', []) if o.get('correct')), None)
        if correct:
            answer_items.append(("✅ Correct option:", correct, False))
    elif qtype == 'truefalse':
        correct = next((o.get('text', '') for o in q.get('options', []) if o.get('correct')), None)
        if correct:
            answer_items.append(("✅ Correct answer:", correct, False))

    if q.get('general_feedback'):
        answer_items.append(("💡 Explanation:", q['general_feedback'], True))

    if answer_items:
        print()
        print_colored("  📖  Answer & Explanation", COLORS.GREEN, bold=True)
        print("  " + "─" * (_QB_WIDTH - 4))
        for label, content, is_html in answer_items:
            if is_html:
                _print_labeled(label, content, indent="     ")
            else:
                print(f"     {label} {content}")

    print()
    print_colored("  " + _rule(), COLORS.CYAN)

def _display_paper(questions, show_answers=False, context_paper=None):
    if not questions:
        print_colored("[i] No questions found.", COLORS.YELLOW)
        return

    first = questions[0]
    inst = first.get('institution') or '(unknown institution)'
    level = first.get('level') or ''
    alias = first.get('alias') or ''
    date_str = first.get('question_date') or ''

    print()
    print_colored("  " + _title_rule("📄 EXAM PAPER"), COLORS.CYAN)
    print()
    print(f"     {color_text(inst, COLORS.BLUE, bold=True)}")
    combined_level = format_level_alias(level, alias)
    if combined_level:
        print(f"     {combined_level}")
    if date_str:
        print(f"     {color_text(date_str, COLORS.MAGENTA)}")

    # ---- Resolved syllabus + paper name ----
    _syl_info = _resolve_against_paper(first, context_paper) if context_paper \
                else resolve_question_syllabus(first)
    if _syl_info.get('paper_key'):
        try:
            from .file_manager import _papers as _get_papers
            from . import syllabus_config as _SC
            _p = _get_papers().get(_syl_info['paper_key'])
            if _p:
                print()
                _sid = _p.get('syllabus_id')
                if _sid:
                    _sylls = {s['id']: s for s in _SC.get_syllabi(active_only=False)}
                    _syl = _sylls.get(_sid)
                    if _syl:
                        _lvl = f"  (Level {_syl['level']})" if _syl.get('level') else ""
                        print(f"     {color_text('📚', COLORS.CYAN)} {_syl['display_name']}{_lvl}")
                print(f"     {color_text('📄', COLORS.CYAN)} {_p['display_name']}")
        except Exception:
            pass

    # ---- Quick summary line ----
    _total_marks = 0
    for q in questions:
        m = q.get('marks')
        if m is None or m == '':
            continue
        try:
            _total_marks += float(m)
        except (ValueError, TypeError):
            continue
    # render as int if whole
    if _total_marks == int(_total_marks):
        _total_marks = int(_total_marks)
    _qword = "question" if len(questions) == 1 else "questions"
    print()
    print(f"     {color_text(f'{len(questions)} {_qword} · {_total_marks} marks', COLORS.WHITE)}")
    print_colored("  " + _rule(), COLORS.CYAN)

    # ---- Passage deduplication state (persists across all subjects) ----
    _last_printed_passage_id = None

    # Group: subject → chapter → questions  (fall back to group → subject)
    from collections import defaultdict
    grouped = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for q in questions:
        info = _resolve_against_paper(q, context_paper) if context_paper \
               else resolve_question_syllabus(q)
        subj = info['subject_name'] or q.get('subject') or 'Uncategorised'
        subj_code = info['subject_code'] or ''
        chap = info['chapter_name'] or q.get('chapter') or 'General'
        chap_code = info['chapter_code'] or ''
        key_subj = f"{subj_code} — {subj}" if subj_code else subj
        key_chap = f"{chap_code} — {chap}" if chap_code else chap
        grouped[key_subj][key_chap][
            (q.get('group') or 'General')] = True   # dummy — just to track group
        grouped[key_subj][key_chap][q['id']] = q     # hold the question itself

    # Flatten: grouped[subject][chapter] = list of q
    flat = {}
    for subj, chapters in grouped.items():
        flat[subj] = {}
        for chap, entries in chapters.items():
            qs = [v for v in entries.values() if isinstance(v, dict)]
            flat[subj][chap] = sorted(qs, key=lambda x: (x.get('question_number') or ''))

    # Render
    for subj_label in sorted(flat):
        print()
        print_colored(f"  📘  {subj_label}", COLORS.CYAN, bold=True)
        for chap_label in sorted(flat[subj_label]):
            qs = flat[subj_label][chap_label]
            print()
            print(f"     {color_text('📗 ' + chap_label, COLORS.GREEN)}  "
                  f"{color_text(f'({len(qs)} question' + ('s' if len(qs) != 1 else '') + ')', COLORS.WHITE)}")
            for q in qs:
                q_no = normalize_question_number(q.get('question_number'))
                marks_display = _format_marks_display(q)
                qtype = q.get('type', 'essay')
                line = f"        {color_text(f'Q.No. {q_no}.', COLORS.CYAN, bold=True)}"
                if marks_display:
                    line += f"  {color_text(f'[{marks_display} marks]', COLORS.YELLOW)}"
                line += f"  {color_text(f'[{qtype}]', COLORS.BLUE)}"
                _grp = (q.get('group') or '').strip()
                if _grp:
                    line += f"  {color_text(f'[Group {_grp}]', COLORS.MAGENTA)}"
                _code = (q.get('syllabus_code') or '').strip()
                if _code:
                    line += f"  {color_text(f'[{_code}]', COLORS.MAGENTA)}"
                _et = (q.get('exam_type') or 'open').lower()
                if _et != 'open':
                    _et_label = EXAM_TYPE_LABELS.get(_et, _et.capitalize())
                    line += f"  {color_text(f'[{_et_label}]', COLORS.YELLOW)}"
                print(line)

                # ---- Source tag (own line, only when set) ----
                # The DB value can contain literal newlines (double-import
                # artefact), which would render the tag twice. Split on
                # newlines, trim, dedupe, and rejoin with a middot.
                _src_raw = (q.get('source') or '').strip()
                if _src_raw:
                    _src_lines = []
                    for _s in _src_raw.split('\n'):
                        _s = _s.strip()
                        if _s and _s not in _src_lines:
                            _src_lines.append(_s)
                    if _src_lines:
                        _src = ' · '.join(_src_lines)
                        print(f"           {color_text('🔖 ' + _src, COLORS.CYAN)}")

                # ---- Reading passage: print only when it changes ----
                # Same passage shared by consecutive questions appears once,
                # above the first question in the run.
                _pid = q.get('passage_id')
                if _pid and _pid != _last_printed_passage_id:
                    _p = get_passage(_pid)
                    if _p and _p.get('content'):
                        print()
                        print(f"        {color_text('📖  Reading Passage', COLORS.CYAN, bold=True)}")
                        print_colored("        " + "─" * (_QB_WIDTH - 12), COLORS.CYAN)
                        for _ln in _p['content'].split('\n'):
                            print(f"           {_ln}" if _ln.strip() else "")
                        _last_printed_passage_id = _pid
                        print()          # ← blank line before the questions

                nep = html_to_terminal(q.get('nepali_transcription') or '').strip()
                eng = html_to_terminal(q.get('english_transcription') or '').strip()
                if nep and eng and nep.lower() == eng.lower():
                    print(_render_block(nep, "           "))
                else:
                    if nep:
                        print(_render_block(nep, "           "))
                    if eng:
                        if nep:
                            if "\n" in eng:
                                eng_lines = eng.split("\n")
                                eng_lines[0] = f"({eng_lines[0]}"
                                eng_lines[-1] = f"{eng_lines[-1]})"
                                eng = "\n".join(eng_lines)
                            else:
                                eng = color_text(f"({eng})", COLORS.WHITE)
                        print(_render_block(eng, "           "))
                if q.get('notes'):
                    print(f"           {color_text('Note:', COLORS.YELLOW)} {q['notes']}")

                # ---- Type-specific structure (choices / pairs always shown;
                #      ✓ marks and explanations only when answers are requested) ----
                if qtype == 'multichoice':
                    options = q.get('options', [])
                    if options:
                        print()
                        for idx, opt in enumerate(options):
                            letter = chr(ord('A') + idx)
                            text = opt.get('text', '')
                            if show_answers and opt.get('correct'):
                                marker = color_text('✓ ', COLORS.GREEN, bold=True)
                                print(f"           {marker}{letter}. {text}")
                            else:
                                print(f"             {letter}. {text}")

                elif qtype == 'truefalse':
                    options = q.get('options', [])
                    if options:
                        print()
                        for opt in options:
                            is_correct = opt.get('correct', False)
                            box = (color_text('(✓)', COLORS.GREEN, bold=True)
                                   if (show_answers and is_correct) else '( )')
                            print(f"           {box} {opt.get('text', '')}")
                        if show_answers:
                            if q.get('feedback_true'):
                                _print_labeled(
                                    color_text('If answered True :', COLORS.GREEN),
                                    q['feedback_true'],
                                    indent="           ",
                                )
                            if q.get('feedback_false'):
                                _print_labeled(
                                    color_text('If answered False:', COLORS.GREEN),
                                    q['feedback_false'],
                                    indent="           ",
                                )

                elif qtype == 'matching':
                    pairs = q.get('pairs', [])
                    if pairs:
                        print()
                        if show_answers:
                            # Full pairing
                            for idx, pair in enumerate(pairs, 1):
                                print(f"           {idx}. {pair.get('subquestion','')}  "
                                      f"{color_text('↔', COLORS.CYAN)}  {pair.get('answer','')}")
                            print()
                            shuffle_text = 'Yes' if q.get('shuffle_answers', True) else 'No'
                            show_num_text = 'Yes' if q.get('show_num_correct', False) else 'No'
                            print(f"           Shuffle answers  : {shuffle_text}")
                            print(f"           Show num correct : {show_num_text}")

                            _hints = q.get('hints', [])
                            if _hints:
                                print()
                                print_colored("           Hints:", COLORS.WHITE)
                                for _hi, _h in enumerate(_hints, 1):
                                    _extra = []
                                    if _h.get('clear_incorrect'):
                                        _extra.append("clears incorrect")
                                    if _h.get('show_num_correct'):
                                        _extra.append("shows count")
                                    _suffix = f"  ({', '.join(_extra)})" if _extra else ""
                                    print(f"             Hint {_hi}: {_h.get('text', '')}{_suffix}")
                        else:
                            # Subquestions numbered, answers alphabetised in a bank
                            print_colored("           Sub-questions:", COLORS.WHITE)
                            for idx, pair in enumerate(pairs, 1):
                                print(f"             {idx}. {pair.get('subquestion','')}")
                            print()
                            print_colored("           Answer bank:", COLORS.WHITE)
                            seen = []
                            for pair in pairs:
                                ans = pair.get('answer', '')
                                if ans not in seen:
                                    seen.append(ans)
                            for ans in sorted(seen):
                                print(f"             • {ans}")

                elif qtype == 'essay':
                    if show_answers and q.get('grader_info'):
                        print()
                        _print_labeled(
                            color_text('📝 Grader:', COLORS.GREEN),
                            q['grader_info'],
                            indent="           ",
                        )

                # ---- General feedback (answer mode only) ----
                if show_answers and q.get('general_feedback'):
                    print()
                    _print_labeled(
                        color_text('💡 Explanation:', COLORS.GREEN),
                        q['general_feedback'],
                        indent="           ",
                    )

    # ---- End-of-paper summary ----
    from collections import Counter as _Counter
    _tc = _Counter((q.get('type') or 'essay') for q in questions)

    print()
    print_colored("  " + _rule(), COLORS.CYAN)
    print()
    print_colored("  📊  PAPER SUMMARY", COLORS.CYAN, bold=True)
    print_colored("  " + "─" * (_QB_WIDTH - 4), COLORS.CYAN)

    print(f"     {'Questions':<14}: {len(questions)}")
    print(f"     {'Total marks':<14}: {_total_marks}")
    if _tc:
        print(f"     {'By type':<14}: " +
              "  ·  ".join(f"{t} {n}" for t, n in sorted(_tc.items())))

    _all_sources = set()
    for q in questions:
        _s_raw = (q.get('source') or '').strip()
        if not _s_raw:
            continue
        for _s in _s_raw.split('\n'):
            _s = _s.strip()
            if _s:
                _all_sources.add(_s)
    _all_sources = sorted(_all_sources)
    if _all_sources:
        print()
        print_colored("  🔖  Sources", COLORS.CYAN, bold=True)
        print_colored("  " + "─" * (_QB_WIDTH - 4), COLORS.CYAN)
        for _s in _all_sources:
            print(f"     • {_s}")

    print()
    print_colored("  " + _rule(), COLORS.CYAN)

# ============================================================
#  Cross-syllabus link management (CLI)
# ============================================================
def _pick_syllabus_paper_subject_chapter(exclude_slots=None):
    """Cascade: syllabus → paper → subject → chapter (with 'b' to go back 1 step).
    Bottom-up exhaustion:
      - Already-linked chapters (paper_key, subj_code, chap_code) are hidden.
      - Subjects with 0 remaining chapters are hidden.
      - Papers with 0 remaining subjects are hidden.
      - Syllabi with 0 remaining papers are hidden.
    Returns (paper_key, syllabus_code, subj, chap) or None."""
    from . import syllabus_config as SC

    all_syllabi = SC.get_syllabi(active_only=True) or []
    if not all_syllabi:
        print_colored("[!] No syllabi configured.", COLORS.RED)
        return None

    excl = set(exclude_slots or ())
    all_papers = SC.get_papers(active_only=True) or []
    all_subjects = SC.get_subjects(active_only=True) or []
    all_chapters = SC.get_chapters(active_only=True) or []

    chapters_by_subj = {}
    for ch in all_chapters:
        chapters_by_subj.setdefault(ch['subject_id'], []).append(ch)

    avail_chapters_by_subj = {}
    avail_subjects_by_paper = {}
    total_subjects_by_paper = {}
    for s in all_subjects:
        pk = s.get('paper')
        total_subjects_by_paper[pk] = total_subjects_by_paper.get(pk, 0) + 1
        sc = str(s.get('chapter') or '').zfill(2)
        sub_chaps = chapters_by_subj.get(s['id'], [])
        rem_chaps = [
            ch for ch in sub_chaps
            if (pk, sc, str(ch.get('chapter_code') or '').zfill(2)) not in excl
        ]
        if rem_chaps:
            avail_chapters_by_subj[s['id']] = rem_chaps
            avail_subjects_by_paper.setdefault(pk, []).append(s)

    avail_papers_by_syl = {}
    total_papers_by_syl = {}
    paper_to_syl = {}
    for p in all_papers:
        sid = p.get('syllabus_id')
        pk = p['paper_key']
        total_papers_by_syl[sid] = total_papers_by_syl.get(sid, 0) + 1
        paper_to_syl[pk] = sid
        if avail_subjects_by_paper.get(pk):
            avail_papers_by_syl.setdefault(sid, []).append(p)

    syllabi = [s for s in all_syllabi if avail_papers_by_syl.get(s['id'])]
    hidden_syl = len(all_syllabi) - len(syllabi)
    if not syllabi:
        print_colored("[✓] All available chapters across all syllabi are already linked to this question.", COLORS.GREEN)
        return None

    syl_link_counts = {}
    paper_link_counts = {}
    subj_link_counts = {}
    for pk, sc, _cc in excl:
        paper_link_counts[pk] = paper_link_counts.get(pk, 0) + 1
        subj_link_counts[(pk, sc)] = subj_link_counts.get((pk, sc), 0) + 1
        sid = paper_to_syl.get(pk)
        if sid is not None:
            syl_link_counts[sid] = syl_link_counts.get(sid, 0) + 1

    step = 1
    syllabus = paper = subject = None
    subj_code = ""

    while True:
        if step == 1:
            print()
            print_colored("  " + _title_rule("🔗 LINK SYLLABUS · STEP 1/4: SYLLABUS"), COLORS.CYAN)
            if hidden_syl:
                print_colored(f"  (i) {hidden_syl} fully-linked syllabus(es) hidden", COLORS.YELLOW)
            print("  " + "─" * (_QB_WIDTH - 6))
            for i, s in enumerate(syllabi, 1):
                lvl = color_text(f"[L{s['level']}]", COLORS.YELLOW) if s.get('level') else "    "
                pcnt = len(avail_papers_by_syl.get(s['id'], []))
                p_info = color_text(f"({pcnt} paper{'s' if pcnt != 1 else ''})", COLORS.BLUE)
                lcnt = syl_link_counts.get(s['id'], 0)
                l_badge = f"  {color_text(f'[{lcnt} linked]', COLORS.GREEN)}" if lcnt else ""
                print(f"    {color_text(f'{i:2}.', COLORS.WHITE, bold=True)} {lvl} {s['display_name']}  {p_info}{l_badge}")
            print(f"     {color_text('0.', COLORS.RED)} Cancel")
            c = input(color_text("  Choose syllabus: ", COLORS.MAGENTA)).strip().lower()
            if c in ('0', ''):
                return None
            if c.isdigit() and 1 <= int(c) <= len(syllabi):
                syllabus = syllabi[int(c) - 1]
                step = 2
            else:
                print_colored("[!] Invalid choice.", COLORS.RED)

        elif step == 2:
            papers = avail_papers_by_syl.get(syllabus['id'], [])
            hidden_p = total_papers_by_syl.get(syllabus['id'], 0) - len(papers)
            print()
            print_colored("  " + _title_rule("📄 LINK SYLLABUS · STEP 2/4: PAPER"), COLORS.CYAN)
            print_colored(f"  📍 {syllabus['display_name']}", COLORS.GREEN)
            if hidden_p > 0:
                print_colored(f"  (i) {hidden_p} fully-linked paper(s) hidden", COLORS.YELLOW)
            print("  " + "─" * (_QB_WIDTH - 6))
            for i, p in enumerate(papers, 1):
                lcnt = paper_link_counts.get(p['paper_key'], 0)
                l_badge = f"  {color_text(f'[{lcnt} linked]', COLORS.GREEN)}" if lcnt else ""
                print(f"    {color_text(f'{i:2}.', COLORS.WHITE, bold=True)} {p['display_name']}  {color_text('[' + p['paper_key'] + ']', COLORS.BLUE)}{l_badge}")
            print(f"     {color_text('b.', COLORS.YELLOW)} Back to syllabi    {color_text('0.', COLORS.RED)} Cancel")
            c = input(color_text("  Choose paper: ", COLORS.MAGENTA)).strip().lower()
            if c in ('0', ''):
                return None
            if c == 'b':
                step = 1
            elif c.isdigit() and 1 <= int(c) <= len(papers):
                paper = papers[int(c) - 1]
                step = 3
            else:
                print_colored("[!] Invalid choice.", COLORS.RED)

        elif step == 3:
            subjects = avail_subjects_by_paper.get(paper['paper_key'], [])
            hidden_s = total_subjects_by_paper.get(paper['paper_key'], 0) - len(subjects)
            print()
            print_colored("  " + _title_rule("📚 LINK SYLLABUS · STEP 3/4: SUBJECT"), COLORS.CYAN)
            print_colored(f"  📍 {syllabus['display_name']}  ›  {paper['display_name']}", COLORS.GREEN)
            if hidden_s > 0:
                print_colored(f"  (i) {hidden_s} fully-linked subject(s) hidden", COLORS.YELLOW)
            print("  " + "─" * (_QB_WIDTH - 6))
            for i, s in enumerate(subjects, 1):
                code = str(s.get('chapter') or '').zfill(2)
                grp = f"  {color_text('[' + s['group'] + ']', COLORS.YELLOW)}" if s.get('group') else ""
                lcnt = subj_link_counts.get((paper['paper_key'], code), 0)
                l_badge = f"  {color_text(f'[{lcnt} linked]', COLORS.GREEN)}" if lcnt else ""
                print(f"    {color_text(f'{i:2}.', COLORS.WHITE, bold=True)} {color_text(code, COLORS.CYAN, bold=True)} — {s['name']}{grp}{l_badge}")
            print(f"     {color_text('b.', COLORS.YELLOW)} Back to papers     {color_text('0.', COLORS.RED)} Cancel")
            c = input(color_text("  Choose subject: ", COLORS.MAGENTA)).strip().lower()
            if c in ('0', ''):
                return None
            if c == 'b':
                step = 2
            elif c.isdigit() and 1 <= int(c) <= len(subjects):
                subject = subjects[int(c) - 1]
                subj_code = str(subject.get('chapter') or '').zfill(2)
                step = 4
            else:
                print_colored("[!] Invalid choice.", COLORS.RED)

        elif step == 4:
            chapters = avail_chapters_by_subj.get(subject['id'], [])
            hidden_ch = len(chapters_by_subj.get(subject['id'], [])) - len(chapters)
            print()
            print_colored("  " + _title_rule("📖 LINK SYLLABUS · STEP 4/4: CHAPTER"), COLORS.CYAN)
            print_colored(f"  📍 {syllabus['display_name']}  ›  {paper['display_name']}  ›  {subj_code} {subject['name']}", COLORS.GREEN)
            if hidden_ch > 0:
                print_colored(f"  (i) {hidden_ch} already-linked chapter(s) hidden", COLORS.YELLOW)
            print("  " + "─" * (_QB_WIDTH - 6))
            for i, ch in enumerate(chapters, 1):
                code = str(ch.get('chapter_code') or '').zfill(2)
                print(f"    {color_text(f'{i:2}.', COLORS.WHITE, bold=True)} {color_text(code, COLORS.GREEN, bold=True)} — {ch['name']}")
            print(f"     {color_text('b.', COLORS.YELLOW)} Back to subjects   {color_text('0.', COLORS.RED)} Cancel")
            c = input(color_text("  Choose chapter: ", COLORS.MAGENTA)).strip().lower()
            if c in ('0', ''):
                return None
            if c == 'b':
                step = 3
            elif c.isdigit() and 1 <= int(c) <= len(chapters):
                chapter = chapters[int(c) - 1]
                chap_code = str(chapter.get('chapter_code') or '').zfill(2)
                return (paper['paper_key'], f"{subj_code}.{chap_code}", subj_code, chap_code)
            else:
                print_colored("[!] Invalid choice.", COLORS.RED)


def _add_question_link_interactive(q):
    exclude_slots = set()
    for l in get_question_links(q['id']):
        pk = (l.get('paper_key') or '').strip()
        sc = str(l.get('subject_code') or '').strip().zfill(2) if l.get('subject_code') else ''
        cc = str(l.get('chapter_code') or '').strip().zfill(2) if l.get('chapter_code') else ''
        if pk and sc and cc:
            exclude_slots.add((pk, sc, cc))
    if q.get('paper') and q.get('syllabus_code'):
        m = re.match(r'^(\d{1,2})\.(\d{1,2})', str(q['syllabus_code']).strip())
        if m:
            exclude_slots.add((q['paper'].strip(), m.group(1).zfill(2), m.group(2).zfill(2)))
    picked = _pick_syllabus_paper_subject_chapter(exclude_slots=exclude_slots)
    if not picked:
        print_colored("Cancelled.", COLORS.YELLOW)
        return
    paper_key, syllabus_code, subj_code, chap_code = picked

    # Reject a link that is identical to the question's PRIMARY link.
    # Adding it as a secondary link would just duplicate the home slot.
    home_paper = (q.get('paper') or '').strip()
    home_code = (q.get('syllabus_code') or '').strip()
    if paper_key == home_paper and syllabus_code == home_code:
        print_colored(
            "[!] This slot is already the PRIMARY link of the question.",
            COLORS.YELLOW,
        )
        print_colored(
            f"    Primary: {home_paper} · {home_code}",
            COLORS.BLUE,
        )
        print_colored(
            "    Add a different paper/code, or swap the primary instead.",
            COLORS.YELLOW,
        )
        return

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT id, is_primary FROM question_links
            WHERE question_id = %s AND paper_key = %s AND syllabus_code = %s
        """, (q['id'], paper_key, syllabus_code))
        existing = cursor.fetchone()
        if existing:
            if existing['is_primary']:
                print_colored(
                    "[!] That slot is already linked as the PRIMARY link.",
                    COLORS.YELLOW,
                )
            else:
                print_colored(
                    "[!] That exact secondary link already exists.",
                    COLORS.YELLOW,
                )
            return

        note = input(color_text(
            "Note (optional, Enter to skip): ",
            COLORS.MAGENTA)).strip() or None

        cursor.execute("""
            INSERT INTO question_links
                (question_id, paper_key, syllabus_code,
                 subject_code, chapter_code, is_primary, note)
            VALUES (%s, %s, %s, %s, %s, 0, %s)
        """, (q['id'], paper_key, syllabus_code,
              subj_code, chap_code, note))
        conn.commit()
        print_colored(f"[✓] Link added: {paper_key} · {syllabus_code}",
                      COLORS.GREEN)
    except Exception as e:
        conn.rollback()
        print_colored(f"[!] Failed: {e}", COLORS.RED)
    finally:
        cursor.close()
        conn.close()


def _delete_question_link_interactive(q):
    links = get_question_links(q['id'])
    deletable = [l for l in links if not l['is_primary']]
    if not deletable:
        print_colored("[i] No additional links to delete.", COLORS.YELLOW)
        return

    print()
    print_colored("  Which link to delete?", COLORS.CYAN, bold=True)
    for i, l in enumerate(deletable, 1):
        print(f"    {i:2}. [{l['id']}]  {l['paper_key']} · {l['syllabus_code']}")
    print("     0. Cancel")
    c = input(color_text("  Choose: ", COLORS.MAGENTA)).strip()
    if not c.isdigit() or int(c) == 0 or int(c) > len(deletable):
        print_colored("Cancelled.", COLORS.YELLOW)
        return
    target = deletable[int(c) - 1]

    if input(color_text(
            f"  Delete link to {target['paper_key']} · "
            f"{target['syllabus_code']}? (y/n): ",
            COLORS.MAGENTA)).strip().lower() != 'y':
        print_colored("Cancelled.", COLORS.YELLOW)
        return

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM question_links WHERE id = %s", (target['id'],))
    conn.commit()
    cursor.close()
    conn.close()
    print_colored("[✓] Link deleted.", COLORS.GREEN)


def _swap_primary_link_interactive(q):
    links = get_question_links(q['id'])
    if len(links) < 2:
        print_colored("[i] Need at least 2 links to swap.", COLORS.YELLOW)
        return

    print()
    print_colored("  Which link becomes the new primary?",
                  COLORS.CYAN, bold=True)
    for i, l in enumerate(links, 1):
        mark = "★" if l['is_primary'] else " "
        print(f"    {mark} {i:2}. [{l['id']}]  "
              f"{l['paper_key']} · {l['syllabus_code']}")
    print("     0. Cancel")
    c = input(color_text("  Choose: ", COLORS.MAGENTA)).strip()
    if not c.isdigit() or int(c) == 0 or int(c) > len(links):
        print_colored("Cancelled.", COLORS.YELLOW)
        return
    target = links[int(c) - 1]
    if target['is_primary']:
        print_colored("[i] Already primary.", COLORS.YELLOW)
        return

    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "UPDATE question_links SET is_primary = 0 WHERE question_id = %s",
            (q['id'],))
        cursor.execute(
            "UPDATE question_links SET is_primary = 1 WHERE id = %s",
            (target['id'],))
        # Sync back so the detail view / exports use the new primary
        cursor.execute("""
            UPDATE questions SET paper = %s, syllabus_code = %s WHERE id = %s
        """, (target['paper_key'], target['syllabus_code'], q['id']))
        conn.commit()
        print_colored(
            "[✓] Primary swapped. Question's `paper`/`syllabus_code` updated.",
            COLORS.GREEN)
    except Exception as e:
        conn.rollback()
        print_colored(f"[!] Failed: {e}", COLORS.RED)
    finally:
        cursor.close()
        conn.close()


def manage_question_links_interactive(qid, return_label="return to question edit"):
    """Submenu for viewing/adding/removing cross-syllabus links."""
    while True:
        q = get_question_by_id(qid)
        if not q:
            print_colored("[!] Question not found.", COLORS.RED)
            return

        links = resolve_question_all_syllabi(q)

        print()
        print_colored(f"  📎  CROSS-SYLLABUS LINKS  ·  Q{qid}",
                      COLORS.CYAN, bold=True)
        print_colored("  " + "─" * 62, COLORS.CYAN)

        if not links:
            print_colored("  (no links yet — the question isn't linked to any syllabus)",
                          COLORS.YELLOW)
        else:
            for i, info in enumerate(links, 1):
                primary = info.get('is_primary')
                marker = (color_text("★ Primary", COLORS.GREEN, bold=True)
                          if primary else color_text("· linked ", COLORS.WHITE))
                syll = info.get('syllabus_display') or '(orphan)'
                lvl = (f"  L{info['syllabus_level']}"
                       if info.get('syllabus_level') else "")
                print(f"   [{i}]  {marker}   {syll}{lvl}")
                print(f"          Paper   : "
                      f"{info.get('paper_display') or info.get('paper_key')}")
                if info.get('subject_name'):
                    print(f"          Subject : {info['subject_code']} — "
                          f"{info['subject_name']}")
                if info.get('chapter_name'):
                    print(f"          Chapter : {info['chapter_code']} — "
                          f"{info['chapter_name']}")
                print(f"          Code    : "
                      f"{info.get('code_display') or '—'}")
                if not primary:
                    print(f"          Link ID : {info.get('link_id')}")
                print()

        print_colored("  Actions:", COLORS.WHITE, bold=True)
        print("    a   add a new link")
        if any(not l.get('is_primary') for l in links):
            print("    d   delete a link")
        if len(links) > 1:
            print("    m   make a link primary (swap)")
        print(f"    q   {return_label}")

        choice = input(color_text("  > ", COLORS.MAGENTA)).strip().lower()

        if choice == 'q' or choice == '':
            return
        elif choice == 'a':
            _add_question_link_interactive(q)
        elif choice == 'd':
            _delete_question_link_interactive(q)
        elif choice == 'm' and len(links) > 1:
            _swap_primary_link_interactive(q)
        else:
            print_colored("[!] Invalid choice.", COLORS.RED)

# ---------- Quick parser ----------
def parse_quick_input(text):
    parts = text.strip().split()
    if len(parts) < 3:
        return None, None, None, None

    date = parts[0]
    question_no = None
    if len(parts) >= 4:
        last = parts[-1]
        if last.isdigit() or (last.startswith('Q') and last[1:].isdigit()):
            question_no = last
            parts = parts[:-1]

    if len(parts) == 2:
        institution = parts[1]
        level = ''
    elif len(parts) >= 3:
        institution = parts[1]
        level = ' '.join(parts[2:])
    else:
        institution = ''
        level = ''

    return date, institution, level, question_no

def quick_lookup_interactive():
    print("\n" + "═" * 50)
    print_colored("  QUICK LOOKUP", COLORS.CYAN, bold=True)
    print("═" * 50)
    print("Enter a line in the format:")
    print("  date institution level [question_no]")
    print("Examples:")
    print("  2081-01-25 NRB Officer         -> shows whole paper")
    print("  2081-01-25 NRB Officer 12      -> shows question 12 only")
    print("(You can also just type a keyword for a full-text search.)")
    print("Type '0' or 'exit' to return to the Question Bank menu.")
    print("═" * 50)

    current_results = None

    def _print_quick_results():
        print(f"\n--- SEARCH RESULTS ({len(current_results)} matches) ---")
        for i, r in enumerate(current_results, 1):
            preview = _short_preview(
                r.get('nepali_transcription') or r.get('english_transcription') or '', 45
            )
            print(f"  {i:2}. [{r['id']:3}] | {r['question_date']} | {r['institution'][:20]:20} | {r['subject'][:25]:25} | {r['level'][:12]:12} | Q{r['question_number']} | {r.get('type', 'essay'):10} | {preview}")
        print("\n  Options:")
        print("  • Enter ID number (e.g., 29) to view details")
        print("  • Type 'b' or 'back' to clear this search")
        print("  • Type '0' or 'exit' to return to menu")
        print("  • Type a new search to start fresh")

    current_query = None

    while True:
        if current_results is None:
            raw = input(color_text("> ", COLORS.MAGENTA)).strip()
        else:
            raw = input(color_text(f"({len(current_results)} results) > ", COLORS.MAGENTA)).strip()

        if not raw:
            continue

        if raw.lower() in ('0', 'exit', 'quit'):
            print_colored("Returning to Question Bank menu.", COLORS.YELLOW)
            break

        if raw.lower() in ('b', 'back'):
            current_results = None
            current_query = None
            continue

        if current_results is not None and raw.isdigit():
            qid = int(raw)
            q = next((r for r in current_results if r['id'] == qid), None)
            if q:
                # Fetch full question with options/pairs/hints
                full_q = get_question_by_id(qid)
                _display_single_question(full_q)
                print()
                _print_quick_results()
                continue
            else:
                print_colored("[!] ID not found in current results.", COLORS.YELLOW)
                continue

        # Parse and search
        date, inst, level, q_no = parse_quick_input(raw)

        if date and inst:
            if q_no:
                results = get_questions_by_criteria(date=date, institution=inst, level=level, question_number=q_no)
                if not results:
                    print_colored("[i] No matching question found.", COLORS.YELLOW)
                    continue
                elif len(results) == 1:
                    full_q = get_question_by_id(results[0]['id'])
                    _display_single_question(full_q)
                    print()
                    continue
                else:
                    print_colored(f"[i] Found {len(results)} questions. Showing all:", COLORS.BLUE)
                    _display_paper(results)
                    current_results = None
                    continue
            else:
                results = get_questions_by_criteria(date=date, institution=inst, level=level)
                if not results:
                    print_colored("[i] No questions found for this paper.", COLORS.YELLOW)
                    continue
                else:
                    show = input(color_text("Include answers? (y/n, default n): ",
                                            COLORS.MAGENTA)).strip().lower() == 'y'
                    _display_paper(results, show_answers=show)
                    current_results = None
                    continue

        # ---- Full-text search using the enhanced function ----
        results = search_questions_all_fields(raw)
        if not results:
            # Try searching by chapter (for syllabus codes like P1-B4.1)
            results = search_questions_by_chapter(raw)
            if not results:
                # Try searching by syllabus_code
                results = get_questions_by_criteria(syllabus_code=raw)
                if not results:
                    print_colored("[i] No matches.", COLORS.YELLOW)
                    current_results = None
                    current_query = None
                    continue

        current_results = results
        current_query = raw
        _print_quick_results()

def find_lectures_for_chapter(paper_key, subj_code, chap_code):
    """
    Return list of youtube_lectures records matching
    (paper_key, subj_code, chap_code) after parsing syllabus_id.
    """
    from .db import get_connection, TABLE_NAME
    from .file_manager import parse_syllabus_id
    if not (paper_key and subj_code and chap_code):
        return []
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(f"""
        SELECT id, video_id, mirror_video_id, video_title, syllabus_id,
               subject, chapter, lecturer, nepali_date, time
        FROM {TABLE_NAME}
        WHERE paper = %s AND syllabus_id IS NOT NULL
        ORDER BY syllabus_id
    """, (paper_key,))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    matched = []
    for r in rows:
        s, c, _l = parse_syllabus_id(r.get('syllabus_id'))
        if s == subj_code and c == chap_code:
            matched.append(r)
    return matched


def find_questions_for_chapter(paper_key, subj_code, chap_code):
    """
    Return all question rows linked to this (paper, subject, chapter)
    slot — reads directly from the question_links junction table so
    cross-syllabus links are honoured.
    """
    from .db import get_connection
    if not (paper_key and subj_code and chap_code):
        return []
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT q.* FROM questions q
        JOIN question_links l ON l.question_id = q.id
        WHERE l.paper_key     = %s
          AND l.subject_code  = %s
          AND l.chapter_code  = %s
        ORDER BY q.question_date, q.question_number
    """, (paper_key, subj_code, chap_code))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows

def _extract_all_syllabus_codes(q):
    """
    Return a list of (paper_key, code) tuples for every syllabus code
    found in the question. Each code's paper is inferred from its
    P-prefix (P1→paper_i, P2→paper_ii, P3→paper_iii); codes without a
    prefix inherit the question's resolved primary paper.

    Non-code parens like (KYC) are ignored. Duplicates are removed.
    """
    from .utils import normalize_syllabus_code, looks_like_syllabus_code

    # Fallback paper for codes without a P-prefix
    primary_paper = q.get('paper') or None

    results = []
    seen = set()

    def _add(candidate):
        c = candidate.strip()
        if not c or not looks_like_syllabus_code(c):
            return
        # Infer paper from P-prefix
        pm = re.match(r'^P(\d)-', c, re.IGNORECASE)
        if pm:
            paper = {'1': 'paper_i', '2': 'paper_ii',
                     '3': 'paper_iii'}.get(pm.group(1), primary_paper)
        else:
            paper = primary_paper
        norm = normalize_syllabus_code(c)
        if not norm:
            return
        key = (paper, norm)
        if key not in seen:
            seen.add(key)
            results.append(key)

    # From syllabus_code column
    raw_sc = (q.get('syllabus_code') or '').strip()
    if raw_sc:
        for token in re.split(r'[\s,]+', raw_sc):
            _add(token)

    # From chapter text
    chapter_text = q.get('chapter') or ''
    for group in re.findall(r'\(([^)]+)\)', chapter_text):
        for candidate in re.split(r'\s*[&/,]\s*', group.strip()):
            _add(candidate)

    return results

def _qb_syllabus_indexes(source_filter=None):
    """
    Return (by_triple, by_pair, by_paper) built fresh from
    question_links. If `source_filter` is given, only questions matching
    that source are indexed.
    """
    from collections import defaultdict
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT q.*,
               l.paper_key    AS link_paper,
               l.subject_code AS link_subj,
               l.chapter_code AS link_chap
        FROM questions q
        JOIN question_links l ON l.question_id = q.id
    """)
    rows = cursor.fetchall()
    cursor.close(); conn.close()

    if source_filter is not None:
        rows = _filter_by_source(rows, source_filter)

    bt  = defaultdict(list)   # (paper, subj, chap) → [q]
    bp  = defaultdict(list)   # (paper, subj)       → [q]
    bpp = defaultdict(list)   # paper               → [q]

    seen_triple, seen_pair, seen_paper = set(), set(), set()
    for r in rows:
        qid = r['id']
        pk  = r['link_paper']
        s   = r['link_subj']
        c   = r['link_chap']
        if not (pk and s):
            continue

        if c and (qid, pk, s, c) not in seen_triple:
            seen_triple.add((qid, pk, s, c))
            bt[(pk, s, c)].append(r)
        if (qid, pk, s) not in seen_pair:
            seen_pair.add((qid, pk, s))
            bp[(pk, s)].append(r)
        if (qid, pk) not in seen_paper:
            seen_paper.add((qid, pk))
            bpp[pk].append(r)

    return bt, bp, bpp

def browse_by_syllabus_interactive():
    """
    Syllabus → Paper → Subject → Chapter → Questions drill-down,
    with an optional source filter that stays active until you exit.
    """
    from . import syllabus_config as SC

    # Session-wide context, shared across drill-down levels
    ctx = {'source_filter': None}      # None = All sources

    while True:
        syllabi = SC.get_syllabi(active_only=True)
        if not syllabi:
            print_colored("[i] No syllabi configured. Add one via "
                          "'📚 Syllabus Setup → sy'.", COLORS.YELLOW)
            input("\nPress Enter to continue...")
            return

        print()
        print_colored("  📖  BROWSE BY SYLLABUS", COLORS.CYAN, bold=True)
        print_colored("  " + _rule(), COLORS.CYAN)

        # Show active filter chip at the top so it's never silent
        filter_chip = ctx['source_filter'] or 'All sources'
        print(f"  Source filter: {color_text(filter_chip, COLORS.GREEN)}"
              f"   {color_text('[f to change]', COLORS.WHITE)}")

        print()
        print("  Syllabi:")
        for i, s in enumerate(syllabi, 1):
            n_papers = len(SC.get_papers(active_only=True, syllabus_id=s['id']))
            lvl = f"  (Level {s['level']})" if s.get('level') else ""
            line = f"    {i:2}. {s['display_name']}{lvl}"
            pad = 56 - len(line) if len(line) < 56 else 4
            line += " " * pad + f"{n_papers:>3} paper(s)"
            print(line)
        print("     0. Back to question bank menu")

        si = input(color_text("\n  Choose syllabus (or 'f' to filter by source): ",
                              COLORS.MAGENTA)).strip().lower()

        if si == 'f':
            all_qs = _load_all_questions()
            new_filter = _pick_source_filter(all_qs, ctx['source_filter'])
            if new_filter != '__SKIP__':
                ctx['source_filter'] = new_filter
            continue

        if si == '0' or not si:
            return
        if not si.isdigit() or not (1 <= int(si) <= len(syllabi)):
            print_colored("[!] Invalid choice.", COLORS.RED)
            continue

        _browse_papers_in_syllabus(syllabi[int(si) - 1], ctx)


def _load_all_questions():
    """Small helper: fetch every question for source-filter counting."""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM questions")
    rows = cursor.fetchall()
    cursor.close(); conn.close()
    return rows


def _browse_papers_in_syllabus(syllabus, ctx):
    """
    Paper → Subject → Chapter → Questions traversal, scoped to one
    syllabus and the current source filter stored in `ctx`.
    """
    from . import syllabus_config as SC

    def _filter_line():
        chip = ctx['source_filter'] or 'All sources'
        return (f"  Source filter: {color_text(chip, COLORS.GREEN)}"
                f"   {color_text('[f to change]', COLORS.WHITE)}")

    def _maybe_change_filter():
        all_qs = _load_all_questions()
        new_filter = _pick_source_filter(all_qs, ctx['source_filter'])
        if new_filter != '__SKIP__':
            ctx['source_filter'] = new_filter
            return True
        return False

    while True:  # paper-selection loop
        by_triple, by_pair, by_paper = _qb_syllabus_indexes(ctx['source_filter'])

        print()
        print_colored(f"  📘  {syllabus['display_name']}", COLORS.CYAN, bold=True)
        print_colored("  " + _rule(), COLORS.CYAN)
        print(_filter_line())

        papers = SC.get_papers(active_only=True, syllabus_id=syllabus['id'])
        if not papers:
            print_colored("[i] No papers in this syllabus yet.", COLORS.YELLOW)
            input("\nPress Enter to continue...")
            return

        print()
        print("  Papers:")
        for i, p in enumerate(papers, 1):
            pk = p['paper_key']
            count = len(by_paper.get(pk, []))
            n_subj = len(SC.get_subjects(paper_key=pk, active_only=True))
            line = f"    {i:2}. {p['display_name']}"
            pad = 52 - len(line) if len(line) < 52 else 4
            line += " " * pad + f"{n_subj:>3} subj · {count:>4} Q"
            print(line)
        print("     0. Back to syllabi")

        pi = input(color_text("\n  Choose paper (or 'f' to filter): ",
                              COLORS.MAGENTA)).strip().lower()
        if pi == 'f':
            _maybe_change_filter()
            continue
        if pi == '0' or not pi:
            return
        if not pi.isdigit() or not (1 <= int(pi) <= len(papers)):
            print_colored("[!] Invalid choice.", COLORS.RED)
            continue

        selected_paper = papers[int(pi) - 1]
        paper_key = selected_paper['paper_key']
        paper_display = selected_paper['display_name']

        # ==============================================================
        # Subject selection
        # ==============================================================
        back_to_papers = False
        while not back_to_papers:
            by_triple, by_pair, by_paper = _qb_syllabus_indexes(ctx['source_filter'])

            print()
            print_colored(f"  📘  {paper_display}", COLORS.CYAN, bold=True)
            print_colored("  " + _rule(), COLORS.CYAN)
            print(_filter_line())

            subjects = SC.get_subjects(paper_key=paper_key, active_only=True)
            if not subjects:
                print_colored("[i] No subjects in this paper.", COLORS.YELLOW)
                input("\nPress Enter to continue...")
                break

            print()
            print("  Subjects:")
            for i, s in enumerate(subjects, 1):
                code = str(s.get('chapter') or '').zfill(2)
                count = len(by_pair.get((paper_key, code), []))
                line = f"    {i:2}. {code} — {s['name']}"
                pad = 56 - len(line) if len(line) < 56 else 4
                line += " " * pad + f"{count:>4} Q"
                print(line)
            print("     0. Back to papers")

            si = input(color_text("\n  Choose subject (or 'f' to filter): ",
                                  COLORS.MAGENTA)).strip().lower()
            if si == 'f':
                _maybe_change_filter()
                continue
            if si == '0' or not si:
                break
            if not si.isdigit() or not (1 <= int(si) <= len(subjects)):
                print_colored("[!] Invalid choice.", COLORS.RED)
                continue

            selected_subject = subjects[int(si) - 1]
            subj_code = str(selected_subject.get('chapter') or '').zfill(2)
            subj_name = selected_subject['name']

            # ==========================================================
            # Chapter selection
            # ==========================================================
            back_to_subjects = False
            while not back_to_subjects:
                by_triple, by_pair, by_paper = _qb_syllabus_indexes(ctx['source_filter'])

                print()
                print_colored(
                    f"  📗  {paper_display}  ›  {subj_code} {subj_name}",
                    COLORS.CYAN, bold=True,
                )
                print_colored("  " + _rule(), COLORS.CYAN)
                print(_filter_line())

                chapters = SC.get_chapters(subject_id=selected_subject['id'],
                                           active_only=True)
                if not chapters:
                    print_colored("[i] No chapters in this subject.", COLORS.YELLOW)
                    input("\nPress Enter to continue...")
                    break

                print()
                print("  Chapters:")
                for i, c in enumerate(chapters, 1):
                    cc = str(c.get('chapter_code') or '').zfill(2)
                    count = len(by_triple.get((paper_key, subj_code, cc), []))
                    line = f"    {i:2}. {cc} — {c['name']}"
                    pad = 56 - len(line) if len(line) < 56 else 4
                    line += " " * pad + f"{count:>4} Q"
                    print(line)
                print("     0. Back to subjects")

                ci = input(color_text("\n  Choose chapter (or 'f' to filter): ",
                                      COLORS.MAGENTA)).strip().lower()
                if ci == 'f':
                    _maybe_change_filter()
                    continue
                if ci == '0' or not ci:
                    break
                if not ci.isdigit() or not (1 <= int(ci) <= len(chapters)):
                    print_colored("[!] Invalid choice.", COLORS.RED)
                    continue

                selected_chapter = chapters[int(ci) - 1]
                chap_code = str(selected_chapter.get('chapter_code') or '').zfill(2)
                chap_name = selected_chapter['name']

                # ======================================================
                # Question list (refreshes on every render)
                # ======================================================
                while True:
                    by_triple, by_pair, by_paper = _qb_syllabus_indexes(ctx['source_filter'])
                    qs = by_triple.get((paper_key, subj_code, chap_code), [])
                    qs_sorted = sorted(
                        qs,
                        key=lambda x: (x.get('question_date') or '',
                                       x.get('question_number') or '')
                    )

                    print()
                    print_colored(
                        f"  📄  {paper_display}  ›  {subj_code} {subj_name}  ›  "
                        f"{chap_code} {chap_name}",
                        COLORS.CYAN, bold=True,
                    )
                    print_colored("  " + _rule(), COLORS.CYAN)
                    print(_filter_line())

                    if not qs_sorted:
                        print_colored("  [i] No questions in this chapter "
                                      "matching the current filter.", COLORS.YELLOW)
                    else:
                        print(f"\n  {len(qs_sorted)} question(s):")
                        print(f"  {'ID':>5}  {'Date':<10}  {'Qno':<4}  "
                              f"{'Type':<12}  {'Source':<22}  Preview")
                        print("  " + "─" * 100)
                        for q in qs_sorted:
                            qno = (q.get('question_number') or '')[:4]
                            qtype = (q.get('type') or 'essay')[:12]
                            src = (q.get('source') or '').strip() or '(untagged)'
                            if len(src) > 20:
                                src = src[:19] + '…'
                            preview = _short_preview(
                                q.get('nepali_transcription')
                                or q.get('english_transcription') or '',
                                40,
                            )
                            print(f"  {q['id']:>5}  "
                                  f"{(q.get('question_date') or ''):<10}  "
                                  f"{qno:<4}  {qtype:<12}  {src:<22}  {preview}")

                    print()
                    print_colored("  Options:", COLORS.WHITE, bold=True)
                    if qs_sorted:
                        print("    <ID>     view that question (stay on this list)")
                    print("    f        filter by source")
                    print("    b        back to chapter list")
                    print("    0        back to subject list")
                    print("    q        back to syllabus list")

                    cmd = input(color_text("  > ", COLORS.MAGENTA)).strip().lower()

                    if cmd == 'q':
                        return
                    if cmd == 'f':
                        _maybe_change_filter()
                        continue
                    if cmd in ('', 'b', 'back'):
                        break
                    if cmd == '0':
                        back_to_subjects = True
                        break
                    if cmd.isdigit():
                        q = get_question_by_id(int(cmd))
                        if q:
                            _display_single_question(q, context_paper=paper_key)
                            input("\nPress Enter to continue...")
                            continue
                        print_colored(f"[!] Question {cmd} not found.", COLORS.RED)
                        input("\nPress Enter to continue...")
                        continue
                    print_colored(
                        "[!] Enter a numeric ID, 'f' to filter, 'b' for chapters, "
                        "'0' for subjects, or 'q' to exit.",
                        COLORS.RED,
                    )

def import_export_submenu():
    while True:
        print("\n" + "─" * 40)
        print_colored("  IMPORT / EXPORT", COLORS.CYAN, bold=True)
        print("─" * 40)
        print("  1. Export to CSV")
        print("  2. Export to JSON")
        print("  3. Export to TXT")
        print("  4. Import from CSV")
        print("  5. Import from JSON")
        print("  6. Import from TXT")
        print("  0. Return to Question Bank menu")
        print("─" * 40)

        choice = input(color_text("Choose an option (0-6): ", COLORS.MAGENTA)).strip()

        if choice == '1':
            export_questions_csv()
        elif choice == '2':
            export_questions_json()
        elif choice == '3':
            export_questions_txt()
        elif choice == '4':
            import_questions_csv()
        elif choice == '5':
            import_questions_json()
        elif choice == '6':
            import_questions_txt()
        elif choice == '0':
            print_colored("Returning to Question Bank menu.", COLORS.YELLOW)
            break
        else:
            print_colored("[!] Invalid option.", COLORS.RED)

# Question bank menu
def unified_question_menu():
    global _last_filtered_questions

    while True:
        print()
        print_colored("  📚  QUESTION BANK", COLORS.CYAN, bold=True)
        print_colored("  " + _rule(), COLORS.CYAN)
        print()

        print(_section_header("📖  BROWSE"))
        print("      1. All questions          paginated, sortable list")
        print("      2. Quick lookup           by date / institution / level / DB ID")
        print("      3. Whole paper view       grouped by section")
        print("      4. " + color_text("Browse by syllabus", COLORS.GREEN) + "     paper → subject → chapter")
        print("      5. Advanced search        multi-field filters")
        print()

        print(_section_header("✏️   EDIT"))
        print("      6. Add a question")
        print("      7. Update a question")
        print("      8. Delete a question")
        print()

        print(_section_header("🛠️   TOOLS"))
        print("      9. Statistics")
        print("     10. Find duplicates")
        print("     11. Bulk update fields")
        print()

        print(_section_header("📥  IMPORT  /  📤  EXPORT"))
        print("     12. Import questions   (TXT / CSV / JSON / XML)")
        print("     13. Export questions   (TXT / CSV / JSON / XML / HTML / Exam)")
        print("     14. Convert file to file  (no DB)")
        print()

        print_colored("      0. Back to main menu", COLORS.WHITE)
        print_colored("  " + _rule(), COLORS.CYAN)

        choice = input(color_text("\n  Choose: ", COLORS.MAGENTA)).strip().lower()

        if choice == '1':
            view_all_questions_interactive()
        elif choice == '2':
            quick_lookup_interactive()
        elif choice == '3':
            view_whole_paper_interactive()
        elif choice == '4':
            browse_by_syllabus_interactive()
        elif choice == '5':
            advanced_search_interactive()
            input(color_text("\nPress Enter to continue...", COLORS.MAGENTA))
        elif choice == '6':
            add_question_interactive()
        elif choice == '7':
            update_question_interactive()
        elif choice == '8':
            delete_question_interactive()
        elif choice == '9':
            question_statistics_interactive()
        elif choice == '10':
            find_duplicates_interactive()
        elif choice == '11':
            bulk_rename_interactive()
        elif choice == '12':
            question_import_menu()
        elif choice == '13':
            question_export_menu()
        elif choice == '14':
            question_convert_menu()
        elif choice == '0':
            break
        else:
            print_colored("[!] Invalid option.", COLORS.RED)

def _preview_import_file(filepath, fmt):
    """
    Parse the file (without touching the DB) and print a preview.
    Returns the parsed list (may be empty) or None on hard error.
    """
    import os
    if not os.path.exists(filepath):
        print_colored(f"[!] File not found: {filepath}", COLORS.RED)
        return None

    from types import SimpleNamespace
    try:
        if fmt == 'txt':
            from .question_converter.text_parser import parse_text_file
            args = SimpleNamespace(verbose=False, bypass_duplicate=True,
                                   bypass_option=True, questions=None)
            questions, _, _ = parse_text_file(filepath, args)
        elif fmt == 'json':
            from .question_converter.json_handler import json_to_questions
            questions = json_to_questions(filepath, verbose=False)
        elif fmt == 'xml':
            from .question_converter.xml_handler import xml_to_questions
            questions = xml_to_questions(filepath, verbose=False)
        else:
            return None
    except Exception as e:
        print_colored(f"[!] Preview failed: {e}", COLORS.RED)
        return None

    # Enrich preview with syllabus defaults (mirrors insert_question)
    if questions:
        try:
            from .question_converter.db_handler import map_paper_value
        except Exception:
            map_paper_value = None
        for q in questions:
            raw_paper = q.get('paper')
            paper_key = raw_paper
            if map_paper_value and raw_paper:
                try:
                    paper_key = map_paper_value(raw_paper, level=q.get('level')) or raw_paper
                    q['paper'] = paper_key
                except Exception:
                    pass
            if paper_key:
                try:
                    syl_def = detect_syllabus_defaults(paper_key, q.get('syllabus_code'))
                    for k in ('institution', 'institution_abbr', 'level', 'alias'):
                        if not q.get(k) and syl_def.get(k):
                            q[k] = syl_def[k]
                    if q.get('syllabus_code'):
                        if syl_def.get('syllabus_code'):
                            q['syllabus_code'] = syl_def['syllabus_code']
                        if not q.get('subject') and syl_def.get('subject'):
                            q['subject'] = syl_def['subject']
                        if not q.get('chapter') and syl_def.get('chapter'):
                            q['chapter'] = syl_def['chapter']
                        if not q.get('group') and syl_def.get('group'):
                            q['group'] = syl_def['group']
                except Exception:
                    pass

    _print_import_preview(filepath, questions)
    return questions


def _print_import_preview(filepath, questions):
    """Compact preview of what an import file contains."""
    import os
    from collections import Counter

    W = 60
    print()
    print_colored("  " + "─" * W, COLORS.CYAN)
    print_colored(
        f"  📋  Preview: {os.path.basename(filepath)}",
        COLORS.CYAN, bold=True,
    )
    print_colored("  " + "─" * W, COLORS.CYAN)

    if not questions:
        print_colored("  No questions detected in this file.", COLORS.YELLOW)
        print_colored("  " + "─" * W, COLORS.CYAN)
        print()
        return

    def _top(counter, n=3):
        items = counter.most_common()
        out = ", ".join(f"{k} ({v})" for k, v in items[:n])
        if len(items) > n:
            out += f"  … +{len(items) - n} more"
        return out or "—"

    dates  = Counter(q.get('question_date') or '(no date)' for q in questions)
    insts  = Counter(q.get('institution')   or '(none)'     for q in questions)
    levels = Counter(str(q.get('level') or '—')            for q in questions)
    papers = Counter(q.get('paper') or '—'                 for q in questions)
    sources = Counter(q.get('source') or '(no source)' for q in questions)
    types  = Counter(q.get('type')  or 'essay'             for q in questions)
    groups = Counter(q.get('group') or '—'                 for q in questions)
    marks  = Counter(str(q.get('marks')) if q.get('marks') is not None else '—'
                     for q in questions)

    print(f"  Total questions : {color_text(str(len(questions)), COLORS.GREEN, bold=True)}")
    print(f"  Dates           : {_top(dates, 2)}")
    print(f"  Institution     : {_top(insts, 1)}")
    print(f"  Level(s)        : {_top(levels, 3)}")
    print(f"  Paper(s)        : {_top(papers, 2)}")
    subjects = Counter(q.get('subject') for q in questions if q.get('subject'))
    if subjects:
        print(f"  Subject(s)      : {_top(subjects, 3)}")
    syll_codes = Counter(q.get('syllabus_code') for q in questions if q.get('syllabus_code'))
    if syll_codes:
        print(f"  Syllabus Code(s): {_top(syll_codes, 4)}")
    also_total = sum(len(q.get('also_in') or []) for q in questions)
    if also_total:
        also_qs = sum(1 for q in questions if q.get('also_in'))
        print(f"  Also in         : {also_total} cross-syllabus link(s) across {also_qs} question(s)")
    print(f"  Source(s)       : {_top(sources, 3)}")
    print(f"  Type(s)         : {_top(types, 4)}")
    if any(q.get('marks') is not None for q in questions):
        print(f"  Marks           : {_top(marks, 4)}")

    group_items = groups.most_common()
    if group_items:
        print("  Group(s)        :")
        for g, n in group_items[:5]:
            print(f"    {g:<20}  {n}")
        if len(group_items) > 5:
            print(f"    … +{len(group_items) - 5} more")

    N = min(3, len(questions))
    print()
    print_colored(f"  First {N} question(s):", COLORS.WHITE, bold=True)
    for i, q in enumerate(questions[:N], 1):
        qno = q.get('question_no') or '?'
        qtype = (q.get('type') or 'essay')[:10]
        preview = (q.get('nepali_transcription')
                   or q.get('english_transcription')
                   or q.get('text') or '').strip()
        preview = re.sub(r'\s+', ' ', preview)
        if len(preview) > 55:
            preview = preview[:52] + '…'
        print(f"    Q{qno:<4}  {qtype:<11}  {preview}")

    print_colored("  " + "─" * W, COLORS.CYAN)
    print()

# ---------- Submenus for import / export / convert ----------
def question_import_menu():
    """Import submenu (previously letters a-e)."""
    while True:
        print()
        print_colored("  📥  IMPORT QUESTIONS", COLORS.CYAN, bold=True)
        print_colored("  " + _rule(), COLORS.CYAN)
        print("      1. From TXT   (human-readable)")
        print("      2. From CSV   (full backup, all columns)")
        print("      3. From JSON  (full backup, all columns)")
        print("      4. From XML   (Moodle format)")
        print("      5. Advanced import with filters (--questions ...)")
        print_colored("      0. Back", COLORS.WHITE)
        choice = input(color_text("\n  Choose: ", COLORS.MAGENTA)).strip()

        if choice == '0':
            return

        if choice in ('1', '3', '4'):
            from .question_converter import import_from_file
            from .question_converter.exceptions import ConverterError
            label, fmt = {
                '1': ("TXT", 'txt'),
                '3': ("JSON", 'json'),
                '4': ("XML", 'xml'),
            }[choice]
            raw = input(color_text(f"{label} file path (bare name searches exports/questions/): ",
                                    COLORS.MAGENTA)).strip()
            if not raw:
                continue
            filepath = resolve_import_path(raw, 'questions')
            source = input(color_text("Source name (optional): ", COLORS.MAGENTA)).strip() or None

            # ---- NEW: preview before asking about duplicates ----
            parsed = _preview_import_file(filepath, fmt)
            if not parsed:
                input(color_text("\nPress Enter to continue...", COLORS.MAGENTA))
                continue

            print("\nHow to handle duplicates?")
            print("  1. Skip duplicates (keep existing)")
            print("  2. Overwrite existing")
            print("  0. Cancel (go back)")
            dup = input(color_text("Choose (1-2, 0 to cancel): ", COLORS.MAGENTA)).strip()
            if dup in ('0', ''):
                print_colored("[i] Import cancelled.", COLORS.YELLOW)
                continue
            if dup not in ('1', '2'):
                print_colored("[!] Invalid choice.", COLORS.RED)
                continue

            force = (dup == '2')
            args = SimpleNamespace(verbose=True, bypass_duplicate=force,
                                   bypass_option=False, questions=None)
            try:
                count, errors = import_from_file(filepath, fmt, source=source, args=args)
                # `import_from_file` prints its own summary and one-liner.
                # We only add per-error details here.
                for e in (errors or [])[:5]:
                    print(f"  {e}")
            except ConverterError as e:
                print_colored(f"[!] {e}", COLORS.RED)

        elif choice == '2':
            import_questions_csv()

        elif choice == '5':
            from .question_converter.converter_main import parser
            from .question_converter import import_from_file
            from .question_converter.exceptions import ConverterError, DuplicateQuestionError, ParseError
            import shlex, os as _os

            print("\nExample: -i input.txt --questions 1,5,10 --bypass-duplicate")
            args_str = input(color_text("Arguments: ", COLORS.MAGENTA)).strip()
            if not args_str:
                continue
            try:
                argv = shlex.split(args_str)
                parsed = parser.parse_args(argv)
                input_file = parsed.input
                # Bare filename → try exports/questions/ first, then CWD
                if not _os.path.isabs(input_file) and _os.sep not in input_file:
                    input_file = resolve_import_path(input_file, 'questions')
                if not _os.path.exists(input_file):
                    print_colored(f"[!] File not found: {input_file}", COLORS.RED)
                    continue
                ext = _os.path.splitext(input_file)[1].lower().lstrip('.')
                fmt = {'txt': 'txt', 'text': 'txt', 'xml': 'xml', 'json': 'json'}.get(ext)
                if not fmt:
                    print_colored(f"[!] Unsupported extension: .{ext}", COLORS.RED)
                    continue
                source = input(color_text("Source name (optional): ", COLORS.MAGENTA)).strip() or None
                iargs = SimpleNamespace(verbose=parsed.verbose,
                                        bypass_duplicate=parsed.bypass_duplicate,
                                        bypass_option=parsed.bypass_option,
                                        questions=parsed.questions)
                count, errors = import_from_file(input_file, fmt, source=source, args=iargs)
                # `import_from_file` prints its own summary and one-liner.
                for e in (errors or [])[:5]:
                    print(f"  {e}")
            except SystemExit:
                print_colored("[!] Invalid arguments.", COLORS.RED)
            except (ConverterError, ParseError, DuplicateQuestionError) as e:
                print_colored(f"[!] {e}", COLORS.RED)
            except Exception as e:
                print_colored(f"[!] {e}", COLORS.RED)

        else:
            print_colored("[!] Invalid option.", COLORS.RED)


def question_export_menu():
    """Export submenu (previously letters f-l)."""
    while True:
        print()
        print_colored("  📤  EXPORT QUESTIONS", COLORS.CYAN, bold=True)
        print_colored("  " + _rule(), COLORS.CYAN)
        print("      1. To TXT      (human-readable)")
        print("      2. To CSV      (full backup)")
        print("      3. To JSON     (full backup)")
        print("      4. To XML      (Moodle)")
        print("      5. To HTML     (web view)")
        print("      6. To Exam HTML (interactive, timed)")
        print("      7. Advanced export with filters")
        print("      8. To Question Paper PDF (printable exam paper)")
        print_colored("      0. Back", COLORS.WHITE)
        choice = input(color_text("\n  Choose: ", COLORS.MAGENTA)).strip()

        if choice == '0':
            return

        global _last_filtered_questions

        # ---- Options 1-5 now share the same filter prompt as 6-7 ----
        if choice in ('1', '2', '3', '4', '5'):
            filtered = _get_export_questions()
            if filtered is None:
                # User cancelled the export-scope prompt
                continue
            ids = [q['id'] for q in filtered if q.get('id')]
            if not ids:
                print_colored("[i] No questions to export.", COLORS.YELLOW)
                continue

            if choice == '1':
                export_questions_txt(question_ids=ids)
            elif choice == '2':
                export_questions_csv(question_ids=ids)
            elif choice == '3':
                # JSON via converter (preserves also_in and passage inline)
                from .question_converter import export_to_file
                default = f"questions_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
                hint = export_default_hint('questions', default)
                outfile = input(color_text(f"Output (default: {hint}): ",
                                           COLORS.MAGENTA)).strip() or default
                outfile = resolve_export_path(outfile, 'questions')
                try:
                    export_to_file(filtered, outfile, 'json',
                                   args=SimpleNamespace(verbose=True))
                    print_colored(f"[✓] Exported {len(filtered)} question(s) to {outfile}",
                                  COLORS.GREEN)
                except Exception as e:
                    print_colored(f"[!] {e}", COLORS.RED)
            elif choice == '4':
                from .question_converter import export_to_file
                default = f"questions_export_moodle_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xml"
                hint = export_default_hint('questions', default)
                outfile = input(color_text(f"Output (default: {hint}): ",
                                           COLORS.MAGENTA)).strip() or default
                outfile = resolve_export_path(outfile, 'questions')
                try:
                    export_to_file(filtered, outfile, 'xml',
                                   args=SimpleNamespace(verbose=True))
                    print_colored(f"[✓] Exported {len(filtered)} question(s) to {outfile}",
                                  COLORS.GREEN)
                except Exception as e:
                    print_colored(f"[!] {e}", COLORS.RED)
            elif choice == '5':
                from .question_converter import export_to_file
                default = f"questions_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html"
                hint = export_default_hint('questions', default)
                outfile = input(color_text(f"Output (default: {hint}): ",
                                           COLORS.MAGENTA)).strip() or default
                outfile = resolve_export_path(outfile, 'questions')
                try:
                    export_to_file(filtered, outfile, 'html',
                                   args=SimpleNamespace(verbose=True))
                    print_colored(f"[✓] Exported {len(filtered)} question(s) to {outfile}",
                                  COLORS.GREEN)
                except Exception as e:
                    print_colored(f"[!] {e}", COLORS.RED)

        elif choice == '6':
            filtered, cancelled = _get_filtered_questions_interactive()
            if cancelled or not filtered:
                continue
            _last_filtered_questions = filtered
            from .question_converter.exam_output import create_exam_html
            default = f"exam_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html"
            hint = export_default_hint('exams', default)
            outfile = input(color_text(f"Output (default: {hint}): ",
                                       COLORS.MAGENTA)).strip() or default
            outfile = resolve_export_path(outfile, 'exams')
            t = input(color_text("Time limit in minutes (default 90): ",
                                 COLORS.MAGENTA)).strip()
            time_min = int(t) if t.isdigit() else 90
            create_exam_html(filtered, outfile, verbose=True,
                             time_minutes=time_min, pass_marks=45)
            print_colored(f"[✓] Exported to {outfile}", COLORS.GREEN)

        elif choice == '7':
            filtered, cancelled = _get_filtered_questions_interactive()
            if cancelled or not filtered:
                continue
            _last_filtered_questions = filtered
            fmt = input(color_text("Format (xml / json / html / txt): ",
                                   COLORS.MAGENTA)).strip()
            if not fmt:
                continue
            default = f"questions_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{fmt}"
            hint = export_default_hint('questions', default)
            outfile = input(color_text(f"Output (default: {hint}): ",
                                       COLORS.MAGENTA)).strip() or default
            outfile = resolve_export_path(outfile, 'questions')
            try:
                from .question_converter import export_to_file
                export_to_file(filtered, outfile, fmt,
                               args=SimpleNamespace(verbose=True))
                print_colored(f"[✓] Exported {len(filtered)} question(s) to {outfile}",
                              COLORS.GREEN)
            except Exception as e:
                print_colored(f"[!] {e}", COLORS.RED)

        elif choice == '8':
            filtered, cancelled = _get_filtered_questions_interactive()
            if cancelled or not filtered:
                continue
            _last_filtered_questions = filtered
            from .question_converter.exam_output import create_exam_pdf
            default = f"question_paper_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
            hint = export_default_hint('exams', default)
            outfile = input(color_text(f"Output (default: {hint}): ",
                                       COLORS.MAGENTA)).strip() or default
            if not outfile.lower().endswith('.pdf'):
                outfile += '.pdf'
            outfile = resolve_export_path(outfile, 'exams')
            t = input(color_text("Time limit in minutes (default 90): ",
                                 COLORS.MAGENTA)).strip()
            time_min = int(t) if t.isdigit() else 90
            fm_raw = input(color_text("Full marks (Enter to auto-sum): ",
                                      COLORS.MAGENTA)).strip()
            fm_val = float(fm_raw) if fm_raw.replace('.', '', 1).isdigit() else None
            lang_raw = (input(color_text("Language (both / nepali / english, default both): ",
                                         COLORS.MAGENTA)).strip().lower() or 'both')
            if lang_raw not in ('both', 'nepali', 'english'):
                lang_raw = 'both'
            type_counts = {}
            for _q in filtered:
                _t = (_q.get('type') or 'essay').strip().lower()
                type_counts[_t] = type_counts.get(_t, 0) + 1
            present_types = list(type_counts.keys())

            if len(present_types) > 1:
                print("\n  Include answers for which question types?")
                print("    0. None (no answers)  [default]")
                print("    a. All types")
                for ti, tname in enumerate(present_types, 1):
                    print(f"    {ti}. {tname} ({type_counts[tname]})")
                ans_raw = input(color_text(
                    "Choose (0 / a / comma numbers e.g. 1,2, default 0): ",
                    COLORS.MAGENTA)).strip().lower()
                if not ans_raw or ans_raw in ('0', 'n', 'no', 'none'):
                    include_answers = False
                elif ans_raw in ('a', 'all', 'y', 'yes'):
                    include_answers = True
                else:
                    selected_types = set()
                    for part in ans_raw.split(','):
                        p = part.strip()
                        if p.isdigit() and 1 <= int(p) <= len(present_types):
                            selected_types.add(present_types[int(p) - 1])
                        elif p in type_counts:
                            selected_types.add(p)
                    include_answers = selected_types if selected_types else False
            else:
                only_type = present_types[0] if present_types else 'questions'
                ans_raw = input(color_text(
                    f"Include answers for {only_type}? (y/n, default n): ",
                    COLORS.MAGENTA)).strip().lower()
                include_answers = ans_raw in ('y', 'yes', '1', 'true')
            try:
                create_exam_pdf(filtered, outfile, verbose=True,
                                time_minutes=time_min, full_marks=fm_val,
                                lang=lang_raw, include_answers=include_answers)
                print_colored(f"[✓] Question Paper PDF saved to {outfile}", COLORS.GREEN)
            except Exception as e:
                print_colored(f"[!] PDF export failed: {e}", COLORS.RED)

        else:
            print_colored("[!] Invalid option.", COLORS.RED)


def question_convert_menu():
    """File-to-file converter (no DB) — previously option 'm'."""
    from .question_converter.converter_main import parser, run_conversion
    import shlex

    print("\n[File → File converter — no DB writes]")
    print("💡 Enclose paths with spaces in quotes: -i \"my file.txt\"")
    args_str = input(color_text("Arguments (e.g. -i input.txt -o output.xml --shuffle): ", COLORS.MAGENTA)).strip()
    if not args_str:
        return
    try:
        argv = shlex.split(args_str)
        parsed = parser.parse_args(argv)
        run_conversion(parsed)
    except SystemExit:
        print_colored("💡 If your path has spaces, wrap it in quotes.", COLORS.YELLOW)
    except Exception as e:
        print_colored(f"[!] {e}", COLORS.RED)

# ---------- Interactive functions ----------
def _prompt_field(prompt, default=None):
    val = input(color_text(prompt, COLORS.MAGENTA)).strip()
    return val if val else default


def _input_with_prefill(prompt, prefill=''):
    """
    input() with the current value already typed in, cursor at end.
    User can edit in place: backspace, arrows, Ctrl+U to clear, etc.
    Enter submits. Falls back to plain input() if readline is unavailable.
    """
    try:
        import readline
    except ImportError:
        return input(prompt)

    def _hook():
        if prefill:
            readline.insert_text(prefill)
        readline.set_startup_hook()

    readline.set_startup_hook(_hook)
    try:
        return input(prompt)
    finally:
        readline.set_startup_hook()

def _prompt_number(prompt, default=None, kind='int'):
    """Prompt for a number. Blank input → default. kind='int' or 'float'."""
    while True:
        raw = input(color_text(prompt, COLORS.MAGENTA)).strip()
        if raw == '':
            return default
        try:
            return int(raw) if kind == 'int' else float(raw)
        except ValueError:
            print_colored(f"[!] Must be a {'whole ' if kind == 'int' else ''}number.", COLORS.YELLOW)

def _prompt_yes_no(prompt, default=True):
    """Prompt for yes/no. Blank input → default (bool)."""
    raw = input(color_text(prompt, COLORS.MAGENTA)).strip().lower()
    if raw == '':
        return default
    return raw in ('y', 'yes', '1', 'true')

def _prompt_multiline(field_label, current_value):
    """
    Quick multi-line editor — no forced $EDITOR.

    Modes
    -----
      Enter  → inline pre-filled (default; edit the current value in place)
      m      → multi-line: one line at a time, blank line to finish
      p      → paste from clipboard (fastest for long blocks on Linux)
      c      → clear the field
      s      → skip (no change)
      e      → open in $EDITOR (opt-in, for rare cases)

    Returns
    -------
      str      — new value
      ''       — clear the field
      '__SKIP__' — no change
    """
    print()
    print_colored(f"  Field: {field_label}", COLORS.CYAN, bold=True)
    if current_value:
        preview = current_value if len(current_value) <= 80 else current_value[:77] + "..."
        print(f"  Current: {preview}")
    else:
        print(f"  Current: {color_text('None', COLORS.YELLOW)}")

    print("  How do you want to edit?")
    print("    Enter — inline (pre-filled, edit in place)   ← default")
    print("    m     — multi-line (one line at a time, blank line to finish)")
    print("    p     — paste from clipboard")
    print("    c     — clear the field")
    print("    s     — skip (no change)")
    print("    e     — open in $EDITOR")

    mode = input(color_text("  Choose [Enter/m/p/c/s/e]: ", COLORS.MAGENTA)).strip().lower()

    # ---------- Skip ----------
    if mode == 's':
        return '__SKIP__'

    # ---------- Clear ----------
    if mode == 'c':
        return ''

    # ---------- Clipboard paste ----------
    if mode == 'p':
        pasted = _paste_from_clipboard()
        if not pasted.strip():
            print_colored("[i] Clipboard empty — no change.", COLORS.YELLOW)
            return '__SKIP__'
        pasted = (pasted
                  .replace('\r\n', '\n')
                  .replace('\r',   '\n')
                  .replace('\v',   '\n')
                  .rstrip())
        return pasted

    # ---------- Multi-line, line by line ----------
    if mode == 'm':
        print()
        print_colored("  Enter lines one at a time.", COLORS.BLUE)
        print_colored("  Finish with a blank line.  (Ctrl+C cancels)", COLORS.BLUE)
        print()
        lines = []
        try:
            while True:
                line = input("  | ")
                if line == '':
                    break
                lines.append(line)
        except KeyboardInterrupt:
            print()
            print_colored("[i] Cancelled — no change.", COLORS.YELLOW)
            return '__SKIP__'
        if not lines:
            print_colored("[i] No lines entered — no change.", COLORS.YELLOW)
            return '__SKIP__'
        return "\n".join(lines)

    # ---------- Editor (opt-in) ----------
    if mode == 'e':
        return _prompt_editor(field_label, current_value)

    # ---------- Default: inline pre-filled ----------
    raw = _input_with_prefill(
        color_text("  New value (Enter to keep, 'clear' to wipe): ", COLORS.MAGENTA),
        prefill=(current_value or '')
    )
    new_val = raw.rstrip('\n')

    if new_val == (current_value or ''):
        return '__SKIP__'          # user just pressed Enter → keep
    if new_val == '':
        return '__SKIP__'          # empty input → keep (use 'c' to clear)
    if new_val.strip().lower() in ('clear', 'null', 'none'):
        return ''                  # explicit clear
    return new_val

def _prompt_editor(field_label, current_value):
    """
    Open $EDITOR (or a sensible fallback) to edit a field.
    Returns the new value, '' for clear, or '__SKIP__' for no change.
    """
    import os, subprocess, tempfile

    editor = os.environ.get('EDITOR') or os.environ.get('VISUAL')
    if not editor:
        for candidate in ('nano', 'vim', 'vi', 'emacs'):
            if subprocess.run(['which', candidate],
                              capture_output=True).returncode == 0:
                editor = candidate
                break

    # No editor available → fall back to inline pre-filled
    if not editor:
        print_colored("[!] No $EDITOR found. Falling back to inline.", COLORS.YELLOW)
        raw = _input_with_prefill(
            color_text("  New value (Enter to skip, 'clear' to wipe): ",
                       COLORS.MAGENTA),
            prefill=(current_value or '')
        )
        new_val = raw.rstrip('\n')
        if new_val == '' or new_val == (current_value or ''):
            return '__SKIP__'
        if new_val.strip().lower() in ('clear', 'null', 'none'):
            return ''
        return new_val

    with tempfile.NamedTemporaryFile(
            mode='w+', suffix='.txt', delete=False, encoding='utf-8') as tmp:
        tmp.write(current_value or '')
        tmp_path = tmp.name

    mtime_before = os.path.getmtime(tmp_path)

    try:
        print_colored(
            f"  Opening {editor} … "
            f"(save & quit to continue; quit without saving to skip)",
            COLORS.BLUE,
        )
        subprocess.run([editor, tmp_path], check=False)

        # Quit-without-saving → no change
        if os.path.getmtime(tmp_path) == mtime_before:
            return '__SKIP__'

        with open(tmp_path, 'r', encoding='utf-8') as f:
            content = f.read()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    content = (content
               .replace('\r\n', '\n')
               .replace('\r',   '\n')
               .replace('\v',   '\n')
               .replace('\x00', '')
               .rstrip())

    if content == '':
        return ''
    if content.strip().lower() in ('clear', 'null', 'none'):
        return ''
    return content

def _paste_from_clipboard():
    """Read clipboard as plain text. Returns '' if no clipboard tool available."""
    import subprocess, shutil
    for tool, args in [
        ('wl-paste', ['wl-paste', '--no-newline']),
        ('xclip',    ['xclip', '-selection', 'clipboard', '-o']),
        ('xsel',     ['xsel', '-b', '-o']),
    ]:
        if shutil.which(tool):
            try:
                r = subprocess.run(args, capture_output=True, text=True, timeout=2)
                return r.stdout
            except Exception:
                pass
    return ''

def add_question_interactive():
    print("\n" + "═" * 50)
    print_colored("  ADD NEW QUESTION", COLORS.CYAN, bold=True)
    print("═" * 50)

    # ========== 1. Question type ==========
    print("\nQuestion type:")
    print("  1. Essay (long answer) — default")
    print("  2. Multichoice (MCQ)")
    print("  3. True/False")
    print("  4. Matching")
    t = input(color_text("Choose type (1-4, default 1): ", COLORS.MAGENTA)).strip() or '1'
    q_type = {'1':'essay', '2':'multichoice', '3':'truefalse', '4':'matching'}.get(t, 'essay')

    # ========== 2. Common metadata ==========
    print_colored("\n  ── Common metadata ──", COLORS.CYAN)
    date = _prompt_field("Date (YYYY-MM-DD, Enter for today): ")
    if not date:
        date = datetime.today().strftime('%Y-%m-%d')

    picked_paper = _pick_paper_interactive(current_paper=None, allow_clear=False, prompt_label="Choose paper")
    paper = None if picked_paper in ('__SKIP__', None) else picked_paper
    if paper:
        print_colored(f"  Selected paper: {paper}", COLORS.GREEN)

    syllabus_code = _prompt_field("Syllabus code (e.g. 1.2 or 01.02, Enter to skip): ")

    syl_def = detect_syllabus_defaults(paper, syllabus_code)
    det_subj = syl_def['subject']
    det_chap = syl_def['chapter']
    det_grp = syl_def['group']
    if syl_def['syllabus_code']:
        syllabus_code = syl_def['syllabus_code']
    auto_institution = syl_def['institution']
    auto_raw_level = syl_def['level']

    if det_subj:
        print_colored(f"  [✓] Subject auto-detected: {det_subj}", COLORS.GREEN)
    if det_chap:
        print_colored(f"  [✓] Chapter auto-detected: {det_chap}", COLORS.GREEN)

    group = det_grp
    if not group and paper and syllabus_code:
        subj_code = str(syllabus_code).split('.')[0].zfill(2)
        conn_g = get_connection()
        cur_g = conn_g.cursor()
        cur_g.execute("SELECT `group` FROM subjects WHERE paper = %s AND chapter = %s LIMIT 1", (paper, subj_code))
        row_g = cur_g.fetchone()
        if row_g and row_g[0]:
            group = str(row_g[0]).strip() or None
        cur_g.close()
        conn_g.close()

    if paper and syllabus_code:
        if group:
            print_colored(f"  [✓] Group aligned with syllabus: {group}", COLORS.GREEN)
        else:
            group = None
            print_colored("  [i] Group aligned with syllabus: None (no group set on subject)", COLORS.YELLOW)
    else:
        group = None

    inst_prompt = f"Institution [{auto_institution}]: " if auto_institution else "Institution: "
    institution = _prompt_field(inst_prompt) or auto_institution

    lvl_prompt = (
        f"Level [{auto_raw_level}] (e.g. '6' or 'Level 6 (Business Officer)'): "
        if auto_raw_level
        else "Level (e.g. '6' or 'Level 6 (Business Officer)'): "
    )
    raw_level = _prompt_field(lvl_prompt) or auto_raw_level
    level, level_alias = split_level_and_alias(raw_level)

    if paper:
        try:
            _conn_s = get_connection()
            _cur_s = _conn_s.cursor()
            _cur_s.execute(
                """
                SELECT s.alias, s.level
                FROM papers p
                JOIN syllabi s ON p.syllabus_id = s.id
                WHERE p.paper_key = %s
                LIMIT 1
                """,
                (paper,),
            )
            _s_row = _cur_s.fetchone()
            _cur_s.close()
            _conn_s.close()
            if _s_row:
                _syl_alias, _syl_level = _s_row[0], _s_row[1]
                if _syl_alias is not None and str(_syl_alias).strip() != '':
                    level_alias = str(_syl_alias).strip()
                if _syl_level is not None and str(_syl_level).strip() != '':
                    level = str(_syl_level).strip()
        except Exception:
            pass

    print("\n  Exam type:")
    for i, (key, label) in enumerate(EXAM_TYPES, 1):
        marker = " (default)" if key == 'open' else ""
        print(f"    {i}. {label}{marker}")
    et_choice = input(color_text("  Choose (1-4, Enter for Open): ", COLORS.MAGENTA)).strip()
    if et_choice.isdigit() and 1 <= int(et_choice) <= len(EXAM_TYPES):
        exam_type = EXAM_TYPES[int(et_choice) - 1][0]
    else:
        exam_type = 'open'

    subj_prompt = f"Subject [{det_subj}]: " if det_subj else "Subject: "
    subject = _prompt_field(subj_prompt) or det_subj or ''

    chap_prompt = f"Chapter [{det_chap}]: " if det_chap else "Chapter: "
    chapter = _prompt_field(chap_prompt) or det_chap or ''

    marks = _prompt_number("Marks (numeric, Enter to skip): ", default=None)
    marks_breakdown = _prompt_field(
        "Marks breakdown (e.g. 2+4+4, Enter to skip): ") or None
    # Shorthand: if breakdown contains a total, warn — the total column
    # is set independently.
    if marks_breakdown and '=' in marks_breakdown:
        print_colored(
            "[i] Tip: for breakdown, use parts only (e.g. '2+4+4'). "
            "The total is entered in the Marks field above.",
            COLORS.YELLOW,
        )

    q_num   = _prompt_field("Question Number: ")

    nep_raw = _prompt_multiline("nepali_transcription", "")
    nepali  = None if nep_raw in ('__SKIP__', '') else nep_raw

    eng_raw = _prompt_multiline("english_transcription", "")
    english = None if eng_raw in ('__SKIP__', '') else eng_raw

    notes_raw = _prompt_multiline("notes", "")
    notes = None if notes_raw in ('__SKIP__', '') else notes_raw

    print_colored("\n  ── Answer & Explanation ──", COLORS.CYAN)
    gf_raw = _prompt_multiline("general_feedback", "")
    gf = None if gf_raw in ('__SKIP__', '') else gf_raw
    penalty = _prompt_number("Penalty (default 0): ", default=0.0, kind='float')

    # ========== 3. Type-specific fields ==========
    options = pairs = hints = None
    feedback_true = feedback_false = None
    correct_feedback = partially_correct_feedback = incorrect_feedback = None
    grader_info = None
    fraction_correct = 100.0
    fraction_wrong   = -20.0
    shuffle_answers  = True
    show_num_correct = False
    response_lines   = 15
    attachments      = 0
    filetypes        = '.doc,.docx,.pdf,.png,.jpg,.jpeg'
    maxbytes         = 2097152

    if q_type == 'essay':
        print_colored("\n  ── Essay settings ──", COLORS.CYAN)
        response_lines = _prompt_number("Response lines (default 15): ", default=15)
        attachments    = _prompt_number("Attachments allowed (default 0): ", default=0)
        if attachments and attachments > 0:
            filetypes = (input(color_text(
                "File types (default .doc,.docx,.pdf,.png,.jpg,.jpeg): ",
                COLORS.MAGENTA)).strip()
                or '.doc,.docx,.pdf,.png,.jpg,.jpeg')
            mb = _prompt_number("Max file size MB (default 2): ", default=2)
            maxbytes = mb * 1024 * 1024
        gi_raw = _prompt_multiline("grader_info", "")
        grader_info = None if gi_raw in ('__SKIP__', '') else gi_raw

    elif q_type == 'multichoice':
        print_colored("\n  ── MCQ options ──", COLORS.CYAN)
        options = _prompt_mcq_options()
        if not options or len(options) < 2:
            print_colored("[!] Need at least 2 options.", COLORS.RED); return
        correct_count = sum(1 for o in options if o['correct'])
        if correct_count != 1:
            print_colored(f"[!] Exactly 1 correct option required (you marked {correct_count}).", COLORS.RED); return

        def _fb_prompt(label, default_txt):
            raw = input(color_text(f"{label} [Enter for default, '-' for none]: ", COLORS.MAGENTA)).strip()
            if raw == '-':
                return None
            return raw or default_txt

        print_colored("\n  ── MCQ scoring & feedback ──", COLORS.CYAN)
        fraction_correct = _prompt_number("Correct fraction % (default 100): ", default=100.0, kind='float')
        fraction_wrong   = _prompt_number("Wrong fraction % (default -20): ",  default=-20.0, kind='float')
        correct_feedback           = _fb_prompt("Correct answer feedback", "✅ Correct! Great job.")
        partially_correct_feedback = _fb_prompt("Partially correct feedback", "🟡 Partially correct — review the key points and try again.")
        incorrect_feedback         = _fb_prompt("Incorrect answer feedback", "❌ Incorrect. Review the explanation below and keep practicing!")

    elif q_type == 'truefalse':
        def _fb_prompt(label, default_txt):
            raw = input(color_text(f"{label} [Enter for default, '-' for none]: ", COLORS.MAGENTA)).strip()
            if raw == '-':
                return None
            return raw or default_txt

        print_colored("\n  ── True / False ──", COLORS.CYAN)
        c = input(color_text("Correct answer (t/f, default t): ", COLORS.MAGENTA)).strip().lower()
        is_true = (c != 'f')
        options = [
            {'text': 'True',  'correct':  is_true, 'fraction': 100 if is_true else -20},
            {'text': 'False', 'correct': not is_true, 'fraction': -20 if is_true else 100},
        ]
        fraction_correct = _prompt_number("Correct fraction % (default 100): ", default=100.0, kind='float')
        fraction_wrong   = _prompt_number("Wrong fraction % (default -20): ",  default=-20.0, kind='float')
        def_true = (
            "✅ Correct! Well done — this statement is true."
            if is_true else
            "❌ Not quite. This statement is false — review the explanation below."
        )
        def_false = (
            "❌ Not quite. This statement is actually true — review the explanation below."
            if is_true else
            "✅ Correct! Well done — this statement is indeed false."
        )
        feedback_true  = _fb_prompt("Feedback if True", def_true)
        feedback_false = _fb_prompt("Feedback if False", def_false)

    elif q_type == 'matching':
        def _fb_prompt(label, default_txt):
            raw = input(color_text(f"{label} [Enter for default, '-' for none]: ", COLORS.MAGENTA)).strip()
            if raw == '-':
                return None
            return raw or default_txt

        print_colored("\n  ── Matching pairs ──", COLORS.CYAN)
        pairs = _prompt_matching_pairs()
        if not pairs or len(pairs) < 2:
            print_colored("[!] Need at least 2 matching pairs.", COLORS.RED); return

        print_colored("\n  ── Matching behaviour ──", COLORS.CYAN)
        shuffle_answers  = _prompt_yes_no("Shuffle answers? (y/n, default y): ", default=True)
        show_num_correct = _prompt_yes_no("Show number correct? (y/n, default n): ", default=False)

        print_colored("\n  ── Matching feedback ──", COLORS.CYAN)
        correct_feedback           = _fb_prompt("Correct feedback", "✅ Correct! All pairs matched accurately.")
        partially_correct_feedback = _fb_prompt("Partially correct feedback", "🟡 Partially correct — some pairs need another look.")
        incorrect_feedback         = _fb_prompt("Incorrect feedback", "❌ Incorrect. Review the explanation below and try matching again!")

        print_colored("\n  ── Hints (optional) ──", COLORS.CYAN)
        print("  Add hints one at a time. Press Enter on empty line to finish.")
        hints = []
        while True:
            h_text = input(color_text(f"  Hint {len(hints)+1} (or Enter to finish): ", COLORS.MAGENTA)).strip()
            if not h_text:
                break
            clear = _prompt_yes_no("    Clear incorrect on this hint? (y/n, default n): ", default=False)
            show  = _prompt_yes_no("    Show number correct? (y/n, default n): ", default=False)
            hints.append({'text': h_text, 'clear_incorrect': clear, 'show_num_correct': show})
        if not hints:
            hints = None

    force = _prompt_yes_no("Force add even if duplicate? (y/n, default n): ", default=False)

    qid = add_question(
        date, institution, subject, paper, group, marks,
        chapter, q_num, nepali, english, level, notes,
        force=force,
        options=options, pairs=pairs, hints=hints,
        general_feedback=gf,
        fraction_correct=fraction_correct, fraction_wrong=fraction_wrong,
        shuffle_answers=shuffle_answers, show_num_correct=show_num_correct,
        correct_feedback=correct_feedback,
        partially_correct_feedback=partially_correct_feedback,
        incorrect_feedback=incorrect_feedback,
        response_lines=response_lines,
        attachments=attachments,
        filetypes=filetypes,
        maxbytes=maxbytes,
        grader_info=grader_info,
        syllabus_code=syllabus_code,
        feedback_true=feedback_true, feedback_false=feedback_false,
        penalty=penalty,
        q_type=q_type,
        exam_type=exam_type,
        alias=level_alias,
        marks_breakdown=marks_breakdown,
    )
    if qid:
        print_colored(f"[✓] Question processed with ID: {qid}", COLORS.GREEN)
        if _prompt_yes_no("Add cross-syllabus link(s) to other papers/chapters? (y/n, default n): ", default=False):
            manage_question_links_interactive(int(qid), return_label="done")
            total_links = len(get_question_links(int(qid)))
            print_colored(f"[✓] Question Q{qid} saved with {total_links} syllabus link(s).", COLORS.GREEN)

def _prompt_mcq_options():
    print("\n  Enter options one per line. Mark the correct one with '*' at the end.")
    print("  Examples:  Kathmandu *  /  Pokhara")
    print("  Empty line when done (at least 2).")
    opts = []
    while True:
        raw = input(color_text(f"  Option {len(opts)+1}: ", COLORS.MAGENTA)).strip()
        if not raw:
            break
        correct = raw.endswith('*')
        text = raw.rstrip('*').strip()
        if text:
            opts.append({'text': text, 'correct': correct})
    return opts


def _prompt_matching_pairs():
    print("\n  Enter pairs: subquestion, then its answer. Empty subquestion ends.")
    print("  Need at least 2 pairs.")
    pairs = []
    while True:
        sub = input(color_text(f"  Subquestion {len(pairs)+1}: ", COLORS.MAGENTA)).strip()
        if not sub:
            break
        ans = input(color_text(f"    Answer for '{sub}': ", COLORS.MAGENTA)).strip()
        if not ans:
            print_colored("  Answer empty — pair skipped.", COLORS.YELLOW); continue
        pairs.append({'subquestion': sub, 'answer': ans})
    return pairs

def view_all_questions_interactive():
    print("\nSort by:")
    print("  1. Date (default)   2. Subject   3. Institution")
    print("  4. Paper            5. Level     6. Type")
    sort_choice = input(color_text("Choose (1-6, default 1): ", COLORS.MAGENTA)).strip()
    sort_map = {
        '1': ('question_date', 'Date'),
        '2': ('subject', 'Subject'),
        '3': ('institution', 'Institution'),
        '4': ('paper', 'Paper'),
        '5': ('level', 'Level'),
        '6': ('type', 'Type'),
    }
    col, display_name = sort_map.get(sort_choice, ('question_date', 'Date'))

    order = input(color_text("Order (a=asc, d=desc, default d): ", COLORS.MAGENTA)).strip().lower()
    order_sql = 'ASC' if order == 'a' else 'DESC'

    # Optional type filter before we fetch
    t_filter = input(color_text("Type filter (essay/multichoice/truefalse/matching, Enter=all): ",
                                COLORS.MAGENTA)).strip().lower()
    rows = get_all_questions(sort_by=col, order=order_sql)
    if t_filter:
        rows = [r for r in rows if (r.get('type') or 'essay').lower() == t_filter]
    if not rows:
        print_colored("[i] No questions found.", COLORS.YELLOW)
        return

    PAGE_SIZE = 20
    total = len(rows)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = 1

    def _print_page(page_items, page_num):
        print(f"\n--- PAGE {page_num}/{pages} — {total} question(s) "
              f"(sorted by {color_text(display_name, COLORS.CYAN, bold=True)}) ---")
        print(f"  {'ID':>5} | {'Date':<10} | {'Institution':<20} | {'Subject':<22} | "
              f"{'Paper':<10} | {'Level':<10} | Qno | Type        | Preview")
        print("  " + "─" * 140)
        for r in page_items:
            qno = r.get('question_number', '') or ''
            qtype = (r.get('type') or 'essay')
            preview = _short_preview(
                r.get('nepali_transcription') or r.get('english_transcription') or '', 45
            )
            print(f"  {r['id']:>5} | "
                  f"{(r.get('question_date') or ''):<10} | "
                  f"{(r.get('institution') or '')[:20]:<20} | "
                  f"{(r.get('subject') or '')[:22]:<22} | "
                  f"{(r.get('paper') or '')[:10]:<10} | "
                  f"{(r.get('level') or '')[:10]:<10} | "
                  f"{qno:>3} | {qtype:<11} | {preview}")

    while True:
        start = (page - 1) * PAGE_SIZE
        end = min(start + PAGE_SIZE, total)
        _print_page(rows[start:end], page)

        print("\n  [n]ext  [p]rev  [g]oto <page>  [i]d <ID> to view  [Enter] exit")
        cmd = input(color_text("> ", COLORS.MAGENTA)).strip().lower()

        if cmd in ('', 'q', 'exit'):
            return
        elif cmd == 'n':
            if page < pages:
                page += 1
            else:
                print_colored("Already on last page.", COLORS.YELLOW)
        elif cmd == 'p':
            if page > 1:
                page -= 1
            else:
                print_colored("Already on first page.", COLORS.YELLOW)
        elif cmd.startswith('g '):
            try:
                p = int(cmd.split()[1])
                if 1 <= p <= pages:
                    page = p
                else:
                    print_colored(f"[!] Page must be 1–{pages}.", COLORS.RED)
            except Exception:
                print_colored("[!] Usage: g <page>", COLORS.RED)
        elif cmd.startswith('i '):
            try:
                qid = int(cmd.split()[1])
                q = get_question_by_id(qid)
                if q:
                    _display_single_question(q)
                else:
                    print_colored(f"[!] Question ID {qid} not found.", COLORS.RED)
            except Exception:
                print_colored("[!] Usage: i <ID>", COLORS.RED)
        else:
            print_colored("[!] Unknown command.", COLORS.RED)

def view_whole_paper_interactive():
    """
    Interactive whole-paper viewer with live preview.
    Mirrors the advanced-search UX: all fields shown at once, pick a
    number to edit one, 90 to display, 0 to return.
    """
    # --- NEW: Expanded fields for maximum flexibility ---
    fields = ['date', 'institution', 'level', 'alias', 'paper', 'source', 'group', 'subject', 'chapter']
    display_names = {
        'date':        'Question date',
        'institution': 'Institution',
        'level':       'Level',
        'alias':       'Alias (role)',
        'paper':       'Paper',
        'source':      'Source (e.g. Facebook PSC L6 Pretest)',
        'group':       'Group (e.g. A, B)',
        'subject':     'Subject',
        'chapter':     'Chapter',
    }
    criteria = {f: '' for f in fields}
    show_answers = False
    answers_index = len(fields) + 1   # the toggle row

    while True:
        print()
        print_colored("  " + _title_rule("📄 WHOLE PAPER VIEW"), COLORS.CYAN)
        print_colored("  CURRENT CRITERIA", COLORS.YELLOW, bold=True)
        print("  " + "─" * 56)
        for i, field in enumerate(fields, 1):
            val = criteria[field]
            shown = (color_text(val, COLORS.GREEN) if val
                     else color_text("(not set)", COLORS.RED))
            print(f"   {i:2}. {display_names[field]:16}: {shown}")
        ans_shown = color_text("Yes" if show_answers else "No",
                               COLORS.GREEN if show_answers else COLORS.BLUE)
        print(f"   {answers_index:2}. {'Include answers':16}: {ans_shown}")
        print("  " + "─" * 56)

        _whole_paper_preview(criteria)

        print()
        print("   90. " + color_text("Display the paper", COLORS.CYAN, bold=True))
        print("    0. " + color_text("Return to Question Bank menu", COLORS.YELLOW))
        choice = input(color_text(
            f"\nChoose field (1-{answers_index}), 90 to display, or 0 to return: ",
            COLORS.MAGENTA,
        )).strip()

        # ---- Execute ----
        if choice == '90':
            kwargs = {k: v.strip() for k, v in criteria.items() if v.strip()}
            if not kwargs:
                print_colored("[!] Set at least one criterion first.", COLORS.RED)
                continue
            results = get_questions_by_criteria(**kwargs)
            if not results:
                print_colored("[i] No questions found.", COLORS.YELLOW)
                continue
            _display_paper(results, show_answers=show_answers,
                           context_paper=kwargs.get('paper') or None)
            input(color_text("\nPress Enter to return to the filter...",
                             COLORS.MAGENTA))
            continue

        # ---- Exit ----
        if choice == '0':
            return

        # ---- Toggle answers ----
        if choice.isdigit() and int(choice) == answers_index:
            show_answers = not show_answers
            continue

        # ---- Edit a field ----
        if choice.isdigit() and 1 <= int(choice) <= len(fields):
            field = fields[int(choice) - 1]
            current = criteria[field]
            new_val = input(color_text(
                f"New value for {display_names[field]} [{current}]: ",
                COLORS.MAGENTA,
            )).strip()
            criteria[field] = new_val
            if new_val:
                print_colored(f"[✓] {display_names[field]} → {new_val}",
                              COLORS.GREEN)
            else:
                print_colored(f"[i] {display_names[field]} cleared.",
                              COLORS.YELLOW)
            continue

        print_colored("[!] Invalid option.", COLORS.RED)


def _whole_paper_preview(criteria):
    """Live count + small sample of what the current filter will return."""
    kwargs = {k: v.strip() for k, v in criteria.items() if v.strip()}
    if not kwargs:
        print_colored("[i] No criteria set — set at least one field.",
                      COLORS.BLUE)
        return

    try:
        results = get_questions_by_criteria(**kwargs)
    except Exception as e:
        print_colored(f"[i] Preview unavailable: {e}", COLORS.YELLOW)
        return

    total = len(results)
    print_colored(f"[i] {total} question(s) match current criteria.",
                  COLORS.BLUE)

    if 0 < total <= 5:
        print(f"\n  {color_text('Preview:', COLORS.CYAN)}")
        for r in results:
            preview = _short_preview(
                r.get('nepali_transcription')
                or r.get('english_transcription') or '',
                50,
            )
            print(f"  {r['id']:>5} | "
                  f"{(r.get('question_date') or ''):<10} | "
                  f"{(r.get('institution') or '')[:22]:<22} | "
                  f"{(r.get('subject') or '')[:22]:<22} | "
                  f"Q{r.get('question_number') or ''}")
            print(f"        {preview}")

def _search_results_view_loop(results):
    """
    Show a numbered list of search results, let the user view any by ID.
    After viewing a question, press Enter and the list re-prints so the
    user doesn't have to remember IDs.
    """
    def _print_list():
        print(f"\n--- SEARCH RESULTS ({len(results)} matches) ---")
        for r in results:
            preview = _short_preview(
                r.get('nepali_transcription') or r.get('english_transcription') or '',
                55,
            )
            print(f"  {r['id']:>5} | "
                  f"{(r.get('question_date') or ''):<10} | "
                  f"{(r.get('institution') or '')[:20]:<20} | "
                  f"{(r.get('subject') or '')[:20]:<20} | "
                  f"Q{r.get('question_number') or ''}")
            print(f"        {preview}")
        print(f"  Total: {len(results)} match"
              f"{'es' if len(results) != 1 else ''}.")
        print_colored(
            "  Commands: <ID> view  ·  Enter/b back  ·  q quit",
            COLORS.WHITE,
        )

    _print_list()
    while True:
        choice_id = input(color_text(
            "\nEnter ID to view (Enter/b = back, q = quit): ",
            COLORS.MAGENTA)).strip().lower()
        if choice_id in ('', 'b', 'back'):
            return 'back'
        if choice_id in ('q', 'quit', 'exit'):
            return 'quit'
        if choice_id == '0':
            return 'back'
        if not choice_id.isdigit():
            print_colored("[!] Enter a numeric ID, or press Enter to return.",
                          COLORS.RED)
            continue
        q = get_question_by_id(int(choice_id))
        if not q:
            print_colored(f"[!] ID {choice_id} not found.", COLORS.RED)
            continue
        _display_single_question(q)
        # Pause, then re-print the list so the user can pick the next ID
        input(color_text("\nPress Enter to return to the list...",
                         COLORS.MAGENTA))
        _print_list()

def _advanced_search_preview(criteria, max_preview=3):
    """
    Show live count + small preview of the current advanced-search criteria.
    Runs the same filter pipeline that the Search action will run, so what
    you see is exactly what will match.
    """
    preview_kwargs = {}
    for f in ('date', 'institution', 'level', 'alias', 'paper',
              'group', 'subject', 'question_number', 'chapter',
              'syllabus_code'):
        v = (criteria.get(f) or '').strip()
        if v:
            preview_kwargs[f] = v

    has_id   = bool((criteria.get('id') or '').strip())
    has_type = bool((criteria.get('type') or '').strip())
    has_exam = bool((criteria.get('exam_type') or '').strip())

    if not (preview_kwargs or has_id or has_type or has_exam):
        print_colored("[i] No criteria set.", COLORS.BLUE)
        return

    try:
        results = get_questions_by_criteria(**preview_kwargs)
    except Exception as e:
        print_colored(f"[i] Preview unavailable: {e}", COLORS.YELLOW)
        return

    if has_type:
        results = [r for r in results
                   if (r.get('type') or '').lower() == criteria['type'].lower()]
    if has_exam:
        results = [r for r in results
                   if (r.get('exam_type') or 'open').lower() == criteria['exam_type'].lower()]
    if has_id:
        include_ids, exclude_ids = _parse_id_list(criteria['id'])
        if include_ids:
            results = [r for r in results if r.get('id') in include_ids]
        if exclude_ids:
            results = [r for r in results if r.get('id') not in exclude_ids]

    total = len(results)
    print_colored(f"[i] {total} question(s) match current criteria.", COLORS.BLUE)

    if 0 < total <= 5:
        print(f"\n  {color_text('Preview:', COLORS.CYAN)}")
        for r in results[:max_preview]:
            preview = _short_preview(
                r.get('nepali_transcription') or r.get('english_transcription') or '',
                50,
            )
            print(f"  {r['id']:>5} | "
                  f"{(r.get('question_date') or ''):<10} | "
                  f"{(r.get('institution') or '')[:22]:<22} | "
                  f"{(r.get('subject') or '')[:22]:<22} | "
                  f"Q{r.get('question_number') or ''}")
            print(f"        {preview}")
        if total > max_preview:
            print_colored(f"  ... and {total - max_preview} more", COLORS.YELLOW)

def advanced_search_interactive():
    print("\n" + "═" * 50)
    print_colored("  ADVANCED SEARCH", COLORS.CYAN, bold=True)
    print("═" * 50)
    print("Set search criteria by choosing a field number, then enter the value.")
    print("Leave value blank to clear that criterion.")
    print("After setting criteria, choose '9. Search' to run the search.\n")

    fields = ['id', 'date', 'institution', 'level', 'alias', 'paper', 'group', 'subject',
            'question_number', 'chapter', 'syllabus_code', 'type', 'exam_type']
    display_names = {
        'id':              'question IDs',
        'date':            'question_date',
        'institution':     'institution',
        'level': 'level',
        'alias': 'alias (role)',
        'paper':           'paper',
        'group':           'group',
        'subject':         'subject',
        'question_number': 'question_number',
        'chapter':         'chapter',
        'syllabus_code':   'syllabus_code',
        'type':            'type',
        'exam_type':       'exam type',
    }
    criteria = {f: '' for f in fields}

    while True:
        print("─" * 50)
        print_colored("  CURRENT CRITERIA", COLORS.YELLOW, bold=True)
        for i, field in enumerate(fields, 1):
            display_name = display_names[field]
            val = criteria[field]
            if not val:
                display = color_text("(not set)", COLORS.RED)
            else:
                display_val = str(val)
                if len(display_val) > 30:
                    display_val = display_val[:27] + "..."
                display = color_text(display_val, COLORS.GREEN)
            print(f"  {i:2}. {display_name:18}: {display}")
        print("─" * 50)
        # Live preview — count + sample of matching questions
        _advanced_search_preview(criteria)
        print()
        print("  90. " + color_text("Search with current criteria", COLORS.CYAN, bold=True))
        print("  0. " + color_text("Return to Question Bank menu", COLORS.YELLOW))
        choice = input(color_text(f"\nChoose a field to edit (1-{len(fields)}), 90 to search, or 0 to return: ", COLORS.MAGENTA)).strip()

        if choice == '90':
            kwargs = {}
            for field in fields:
                val = criteria[field].strip()
                if val:
                    kwargs[field] = val

            # Default empty exclusion set — overwritten below if the user
            # supplied a pure-'!' ID filter. Without this default, the
            # later `if id_exclude_after:` raises UnboundLocalError when
            # no ID filter was set at all.
            id_exclude_after = set()

            # ---- Direct ID lookup takes precedence ----
            # Accepts single IDs, comma lists, and ranges:
            #     5,  5,10,20,  5..10,  5,10..15,20
            # ---- ID lookup takes precedence ----
            # Accepts single IDs, comma lists, ranges, and '!' negation.
            if 'id' in kwargs:
                include_ids, exclude_ids = _parse_id_list(kwargs.pop('id'))
                if include_ids or exclude_ids:

                    # ---- Single include, no exclusions → detail view ----
                    if len(include_ids) == 1 and not exclude_ids:
                        only_id = next(iter(include_ids))
                        q = get_question_by_id(only_id)
                        if q:
                            _display_single_question(q)
                            input(color_text("\nPress Enter to continue...",
                                             COLORS.MAGENTA))
                        else:
                            print_colored(
                                f"[!] Question ID {only_id} not found.",
                                COLORS.RED,
                            )
                        continue

                    # ---- Includes present → fetch exactly those (minus exclusions) ----
                    if include_ids:
                        ids_to_fetch = sorted(include_ids - exclude_ids)
                        found = []
                        missing = []
                        for qid in ids_to_fetch:
                            q = get_question_by_id(qid)
                            if q:
                                found.append(q)
                            else:
                                missing.append(qid)

                        if not found:
                            print_colored(
                                f"[!] None of the {len(ids_to_fetch)} ID(s) were found.",
                                COLORS.RED,
                            )
                            continue

                        # Apply remaining criteria on top of the ID selection
                        for key, value in kwargs.items():
                            if not value:
                                continue
                            if key == 'type':
                                found = [q for q in found
                                         if (q.get('type') or '').lower() == value.lower()]
                            elif key == 'date':
                                found = [q for q in found
                                         if (q.get('question_date') or '') == value]
                            elif key == 'paper':
                                found = [q for q in found
                                         if (q.get('paper') or '').lower() == value.lower()]
                            else:
                                found = [q for q in found
                                         if value.lower() in (q.get(key) or '').lower()]

                        def _print_search_list():
                            print(f"\n--- {len(found)} QUESTION(S) SELECTED ---")
                            for r in found:
                                preview = _short_preview(
                                    r.get('nepali_transcription')
                                    or r.get('english_transcription') or '', 55
                                )
                                print(f"  {r['id']:>5} | "
                                      f"{(r.get('question_date') or ''):<10} | "
                                      f"{(r.get('institution') or '')[:20]:<20} | "
                                      f"{(r.get('subject') or '')[:25]:<25} | "
                                      f"Q{r.get('question_number') or ''}")
                                print(f"        {preview}")

                            if missing:
                                print_colored(
                                    f"[!] Not found: {missing[:20]}"
                                    + (" ..." if len(missing) > 20 else ""),
                                    COLORS.YELLOW,
                                )

                        _print_search_list()

                        while True:
                            cid = input(color_text(
                                "\nEnter ID to view (Enter/b = back, q = quit): ",
                                COLORS.MAGENTA)).strip().lower()
                            if cid in ('', 'b', 'back'):
                                break
                            if cid in ('q', 'quit', 'exit'):
                                return
                            if not cid.isdigit():
                                print_colored("[!] Enter a numeric ID.", COLORS.RED)
                                continue
                            q = get_question_by_id(int(cid))
                            if q:
                                _display_single_question(q)
                                input(color_text("\nPress Enter to continue...",
                                                 COLORS.MAGENTA))
                                _print_search_list()
                            else:
                                print_colored(f"[!] ID {cid} not found.", COLORS.RED)
                        continue

                    # ---- Pure exclusions (only '!' entries) ----
                    # Fall through to the normal search, then drop the excluded IDs.
                    # We stash the exclusion set so we can apply it after fetching.
                    id_exclude_after = exclude_ids


            # Family mode is always on — '1' matches 1, 01, 1a, 1b, 1(a), 1.5
            family_mode = True

            # Don't pass question_number to SQL — we filter it in Python below
            # so that '1' can match '1a', '1b', etc. when in family mode.
            sql_kwargs = {k: v for k, v in kwargs.items()
                          if k not in ('type', 'question_number', 'exam_type')}
            results = get_questions_by_criteria(**sql_kwargs)

            # ─── BLOCK 2: apply the question_number filter in Python ───
            if 'question_number' in kwargs:
                want = canonical_qno(kwargs['question_number'])
                if want is None:
                    # User typed something that canonicalised to nothing (e.g. just 'Q').
                    # Nothing to match — skip question_number filtering entirely.
                    pass
                else:
                    def _in_family(qno):
                        c = canonical_qno(qno) or ''
                        if not c.startswith(want):
                            return False
                        tail = c[len(want):]
                        return (not tail) or (not tail[0].isdigit())

                    if family_mode:
                        results = [q for q in results if _in_family(q.get('question_number'))]
                    else:
                        results = [q for q in results
                                   if canonical_qno(q.get('question_number')) == want]

            # Type filter
            if 'type' in kwargs:
                results = [q for q in results if q.get('type', '').lower() == kwargs['type'].lower()]

            # Exam-type filter
            if 'exam_type' in kwargs:
                wanted = kwargs['exam_type'].strip().lower()
                results = [q for q in results
                           if (q.get('exam_type') or 'open').lower() == wanted]

            # Apply any pending ID exclusion from the pure-'!' filter case
            if id_exclude_after:
                results = [r for r in results
                           if r.get('id') not in id_exclude_after]
                id_exclude_after = set()

            if not results:
                print_colored("[i] No matches found.", COLORS.YELLOW)
                continue

            if len(results) == 1:
                full_q = get_question_by_id(results[0]['id'])
                _display_single_question(full_q)
                input(color_text("\nPress Enter to continue...",
                                 COLORS.MAGENTA))
            else:
                action = _search_results_view_loop(results)
                if action == 'quit':
                    return
            continue

        elif choice == '0':
            break

        elif choice.isdigit() and 1 <= int(choice) <= len(fields):
            idx = int(choice) - 1
            field = fields[idx]
            current = criteria[field]
            display_name = display_names[field]
            new_val = input(color_text(f"Value for {display_name} [{current}]: ", COLORS.MAGENTA)).strip()
            criteria[field] = new_val
            print_colored(f"[✓] {display_name} set to: {new_val if new_val else '(cleared)'}", COLORS.GREEN)
            continue
        else:
            print_colored("[!] Invalid option.", COLORS.RED)

def update_question_interactive():
    qid = input(color_text("Enter question ID to update: ", COLORS.MAGENTA)).strip()
    if not qid or not qid.isdigit():
        print_colored("[!] Invalid ID.", COLORS.RED)
        return

    row = get_question_by_id(int(qid))
    if not row:
        print_colored("[!] Question not found.", COLORS.RED)
        return

    q_type = row.get('type', 'essay')

    # ============================================================
    # Field groups per question type
    # ============================================================
    def _build_field_groups(kind):
        common = [
            'question_date', 'institution', 'subject', 'paper', 'group',
            'marks', 'marks_breakdown', 'chapter', 'question_number',
            'syllabus_code', 'source',
            'type', 'level', 'alias',
            'nepali_transcription', 'english_transcription', 'notes', 'exam_type',
            'links',
        ]

        answer_map = {
            'essay':       ['general_feedback', 'grader_info'],
            'multichoice': ['options', 'general_feedback',
                            'correct_feedback',
                            'partially_correct_feedback',
                            'incorrect_feedback'],
            'truefalse':   ['options', 'general_feedback',
                            'feedback_true', 'feedback_false'],
            'matching':    ['options', 'general_feedback',
                            'correct_feedback',
                            'partially_correct_feedback',
                            'incorrect_feedback'],
        }

        scoring_map = {
            'essay':       [],
            'multichoice': ['shuffle_answers',
                            'fraction_correct', 'fraction_wrong', 'penalty'],
            'truefalse':   ['fraction_correct', 'fraction_wrong', 'penalty'],
            'matching':    ['shuffle_answers', 'show_num_correct', 'penalty'],
        }

        presentation_map = {
            'essay':       ['response_lines', 'attachments',
                            'filetypes', 'maxbytes'],
            'multichoice': [],
            'truefalse':   [],
            'matching':    [],
        }

        groups = [
            ("📋  Metadata",             common),
            ("📝  Answer & Explanation", answer_map.get(kind, [])),
            ("⚙️   Behaviour & Scoring", scoring_map.get(kind, [])),
            ("🎨  Presentation",         presentation_map.get(kind, [])),
        ]
        # Drop empty groups (e.g. essay has no scoring group)
        return [(label, g) for label, g in groups if g]

    def _flatten(groups):
        return [f for _label, g in groups for f in g]

    field_groups = _build_field_groups(q_type)
    flat_fields  = _flatten(field_groups)

    updates = {}

    while True:
        # ---------- Display ----------
        print("\n" + "═" * 60)
        print_colored(f"  UPDATE QUESTION   [{q_type.upper()}]   ID: {qid}",
                      COLORS.CYAN, bold=True)
        print("═" * 60)

        counter = 1
        for label, group in field_groups:
            print()
            print_colored(f"  {label}", COLORS.CYAN, bold=True)
            for f in group:
                # Virtual field: link count, sourced from question_links
                if f == 'links':
                    n_total = len(get_question_links(int(qid)))
                    n_extra = max(0, n_total - 1)
                    if n_total == 0:
                        display_val = color_text("(none)", COLORS.YELLOW)
                    else:
                        display_val = color_text(
                            f"{n_total} link(s)"
                            + (f"  ({n_extra} extra)" if n_extra else
                               "  (primary only)"),
                            COLORS.CYAN)
                    print(f"   {counter:2}. {'links':28}: {display_val}")
                    counter += 1
                    continue

                val = row.get(f)
                if val is None or val == '':
                    display_val = color_text("None", COLORS.YELLOW)
                else:
                    display_val = str(val)
                    if len(display_val) > 55:
                        display_val = display_val[:52] + "..."
                print(f"   {counter:2}. {f:28}: {display_val}")
                counter += 1

        print("\n" + "─" * 60)
        print("   0. " + color_text("Save changes and exit", COLORS.GREEN))
        print("─" * 60)

        choice = input(color_text(f"Choose field (0-{len(flat_fields)}): ",
                                  COLORS.MAGENTA)).strip()

        # ---------- Save & exit ----------
        if choice == '0':
            if not updates:
                print_colored("[i] No changes made.", COLORS.YELLOW)
                return
            status = update_question(int(qid), **updates)
            if status == 'updated':
                print_colored("[✓] Question updated successfully.", COLORS.GREEN)
            elif status == 'no_change':
                print_colored("[i] No changes (values already the same).", COLORS.YELLOW)
            elif status.startswith('error'):
                print_colored(f"[!] Update failed: {status}", COLORS.RED)
            else:
                print_colored(f"[!] Unexpected status: {status}", COLORS.RED)
            return

        if not choice.isdigit():
            print_colored("[!] Please enter a number.", COLORS.RED); continue

        idx = int(choice)
        if idx < 1 or idx > len(flat_fields):
            print_colored(f"[!] Enter a number between 1 and {len(flat_fields)}.", COLORS.RED)
            continue

        field = flat_fields[idx - 1]
        current = row.get(field, '')

        # ---------- Special: links (virtual field) ----------
        if field == 'links':
            manage_question_links_interactive(int(qid))
            refreshed = get_question_by_id(int(qid))
            if refreshed:
                row.update(refreshed)
            continue

        # ---------- Special: type (rebuild groups on change) ----------
        if field == 'type':
            valid_types = ['essay', 'multichoice', 'truefalse', 'matching']
            print("\n  Question type:")
            for i, t in enumerate(valid_types, 1):
                cur = " ← current" if t == q_type else ""
                print(f"    {i}. {t}{cur}")
            tc = input(color_text(f"  Choose (1-4, Enter to keep): ",
                                  COLORS.MAGENTA)).strip()
            if tc.isdigit() and 1 <= int(tc) <= 4:
                new_type = valid_types[int(tc) - 1]
                if new_type != q_type:
                    print_colored(
                        f"[!] Changing type {q_type} → {new_type} may leave "
                        f"incompatible data (options/pairs/feedback).",
                        COLORS.YELLOW)
                    if _prompt_yes_no("  Continue? (y/n, default n): ", default=False):
                        updates['type'] = new_type
                        row['type'] = new_type
                        q_type = new_type
                        field_groups = _build_field_groups(q_type)
                        flat_fields  = _flatten(field_groups)
                        print_colored("[✓] Type changed. Field list refreshed.",
                                      COLORS.GREEN)
                    else:
                        print_colored("[i] Type change cancelled.", COLORS.YELLOW)
                else:
                    print_colored("[i] Same type.", COLORS.YELLOW)
            else:
                print_colored("[i] No change.", COLORS.YELLOW)
            continue

        # ---------- Special: exam_type ----------
        if field == 'exam_type':
            print("\n  Exam type:")
            for i, (key, label) in enumerate(EXAM_TYPES, 1):
                cur = " ← current" if key == (row.get('exam_type') or 'open') else ""
                print(f"    {i}. {label}{cur}")
            et = input(color_text(f"  Choose (1-{len(EXAM_TYPES)}, Enter to keep): ",
                                  COLORS.MAGENTA)).strip()
            if et.isdigit() and 1 <= int(et) <= len(EXAM_TYPES):
                updates['exam_type'] = EXAM_TYPES[int(et) - 1][0]
                row['exam_type'] = updates['exam_type']
                print_colored(
                    f"[✓] Exam type set to {EXAM_TYPE_LABELS[updates['exam_type']]}.",
                    COLORS.GREEN)
            else:
                print_colored("[i] No change.", COLORS.YELLOW)
            continue

        # ---------- Special: options / pairs ----------
        if field == 'options':
            q_full = get_question_by_id(int(qid))
            q_kind = q_full.get('type', 'essay')
            if q_kind == 'multichoice':
                print("\n  Current options:")
                for i, o in enumerate(q_full.get('options', []), 1):
                    marker = "✓" if o.get('correct') else " "
                    print(f"    {i}. [{marker}] {o['text']}")
                print("\n  Enter new options (one per line, '*' = correct). "
                      "Empty line when done.")
                print("  Or press Enter immediately to keep existing.")
                new_options = _prompt_mcq_options()
                if new_options:
                    correct_n = sum(1 for o in new_options if o['correct'])
                    if correct_n != 1:
                        print_colored(
                            f"[!] Need exactly 1 correct (got {correct_n}). "
                            f"Keeping existing.", COLORS.RED)
                    else:
                        updates['options'] = new_options
                        print_colored(f"[✓] {len(new_options)} option(s) staged.",
                                      COLORS.GREEN)
                else:
                    print_colored("[i] No change to options.", COLORS.YELLOW)
            elif q_kind == 'truefalse':
                print("\n  Current:")
                for o in q_full.get('options', []):
                    print(f"    [{'✓' if o.get('correct') else ' '}] {o['text']}")
                c = input(color_text("Change correct answer to (t/f, Enter to keep): ",
                                     COLORS.MAGENTA)).strip().lower()
                if c in ('t', 'f'):
                    is_true = (c == 't')
                    updates['options'] = [
                        {'text': 'True',  'correct':  is_true,
                         'fraction': 100 if is_true else -20},
                        {'text': 'False', 'correct': not is_true,
                         'fraction': -20 if is_true else 100},
                    ]
                    print_colored(f"[✓] Correct answer set to {c.upper()}.",
                                  COLORS.GREEN)
            elif q_kind == 'matching':
                print("\n  Current pairs:")
                for p in q_full.get('pairs', []):
                    print(f"    {p['subquestion']}  ↔  {p['answer']}")
                if _prompt_yes_no("  Replace all pairs? (y/n, default n): ",
                                  default=False):
                    new_pairs = _prompt_matching_pairs()
                    if new_pairs and len(new_pairs) >= 2:
                        updates['pairs'] = new_pairs
                        print_colored(f"[✓] {len(new_pairs)} pair(s) staged.",
                                      COLORS.GREEN)
                    else:
                        print_colored("[i] Not enough pairs — keeping existing.",
                                      COLORS.YELLOW)
            else:
                print_colored("[i] Essay questions have no options/pairs.",
                              COLORS.YELLOW)
            continue

        # ---------- Special: booleans ----------
        if field in ('shuffle_answers', 'show_num_correct'):
            cur_bool = bool(row.get(field))
            print(f"\nCurrent: {'Yes' if cur_bool else 'No'}")
            ans = input(color_text("New value (y/n, Enter to keep): ",
                                   COLORS.MAGENTA)).strip().lower()
            if ans == '':
                print_colored("[i] No change.", COLORS.YELLOW); continue
            new_bool = ans in ('y', 'yes', '1', 'true')
            updates[field] = new_bool
            row[field] = new_bool
            print_colored(f"[✓] {field} → {'Yes' if new_bool else 'No'}",
                          COLORS.GREEN)
            continue

        # ---------- Special: alias ----------
        if field == 'alias':
            current = row.get('alias') or ''
            print(f"\nCurrent alias: {color_text(current or '(empty)', COLORS.BLUE)}")
            raw = input(color_text("New alias (or 'clear' to blank): ",
                                   COLORS.MAGENTA)).strip()
            if raw == '':
                print_colored("[i] Skipped.", COLORS.YELLOW); continue
            if raw.lower() in ('clear', 'null', 'none'):
                updates['alias'] = None; row['alias'] = None
                print_colored("[✓] Alias will be cleared.", COLORS.GREEN)
            else:
                updates['alias'] = raw; row['alias'] = raw
                print_colored(f"[✓] Alias will be updated to: {raw}", COLORS.GREEN)
            continue

        # ---------- Special: syllabus_code ----------
        if field == 'syllabus_code':
            raw = input(color_text(
                "New syllabus code (e.g. 1.2 or 06.03, or 'clear' to blank it): ",
                COLORS.MAGENTA)).strip()
            if raw.lower() == 'clear':
                updates['syllabus_code'] = None; row['syllabus_code'] = None
                print_colored("[✓] syllabus_code will be cleared.", COLORS.GREEN)
                continue
            m_code = re.search(r'(\d{1,2})\.(\d{1,2})', raw)
            if not m_code:
                print_colored("[!] Must contain subject.chapter, e.g. '1.2' or '06.03'.",
                              COLORS.RED)
                continue
            norm_sc = f"{int(m_code.group(1)):02d}.{int(m_code.group(2)):02d}"
            updates['syllabus_code'] = norm_sc; row['syllabus_code'] = norm_sc
            print_colored(f"[✓] syllabus_code will be updated to {norm_sc}",
                          COLORS.GREEN)
            det_subj, det_chap, det_grp, _ = detect_subject_chapter_from_syllabus(
                row.get('paper'), norm_sc
            )
            if det_subj:
                updates['subject'] = det_subj; row['subject'] = det_subj
                print_colored(f"[✓] subject auto-detected: {det_subj}", COLORS.GREEN)
            if det_chap:
                updates['chapter'] = det_chap; row['chapter'] = det_chap
                print_colored(f"[✓] chapter auto-detected: {det_chap}", COLORS.GREEN)
            else:
                old_chapter = row.get('chapter') or ''
                new_chapter = re.sub(r'\([^)]*\)\s*$', f'({norm_sc})', old_chapter)
                if new_chapter != old_chapter:
                    updates['chapter'] = new_chapter; row['chapter'] = new_chapter
                    print_colored("[✓] chapter description updated to match.",
                                  COLORS.GREEN)
            aligned_grp = det_grp or None
            updates['group'] = aligned_grp; row['group'] = aligned_grp
            if aligned_grp:
                print_colored(f"[✓] group aligned with syllabus: {aligned_grp}", COLORS.GREEN)
            else:
                print_colored("[i] group aligned with syllabus: None", COLORS.YELLOW)
            continue

        # ---------- Special: paper (select from syllabus + auto-detect) ----------
        if field == 'paper':
            cur_p = row.get('paper') or ''
            picked = _pick_paper_interactive(
                current_paper=cur_p,
                allow_clear=True,
                prompt_label="Choose paper (Enter to keep)",
            )
            if picked == '__SKIP__':
                print_colored("[i] No change to paper.", COLORS.YELLOW)
                continue
            updates['paper'] = picked
            row['paper'] = picked
            print_colored(f"[✓] paper will be updated to: {picked or '(cleared)'}", COLORS.GREEN)

            eff_code = updates.get('syllabus_code') or row.get('syllabus_code')
            if picked and eff_code:
                det_subj, det_chap, det_grp, norm_sc = detect_subject_chapter_from_syllabus(
                    picked, eff_code
                )
                if norm_sc and 'syllabus_code' not in updates:
                    updates['syllabus_code'] = norm_sc; row['syllabus_code'] = norm_sc
                if det_subj:
                    updates['subject'] = det_subj; row['subject'] = det_subj
                    print_colored(f"[✓] subject auto-detected: {det_subj}", COLORS.GREEN)
                if det_chap:
                    updates['chapter'] = det_chap; row['chapter'] = det_chap
                    print_colored(f"[✓] chapter auto-detected: {det_chap}", COLORS.GREEN)
                aligned_grp = det_grp or None
                updates['group'] = aligned_grp; row['group'] = aligned_grp
                if aligned_grp:
                    print_colored(f"[✓] group aligned with syllabus: {aligned_grp}", COLORS.GREEN)
                else:
                    print_colored("[i] group aligned with syllabus: None", COLORS.YELLOW)

            syl_def = detect_syllabus_defaults(picked, eff_code)
            det_inst = syl_def['institution']
            det_abbr = syl_def['institution_abbr']
            det_lvl = syl_def['level']
            det_alias = syl_def['alias']

            if det_inst and 'institution' not in updates:
                updates['institution'] = det_inst; row['institution'] = det_inst
                print_colored(f"[✓] institution auto-detected: {det_inst}", COLORS.GREEN)

            if det_abbr and 'institution_abbr' not in updates:
                updates['institution_abbr'] = det_abbr; row['institution_abbr'] = det_abbr
                print_colored(f"[✓] institution_abbr auto-detected: {det_abbr}", COLORS.GREEN)

            if det_lvl and 'level' not in updates:
                updates['level'] = det_lvl; row['level'] = det_lvl
                print_colored(f"[✓] level auto-detected: {det_lvl}", COLORS.GREEN)

            if det_alias and 'alias' not in updates:
                updates['alias'] = det_alias; row['alias'] = det_alias
                print_colored(f"[✓] alias auto-detected: {det_alias}", COLORS.GREEN)
            continue

        # ---------- Special: type (rebuild groups on change) ----------
        if field == 'level':
            print(f"\nCurrent value: {color_text(current if current != '' else '(empty)', COLORS.BLUE)}")
            raw = input(color_text("New value (Enter to skip): ",
                                   COLORS.MAGENTA)).strip()
            if raw == '':
                print_colored("[i] Skipped.", COLORS.YELLOW); continue
            new_level, new_alias = split_level_and_alias(raw)
            updates['level'] = new_level; row['level'] = new_level
            if new_alias:
                updates['alias'] = new_alias; row['alias'] = new_alias
                print_colored(f"[✓] Split → level='{new_level}', alias='{new_alias}'",
                              COLORS.GREEN)
            else:
                print_colored(f"[✓] Level set to '{new_level}'", COLORS.GREEN)
            continue

        # ---------- Generic: numeric and text ----------
        # Long-form text fields get the editor path
        _MULTILINE_FIELDS = {
            'general_feedback',
            'grader_info',
            'notes',
            'correct_feedback',
            'partially_correct_feedback',
            'incorrect_feedback',
            'feedback_true',
            'feedback_false',
            'nepali_transcription',
            'english_transcription',
        }

        if field in _MULTILINE_FIELDS:
            result = _prompt_multiline(field, current or '')
            if result == '__SKIP__':
                print_colored("[i] Skipped (no change).", COLORS.YELLOW)
                continue
            if result == '':
                updates[field] = ''
                row[field] = ''
                print_colored("[✓] Field will be cleared.", COLORS.GREEN)
            else:
                updates[field] = result
                row[field] = result
                print_colored(
                    f"[✓] {field} will be updated ({len(result)} chars).",
                    COLORS.GREEN)
            continue

        print(f"\nCurrent value: {color_text(current if current != '' else '(empty)', COLORS.BLUE)}")
        raw = _input_with_prefill(
            color_text("New value (Enter to skip, or 'clear' to empty): ",
                       COLORS.MAGENTA),
            prefill=(current or '')
        ).strip()

        if raw == '':
            print_colored("[i] Skipped (no change).", COLORS.YELLOW); continue

        if raw.lower() in ('clear', 'null', 'none'):
            if field in ('marks', 'response_lines', 'attachments', 'maxbytes'):
                updates[field] = None; row[field] = None
            else:
                updates[field] = ''; row[field] = ''
            print_colored("[✓] Field will be cleared.", COLORS.GREEN)
            continue

        _INT_FIELDS   = {'marks', 'response_lines', 'attachments', 'maxbytes'}
        _FLOAT_FIELDS = {'fraction_correct', 'fraction_wrong', 'penalty'}

        if field in _INT_FIELDS:
            if raw.lstrip('-').isdigit():
                updates[field] = int(raw); row[field] = int(raw)
                print_colored(f"[✓] {field} → {raw}", COLORS.GREEN)
            else:
                print_colored(f"[!] {field} must be a whole number.", COLORS.YELLOW)
        elif field in _FLOAT_FIELDS:
            try:
                val = float(raw)
                updates[field] = val; row[field] = val
                print_colored(f"[✓] {field} → {val}", COLORS.GREEN)
            except ValueError:
                print_colored(f"[!] {field} must be a number.", COLORS.YELLOW)
        else:
            updates[field] = raw; row[field] = raw
            print_colored(f"[✓] {field} will be updated to: {raw}", COLORS.GREEN)

def delete_question_interactive():
    qid = input(color_text("Enter question ID to delete: ", COLORS.MAGENTA)).strip()
    if not qid or not qid.isdigit():
        print_colored("[!] Invalid ID.", COLORS.RED)
        return
    row = get_question_by_id(int(qid))
    if not row:
        print_colored("[!] Question not found.", COLORS.RED)
        return
    print(f"Question: {row['subject']} - {row['question_number']} ({row['institution']})")
    confirm = input(color_text("Delete this question? (y/n): ", COLORS.RED)).strip().lower()
    if confirm == 'y':
        if delete_question(int(qid)):
            print_colored("[✓] Question deleted.", COLORS.GREEN)
        else:
            print_colored("[!] Deletion failed.", COLORS.RED)
    else:
        print_colored("Cancelled.", COLORS.YELLOW)

def _json_safe_default(o):
    """Fallback encoder for json.dumps: handles Decimal and date/datetime."""
    if isinstance(o, Decimal):
        return int(o) if o % 1 == 0 else float(o)
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")

# ---------- Export / Import (CSV) ----------
def export_questions_csv(question_ids=None, verbose=True):
    print("\n" + "═" * 50)
    print_colored("  EXPORT QUESTIONS TO CSV (FULL)", COLORS.CYAN, bold=True)
    print("═" * 50)

    if question_ids is not None:
        if not question_ids:
            print_colored("[i] No questions selected.", COLORS.YELLOW)
            return
        print_colored(f"[i] Fetching {len(question_ids)} selected question(s)...",
                      COLORS.BLUE)
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        placeholders = ','.join(['%s'] * len(question_ids))
        cursor.execute(
            f"SELECT * FROM questions WHERE id IN ({placeholders}) "
            f"ORDER BY question_date DESC, question_number ASC",
            list(question_ids))
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
    else:
        print_colored("[i] Fetching questions from database...", COLORS.BLUE)
        rows = get_all_questions()

    if not rows:
        print_colored("[i] No questions to export.", COLORS.YELLOW)
        return

    default_name = "questions_export_full.csv"
    hint = export_default_hint('questions', default_name)
    filename = input(color_text(f"Enter CSV filename (default: {hint}): ", COLORS.MAGENTA)).strip()
    if not filename:
        filename = default_name
    if not filename.endswith('.csv'):
        filename += '.csv'
    filename = resolve_export_path(filename, 'questions')

    import json
    from decimal import Decimal
    from datetime import date, datetime

    export_fields = [
        'id',
        'question_date', 'institution', 'institution_abbr', 'level', 'alias', 'paper', 'group',
        'subject', 'chapter', 'question_number', 'marks', 'marks_breakdown',
        'nepali_transcription', 'english_transcription', 'notes',
        'source', 'type', 'exam_type',
        'general_feedback', 'fraction_correct', 'fraction_wrong',
        'syllabus_code',
        'shuffle_answers', 'show_num_correct',
        'correct_feedback', 'partially_correct_feedback', 'incorrect_feedback',
        'response_lines', 'attachments', 'filetypes', 'maxbytes',
        'grader_info',
        'penalty',
        'feedback_true', 'feedback_false',
        'passage_id',
    ]

    data = []
    conn = get_connection()
    total = len(rows)
    if verbose:
        print_colored(f"[i] Exporting {total} questions to {filename}…", COLORS.BLUE)
    else:
        print_colored(f"[i] Exporting {total} questions…", COLORS.BLUE)
    import time
    _start = time.time()

    for idx, row in enumerate(rows, 1):
        qid = row['id']

        if verbose:
            q_type   = row.get('type') or 'essay'
            qno      = row.get('question_number') or '?'
            qdate    = row.get('question_date') or '          '
            preview  = _short_preview(
                row.get('nepali_transcription')
                or row.get('english_transcription')
                or row.get('text') or '',
                42,
            )
            marker = ' 📖' if row.get('passage_id') else ''
            print(f"  [{idx:>3}/{total}]  ID {qid:>5}  "
                  f"{qdate:<10}  Q{qno:<4}  "
                  f"{q_type:<11}  {preview}{marker}")

        cursor = conn.cursor(dictionary=True)

        cursor.execute("SELECT * FROM question_options WHERE question_id = %s ORDER BY display_order", (qid,))
        options = cursor.fetchall()
        cursor.execute("SELECT * FROM question_matching_pairs WHERE question_id = %s ORDER BY display_order", (qid,))
        pairs = cursor.fetchall()
        cursor.execute("SELECT * FROM question_hints WHERE question_id = %s ORDER BY hint_number", (qid,))
        hints = cursor.fetchall()

        _home_paper = (row.get('paper') or '').strip()
        _home_code  = (row.get('syllabus_code') or '').strip()
        cursor.execute("""
            SELECT paper_key, syllabus_code, note
            FROM question_links
            WHERE question_id = %s
              AND is_primary = 0
              AND NOT (paper_key = %s AND syllabus_code = %s)
            ORDER BY id
        """, (qid, _home_paper, _home_code))
        extra_links = cursor.fetchall()
        cursor.close()

        out_row = {}
        for f in export_fields:
            val = row.get(f)
            if isinstance(val, (datetime, date)):
                val = str(val)
            if isinstance(val, Decimal):
                val = int(val) if val % 1 == 0 else float(val)
            out_row[f] = val

        out_row['options_json'] = json.dumps(options, ensure_ascii=False,
                                             default=_json_safe_default) if options else None
        out_row['pairs_json']   = json.dumps(pairs, ensure_ascii=False,
                                             default=_json_safe_default) if pairs else None
        out_row['hints_json']   = json.dumps(hints, ensure_ascii=False,
                                             default=_json_safe_default) if hints else None
        out_row['also_in_json'] = json.dumps(extra_links, ensure_ascii=False,
                                             default=_json_safe_default) if extra_links else None

        data.append(out_row)

    conn.close()

    fieldnames = export_fields + ['options_json', 'pairs_json', 'hints_json', 'also_in_json']
    print_colored(f"[i] Writing CSV file: {filename}...", COLORS.BLUE)
    try:
        with open(filename, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(data)
        elapsed = time.time() - _start
        size_kb = os.path.getsize(filename) / 1024
        print_colored(f"[✓] Exported {len(data)} questions to {filename} "
                      f"({size_kb:.1f} KB, {elapsed:.2f}s)", COLORS.GREEN)
        print_colored("[i] Options, pairs, hints are saved as JSON strings in separate columns.", COLORS.YELLOW)
        print_colored("[i] To re-import this CSV, use the enhanced import function (option b).", COLORS.YELLOW)
    except Exception as e:
        print_colored(f"[!] Export failed: {e}", COLORS.RED)

def import_questions_csv():
    print("\n" + "═" * 50)
    print_colored("  IMPORT QUESTIONS FROM CSV (FULL)", COLORS.CYAN, bold=True)
    print("═" * 50)
    print("Expects a CSV with all scalar columns + options_json, pairs_json, hints_json.\n")

    raw = input(color_text("Enter CSV filename (bare name searches exports/questions/): ",
                            COLORS.MAGENTA)).strip()
    filename = resolve_import_path(raw, 'questions')
    if not raw or not os.path.exists(filename):
        print_colored("[!] File not found.", COLORS.RED)
        return

    try:
        with open(filename, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            rows = list(reader)
    except Exception as e:
        print_colored(f"[!] Failed to read CSV: {e}", COLORS.RED)
        return

    if not rows:
        print_colored("[i] No data found.", COLORS.YELLOW)
        return

    # Normalise rows
    for row in rows:
        row.pop('id', None)
        for field in ['paper', 'group', 'chapter', 'notes', 'source']:
            if field in row and row[field] == '':
                row[field] = None

        if row.get('marks'):
            try:
                fval = float(row['marks'])
                row['marks'] = int(fval) if fval.is_integer() else fval
            except (ValueError, TypeError):
                row['marks'] = None
        if row.get('marks_breakdown') == '':
            row['marks_breakdown'] = None
        if row.get('grade'):
            try:
                row['grade'] = float(row['grade'])
            except ValueError:
                row['grade'] = 1

        for json_col in ['options_json', 'pairs_json', 'hints_json']:
            if row.get(json_col):
                try:
                    row[json_col] = json.loads(row[json_col])
                except json.JSONDecodeError:
                    row[json_col] = None
            else:
                row[json_col] = None

        # Parse also_in_json → list of "paper|code" strings
        if row.get('also_in_json'):
            try:
                _links = json.loads(row['also_in_json'])
                if isinstance(_links, list):
                    row['also_in'] = [
                        (f"{l.get('paper_key','')}|{l.get('syllabus_code','')}"
                         + (f"|{l.get('note')}" if l.get('note') else ""))
                        for l in _links if isinstance(l, dict) and l.get('paper_key')
                    ]
                else:
                    row['also_in'] = []
            except json.JSONDecodeError:
                row['also_in'] = []
        else:
            row['also_in'] = []

        if 'question_number' in row:
            row['question_no'] = row['question_number']
        if 'response_lines' in row:
            row['lines'] = row['response_lines']

    from .question_converter.db_handler import insert_question
    from .question_converter.exceptions import DuplicateQuestionError

    import time
    _start = time.time()
    print(f"\n[i] Found {len(rows)} questions in the CSV file.")
    print("How to handle duplicates?")
    print("  1. Skip duplicates (keep existing)")
    print("  2. Overwrite existing (by duplicate key)")
    print("  3. Abort on any duplicate")
    choice = input(color_text("Choose (1-3): ", COLORS.MAGENTA)).strip()
    if choice not in ('1', '2', '3'):
        print_colored("[!] Invalid choice. Aborting.", COLORS.RED)
        return

    conn = get_connection()
    cursor = conn.cursor()
    added = 0
    updated = 0
    skipped = 0
    errors = []

    total = len(rows)
    for idx, row in enumerate(rows, 1):
        q_dict = {
            'question_date': row.get('question_date'),
            'institution': row.get('institution'),
            'institution_abbr': row.get('institution_abbr'),
            'level': row.get('level'),
            'alias': row.get('alias'),
            'paper': row.get('paper'),
            'group': row.get('group'),
            'subject': row.get('subject'),
            'chapter': row.get('chapter'),
            'question_no': row.get('question_no'),
            'marks': row.get('marks'),
            'marks_breakdown': row.get('marks_breakdown'),
            'nepali_transcription': row.get('nepali_transcription'),
            'english_transcription': row.get('english_transcription'),
            'notes': row.get('notes'),
            'source': row.get('source'),
            'syllabus_code': row.get('syllabus_code'),
            'type': row.get('type', 'essay'),
            'grade': row.get('grade', 1),
            'lines': row.get('lines', 15),
            'penalty': row.get('penalty', 0),
            'general_feedback': row.get('general_feedback'),
            'fraction_correct': row.get('fraction_correct', 100),
            'fraction_wrong': row.get('fraction_wrong', -20),
            'shuffle_answers': row.get('shuffle_answers', True),
            'show_num_correct': row.get('show_num_correct', False),
            'correct_feedback': row.get('correct_feedback'),
            'partially_correct_feedback': row.get('partially_correct_feedback'),
            'incorrect_feedback': row.get('incorrect_feedback'),
            'attachments': row.get('attachments', 0),
            'filetypes': row.get('filetypes', '.doc,.docx,.pdf,.png,.jpg,.jpeg'),
            'maxbytes': row.get('maxbytes', 2097152),
            'grader_info': row.get('grader_info'),
            'penalty': row.get('penalty', 0),
            'feedback_true': row.get('feedback_true'),
            'feedback_false': row.get('feedback_false'),
            'exam_type': row.get('exam_type') or 'open',
            'options': row.get('options_json'),
            'pairs': row.get('pairs_json'),
            'hints': row.get('hints_json'),
            'passage_id': row.get('passage_id'),
            'also_in': row.get('also_in') or [],
        }
        q_dict = {k: v for k, v in q_dict.items() if v is not None}

        try:
            if choice == '1':
                insert_question(q_dict, source=row.get('source'), force=False)
                added += 1
            elif choice == '2':
                insert_question(q_dict, source=row.get('source'), force=True)
                updated += 1
            else:
                insert_question(q_dict, source=row.get('source'), force=False)
                added += 1
        except DuplicateQuestionError as e:
            if choice == '1':
                skipped += 1
            elif choice == '3':
                print_colored(f"\n[!] Duplicate found. Aborting: {e}", COLORS.RED)
                conn.rollback()
                cursor.close()
                conn.close()
                return
            else:
                skipped += 1
        except Exception as e:
            errors.append(str(e))

    conn.commit()
    cursor.close()
    conn.close()

    elapsed = time.time() - _start
    print("\n" + "═" * 50)
    print_colored("  IMPORT COMPLETE", COLORS.CYAN, bold=True)
    print(f"  {COLORS.GREEN}✅ Added   : {added}{COLORS.RESET}")
    print(f"  {COLORS.BLUE}🔄 Updated : {updated}{COLORS.RESET}")
    print(f"  {COLORS.YELLOW}⏭️ Skipped : {skipped}{COLORS.RESET}")
    if errors:
        print(f"  {COLORS.RED}❌ Errors  : {len(errors)}{COLORS.RESET}")
    print(f"  ⏱️  Time    : {elapsed:.2f}s")
    print("═" * 50)

def _print_export_progress_line(idx, total, row):
    qid = row.get('id') or '?'
    q_type = row.get('type') or 'essay'
    qno = row.get('question_number') or '?'
    qdate = str(row.get('question_date') or '          ')[:10]
    preview = _short_preview(
        row.get('nepali_transcription')
        or row.get('english_transcription')
        or row.get('text') or '',
        42,
    )
    marker = ' 📖' if row.get('passage_id') else ''
    print(f"  [{idx:>3}/{total}]  ID {str(qid):>5}  {qdate:<10}  Q{str(qno):<4}  {q_type:<11}  {preview}{marker}")


def _print_export_summary_box(fmt_label, rows, filename, elapsed, passages_count=0):
    from collections import Counter
    file_size = os.path.getsize(filename) / 1024
    type_counts = Counter((r.get('type') or 'essay') for r in rows if r)
    breakdown = ", ".join(f"{t}: {c}" for t, c in sorted(type_counts.items()))
    print("\n" + "─" * 56)
    print_colored(f"  [✓] {fmt_label} Export Complete", COLORS.GREEN, bold=True)
    print(f"      File      : {filename}")
    print(f"      Questions : {len(rows)} ({breakdown})")
    if passages_count:
        print(f"      Passages  : {passages_count}")
    print(f"      Size/Time : {file_size:.2f} KB in {elapsed:.2f}s")
    print("─" * 56)


def _print_import_summary_box(fmt_label, added, updated, no_change, skipped, elapsed):
    print("\n" + "─" * 56)
    print_colored(f"  [✓] {fmt_label} Import Complete ({elapsed:.2f}s)", COLORS.GREEN, bold=True)
    print(
        f"      Added: {color_text(str(added), COLORS.GREEN)}  |  "
        f"Updated: {color_text(str(updated), COLORS.BLUE)}  |  "
        f"Unchanged: {no_change}  |  "
        f"Skipped: {color_text(str(skipped), COLORS.YELLOW)}"
    )
    print("─" * 56)


def export_questions_txt(question_ids=None, verbose=True):
    print("\n" + "═" * 50)
    print_colored("  📤 EXPORT TO TXT", COLORS.CYAN, bold=True)
    print("═" * 50)

    if question_ids is not None:
        if not question_ids:
            print_colored("[i] No questions selected.", COLORS.YELLOW)
            return
        print_colored(f"[i] Fetching {len(question_ids)} selected question(s)...", COLORS.BLUE)
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        placeholders = ','.join(['%s'] * len(question_ids))
        cursor.execute(
            f"SELECT * FROM questions WHERE id IN ({placeholders}) "
            f"ORDER BY question_date DESC, question_number ASC",
            list(question_ids))
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
    else:
        print_colored("[i] Fetching questions from database...", COLORS.BLUE)
        rows = get_all_questions()

    if not rows:
        print_colored("[i] No questions to export.", COLORS.YELLOW)
        return

    rows = _attach_children_to_questions(rows)

    default_name = "questions_export.txt"
    hint = export_default_hint('questions', default_name)
    filename = input(color_text(f"Enter TXT filename (default: {hint}): ", COLORS.MAGENTA)).strip()
    if not filename:
        filename = default_name
    if not filename.endswith('.txt'):
        filename += '.txt'
    filename = resolve_export_path(filename, 'questions')

    # Helper to write multi-line fields safely for the importer
    def _write_multiline_field(f, label, text, suffix=""):
        if text is None: return
        text = str(text).strip()
        if not text: return
        lines = text.split('\n')
        f.write(f"{label}: {lines[0]}{suffix}\n")
        for line in lines[1:]:
            f.write(f"    {line}\n") # 4-space indentation

    field_order = [
        'question_date', 'institution', 'level', 'alias', 'paper', 'group',
        'subject', 'chapter', 'marks', 'marks_breakdown', 'notes', 'source'
    ]
    labels = {
        'question_date': 'Date', 'institution': 'Institution', 'level': 'Level',
        'alias': 'Alias', 'paper': 'Paper', 'group': 'Group',
        'subject': 'Subject', 'chapter': 'Chapter', 'marks': 'Marks',
        'marks_breakdown': 'Marks Breakdown', 'notes': 'Notes', 'source': 'Source'
    }

    used_passages = {}
    for q in rows:
        pid = q.get('passage_id')
        if pid and pid not in used_passages:
            used_passages[pid] = len(used_passages) + 1

    passage_content = {}
    for pid in used_passages:
        p = get_passage(pid)
        if p:
            passage_content[pid] = p['content']

    total = len(rows)
    if verbose:
        print_colored(f"[i] Exporting {total} questions to {filename}…", COLORS.BLUE)
    else:
        print_colored(f"[i] Exporting {total} questions…", COLORS.BLUE)
    import time
    start_time = time.time()

    try:
        with open(filename, 'w', encoding='utf-8') as f:
            f.write("# Exported Question Bank (with IDs)\n")
            f.write(f"# Total: {total} questions\n")
            if used_passages:
                f.write(f"# Passages: {len(used_passages)}\n")
            f.write("# Each block is separated by '---'\n")
            f.write("# Indented lines are continuations of the field above them.\n\n")

            for pid, num in used_passages.items():
                if pid not in passage_content: continue
                f.write(f"[passage:{num}]\n")
                f.write(passage_content[pid].rstrip() + "\n\n")

            for idx, q in enumerate(rows, 1):
                if not q: continue
                if verbose:
                    _print_export_progress_line(idx, total, q)
                q_type = q.get('type', 'essay')

                f.write("---\n")

                qno = q.get('question_number', '')
                marker = ""
                if q.get('passage_id') and q['passage_id'] in used_passages:
                    marker = f" (passage:{used_passages[q['passage_id']]})"

                if qno:
                    f.write(f"Question No. {qno}{marker}:\n")
                else:
                    f.write(f"Question{marker}:\n")

                if q.get('id'):
                    f.write(f"ID: {q['id']}\n")

                # ---- Metadata ----
                for key in field_order:
                    val = q.get(key)
                    if val is not None and val != '':
                        if key == 'marks':
                            val = _fmt_marks(val)
                            f.write(f"{labels.get(key, key)}: {val}\n")
                        elif isinstance(val, (date, datetime)):
                            val = str(val)
                            f.write(f"{labels.get(key, key)}: {val}\n")
                        elif key == 'notes':
                            _write_multiline_field(f, labels.get(key, key), val)
                        else:
                            f.write(f"{labels.get(key, key)}: {val}\n")

                if q.get('syllabus_code'):
                    f.write(f"Syllabus Code: {q['syllabus_code']}\n")

                # ---- Cross-syllabus links ----
                _home_paper = (q.get('paper') or '').strip()
                _home_code = (q.get('syllabus_code') or '').strip()
                for _l in get_question_links(q['id']):
                    if _l['is_primary']: continue
                    if (_l['paper_key'] == _home_paper and _l['syllabus_code'] == _home_code): continue
                    line = f"Also in: {_l['paper_key']} | {_l['syllabus_code']}"
                    if _l.get('note'):
                        line += f" | {_l['note']}"
                    f.write(f"{line}\n")

                et = (q.get('exam_type') or 'open').lower()
                if et != 'open':
                    nice = {'internal': 'Internal', 'promotional': 'Promotional', 'other': 'Other'}.get(et, et.capitalize())
                    f.write(f"Exam Type: {nice}\n")

                # ---- Question text ----
                nep = (q.get('nepali_transcription') or '').strip()
                eng = (q.get('english_transcription') or '').strip()

                if nep and eng and nep.lower() == eng.lower():
                    _write_multiline_field(f, "Nepali", nep)
                else:
                    if nep: _write_multiline_field(f, "Nepali", nep)
                    if eng: _write_multiline_field(f, "English", eng)

                if not nep and not eng:
                    _fb = (q.get('text') or '').strip()
                    if _fb:
                        if re.search(r'[\u0900-\u097F]', _fb):
                            _write_multiline_field(f, "Nepali", _fb)
                        else:
                            _write_multiline_field(f, "English", _fb)

                f.write(f"Type: {q_type}\n")

                # ---- Type-specific content ----
                if q_type == "multichoice":
                    for opt in q.get('options', []):
                        marker_opt = " *" if opt.get('correct', False) else ""
                        _write_multiline_field(f, "Option", opt.get('text', ''), suffix=marker_opt)

                    if q.get('grade', 1) != 1: f.write(f"Grade: {q.get('grade', 1)}\n")
                    if q.get('penalty', 0) != 0: f.write(f"Penalty: {q.get('penalty', 0)}\n")

                    for _lbl, _key in (('Correct Feedback', 'correct_feedback'), ('Partially Correct Feedback', 'partially_correct_feedback'), ('Incorrect Feedback', 'incorrect_feedback')):
                        if q.get(_key): _write_multiline_field(f, _lbl, q[_key])

                elif q_type == "truefalse":
                    for opt in q.get('options', []):
                        if opt.get('correct', False):
                            f.write(f"Correct: {opt.get('text', '').lower()}\n")
                            break
                    if q.get('grade', 1) != 1: f.write(f"Grade: {q.get('grade', 1)}\n")
                    if q.get('penalty', 0) != 0: f.write(f"Penalty: {q.get('penalty', 0)}\n")
                    if q.get('feedback_true'): _write_multiline_field(f, "Feedback True", q['feedback_true'])
                    for _lbl, _key in (('Correct Feedback', 'correct_feedback'), ('Partially Correct Feedback', 'partially_correct_feedback'), ('Incorrect Feedback', 'incorrect_feedback')):
                        if q.get(_key): _write_multiline_field(f, _lbl, q[_key])

                elif q_type == "matching":
                    for pair in q.get('pairs', []):
                        _write_multiline_field(f, "Subquestion", pair.get('subquestion', ''))
                        _write_multiline_field(f, "Answer", pair.get('answer', ''))

                    if q.get('grade', 1) != 1: f.write(f"Grade: {q.get('grade', 1)}\n")
                    if q.get('penalty', 0) != 0: f.write(f"Penalty: {q.get('penalty', 0)}\n")
                    if q.get('shuffle_answers', True) is False: f.write("Shuffle Answers: false\n")
                    if q.get('show_num_correct', False): f.write("Show Number Correct: true\n")

                    for _lbl, _key in (('Correct Feedback', 'correct_feedback'), ('Partially Correct Feedback', 'partially_correct_feedback'), ('Incorrect Feedback', 'incorrect_feedback')):
                        if q.get(_key) and q[_key] not in ("Your answer is correct.", "Your answer is partially correct.", "Your answer is incorrect."):
                            _write_multiline_field(f, _lbl, q[_key])

                    for h_idx, h in enumerate(q.get('hints', []), 1):
                        _write_multiline_field(f, f"Hint {h_idx}", h.get('text', ''))
                        if h.get('clear_incorrect', False): f.write(f"Hint {h_idx} Clear Incorrect: true\n")
                        if h.get('show_num_correct', False): f.write(f"Hint {h_idx} Show Number Correct: true\n")

                else:  # essay
                    if q.get('grade', 1) != 1: f.write(f"Grade: {q.get('grade', 1)}\n")
                    if q.get('lines', 15) != 15: f.write(f"Lines: {q.get('lines', 15)}\n")
                    if q.get('attachments', 0) > 0:
                        f.write(f"Attachments: {q.get('attachments')}\n")
                        f.write(f"FileTypes: {q.get('filetypes', '.doc,.docx,.pdf,.png,.jpg,.jpeg')}\n")
                        _mb = q.get('maxbytes', 2 * 1024 * 1024) / (1024 * 1024)
                        f.write(f"MaxFileSizeMB: {_mb:.0f}\n")
                    if q.get('grader_info'): _write_multiline_field(f, "Grader Information", q['grader_info'])

                if q.get('feedback_true'): _write_multiline_field(f, "Feedback True", q['feedback_true'])
                if q.get('feedback_false'): _write_multiline_field(f, "Feedback False", q['feedback_false'])
                if q.get('general_feedback'): _write_multiline_field(f, "General Feedback", q['general_feedback'])

                f.write("\n")

            f.write("---\n")

    except Exception as e:
        print_colored(f"[!] Export failed: {e}", COLORS.RED)
        return

    elapsed = time.time() - start_time
    _print_export_summary_box("TXT", rows, filename, elapsed, passages_count=len(used_passages))

def import_questions_txt():
    print("\n" + "═" * 50)
    print_colored("  IMPORT FROM TEXT FILE (Smart)", COLORS.CYAN, bold=True)
    print("═" * 50)
    print("Supports both full (all fields repeated) and context‑aware formats.")
    print("Context lines (Date, Institution, Level, Paper, Group, etc.)")
    print("apply to all following question blocks until changed.\n")

    raw = input(color_text("Enter Text filename (bare name searches exports/questions/): ",
                            COLORS.MAGENTA)).strip()
    filename = resolve_import_path(raw, 'questions') if raw else ''
    if not raw or not os.path.exists(filename):
        print_colored(f"[!] File not found: {filename or raw}", COLORS.RED)
        return

    try:
        with open(filename, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception as e:
        print_colored(f"[!] Failed to read file: {e}", COLORS.RED)
        return

    raw_blocks = re.split(r'\n---+\s*\n', content)
    raw_blocks = [b.strip() for b in raw_blocks if b.strip()]

    if not raw_blocks:
        print_colored("[i] No blocks found.", COLORS.YELLOW)
        return

    context = {}
    questions = []
    for block in raw_blocks:
        lines = block.split('\n')
        block_data = {}
        for line in lines:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if ':' not in line:
                continue
            key, val = line.split(':', 1)
            key = key.strip().lower().replace(' ', '_')
            val = val.strip()
            if key == 'marks':
                try:
                    fval = float(val)
                    val = int(fval) if fval.is_integer() else fval
                except (ValueError, TypeError):
                    pass  # leave as raw string
            if key == 'marks_breakdown':
                pass  # keep as string
            if key == 'question_number':
                val = normalize_question_number(val)
            block_data[key] = val

        if 'question_number' not in block_data:
            context.update(block_data)
            continue

        merged = context.copy()
        merged.update(block_data)

        from .utils import normalize_syllabus_code, looks_like_syllabus_code
        syll_code = merged.get('syllabus_code')
        if not syll_code and merged.get('chapter'):
            _m = re.search(r'\(([^()]+)\)\s*$', str(merged.get('chapter')))
            if _m and looks_like_syllabus_code(_m.group(1).strip()):
                syll_code = normalize_syllabus_code(_m.group(1).strip())
        elif syll_code and looks_like_syllabus_code(syll_code):
            syll_code = normalize_syllabus_code(syll_code)

        syl_def = detect_syllabus_defaults(merged.get('paper'), syll_code) if merged.get('paper') else {}
        if syl_def.get('syllabus_code'):
            syll_code = syl_def['syllabus_code']
        if not merged.get('institution') and syl_def.get('institution'):
            merged['institution'] = syl_def['institution']
        if not merged.get('level') and syl_def.get('level'):
            merged['level'] = syl_def['level']
        if not merged.get('alias') and syl_def.get('alias'):
            merged['alias'] = syl_def['alias']

        required = ('date', 'institution', 'level', 'question_number')
        missing = [r for r in required if r not in merged]
        if missing:
            print_colored(f"[!] Skipping block: missing {', '.join(missing)}", COLORS.YELLOW)
            continue

        db_q = {
            'question_date': merged.get('date'),
            'institution': merged.get('institution'),
            'level': merged.get('level'),
            'alias': merged.get('alias'),
            'subject': syl_def.get('subject') or merged.get('subject'),
            'paper': merged.get('paper'),
            'group': syl_def.get('group') or merged.get('group'),
            'marks': merged.get('marks'),
            'marks_breakdown': merged.get('marks_breakdown'),
            'chapter': syl_def.get('chapter') or merged.get('chapter'),
            'syllabus_code': syll_code,
            'question_number': merged.get('question_number'),
            'nepali_transcription': merged.get('nepali'),
            'english_transcription': merged.get('english'),
            'notes': merged.get('notes') or merged.get('note'),
            'feedback_true': merged.get('feedback_true'),
            'feedback_false': merged.get('feedback_false'),
            'type': merged.get('type') or 'essay',
            'exam_type': merged.get('exam_type') or 'open',
        }
        questions.append(db_q)

    if not questions:
        print_colored("[i] No valid question blocks found.", COLORS.YELLOW)
        return

    print(f"\n[i] Found {len(questions)} valid question(s) in the text file.")
    print("How to handle duplicates?")
    print("  1. Skip duplicates (keep existing)")
    print("  2. Overwrite existing records (update all fields)")
    print("  3. Abort on any duplicate")
    choice = input(color_text("Choose (1-3): ", COLORS.MAGENTA)).strip()
    if choice not in ('1', '2', '3'):
        print_colored("[!] Invalid choice. Aborting.", COLORS.RED)
        return

    import time
    _start = time.time()
    conn = get_connection()
    cursor = conn.cursor()
    added = 0
    updated = 0
    no_change = 0
    skipped = 0

    total = len(questions)
    for idx, q in enumerate(questions, 1):
        date = q.get('question_date')
        institution = q.get('institution')
        level = q.get('level')
        paper = q.get('paper')
        group = q.get('group')
        question_number = q.get('question_number')

        dup_id = check_duplicate(date, institution, level, paper, group, question_number)

        if dup_id:
            if choice == '1':
                skipped += 1
                print_colored(f"  [{idx:>3}/{total}] - Skipped Q{question_number} (ID: {dup_id})", COLORS.YELLOW)
                continue
            elif choice == '2':
                updates = {k: v for k, v in q.items() if v is not None and k != 'question_date'}
                if not updates:
                    print_colored(f"  [{idx:>3}/{total}] - Q{question_number} – no fields to update, skipping.", COLORS.YELLOW)
                    skipped += 1
                    continue

                status = update_question(dup_id, **updates)
                if status == 'updated':
                    updated += 1
                    print_colored(f"  [{idx:>3}/{total}] ~ Updated Q{question_number} (ID: {dup_id})", COLORS.BLUE)
                elif status == 'no_change':
                    no_change += 1
                    print(f"  [{idx:>3}/{total}] = Q{question_number} (ID: {dup_id}) already up-to-date.")
                else:
                    print_colored(f"  [{idx:>3}/{total}] ! Error updating Q{question_number}: {status}", COLORS.RED)
                    skipped += 1
                continue
            else:
                print_colored(f"\n[!] Duplicate found for question {question_number} (ID: {dup_id}). Aborting.", COLORS.RED)
                conn.rollback()
                cursor.close()
                conn.close()
                return
        else:
            fields = [k for k, v in q.items() if v is not None]
            values = [v for v in q.values() if v is not None]
            escaped_fields = [f"`{f}`" if f == 'group' else f for f in fields]
            placeholders = ','.join(['%s'] * len(fields))
            sql = f"INSERT INTO {TABLE_NAME} ({', '.join(escaped_fields)}) VALUES ({placeholders})"
            try:
                cursor.execute(sql, values)
                new_id = cursor.lastrowid
                added += 1
                print_colored(f"  [{idx:>3}/{total}] + Added Q{question_number} (ID: {new_id})", COLORS.GREEN)
            except Exception as e:
                print_colored(f"  [{idx:>3}/{total}] ! Failed to insert Q{question_number}: {e}", COLORS.RED)
                skipped += 1

    conn.commit()
    cursor.close()
    conn.close()
    _print_import_summary_box("TXT", added, updated, no_change, skipped, time.time() - _start)

def export_questions_json(question_ids=None, verbose=True):
    print("\n" + "═" * 50)
    print_colored("  EXPORT QUESTIONS TO JSON", COLORS.CYAN, bold=True)
    print("═" * 50)

    if question_ids is not None:
        if not question_ids:
            print_colored("[i] No questions selected.", COLORS.YELLOW)
            return
        print_colored(f"[i] Fetching {len(question_ids)} selected question(s)...",
                      COLORS.BLUE)
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        placeholders = ','.join(['%s'] * len(question_ids))
        cursor.execute(
            f"SELECT * FROM questions WHERE id IN ({placeholders}) "
            f"ORDER BY question_date DESC, question_number ASC",
            list(question_ids))
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
    else:
        print_colored("[i] Fetching questions from database...", COLORS.BLUE)
        rows = get_all_questions()

    if not rows:
        print_colored("[i] No questions to export.", COLORS.YELLOW)
        return

    default_name = "questions_export.json"
    hint = export_default_hint('questions', default_name)
    filename = input(color_text(f"Enter JSON filename (default: {hint}): ", COLORS.MAGENTA)).strip()
    if not filename:
        filename = default_name
    if not filename.endswith('.json'):
        filename += '.json'
    filename = resolve_export_path(filename, 'questions')

    total = len(rows)
    if verbose:
        print_colored(f"[i] Exporting {total} questions to {filename}…", COLORS.BLUE)
    else:
        print_colored(f"[i] Exporting {total} questions…", COLORS.BLUE)
    import time
    _start = time.time()

    export_data = []
    for idx, row in enumerate(rows, 1):
        if verbose:
            _print_export_progress_line(idx, total, row)
        clean_row = row.copy()
        clean_row.pop('created_at', None)
        clean_row.pop('updated_at', None)

        # Attach non-primary links, skipping any that duplicate the
        # question's own primary (paper + code).
        _home_paper = (row.get('paper') or '').strip()
        _home_code  = (row.get('syllabus_code') or '').strip()
        links = get_question_links(row['id'])
        clean_row['also_in'] = [
            {'paper_key':   l['paper_key'],
             'code':        l['syllabus_code'],
             'note':        l.get('note')}
            for l in links
            if not l['is_primary']
            and not (l['paper_key'] == _home_paper
                     and l['syllabus_code'] == _home_code)
        ]
        if 'question_date' in clean_row and clean_row['question_date']:
            if hasattr(clean_row['question_date'], 'isoformat'):
                clean_row['question_date'] = clean_row['question_date'].isoformat()
            else:
                clean_row['question_date'] = str(clean_row['question_date'])
        for key, value in clean_row.items():
            if isinstance(value, Decimal):
                clean_row[key] = int(value) if value % 1 == 0 else float(value)
        export_data.append(sanitize_for_json(clean_row))

    try:
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(export_data, f, indent=2, ensure_ascii=False)
        _print_export_summary_box("JSON", rows, filename, time.time() - _start)
    except Exception as e:
        print_colored(f"[!] Export failed: {e}", COLORS.RED)

def import_questions_json():
    from .question_converter.constants import C
    print("\n" + "═" * 50)
    print_colored("  IMPORT QUESTIONS FROM JSON", COLORS.CYAN, bold=True)
    print("═" * 50)
    print("The JSON file should be an array of question objects.")
    print("Each object can have keys matching the database columns (except 'id', 'created_at', 'updated_at').")
    print("If a duplicate is found (same date, institution, level, paper, group, question_number), you can skip, overwrite, or abort.\n")

    raw = input(color_text("Enter JSON filename (bare name searches exports/questions/): ",
                            COLORS.MAGENTA)).strip()
    filename = resolve_import_path(raw, 'questions') if raw else ''
    if not raw or not os.path.exists(filename):
        print_colored(f"[!] File not found: {filename or raw}", COLORS.RED)
        return

    try:
        with open(filename, 'r', encoding='utf-8') as f:
            rows = json.load(f)
    except Exception as e:
        print_colored(f"[!] Failed to read JSON: {e}", COLORS.RED)
        return

    if not isinstance(rows, list):
        print_colored("[!] JSON must be an array of objects.", COLORS.RED)
        return
    if not rows:
        print_colored("[i] No data found.", COLORS.YELLOW)
        return

    for obj in rows:
        obj.pop('id', None)
        if 'question_number' in obj and obj['question_number']:
            obj['question_number'] = normalize_question_number(obj['question_number'])
        for field in ['paper', 'group', 'chapter', 'notes']:
            if field in obj and obj[field] == '':
                obj[field] = None

    print(f"\n[i] Found {len(rows)} questions in the JSON file.")
    print("How to handle duplicates?")
    print("  1. Skip duplicates (keep existing)")
    print("  2. Overwrite existing (by duplicate key)")
    print("  3. Abort on any duplicate")
    choice = input(color_text("Choose (1-3): ", COLORS.MAGENTA)).strip()
    if choice not in ('1', '2', '3'):
        print_colored("[!] Invalid choice. Aborting.", COLORS.RED)
        return

    import time
    _start = time.time()
    conn = get_connection()
    cursor = conn.cursor()
    added = 0
    updated = 0
    no_change = 0
    skipped = 0

    fields = [
        'question_date', 'institution', 'institution_abbr', 'level', 'alias',
        'paper', 'group', 'subject', 'chapter', 'syllabus_code',
        'question_number', 'marks', 'marks_breakdown',
        'nepali_transcription', 'english_transcription', 'notes',
        'source', 'type', 'exam_type',
        'general_feedback', 'fraction_correct', 'fraction_wrong',
        'shuffle_answers', 'show_num_correct',
        'correct_feedback', 'partially_correct_feedback', 'incorrect_feedback',
        'response_lines', 'attachments', 'filetypes', 'maxbytes',
        'grader_info', 'penalty', 'feedback_true', 'feedback_false',
        'passage_id',
    ]
    escaped_fields = [f"`{f}`" if f == 'group' else f for f in fields]

    total = len(rows)
    for idx, obj in enumerate(rows, 1):
        date = obj.get('question_date')
        institution = obj.get('institution')
        level = obj.get('level')
        paper = obj.get('paper')
        group = obj.get('group')
        question_number = obj.get('question_number')

        dup_id = None
        if date and institution and level and paper is not None and group is not None and question_number:
            dup_id = check_duplicate(date, institution, level, paper, group, question_number)

        # Attach any cross-syllabus links from the JSON payload
        _also = obj.get('also_in') or []
        def _write_links(target_id):
            if not _also:
                return
            try:
                from .question_converter.db_handler import _apply_also_in
                _apply_also_in(target_id, _also)
            except Exception:
                pass

        if dup_id:
            if choice == '1':
                skipped += 1
                print(f"  [{idx}/{total}] Skipped Q{question_number} (ID: {dup_id})     ")
                continue
            elif choice == '2':
                updates = {}
                for f in fields:
                    val = obj.get(f)
                    if val is not None:
                        updates[f] = val
                if not updates:
                    print(f"  [{idx}/{total}] Q{question_number} (ID: {dup_id}) – no fields to update, skipping.")
                    skipped += 1
                    continue

                status = update_question(dup_id, **updates)
                if status == 'updated':
                    updated += 1
                    _write_links(dup_id)
                    print(f"  [{idx}/{total}] Updated Q{question_number} (ID: {dup_id})     ")
                elif status == 'no_change':
                    no_change += 1
                    _write_links(dup_id)
                    print(f"  [{idx}/{total}] Q{question_number} (ID: {dup_id}) already up-to-date.")
                else:
                    print_colored(f"  [{idx}/{total}] Error updating Q{question_number}: {status}", COLORS.RED)
                    skipped += 1
                continue
            else:
                print_colored(f"\n[!] Duplicate found for question {question_number} (ID: {dup_id}). Aborting.", COLORS.RED)
                conn.rollback()
                cursor.close()
                conn.close()
                return
        else:
            placeholders = ','.join(['%s'] * len(fields))
            cols = ','.join(escaped_fields)
            values = [obj.get(f) for f in fields]
            values = [v if v is not None else None for v in values]
            try:
                cursor.execute(f"INSERT INTO {TABLE_NAME} ({cols}) VALUES ({placeholders})", values)
                new_id = cursor.lastrowid
                _write_links(new_id)
                added += 1
                print(f"  [{idx}/{total}] Added Q{question_number} (ID: {new_id})     ")
            except Exception as e:
                print_colored(f"  [{idx}/{total}] Failed to insert Q{question_number}: {e}", COLORS.RED)
                skipped += 1

    conn.commit()
    cursor.close()
    conn.close()
    _print_import_summary_box("JSON", added, updated, no_change, skipped, time.time() - _start)

# ---------- Chapter browsing ----------
def get_distinct_chapters():
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(f"SELECT DISTINCT chapter FROM {TABLE_NAME} WHERE chapter IS NOT NULL AND chapter != '' ORDER BY chapter")
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return [row[0] for row in rows]

def get_distinct_values(column, search_term, limit=10):
    conn = get_connection()
    cursor = conn.cursor()
    sql = f"SELECT DISTINCT {column} FROM {TABLE_NAME} WHERE {column} LIKE %s ORDER BY {column} LIMIT %s"
    cursor.execute(sql, (f"{search_term}%", limit))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    result = []
    for row in rows:
        val = row[0]
        if val is None:
            continue
        if column == 'question_date' and isinstance(val, (date, datetime)):
            val = val.strftime('%Y-%m-%d')
        else:
            val = str(val)
        result.append(val)
    return result

def get_questions_by_chapter(chapter_code):
    """
    Accepts either a raw code ('06.03') or a chapter title with a code
    in parentheses ('Introduction (06.03)'). Uses question_links so
    cross-syllabus questions are included.
    """
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)

    # Try to pull a syllabus code out of the input
    m = re.search(r'\(([\d.]+(?:-\d+)?)\)', chapter_code) \
        or re.match(r'^\d{1,2}\.\d{1,2}', chapter_code)
    if m:
        code = m.group(1) if m.lastindex else m.group(0)
        cursor.execute("""
            SELECT q.* FROM questions q
            JOIN question_links l ON l.question_id = q.id
            WHERE l.syllabus_code = %s
            ORDER BY q.question_number
        """, (code,))
    else:
        # Fallback: text match on the chapter column (legacy behaviour)
        cursor.execute(f"""
            SELECT * FROM questions
            WHERE chapter LIKE %s
            ORDER BY question_number
        """, (f"%{chapter_code}%",))

    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return _attach_children_to_questions(rows)

def get_distinct_chapters_like(search_term):
    conn = get_connection()
    cursor = conn.cursor()
    like = f"%{search_term}%"
    cursor.execute(
        "SELECT DISTINCT chapter FROM questions WHERE chapter LIKE %s ORDER BY chapter LIMIT 10",
        (like,)
    )
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return [row[0] for row in rows]

def find_duplicates_interactive():
    print("\n" + "═" * 60)
    print_colored("  FIND DUPLICATE QUESTIONS", COLORS.CYAN, bold=True)
    print("═" * 60)
    print("  Groups by (date, institution, level, paper, group, number).")
    print("  Any group with more than one row is a duplicate cluster.\n")

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT question_date, institution, level, paper, `group`, question_number,
               COUNT(*) AS n, GROUP_CONCAT(id ORDER BY id) AS ids
        FROM questions
        GROUP BY question_date, institution, level, paper, `group`, question_number
        HAVING n > 1
        ORDER BY n DESC, question_date DESC
    """)
    groups = cursor.fetchall()
    cursor.close(); conn.close()

    if not groups:
        print_colored("[✓] No duplicate clusters found.", COLORS.GREEN); return

    print_colored(f"[!] {len(groups)} duplicate cluster(s):\n", COLORS.YELLOW)
    for g in groups:
        ids = g['ids'].split(',')
        print(f"  {g['question_date']} | {g['institution']} | {g['level']} "
              f"| {g['paper'] or '-'} | {g['group'] or '-'} | Q{g['question_number']} "
              f"→ {g['n']} copies  (IDs: {', '.join(ids)})")

    pick = input(color_text("\nEnter IDs to view (comma-separated) or Enter to skip: ", COLORS.MAGENTA)).strip()
    if pick:
        for qid in [x.strip() for x in pick.split(',') if x.strip().isdigit()]:
            q = get_question_by_id(int(qid))
            if q:
                _display_single_question(q); print()


def question_statistics_interactive():
    print("\n" + "═" * 60)
    print_colored("  📊 QUESTION BANK STATISTICS", COLORS.CYAN, bold=True)
    print("═" * 60)

    conn = get_connection(); cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT COUNT(*) AS n FROM questions")
    total = cursor.fetchone()['n']
    cursor.execute("SELECT COALESCE(type,'essay') AS type, COUNT(*) AS n FROM questions GROUP BY type ORDER BY n DESC")
    by_type = cursor.fetchall()
    cursor.execute("SELECT institution, COUNT(*) AS n FROM questions WHERE institution IS NOT NULL AND institution != '' GROUP BY institution ORDER BY n DESC LIMIT 10")
    by_inst = cursor.fetchall()
    cursor.execute("SELECT subject, COUNT(*) AS n FROM questions WHERE subject IS NOT NULL AND subject != '' GROUP BY subject ORDER BY n DESC LIMIT 10")
    by_subj = cursor.fetchall()
    cursor.execute("SELECT COUNT(*) AS n FROM questions WHERE source IS NULL OR source = ''")
    no_source = cursor.fetchone()['n']
    cursor.execute("SELECT COUNT(*) AS n FROM questions WHERE general_feedback IS NULL OR general_feedback = ''")
    no_fb = cursor.fetchone()['n']
    cursor.close(); conn.close()

    print(f"\n  Total questions     : {color_text(str(total), COLORS.GREEN, bold=True)}")
    print(f"  Missing source tag  : {no_source}")
    print(f"  Missing explanation : {no_fb}")
    print(f"\n  By type:")
    for r in by_type: print(f"    {r['type']:<12}: {r['n']}")
    print(f"\n  Top institutions:")
    for r in by_inst: print(f"    {(r['institution'] or '')[:40]:<40}: {r['n']}")
    print(f"\n  Top subjects:")
    for r in by_subj: print(f"    {(r['subject'] or '')[:40]:<40}: {r['n']}")

def _show_current_values(field_name, ids):
    """
    Display the distinct current values of `field_name` across the given
    question IDs, with counts. Keeps the list short (top 10 by default).
    """
    if not ids:
        return

    # Backtick reserved words
    col_expr = f"`{field_name}`" if field_name in ('group', 'type') else field_name
    placeholders = ','.join(['%s'] * len(ids))

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            f"SELECT {col_expr} AS v, COUNT(*) AS n "
            f"FROM questions WHERE id IN ({placeholders}) "
            f"GROUP BY {col_expr} "
            f"ORDER BY n DESC",
            ids,
        )
        rows = cursor.fetchall()
    except Exception as e:
        print_colored(f"[i] Could not read current values: {e}", COLORS.YELLOW)
        return
    finally:
        cursor.close()
        conn.close()

    print()
    print_colored(f"  Current values of '{field_name}':", COLORS.CYAN, bold=True)
    print_colored("  " + "─" * 60, COLORS.CYAN)

    if not rows:
        print_colored("  (no rows)", COLORS.YELLOW)
    else:
        # If everything is one value, show it inline
        if len(rows) == 1:
            v = rows[0]['v']
            v_str = str(v) if v not in (None, '') else '(NULL / empty)'
            print(f"  {v_str}   ({rows[0]['n']} row"
                  f"{'s' if rows[0]['n'] != 1 else ''})")
        else:
            shown = 0
            for r in rows:
                v = r['v']
                v_str = str(v) if v not in (None, '') else '(NULL / empty)'
                if len(v_str) > 60:
                    v_str = v_str[:57] + '…'
                print(f"  • {v_str:<60}  {r['n']:>4}")
                shown += 1
                if shown >= 15:
                    remaining = len(rows) - shown
                    if remaining > 0:
                        print_colored(
                            f"  … and {remaining} more distinct value(s)",
                            COLORS.YELLOW,
                        )
                    break

    print_colored("  " + "─" * 60, COLORS.CYAN)
    print()

def _bulk_update_filtered():
    """
    Filter questions once, then apply any number of UPDATEs to the same
    set. After each change it loops back to the field picker so you can
    update A, then B, then C without re-running the filter.
    """
    from .question_converter.db_handler import _build_question_where

    # ---------- Step 1: filter (once) ----------
    print()
    print_colored("  Step 1 — Build the filter", COLORS.CYAN, bold=True)
    filtered, cancelled = _get_filtered_questions_interactive()
    if cancelled or not filtered:
        print_colored("Cancelled.", COLORS.YELLOW)
        return

    ids = [q['id'] for q in filtered]

    UPDATABLE = [
        ('source',          'text'),
        ('institution',     'text'),
        ('subject',         'text'),
        ('paper',           'text'),
        ('group',           'text'),
        ('chapter',         'text'),
        ('syllabus_code',   'text'),
        ('level',           'text'),
        ('alias',           'text'),
        ('notes',           'text'),
        ('question_date',   'text'),
        ('exam_type',       'menu_exam'),
        ('type',            'menu_qtype'),
        ('marks',           'number'),
        ('marks_breakdown', 'text'),
        ('penalty',         'float'),
        ('fraction_correct','float'),
        ('fraction_wrong',  'float'),
        ('response_lines',  'number'),
    ]

    def _header():
        print()
        print_colored("  " + "─" * 60, COLORS.CYAN)
        print_colored(
            f"  ✏️   BULK UPDATE  ·  {len(ids)} question(s) selected",
            COLORS.CYAN, bold=True,
        )
        print_colored("  " + "─" * 60, COLORS.CYAN)

    # ---------- Loop: pick field → set value → apply → ask again ----------
    while True:
        _header()

        # ---- Step 2: field ----
        for i, (f, kind) in enumerate(UPDATABLE, 1):
            hint = {
                'menu_exam':  ' (menu)',
                'menu_qtype': ' (menu)',
                'number':     ' (integer)',
                'float':      ' (decimal)',
            }.get(kind, '')
            print(f"   {i:>2}. {f}{hint}")
        print("    0. Done — return to bulk menu")

        fi = input(color_text(
            f"\nChoose field to update (0-{len(UPDATABLE)}): ",
            COLORS.MAGENTA,
        )).strip()

        if not fi.isdigit():
            continue
        fidx = int(fi)
        if fidx == 0:
            print_colored("Exiting bulk update.", COLORS.YELLOW)
            return
        if fidx > len(UPDATABLE):
            print_colored("[!] Invalid choice.", COLORS.RED)
            continue

        field_name, kind = UPDATABLE[fidx - 1]

        # ---- Show current values (fresh each iteration) ----
        _show_current_values(field_name, ids)

        # ---- Step 3: new value ----
        if kind == 'menu_exam':
            print()
            for i, (k, lbl) in enumerate(EXAM_TYPES, 1):
                print(f"   {i}. {lbl}")
            ei = input(color_text("Choose exam type (blank to cancel): ",
                                  COLORS.MAGENTA)).strip()
            if not ei:
                continue
            if not ei.isdigit() or not (1 <= int(ei) <= len(EXAM_TYPES)):
                print_colored("Cancelled.", COLORS.YELLOW)
                continue
            new_value = EXAM_TYPES[int(ei) - 1][0]

        elif kind == 'menu_qtype':
            opts = ['essay', 'multichoice', 'truefalse', 'matching']
            print()
            for i, t in enumerate(opts, 1):
                print(f"   {i}. {t}")
            ti = input(color_text("Choose type (blank to cancel): ",
                                  COLORS.MAGENTA)).strip()
            if not ti:
                continue
            if not ti.isdigit() or not (1 <= int(ti) <= 4):
                print_colored("Cancelled.", COLORS.YELLOW)
                continue
            new_value = opts[int(ti) - 1]

        elif kind == 'number':
            nv = input(color_text(
                f"New {field_name} (integer, 'clear' for NULL, "
                f"blank to cancel): ",
                COLORS.MAGENTA,
            )).strip()
            if not nv:
                continue
            if nv.lower() == 'clear':
                new_value = None
            elif nv.lstrip('-').isdigit():
                new_value = int(nv)
            else:
                print_colored("[!] Must be an integer.", COLORS.RED)
                continue

        elif kind == 'float':
            nv = input(color_text(
                f"New {field_name} (decimal, 'clear' for NULL, "
                f"blank to cancel): ",
                COLORS.MAGENTA,
            )).strip()
            if not nv:
                continue
            if nv.lower() == 'clear':
                new_value = None
            else:
                try:
                    new_value = float(nv)
                except ValueError:
                    print_colored("[!] Must be a number.", COLORS.RED)
                    continue

        elif field_name == 'paper':
            picked = _pick_paper_interactive(
                current_paper=None,
                allow_clear=True,
                prompt_label="Choose target paper",
            )
            if picked == '__SKIP__':
                continue
            new_value = picked

        else:  # text
            nv = input(color_text(
                f"New {field_name} (or 'clear' for NULL, "
                f"blank to cancel): ",
                COLORS.MAGENTA,
            )).strip()
            if not nv:
                continue
            new_value = None if nv.lower() == 'clear' else nv

        # ---- Paper sanity warning (unchanged) ----
        if field_name == 'paper' and new_value is not None:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT paper_key FROM papers")
            valid = {row[0] for row in cursor.fetchall()}
            cursor.close()
            conn.close()
            if new_value not in valid:
                print_colored(
                    f"[!] Warning: '{new_value}' is not a configured paper key.",
                    COLORS.YELLOW,
                )
                print_colored(
                    f"    Valid keys: {', '.join(sorted(valid))}",
                    COLORS.YELLOW,
                )
                if input(color_text("    Continue anyway? (y/n): ",
                                    COLORS.MAGENTA)).strip().lower() != 'y':
                    print_colored("Cancelled.", COLORS.YELLOW)
                    continue

        # ---- Step 4: confirm ----
        print()
        print_colored("  Confirm", COLORS.CYAN, bold=True)
        print(f"   Questions : {len(ids)}")
        print(f"   Field     : {field_name}")
        print(f"   New value : "
              f"{new_value if new_value is not None else '(NULL)'}")
        confirm = input(color_text("Apply? (y/n): ",
                                   COLORS.MAGENTA)).strip().lower()
        if confirm != 'y':
            print_colored("Cancelled.", COLORS.YELLOW)
            continue

        # ---- Step 5: execute ----
        col_expr = (f"`{field_name}`" if field_name in ('group', 'type')
                    else field_name)
        placeholders = ','.join(['%s'] * len(ids))

        conn = get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"UPDATE questions SET {col_expr} = %s "
                f"WHERE id IN ({placeholders})",
                [new_value] + ids,
            )

            # If we just changed paper or syllabus_code, sync the
            # PRIMARY question_links row so tree/browse views stay correct.
            if field_name in ('paper', 'syllabus_code'):
                for qid in ids:
                    cursor.execute(
                        "SELECT paper, syllabus_code FROM questions WHERE id = %s",
                        (qid,))
                    r = cursor.fetchone()
                    if not r:
                        continue
                    pk, code = r[0], (r[1] or '').strip()
                    m = re.match(r'^(\d{1,2})\.(\d{1,2})', code)
                    if not pk or not m:
                        continue
                    subj = f"{int(m.group(1)):02d}"
                    chap = f"{int(m.group(2)):02d}"
                    norm = f"{subj}.{chap}"

                    # Remove any EXTRA link that now collides with the
                    # new primary values — otherwise the UPDATE below
                    # would fail the UNIQUE (question_id, paper_key,
                    # syllabus_code) constraint.
                    cursor.execute("""
                        DELETE FROM question_links
                        WHERE question_id = %s
                          AND paper_key = %s
                          AND syllabus_code = %s
                          AND is_primary = 0
                    """, (qid, pk, norm))

                    cursor.execute("""
                        UPDATE question_links
                        SET paper_key     = %s,
                            syllabus_code = %s,
                            subject_code  = %s,
                            chapter_code  = %s
                        WHERE question_id = %s AND is_primary = 1
                    """, (pk, norm, subj, chap, qid))
            conn.commit()
            cursor.execute(
                f"SELECT COUNT(*) FROM questions WHERE id IN ({placeholders})",
                ids,
            )
            matched = cursor.fetchone()[0] or 0
            if matched == 0:
                print_colored(
                    "\n[!] The filter matched rows, but they no longer exist.",
                    COLORS.YELLOW,
                )
            else:
                print_colored(
                    f"\n[✓] Updated {matched} question(s).", COLORS.GREEN,
                )
        except Exception as e:
            conn.rollback()
            print_colored(f"\n[!] Update failed: {e}", COLORS.RED)
        finally:
            cursor.close()
            conn.close()

        # ---- Step 6: loop or exit ----
        print()
        again = input(color_text(
            "Update another field on the same set? (y/n): ",
            COLORS.MAGENTA,
        )).strip().lower()
        if again != 'y':
            print_colored("Returning to bulk menu.", COLORS.YELLOW)
            return

def bulk_rename_interactive():
    """
    Bulk operations on questions. Two modes:
      1. Simple rename — replace one field's value everywhere it appears
      2. Filtered update — filter questions by any criteria, then set
         a chosen field on all matching rows
    """
    print()
    print_colored("  🔧  BULK UPDATE", COLORS.CYAN, bold=True)
    print_colored("  " + "─" * 56, COLORS.CYAN)
    print("   1. Rename a field value  (simple: one value → one new value)")
    print("   2. " + color_text("Filtered update", COLORS.GREEN)
          + "  (filter by date/source/etc, then update any field)")
    print("   0. Cancel")
    mode = input(color_text("Choose (1/2/0): ", COLORS.MAGENTA)).strip()

    if mode == '0' or not mode:
        return
    if mode == '2':
        _bulk_update_filtered()
        return
    if mode != '1':
        print_colored("[!] Invalid choice.", COLORS.RED)
        return

    # ---------- Mode 1: existing simple rename ----------
    # (display label, db column, kind)
    # kind: 'text' | 'number' | 'exam_type' | 'q_type'
    FIELDS = [
        ('institution',    'institution',   'text'),
        ('subject',        'subject',       'text'),
        ('paper',          'paper',         'text'),
        ('level',          'level',         'text'),
        ('alias',          'alias',         'text'),
        ('group',          'group',         'text'),
        ('source',         'source',        'text'),
        ('exam_type',      'exam_type',     'exam_type'),
        ('marks',          'marks',         'number'),
        ('chapter',        'chapter',       'text'),
        ('syllabus_code',  'syllabus_code', 'text'),
        ('type',           'type',          'q_type'),
        ('question_date',  'question_date', 'text'),
    ]

    print()
    print_colored("  BULK RENAME FIELD", COLORS.CYAN, bold=True)
    print_colored("  " + "─" * 56, COLORS.CYAN)
    for i, (label, _col, kind) in enumerate(FIELDS, 1):
        hint = {
            'exam_type': ' (menu)',
            'q_type':    ' (menu)',
            'number':    ' (numeric)',
        }.get(kind, '')
        print(f"   {i:>2}. {label}{hint}")
    print("     0. Cancel")

    raw = input(color_text(f"\nChoose field (0-{len(FIELDS)}): ", COLORS.MAGENTA)).strip()
    if not raw.isdigit():
        return
    idx = int(raw)
    if idx == 0:
        return
    if not (1 <= idx <= len(FIELDS)):
        print_colored("[!] Invalid choice.", COLORS.RED)
        return

    label, column, kind = FIELDS[idx - 1]

    # Backtick reserved words
    col_expr = f"`{column}`" if column in ('group', 'type') else column

    # ---------- Show top existing values ----------
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(f"""
            SELECT {col_expr} AS v, COUNT(*) AS n
            FROM questions
            GROUP BY {col_expr}
            ORDER BY n DESC
            LIMIT 20
        """)
        distinct_rows = cursor.fetchall()
    finally:
        cursor.close()
        conn.close()

    if distinct_rows:
        print()
        print_colored(f"  Existing values of '{label}' (top 20):", COLORS.YELLOW)
        for i, r in enumerate(distinct_rows, 1):
            v = r['v'] if r['v'] is not None else '(null)'
            v_str = str(v)
            if len(v_str) > 48:
                v_str = v_str[:45] + '...'
            print(f"   {i:>2}. {v_str:<50}  {r['n']:>5} rows")
        print_colored("       (or type any value manually)", COLORS.WHITE)

    # ---------- Old value ----------
    print()
    print_colored("  Old value:", COLORS.WHITE)
    print("    • Type a number from the list above to pick that value")
    print("    • Type 'clear' to match NULL rows")
    print("    • Or type any value manually (exact match)")
    old_raw = input(color_text(f"  Old {label}: ", COLORS.MAGENTA)).strip()

    if old_raw == '':
        print_colored("Cancelled.", COLORS.YELLOW)
        return

    if old_raw.isdigit() and distinct_rows and 1 <= int(old_raw) <= len(distinct_rows):
        old = distinct_rows[int(old_raw) - 1]['v']
    elif old_raw.lower() == 'clear':
        old = None
    else:
        old = old_raw

    # ---------- New value ----------
    print()
    if kind == 'exam_type':
        print_colored("  New exam type:", COLORS.WHITE)
        for i, (k, lbl) in enumerate(EXAM_TYPES, 1):
            print(f"   {i:>2}. {lbl}")
        et = input(color_text("  Choose (1-4): ", COLORS.MAGENTA)).strip()
        if not et.isdigit() or not (1 <= int(et) <= len(EXAM_TYPES)):
            print_colored("[!] Invalid.", COLORS.RED)
            return
        new = EXAM_TYPES[int(et) - 1][0]

    elif kind == 'q_type':
        opts = ['essay', 'multichoice', 'truefalse', 'matching']
        print_colored("  New type:", COLORS.WHITE)
        for i, t in enumerate(opts, 1):
            print(f"   {i:>2}. {t}")
        t = input(color_text("  Choose (1-4): ", COLORS.MAGENTA)).strip()
        if not t.isdigit() or not (1 <= int(t) <= 4):
            print_colored("[!] Invalid.", COLORS.RED)
            return
        new = opts[int(t) - 1]

    elif kind == 'number':
        n = input(color_text(f"  New {label} (number, or 'clear' for NULL): ", COLORS.MAGENTA)).strip()
        if n == '':
            print_colored("Cancelled.", COLORS.YELLOW)
            return
        if n.lower() == 'clear':
            new = None
        elif n.isdigit():
            new = int(n)
        else:
            print_colored("[!] Must be a number.", COLORS.RED)
            return

    else:  # text
        n = input(color_text(f"  New {label} (or 'clear' for NULL): ", COLORS.MAGENTA)).strip()
        if n == '':
            print_colored("Cancelled.", COLORS.YELLOW)
            return
        new = None if n.lower() == 'clear' else n

    # ---------- Confirm ----------
    # Count matching rows BEFORE update
    conn = get_connection()
    cursor = conn.cursor()
    try:
        if old is None:
            cursor.execute(f"SELECT COUNT(*) FROM questions WHERE {col_expr} IS NULL")
        else:
            cursor.execute(f"SELECT COUNT(*) FROM questions WHERE {col_expr} = %s", (old,))
        match_count = cursor.fetchone()[0]
    finally:
        cursor.close()
        conn.close()

    print()
    print_colored("  Summary", COLORS.YELLOW, bold=True)
    print_colored("  " + "─" * 56, COLORS.YELLOW)
    print(f"   Field        : {label}")
    print(f"   Old value    : {old if old is not None else '(NULL)'}")
    print(f"   New value    : {new if new is not None else '(NULL)'}")
    print(f"   Rows matched : {match_count}")

    if match_count == 0:
        print_colored("\n  [i] No rows match. Nothing to do.", COLORS.YELLOW)
        return

    confirm = input(color_text("\n  Apply rename? (y/n): ", COLORS.MAGENTA)).strip().lower()
    if confirm != 'y':
        print_colored("Cancelled.", COLORS.YELLOW)
        return

    # ---------- Execute ----------
    conn = get_connection()
    cursor = conn.cursor()
    try:
        if old is None and new is None:
            print_colored("[i] Old and new are both NULL — nothing to do.", COLORS.YELLOW)
            return

        # Capture the affected IDs first so we can sync question_links
        if old is None:
            cursor.execute(
                f"SELECT id FROM questions WHERE {col_expr} IS NULL")
        elif new is None:
            cursor.execute(
                f"SELECT id FROM questions WHERE {col_expr} = %s", (old,))
        else:
            cursor.execute(
                f"SELECT id FROM questions WHERE {col_expr} = %s", (old,))
        affected_ids = [r[0] for r in cursor.fetchall()]

        if old is None:
            cursor.execute(f"UPDATE questions SET {col_expr} = %s WHERE {col_expr} IS NULL", (new,))
        elif new is None:
            cursor.execute(f"UPDATE questions SET {col_expr} = NULL WHERE {col_expr} = %s", (old,))
        else:
            cursor.execute(f"UPDATE questions SET {col_expr} = %s WHERE {col_expr} = %s", (new, old))

        # Sync primary link rows if we just changed paper or syllabus_code
        if column in ('paper', 'syllabus_code') and affected_ids:
            for qid in affected_ids:
                cursor.execute(
                    "SELECT paper, syllabus_code FROM questions WHERE id = %s",
                    (qid,))
                r = cursor.fetchone()
                if not r:
                    continue
                pk, code = r[0], (r[1] or '').strip()
                m = re.match(r'^(\d{1,2})\.(\d{1,2})', code)
                if not pk or not m:
                    continue
                subj = f"{int(m.group(1)):02d}"
                chap = f"{int(m.group(2)):02d}"
                norm = f"{subj}.{chap}"

                # Same collision guard as _bulk_update_filtered: drop any
                # secondary link whose (paper, code) now matches the new
                # primary — otherwise the primary UPDATE would fail the
                # UNIQUE constraint.
                cursor.execute("""
                    DELETE FROM question_links
                    WHERE question_id = %s
                      AND paper_key = %s
                      AND syllabus_code = %s
                      AND is_primary = 0
                """, (qid, pk, norm))

                cursor.execute("""
                    UPDATE question_links
                    SET paper_key     = %s,
                        syllabus_code = %s,
                        subject_code  = %s,
                        chapter_code  = %s
                    WHERE question_id = %s AND is_primary = 1
                """, (pk, norm, subj, chap, qid))

        conn.commit()
        updated = cursor.rowcount
        print_colored(f"\n[✓] Updated {updated} row(s).", COLORS.GREEN)
        if column in ('paper', 'syllabus_code'):
            print_colored(
                f"[✓] Synced primary question_links rows for {len(affected_ids)} "
                f"question(s).", COLORS.GREEN)
    except Exception as e:
        conn.rollback()
        print_colored(f"\n[!] Failed: {e}", COLORS.RED)
    finally:
        cursor.close()
        conn.close()
