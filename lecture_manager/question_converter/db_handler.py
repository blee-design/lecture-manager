import sys
import re
import time
from collections import Counter
from types import SimpleNamespace

from .constants import C
from .utils import log, filter_questions
from ..utils import print_colored, COLORS, color_text
from ..db import get_connection
from .exceptions import DuplicateQuestionError, ConverterError, ValidationError
from .text_parser import parse_text_file
from .xml_handler import xml_to_questions
from .json_handler import json_to_questions
import re as _re

def _apply_also_in(qid, also_in):
    """
    Sync the non-primary links for this question to match `also_in`.

    - Rows whose (paper_key, syllabus_code) is in `also_in` but not in
      the DB are inserted.
    - Rows whose (paper_key, syllabus_code) is in the DB but not in
      `also_in` are deleted.
    - The question's primary link (is_primary=1) is never touched.
    - Any incoming link whose (paper_key, syllabus_code) duplicates the
      question's own primary is skipped.

    `also_in` may be:
      - None       → leave the DB links untouched (backward compat)
      - []         → wipe all non-primary links
      - [str, ...] → sync to exactly these

    Returns the number of rows added (int).
    """
    if also_in is None:
        return 0
    if isinstance(also_in, str):
        also_in = [also_in]

    conn = get_connection()
    cur = conn.cursor(dictionary=True)
    changed = 0
    try:
        # Fetch the question's primary identity
        cur.execute(
            "SELECT paper, syllabus_code FROM questions WHERE id = %s",
            (qid,),
        )
        home = cur.fetchone() or {}
        home_paper = (home.get('paper') or '').strip()
        home_code  = (home.get('syllabus_code') or '').strip()

        # --- NEW: Fetch the home paper's syllabus ID ---
        cur.execute("SELECT syllabus_id FROM papers WHERE paper_key = %s", (home_paper,))
        home_syll_row = cur.fetchone()
        home_syllabus_id = home_syll_row['syllabus_id'] if home_syll_row else None

        # Parse the incoming list into a dict: {(paper, code): note}
        wanted = {}
        for raw in also_in:
            if isinstance(raw, dict):
                # Handle JSON/exported dictionaries
                paper_key = (raw.get('paper_key') or '').strip()
                spec = (raw.get('code') or raw.get('syllabus_code') or '').strip()
                note = raw.get('note')
            else:
                # Handle standard string format (paper_key|code|note)
                raw = (raw or '').strip()
                if not raw:
                    continue
                parts = [p.strip() for p in raw.split('|')]
                if len(parts) < 2:
                    continue
                paper_key = parts[0]
                spec      = parts[1]
                note      = parts[2] if len(parts) >= 3 else None

            if not paper_key or not spec:
                continue

            m = _re.search(r'\(([\d.]+(?:-\d+)?)\)', spec)
            code = m.group(1) if m else spec.strip()
            m2 = _re.match(r'^(\d{1,2})\.(\d{1,2})', code)
            if not m2:
                continue
            subj = f"{int(m2.group(1)):02d}"
            chap = f"{int(m2.group(2)):02d}"
            norm = f"{subj}.{chap}"

            # --- NEW: Loop Prevention Logic ---
            # Check if the target paper belongs to the same syllabus as the primary paper
            cur.execute("SELECT syllabus_id FROM papers WHERE paper_key = %s", (paper_key,))
            target_syll_row = cur.fetchone()
            target_syllabus_id = target_syll_row['syllabus_id'] if target_syll_row else None

            if home_syllabus_id and target_syllabus_id and home_syllabus_id == target_syllabus_id:
                raise ValidationError(
                    f"Loop Prevention: Question {qid} is primarily in '{home_paper}'. "
                    f"You cannot cross-link to '{paper_key}' because it belongs to the SAME syllabus. "
                    f"Please remove the 'Also in: {paper_key}' line."
                )

            if paper_key == home_paper and norm == home_code:
                raise ValidationError(
                    f"Loop Prevention: You cannot cross-link '{paper_key} · {norm}' "
                    f"because it is the exact same as the primary link. "
                    f"Please remove the 'Also in: {paper_key}' line."
                )

            wanted[(paper_key, norm)] = note

        # Fetch existing non-primary links
        cur.execute("""
            SELECT paper_key, syllabus_code FROM question_links
            WHERE question_id = %s AND is_primary = 0
        """, (qid,))
        existing = {(r['paper_key'], r['syllabus_code'])
                    for r in cur.fetchall()}

        # Delete links that are no longer wanted
        for pk, code in (existing - set(wanted.keys())):
            cur.execute("""
                DELETE FROM question_links
                WHERE question_id = %s
                  AND paper_key = %s
                  AND syllabus_code = %s
                  AND is_primary = 0
            """, (qid, pk, code))
            changed += cur.rowcount

        # Insert new links; update the note on existing ones if it changed
        for (pk, norm), note in wanted.items():
            subj, chap = norm.split('.')
            if (pk, norm) in existing:
                cur.execute("""
                    UPDATE question_links
                    SET note = %s
                    WHERE question_id = %s AND paper_key = %s
                      AND syllabus_code = %s AND is_primary = 0
                """, (note, qid, pk, norm))
                changed += cur.rowcount
                continue
            cur.execute("""
                INSERT INTO question_links
                    (question_id, paper_key, syllabus_code,
                     subject_code, chapter_code, is_primary, note)
                VALUES (%s, %s, %s, %s, %s, 0, %s)
            """, (qid, pk, norm, subj, chap, note))
            changed += cur.rowcount

        conn.commit()
    except Exception as e:
        conn.rollback()
        print_colored(f"[!] _apply_also_in failed: {e}", COLORS.RED)
    finally:
        cur.close()
        conn.close()
    return changed

def map_paper_value(paper_str, level=None):
    """
    Resolve a paper string from an import file to a paper_key.

    Resolution order:
      1. Exact match against paper_key / display_name / folder_name
      2. Loose substring match, preferring the one whose syllabus level
         matches the question's level (if provided)
      3. Legacy aliases for very old import files

    Returns a paper_key, or None if nothing matches.
    """
    if not paper_str:
        return None

    raw = paper_str.strip().lower()
    from ..syllabus_config import get_papers, get_syllabi

    papers = get_papers(active_only=False)

    raw = paper_str.strip().lower()
    from ..syllabus_config import get_papers, get_syllabi

    papers = get_papers(active_only=False)

    def _norm(s):
        """Normalize for comparison: lowercase, single spaces, spaces→underscore."""
        if s is None:
            return ''
        return re.sub(r'\s+', '_', str(s).strip().lower())

    raw_norm = _norm(raw)

    # ---- 1. Exact match on key / name / folder (normalized) ----
    for p in papers:
        for candidate in (p.get('paper_key'), p.get('display_name'), p.get('folder_name')):
            if _norm(candidate) == raw_norm:
                return p['paper_key']

    # ---- 2. Substring match (raw is contained in key/name/folder) ----
    candidates = []
    for p in papers:
        for candidate in (p.get('paper_key'), p.get('display_name'), p.get('folder_name')):
            if _norm(raw) in _norm(candidate):
                candidates.append(p)
                break

    if candidates:
        # Prefer the candidate whose syllabus level matches the question level
        if level:
            level_norm = _norm(level).replace('level_', '').lstrip('l')
            syllabi = {s['id']: s for s in get_syllabi(active_only=False)}
            for c in candidates:
                sid = c.get('syllabus_id')
                if sid and sid in syllabi:
                    c_level = _norm(syllabi[sid].get('level')).replace('level_', '').lstrip('l')
                    if c_level == level_norm:
                        return c['paper_key']
        # Fall back to the first candidate only if it's unambiguous
        if len(candidates) == 1:
            return candidates[0]['paper_key']
        # Multiple candidates with no level to disambiguate: pick nothing.
        # The caller will raise ValidationError with the full list.

    # ---- 3. Legacy aliases ----
    legacy = {
        'pretest officer':  'pretest',
        'first paper':      'paper_i',
        'first paper: economics': 'paper_i',
        'second paper':     'paper_ii',
        'second paper: management': 'paper_ii',
        'third paper':      'paper_iii',
        'third paper: research methodologies, ict and banking laws & regulation': 'paper_iii',
    }
    raw_normalised = re.sub(r'\s+', ' ', raw.strip()).lower()
    return legacy.get(raw_normalised)

def _compute_marks(q_dict):
    """
    Determine the marks value for a question.

    Priority:
      1. Explicit 'marks' (accepts int or float)
      2. Sum of 'marks_breakdown' parts, if provided
      3. 'grade' (Moodle <defaultgrade>)
      4. "5+5" pattern found in notes
      5. None
    """
    # 1. Explicit marks
    marks = q_dict.get('marks')
    if marks is not None:
        try:
            val = float(marks)
            return int(val) if val.is_integer() else val
        except (ValueError, TypeError):
            pass

    # 2. Sum the breakdown, when the caller gave us one
    breakdown = q_dict.get('marks_breakdown')
    if breakdown:
        try:
            parts = re.split(r'\s*\+\s*', str(breakdown).strip())
            nums = [float(p) for p in parts if p.strip()]
            if len(nums) >= 2:
                total = sum(nums)
                return int(total) if total.is_integer() else total
        except (ValueError, TypeError):
            pass

    # 3. Grade
    grade = q_dict.get('grade')
    if grade is not None:
        try:
            val = float(grade)
            return int(val) if val.is_integer() else val
        except (ValueError, TypeError):
            pass

    # 4. "5+5" in notes
    notes = (q_dict.get('notes') or '')
    if isinstance(notes, str):
        match = re.search(
            r'(\d+(?:\.\d+)?(?:\s*\+\s*\d+(?:\.\d+)?)+)', notes)
        if match:
            parts = re.split(r'\s*\+\s*', match.group(1))
            try:
                total = sum(float(p) for p in parts)
                return int(total) if total.is_integer() else total
            except ValueError:
                pass

    return None


def _split_text_into_transcriptions(q_dict):
    """
    Return (nepali_value, english_value) for the given question dict.

    Rules:
      - If both 'nepali_transcription' and 'english_transcription' are explicitly
        provided, use them as-is.
      - Otherwise, examine 'text' (the combined field the parsers set).
        - If 'text' contains Devanagari characters, put it in Nepali.
        - Otherwise, put it in English.
      - Never duplicate the same value into both columns.
    """
    nep = q_dict.get('nepali_transcription')
    eng = q_dict.get('english_transcription')

    # If both explicitly provided, trust them.
    if nep is not None or eng is not None:
        return (nep or ''), (eng or '')

    text = q_dict.get('text') or ''
    if not text:
        return '', ''

    has_devanagari = bool(re.search(r'[\u0900-\u097F]', text))
    if has_devanagari:
        return text, ''
    return '', text

# -------------------- Table Creation --------------------
def create_tables():
    """Create unified tables if they don't exist."""
    conn = get_connection()
    cursor = conn.cursor()

    # Ensure the questions table has the new columns (they should already exist from SQL)
    # We'll just check if the columns exist and add if missing (optional)
    # But we already ran the ALTER, so we can skip. However, we can make it idempotent.

    # We'll not create qc_* tables anymore. They should be dropped after migration.

    # Ensure supporting tables exist
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS question_options (
        id INT AUTO_INCREMENT PRIMARY KEY,
        question_id INT NOT NULL,
        text LONGTEXT NOT NULL,
        fraction DECIMAL(10,2) DEFAULT 0.00,
        feedback LONGTEXT,
        display_order INT DEFAULT 0,
        FOREIGN KEY (question_id) REFERENCES questions(id) ON DELETE CASCADE
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS question_matching_pairs (
        id INT AUTO_INCREMENT PRIMARY KEY,
        question_id INT NOT NULL,
        subquestion LONGTEXT NOT NULL,
        answer LONGTEXT NOT NULL,
        display_order INT DEFAULT 0,
        FOREIGN KEY (question_id) REFERENCES questions(id) ON DELETE CASCADE
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS question_hints (
        id INT AUTO_INCREMENT PRIMARY KEY,
        question_id INT NOT NULL,
        hint_text LONGTEXT NOT NULL,
        clear_incorrect BOOLEAN DEFAULT FALSE,
        show_num_correct BOOLEAN DEFAULT FALSE,
        hint_number INT NOT NULL,
        FOREIGN KEY (question_id) REFERENCES questions(id) ON DELETE CASCADE
    );
    """)

    conn.commit()
    cursor.close()
    conn.close()
    print_colored("[✓] Converter database tables ready (unified).", COLORS.GREEN)

# -------------------- Insert / Update / Delete --------------------
def insert_question(q_dict, source=None, force=False):
    from ..question_bank import (
        add_question, check_duplicate, update_question,
        get_or_create_passage,
    )

    # Resolve passage first.
    # Preferred: _passage_text (deduped via content hash; TXT/JSON/XML path).
    # Fallback: numeric passage_id from a CSV restore — trusting it points
    # at a passage row that exists in this DB.
    passage_id = None
    if q_dict.get('_passage_text'):
        passage_id = get_or_create_passage(q_dict['_passage_text'])
    elif q_dict.get('passage_id'):
        try:
            passage_id = int(q_dict['passage_id'])
        except (ValueError, TypeError):
            passage_id = None

    def clean_value(val):
        if val is None:
            return None
        if isinstance(val, str):
            val = val.strip()
            return val if val != '' else None
        return val

    # Extract and clean all fields
    date = clean_value(q_dict.get('question_date'))
    institution = clean_value(q_dict.get('institution'))
    institution_abbr = clean_value(q_dict.get('institution_abbr'))
    level = clean_value(q_dict.get('level'))
    paper = map_paper_value(
        clean_value(q_dict.get('paper')),
        level=clean_value(q_dict.get('level')),
    )
    from ..syllabus_config import get_papers
    if q_dict.get('paper') and not paper:
        valid = [p['paper_key'] for p in get_papers(active_only=False)]
        raise ValidationError(
            f"Unknown paper value: {q_dict['paper']!r}. "
            f"Valid keys: {valid}. Fix the source file or add the paper via Syllabus Setup."
        )
    alias_val = clean_value(q_dict.get('alias'))
    group = clean_value(q_dict.get('group'))
    subject_val = clean_value(q_dict.get('subject')) or ''
    chapter_val = clean_value(q_dict.get('chapter')) or ''
    syll_code_val = clean_value(q_dict.get('syllabus_code'))

    # Auto-detect institution, level, alias, subject, chapter, and group from paper + syllabus_code
    if paper:
        from ..question_bank import detect_syllabus_defaults
        syl_def = detect_syllabus_defaults(paper, syll_code_val)
        if not institution and syl_def['institution']:
            institution = syl_def['institution']
        if not institution_abbr and syl_def['institution_abbr']:
            institution_abbr = syl_def['institution_abbr']
        if not level and syl_def['level']:
            level = syl_def['level']
        if not alias_val and syl_def['alias']:
            alias_val = syl_def['alias']
        if syll_code_val:
            if syl_def['syllabus_code']:
                syll_code_val = syl_def['syllabus_code']
            if syl_def['subject'] and not subject_val:
                subject_val = syl_def['subject']
            if syl_def['chapter'] and not chapter_val:
                chapter_val = syl_def['chapter']
            group = syl_def['group'] or group or None

    # If no group is provided in the import file, auto-lookup from the syllabus!
    if not group and paper and syll_code_val:
        subj_code = str(syll_code_val).split('.')[0].zfill(2)
        conn_g = get_connection()
        cur_g = conn_g.cursor()
        cur_g.execute("SELECT `group` FROM subjects WHERE paper = %s AND chapter = %s", (paper, subj_code))
        row_g = cur_g.fetchone()
        if row_g and row_g[0]:
            group = row_g[0]
        cur_g.close()
        conn_g.close()

    qno = q_dict.get('question_no')
    if qno is not None and str(qno).strip():
        question_number = str(qno).strip().zfill(2)
    else:
        question_number = None

    # Check duplicate
    dup_id = check_duplicate(date, institution, level, paper, group, question_number)
    if dup_id:
        if force:
            # Build keyword arguments for update
            nep_val, eng_val = _split_text_into_transcriptions(q_dict)
            update_kwargs = {
                'institution': institution,
                'institution_abbr': institution_abbr,
                'subject': subject_val,
                'paper': paper,
                'group': group,
                'marks': _compute_marks(q_dict),
                'marks_breakdown': q_dict.get('marks_breakdown'),
                'penalty': q_dict.get('penalty', 0),
                'chapter': chapter_val,
                'question_number': question_number,
                'nepali_transcription': nep_val,
                'english_transcription': eng_val,
                'level': level,
                'notes': q_dict.get('notes'),
                'options': q_dict.get('options'),
                'pairs': q_dict.get('pairs'),
                'hints': q_dict.get('hints'),
                'general_feedback': q_dict.get('general_feedback'),
                'fraction_correct': q_dict.get('fraction_correct', 100),
                'fraction_wrong': q_dict.get('fraction_wrong', -20),
                'shuffle_answers': q_dict.get('shuffle_answers', True),
                'show_num_correct': q_dict.get('show_num_correct', False),
                'correct_feedback': q_dict.get('correct_feedback'),
                'partially_correct_feedback': q_dict.get('partially_correct_feedback'),
                'incorrect_feedback': q_dict.get('incorrect_feedback'),
                'response_lines': q_dict.get('lines', 15),
                'attachments': q_dict.get('attachments', 0),
                'filetypes': q_dict.get('filetypes', '.doc,.docx,.pdf,.png,.jpg,.jpeg'),
                'maxbytes': q_dict.get('maxbytes', 2097152),
                'grader_info': q_dict.get('grader_info'),
                'syllabus_code': syll_code_val,
                'type': q_dict.get('type', 'essay'),
                'feedback_true': q_dict.get('feedback_true'),
                'feedback_false': q_dict.get('feedback_false'),
                'exam_type': q_dict.get('exam_type', 'open'),
                'alias': alias_val,
                'source': (q_dict.get('source') or source),
                'passage_id': passage_id,
            }
            # Remove None values so defaults are used — EXCEPT for
            # passage_id, where None is a meaningful "clear it" signal.
            _SENTINEL_NONE_OK = {'passage_id'}
            update_kwargs = {
                k: v for k, v in update_kwargs.items()
                if v is not None or k in _SENTINEL_NONE_OK
            }

            # Strip child lists only when they're literally None.
            # An empty list means "the source has none of these" — that
            # is meaningful (e.g. MCQ → essay transition) and must be
            # passed through so the old rows get wiped.
            for _k in ('options', 'pairs', 'hints'):
                if _k in update_kwargs and update_kwargs[_k] is None:
                    del update_kwargs[_k]

            result = update_question(dup_id, **update_kwargs)
            links_changed = _apply_also_in(dup_id, q_dict.get('also_in'))

            if result == 'updated':
                return 'updated', dup_id
            elif result == 'no_change':
                # If links changed (added, removed, or note-updated),
                # that still counts as a change worth reporting.
                if links_changed > 0:
                    return 'updated', dup_id
                return 'unchanged', dup_id
            else:
                raise Exception(f"Update failed: {result}")
        else:
            raise DuplicateQuestionError(
                f"Question already exists with ID {dup_id} for {date} {institution} {level} {paper} {group} Q{question_number}"
            )

    # No duplicate – insert new
    nep_val, eng_val = _split_text_into_transcriptions(q_dict)
    qid = add_question(
        exam_type=q_dict.get('exam_type', 'open'),
        alias=alias_val,
        date=date,
        institution=institution,
        institution_abbr=institution_abbr,
        subject=subject_val,
        paper=paper,
        group=group,
        marks=_compute_marks(q_dict),
        marks_breakdown=q_dict.get('marks_breakdown'),
        penalty=q_dict.get('penalty', 0),
        chapter=chapter_val,
        question_number=question_number,
        nepali=nep_val,
        english=eng_val,
        level=level,
        notes=q_dict.get('notes'),
        force=True,
        options=q_dict.get('options'),
        pairs=q_dict.get('pairs'),
        hints=q_dict.get('hints'),
        general_feedback=q_dict.get('general_feedback'),
        fraction_correct=q_dict.get('fraction_correct', 100),
        fraction_wrong=q_dict.get('fraction_wrong', -20),
        shuffle_answers=q_dict.get('shuffle_answers', True),
        show_num_correct=q_dict.get('show_num_correct', False),
        correct_feedback=q_dict.get('correct_feedback'),
        partially_correct_feedback=q_dict.get('partially_correct_feedback'),
        incorrect_feedback=q_dict.get('incorrect_feedback'),
        response_lines=q_dict.get('lines', 15),
        attachments=q_dict.get('attachments', 0),
        filetypes=q_dict.get('filetypes', '.doc,.docx,.pdf,.png,.jpg,.jpeg'),
        maxbytes=q_dict.get('maxbytes', 2097152),
        grader_info=q_dict.get('grader_info'),
        syllabus_code=syll_code_val,
        q_type=q_dict.get('type', 'essay'),
        feedback_true=q_dict.get('feedback_true'),
        feedback_false=q_dict.get('feedback_false'),
        source=(q_dict.get('source') or source),
        passage_id=passage_id,
    )
    _apply_also_in(qid, q_dict.get('also_in'))
    return 'inserted', qid

def _convert_to_db_fields(q_dict):
    """Map converter dict keys to database column names."""
    return {
        'question_date': q_dict.get('question_date'),
        'institution': q_dict.get('institution'),
        'level': q_dict.get('level'),
        'alias': q_dict.get('alias'),
        'paper': q_dict.get('paper'),
        'group': q_dict.get('group'),
        'subject': q_dict.get('subject'),
        'marks': q_dict.get('marks'),
        'marks_breakdown': q_dict.get('marks_breakdown'),
        'chapter': q_dict.get('chapter'),
        'syllabus_code': q_dict.get('syllabus_code'),
        'question_number': str(q_dict.get('question_no', '')).zfill(2),
        'nepali_transcription': q_dict.get('nepali_transcription') or q_dict.get('text'),
        'english_transcription': q_dict.get('english_transcription') or q_dict.get('english'),
        'notes': q_dict.get('notes'),
        'general_feedback': q_dict.get('general_feedback'),
        'fraction_correct': q_dict.get('fraction_correct', 100),
        'fraction_wrong': q_dict.get('fraction_wrong', -20),
        'shuffle_answers': q_dict.get('shuffle_answers', True),
        'show_num_correct': q_dict.get('show_num_correct', False),
        'correct_feedback': q_dict.get('correct_feedback'),
        'partially_correct_feedback': q_dict.get('partially_correct_feedback'),
        'incorrect_feedback': q_dict.get('incorrect_feedback'),
        'feedback_true': q_dict.get('feedback_true'),
        'feedback_false': q_dict.get('feedback_false'),
        'response_lines': q_dict.get('lines', 15),
        'attachments': q_dict.get('attachments', 0),
        'filetypes': q_dict.get('filetypes', '.doc,.docx,.pdf,.png,.jpg,.jpeg'),
        'maxbytes': q_dict.get('maxbytes', 2097152),
        'grader_info': q_dict.get('grader_info'),
        'penalty': q_dict.get('penalty', 0),
        'type': q_dict.get('type', 'essay'),
        'exam_type': q_dict.get('exam_type') or 'open',
        'source': q_dict.get('source'),
    }

def update_question(qid, **kwargs):
    from ..question_bank import update_question as update_q
    """
    Update an existing question in the unified database.
    Expects qid (the question ID) and any fields to update.
    Automatically replaces options, pairs, and hints if provided.
    """
    # Extract related data from kwargs
    options = kwargs.pop('options', None)
    pairs = kwargs.pop('pairs', None)
    hints = kwargs.pop('hints', None)

    # Call the question_bank update function
    return update_q(qid,
                    options=options,
                    pairs=pairs,
                    hints=hints,
                    **kwargs)  # pass all other fields (text, grade, etc.)

def delete_question(qid):
    """Delete a question (cascade will remove dependent rows)."""
    from ..question_bank import delete_question as delete_q
    return delete_q(qid)

# -------------------- Get Questions --------------------
def _parse_multi(raw):
    """
    Parse 'a,b,!c,d..e,!f..g' into a list of items with negation flags.

    Returns tuples:
      ('eq',       val)
      ('between',  lo, hi)
      ('neq',      val)
      ('nbetween', lo, hi)

    A leading '!' marks exclusion. Both '..' and '...' work for ranges.
    """
    items = []
    for part in str(raw).split(','):
        part = part.strip()
        if not part:
            continue
        negate = part.startswith('!')
        if negate:
            part = part[1:].strip()
            if not part:
                continue
        # Normalise '...' → '..' so range parsing is uniform
        part = part.replace('...', '..')
        if '..' in part:
            lo, _, hi = part.partition('..')
            items.append(('nbetween' if negate else 'between',
                          lo.strip(), hi.strip()))
        else:
            items.append(('neq' if negate else 'eq', part))
    return items


def _multi_eq_clause(col, raw, params):
    """
    Build a clause from a comma/range string with optional '!' negation.

    Mixed example: 'a,b,!c..d'
      → (col = a OR col = b) AND NOT (col BETWEEN c AND d)
    Pure exclusions: '!a'
      → NOT (col = a)
    """
    include_parts = []
    exclude_parts = []
    for it in _parse_multi(raw):
        kind = it[0]
        if kind == 'eq':
            include_parts.append(f"{col} = %s")
            params.append(it[1])
        elif kind == 'neq':
            exclude_parts.append(f"{col} = %s")
            params.append(it[1])
        elif kind == 'between':
            include_parts.append(f"{col} BETWEEN %s AND %s")
            params.extend([it[1], it[2]])
        elif kind == 'nbetween':
            exclude_parts.append(f"{col} BETWEEN %s AND %s")
            params.extend([it[1], it[2]])

    parts = []
    if include_parts:
        parts.append("(" + " OR ".join(include_parts) + ")")
    if exclude_parts:
        parts.append("NOT (" + " OR ".join(exclude_parts) + ")")
    return " AND ".join(parts) if parts else "1=1"


def _multi_like_clause(col, raw, params, prefix=True):
    """Same as _multi_eq_clause but LIKE-based (prefix or substring)."""
    include_parts = []
    exclude_parts = []
    for it in _parse_multi(raw):
        kind = it[0]
        if kind == 'eq':
            include_parts.append(f"{col} LIKE %s")
            params.append(f"{it[1]}%" if prefix else f"%{it[1]}%")
        elif kind == 'neq':
            exclude_parts.append(f"{col} LIKE %s")
            params.append(f"{it[1]}%" if prefix else f"%{it[1]}%")
        elif kind == 'between':
            include_parts.append(f"{col} BETWEEN %s AND %s")
            params.extend([it[1], it[2]])
        elif kind == 'nbetween':
            exclude_parts.append(f"{col} BETWEEN %s AND %s")
            params.extend([it[1], it[2]])

    parts = []
    if include_parts:
        parts.append("(" + " OR ".join(include_parts) + ")")
    if exclude_parts:
        parts.append("NOT (" + " OR ".join(exclude_parts) + ")")
    return " AND ".join(parts) if parts else "1=1"


def _build_question_where(filters):
    """
    Build (where_sql, params) for the given filter dict.
    Used by both get_questions() and count_questions() so the WHERE
    logic lives in one place.
    """
    if not filters:
        return "", []

    clauses = []
    params = []

    # --- ID include/exclude ---
    if filters.get('id_list'):
        ids = list(filters['id_list'])
        placeholders = ','.join(['%s'] * len(ids))
        clauses.append(f"q.id IN ({placeholders})")
        params.extend(ids)
    if filters.get('id_exclude'):
        ids = list(filters['id_exclude'])
        placeholders = ','.join(['%s'] * len(ids))
        clauses.append(f"q.id NOT IN ({placeholders})")
        params.extend(ids)

    # --- Date: exact / list / range ---
    # Compare only the date part (first 10 chars, whitespace stripped).
    # This matches rows stored as bare 'YYYY-MM-DD' AND rows that carry
    # a time component ('YYYY-MM-DD HH:MM:SS') or stray whitespace.
    # --- Date: exact / list / range ---
    if filters.get('date'):
        clauses.append(_multi_eq_clause(
            'LEFT(TRIM(q.question_date), 10)', filters['date'], params))

    # --- Paper: list, link-aware, negation-aware ---
    if filters.get('paper'):
        include_parts = []
        exclude_parts = []
        for it in _parse_multi(filters['paper']):
            if it[0] not in ('eq', 'neq'):
                continue
            frag = ("(q.paper = %s OR q.id IN "
                    "(SELECT question_id FROM question_links "
                    "WHERE paper_key = %s))")
            params.extend([it[1], it[1]])
            if it[0] == 'eq':
                include_parts.append(frag)
            else:
                exclude_parts.append(frag)
        parts = []
        if include_parts:
            parts.append("(" + " OR ".join(include_parts) + ")")
        if exclude_parts:
            parts.append("NOT (" + " OR ".join(exclude_parts) + ")")
        if parts:
            clauses.append(" AND ".join(parts))

    # --- Type: list ---
    if filters.get('type'):
        clauses.append(_multi_eq_clause('q.type', filters['type'], params))

    # --- Institution / Subject: prefix match on full name or abbreviation, list OK ---
    if filters.get('institution'):
        inst_inc, inst_exc = [], []
        for it in _parse_multi(filters['institution']):
            if it[0] not in ('eq', 'neq'):
                continue
            frag = "(q.institution LIKE %s OR q.institution_abbr LIKE %s)"
            params.extend([f"{it[1]}%", f"{it[1]}%"])
            (inst_inc if it[0] == 'eq' else inst_exc).append(frag)
        inst_parts = []
        if inst_inc:
            inst_parts.append("(" + " OR ".join(inst_inc) + ")")
        if inst_exc:
            inst_parts.append("NOT (" + " OR ".join(inst_exc) + ")")
        if inst_parts:
            clauses.append(" AND ".join(inst_parts))
    if filters.get('subject'):
        clauses.append(_multi_like_clause('q.subject',
                                          filters['subject'],
                                          params, prefix=True))

    # --- Level / Group: prefix match, list OK ---
    if filters.get('level'):
        clauses.append(_multi_like_clause('q.level',
                                          filters['level'],
                                          params, prefix=True))
    if filters.get('group'):
        clauses.append(_multi_like_clause('q.`group`',
                                          filters['group'],
                                          params, prefix=True))

    # --- LIKE substring matches (support `*` = has value, `-` = empty/null) ---
    if filters.get('alias'):
        v = filters['alias']
        if v == '*':
            clauses.append("q.alias IS NOT NULL AND q.alias != ''")
        elif v == '-':
            clauses.append("(q.alias IS NULL OR q.alias = '')")
        else:
            clauses.append("q.alias LIKE %s")
            params.append(f"%{v}%")
    if filters.get('chapter'):
        v = filters['chapter']
        if v == '*':
            clauses.append("q.chapter IS NOT NULL AND q.chapter != ''")
        elif v == '-':
            clauses.append("(q.chapter IS NULL OR q.chapter = '')")
        else:
            clauses.append("LOWER(q.chapter) LIKE LOWER(%s)")
            params.append(f"%{v}%")

    # --- Legacy keys kept for backward compatibility ---
    if filters.get('source'):
        clauses.append(_multi_eq_clause('q.source', filters['source'], params))
    if filters.get('group_name'):
        clauses.append("q.`group` = %s")
        params.append(filters['group_name'])
    if filters.get('question_nos'):
        placeholders = ','.join(['%s'] * len(filters['question_nos']))
        clauses.append(f"q.question_number IN ({placeholders})")
        params.extend(filters['question_nos'])

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where_sql, params


def count_questions(filters=None):
    """
    Return the count of questions matching the filters — no row fetching.
    This is what the interactive filter menu uses to show live counts.
    """
    where, params = _build_question_where(filters)
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(f"SELECT COUNT(*) FROM questions q {where}", params)
    n = cursor.fetchone()[0]
    cursor.close()
    conn.close()
    return n


def get_questions(filters=None):
    """
    Fetch questions from the unified `questions` table,
    including options, matching pairs, and hints.
    Returns a list of question dicts in the converter's internal format.
    Only rows matching the filters are fetched.
    """
    where, params = _build_question_where(filters)
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)

    sql = f"SELECT q.* FROM questions q {where}"
    sql += " ORDER BY q.question_date DESC, q.question_number ASC"
    cursor.execute(sql, params)
    rows = cursor.fetchall()

    questions = []
    for row in rows:
        qid = row['id']

        # ----- EXTRACT NEPALI AND ENGLISH -----
        nep = row.get('nepali_transcription', '') or ''
        eng = row.get('english_transcription', '') or ''
        combined = f"{nep} ({eng})" if nep and eng else (nep or eng)

        # Build the question dict in converter format
        q = {
            'id': qid,
            'question_no': row.get('question_number', ''),
            'text': combined,                     # for human-readable exports
            'nepali_transcription': nep,          # for JSON/backup
            'english_transcription': eng,         # for JSON/backup
            'type': row.get('type', 'essay'),  # default – will be overridden if options/pairs exist
            'general_feedback': row.get('general_feedback') or '',
            'grade': row.get('marks') or 1,
            'penalty': row.get('penalty') or 0,
            'fraction_correct': row.get('fraction_correct', 100),
            'fraction_wrong': row.get('fraction_wrong', -20),
            'shuffle_answers': row.get('shuffle_answers', True),
            'show_num_correct': row.get('show_num_correct', False),
            'correct_feedback': row.get('correct_feedback') or '',
            'partially_correct_feedback': row.get('partially_correct_feedback') or '',
            'incorrect_feedback': row.get('incorrect_feedback') or '',
            'group': row.get('group') or '',
            'options': [],
            'pairs': [],
            'hints': [],
            'also_in': row.get('also_in'),
            'institution': row.get('institution') or '',
            'institution_abbr': row.get('institution_abbr') or '',
            'level': row.get('level') or '',
            'alias': row.get('alias'),
            'paper': row.get('paper') or '',
            'subject': row.get('subject') or '',
            'date': row.get('question_date') or '',
            'chapter': row.get('chapter') or '',
            'marks': row.get('marks'),
            'marks_breakdown': row.get('marks_breakdown') or '',
            'notes': row.get('notes') or '',
            'source': row.get('source') or '',
            'exam_type': row.get('exam_type') or 'open',
            'syllabus_code': row.get('syllabus_code') or '',
            'passage_id':    row.get('passage_id'),
            'feedback_true': row.get('feedback_true') or '',
            'feedback_false': row.get('feedback_false') or '',
            'grader_info':   row.get('grader_info') or '',
            'lines':         row.get('response_lines', 15),
            'attachments':   row.get('attachments', 0),
            'filetypes':     row.get('filetypes', '.doc,.docx,.pdf,.png,.jpg,.jpeg'),
            'maxbytes':      row.get('maxbytes', 2097152),
        }

        # Fetch options
        cursor.execute("SELECT * FROM question_options WHERE question_id = %s ORDER BY display_order", (qid,))
        opts = cursor.fetchall()
        for opt in opts:
            q['options'].append({
                'text': opt['text'],
                'fraction': float(opt['fraction']),
                'feedback': opt['feedback'] or '',
                'correct': float(opt['fraction']) > 0
            })
        if q['options']:
            q['type'] = 'multichoice'  # if options exist, it's MCQ or truefalse

        # Fetch matching pairs
        cursor.execute("SELECT * FROM question_matching_pairs WHERE question_id = %s ORDER BY display_order", (qid,))
        pairs = cursor.fetchall()
        for pair in pairs:
            q['pairs'].append({
                'subquestion': pair['subquestion'],
                'answer': pair['answer']
            })
        if q['pairs']:
            q['type'] = 'matching'

        # Fetch hints
        cursor.execute("SELECT * FROM question_hints WHERE question_id = %s ORDER BY hint_number", (qid,))
        hints = cursor.fetchall()
        for hint in hints:
            q['hints'].append({
                'text': hint['hint_text'],
                'clear_incorrect': bool(hint['clear_incorrect']),
                'show_num_correct': bool(hint['show_num_correct'])
            })

        # If still 'essay' but no options/pairs, keep as essay
        if q['type'] == 'essay' and not q['options'] and not q['pairs']:
            q['type'] = 'essay'

        # Cross-syllabus links (non-primary only; primary is already in `paper`)
        cursor.execute("""
            SELECT paper_key, syllabus_code, note
            FROM question_links
            WHERE question_id = %s AND is_primary = 0
            ORDER BY id
        """, (qid,))
        q['also_in'] = [
            {'paper_key': r['paper_key'],
             'code':      r['syllabus_code'],
             'note':      r.get('note')}
            for r in cursor.fetchall()
        ]

        questions.append(q)

    cursor.close()
    conn.close()
    return questions

# -------------------- High‑level Import/Export --------------------
def import_from_file(file_path, format, source=None, args=None):
    if args is None:
        args = SimpleNamespace(verbose=False, bypass_duplicate=False, bypass_option=False, questions=None)

    log(f"📂 Importing from {file_path} (format: {format})", "INFO", args.verbose)

    start_time = time.time()

    # Parse questions
    if format == 'txt':
        questions, bypass_used, skipped_lines = parse_text_file(file_path, args)
    elif format == 'xml':
        questions = xml_to_questions(file_path, args.verbose)
    elif format == 'json':
        questions = json_to_questions(file_path, args.verbose)
    else:
        raise ValueError(f"Unsupported import format: {format}")

    # --- Sort by date (oldest first) so DB ids follow chronology ---
    # Questions with no date fall to the end, keeping their file order.
    def _date_sort_key(q):
        d = (q.get('question_date') or '').strip()
        return (d == '', d)   # non-empty dates first, then empty

    questions.sort(key=_date_sort_key)

    # --- Apply question filter if specified ---
    if args.questions:
        original_count = len(questions)
        questions = filter_questions(questions, args.questions, args.verbose)
        filtered_out = original_count - len(questions)
        if args.verbose and filtered_out > 0:
            log(f"Filtered out {filtered_out} questions, keeping {len(questions)}", "INFO", args.verbose)

    total = len(questions)
    if total == 0:
        print_colored("⚠️  No questions found in the file.", COLORS.YELLOW)
        return 0, []

    # Count types
    type_counts = Counter(q.get('type', 'essay') for q in questions)

    count = 0      # inserted
    updated = 0
    unchanged = 0
    skipped = 0
    errors = []

    for idx, q in enumerate(questions, 1):
        q_no = q.get('question_no', '?')

        # ---- Verbose duplicate check info (restored) ----
        if args.verbose:
            _dbg_inst = q.get('institution')
            _dbg_lvl = q.get('level')
            _raw_paper = str(q.get('paper')).strip() if q.get('paper') is not None else None
            _raw_lvl = str(_dbg_lvl).strip() if _dbg_lvl is not None else None
            _dbg_paper = map_paper_value(_raw_paper or None, level=_raw_lvl or None) or q.get('paper')
            _dbg_grp = q.get('group')
            if _dbg_paper and (not _dbg_inst or not _dbg_lvl or not _dbg_grp):
                try:
                    from ..question_bank import detect_syllabus_defaults
                    _raw_code = str(q.get('syllabus_code')).strip() if q.get('syllabus_code') is not None else None
                    _syl = detect_syllabus_defaults(_dbg_paper, _raw_code or None)
                    _dbg_inst = _dbg_inst or _syl.get('institution')
                    _dbg_lvl = _dbg_lvl or _syl.get('level')
                    _dbg_grp = _dbg_grp or _syl.get('group')
                except Exception:
                    pass
            dup_info = (
                f"date={q.get('question_date')}, "
                f"institution={_dbg_inst}, "
                f"level={_dbg_lvl}, "
                f"paper={_dbg_paper}, "
                f"group={_dbg_grp}, "
                f"qno={q_no}"
            )
            print(f"[DEBUG] Checking duplicate: {dup_info}")

        try:
            status, qid = insert_question(q, source=source, force=args.bypass_duplicate)
            if status == 'inserted':
                count += 1
                if args.verbose:
                    print(f"    {C.GREEN}✅ Inserted (ID: {qid}){C.RESET}")
            elif status == 'updated':
                updated += 1
                if args.verbose:
                    print(f"    {C.BLUE}🔄 Updated (ID: {qid}){C.RESET}")
            elif status == 'unchanged':
                unchanged += 1
                if args.verbose:
                    print(f"    {C.CYAN}🔁 Unchanged (ID: {qid}){C.RESET}")
        except DuplicateQuestionError as e:
            skipped += 1
            if args.verbose:
                print(f"    {C.YELLOW}⏭️  Skipped duplicate: {e}{C.RESET}")
        except Exception as e:
            errors.append(str(e))
            if args.verbose:
                print(f"    {C.RED}❌ Error: {e}{C.RESET}")

    elapsed = time.time() - start_time

    # ---- Summary ----
    print("\n" + "═" * 60)
    print_colored("  📋 IMPORT SUMMARY", COLORS.CYAN, bold=True)
    print("═" * 60)
    print(f"  {COLORS.GREEN}✅ Inserted   : {count}{COLORS.RESET}")
    print(f"  {COLORS.BLUE}🔄 Updated    : {updated}{COLORS.RESET}")
    print(f"  {COLORS.CYAN}🔁 Unchanged  : {unchanged}{COLORS.RESET}")   # <-- new
    print(f"  {COLORS.YELLOW}⏭️  Skipped    : {skipped}{COLORS.RESET}")
    if errors:
        print(f"  {COLORS.RED}❌ Errors     : {len(errors)}{COLORS.RESET}")
    else:
        print(f"  {COLORS.GREEN}❌ Errors     : 0{COLORS.RESET}")
    print(f"  ⏱️  Time       : {elapsed:.2f}s")
    total_processed = count + updated + unchanged + skipped
    if total_processed > 0:
        success_rate = (count + updated + unchanged) / total_processed * 100
        print(f"  📊 Success rate: {success_rate:.1f}%")
    else:
        print("  📊 Success rate: N/A")
    print("═" * 60)

    # ---- Final user-friendly message ----
    if count == 0 and updated == 0 and unchanged == 0 and skipped == 0 and not errors:
        print_colored("[i] No questions were processed.", COLORS.YELLOW)
    elif count == 0 and updated == 0 and skipped == 0 and errors == 0 and unchanged > 0:
        print_colored("[i] All questions are already up‑to‑date. Nothing new to insert or update.", COLORS.BLUE)
    elif count == 0 and updated == 0 and skipped == 0 and errors == 0:
        print_colored("[i] No changes were made.", COLORS.YELLOW)
    else:
        if count > 0:
            print_colored(f"[✓] Inserted {count} new question{'s' if count != 1 else ''}.", COLORS.GREEN)
        if updated > 0:
            print_colored(f"[✓] Updated {updated} existing question{'s' if updated != 1 else ''}.", COLORS.BLUE)
        if unchanged > 0:
            print_colored(f"[i] {unchanged} question{'s' if unchanged != 1 else ''} were unchanged.", COLORS.CYAN)
        if skipped > 0:
            print_colored(f"[!] Skipped {skipped} duplicate question{'s' if skipped != 1 else ''}.", COLORS.YELLOW)
        if errors:
            print_colored(f"[!] {len(errors)} error{'s' if len(errors) != 1 else ''} occurred.", COLORS.RED)

    if args.verbose and errors:
        print_colored(f"\n  First 5 errors:", COLORS.YELLOW)
        for e in errors[:5]:
            print(f"    {e}")
        if len(errors) > 5:
            print(f"    ... and {len(errors)-5} more")

    return count, errors

def export_to_file(questions, output_file, format, args=None):
    if args is None:
        args = type('Args', (), {'verbose': False})()
    import time
    start_time = time.time()
    log(f"📤 Exporting {len(questions)} questions to {output_file} (format: {format})", "INFO", args.verbose)

    total = len(questions)
    # Count types
    from collections import Counter
    type_counts = Counter(q.get('type', 'essay') for q in questions)
    if args.verbose:
        print_colored(f"   Types: {', '.join(f'{k}: {v}' for k, v in type_counts.items())}", COLORS.BLUE)

    # Perform export
    if format == 'xml':
        from .xml_handler import create_moodle_xml
        create_moodle_xml(questions, output_file, args.verbose)
    elif format == 'json':
        from .json_handler import create_json_output
        create_json_output(questions, output_file, args.verbose)
    elif format == 'html':
        from .html_output import create_html_output
        create_html_output(questions, output_file, args.verbose)
    elif format == 'txt':
        from .text_output import create_text_output
        create_text_output(questions, output_file, args.verbose)
    else:
        raise ValueError(f"Unsupported export format: {format}")

    elapsed = time.time() - start_time
    # ---- Summary (unchanged) ----
    print("\n" + "═" * 60)
    print_colored("  📤 EXPORT SUMMARY", COLORS.CYAN, bold=True)
    print("═" * 60)
    print(f"  📁 Output file: {output_file}")
    print(f"  📊 Questions  : {len(questions)}")
    print(f"  🏷️  Format     : {format}")
    print(f"  ⏱️  Time       : {elapsed:.2f}s")
    print("═" * 60)
