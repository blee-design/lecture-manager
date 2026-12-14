import re
import sys
import os
import hashlib
from bs4 import BeautifulSoup, NavigableString, Tag
from tabulate import tabulate
import html2text
from decimal import Decimal
from .constants import DISPLAY_SEPARATOR

_DEFAULT_ROOT_DIR = os.path.expanduser("~/foxCloud/office/RootData")
_DEFAULT_TRASH_DIR = os.path.expanduser("~/.lecture_trash")
_DEFAULT_DOWNLOAD_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'downloads',
)

ROOT_DIR = _DEFAULT_ROOT_DIR
TRASH_DIR = _DEFAULT_TRASH_DIR
DOWNLOAD_DIR = _DEFAULT_DOWNLOAD_DIR


# ANSI color codes
class COLORS:
    HEADER = '\033[95m'
    BLUE = '\033[94m'
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    MAGENTA = '\033[95m'
    BOLD = '\033[1m'
    UNDERLINE = '\033[4m'
    END = '\033[0m'
    WHITE = '\033[97m'
    RESET = '\033[0m'

# Map color names to codes for convenience
COLOR_MAP = {
    'header': COLORS.HEADER,
    'blue': COLORS.BLUE,
    'cyan': COLORS.CYAN,
    'green': COLORS.GREEN,
    'yellow': COLORS.YELLOW,
    'red': COLORS.RED,
    'magenta': COLORS.MAGENTA,
    'bold': COLORS.BOLD,
    'underline': COLORS.UNDERLINE,
    'white': COLORS.WHITE
}

# ---------------------------------------------------------------------------
#  Export / import directory management
# ---------------------------------------------------------------------------
# Code-repo root (parent of the lecture_manager package)
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPORTS_ROOT = os.path.join(PROJECT_ROOT, 'exports')

_DEFAULT_EXPORTS_ROOT = EXPORTS_ROOT
_DEFAULT_BACKUPS_DIR = os.path.join(PROJECT_ROOT, 'backups')

_EXPORT_CATEGORIES = {
    'questions':       os.path.join(EXPORTS_ROOT, 'questions'),
    'lectures':        os.path.join(EXPORTS_ROOT, 'lectures'),
    'facebook':        os.path.join(EXPORTS_ROOT, 'facebook'),
    'syllabus':        os.path.join(EXPORTS_ROOT, 'syllabus'),
    'exams':           os.path.join(EXPORTS_ROOT, 'exams'),
    'pomodoro':        os.path.join(EXPORTS_ROOT, 'pomodoro'),
    'study_timetable': os.path.join(EXPORTS_ROOT, 'study_timetable'),
}


def _cfg_path(key, default_path):
    try:
        from .app_config import get_setting
        val = (get_setting(key, "") or "").strip()
        return os.path.expanduser(val) if val else default_path
    except Exception:
        return default_path


def get_root_dir():
    return _cfg_path("root_dir", _DEFAULT_ROOT_DIR)


def get_trash_dir():
    return _cfg_path("trash_dir", _DEFAULT_TRASH_DIR)


def get_download_dir():
    return _cfg_path("download_dir", _DEFAULT_DOWNLOAD_DIR)


def get_exports_root():
    return _cfg_path("exports_dir", _DEFAULT_EXPORTS_ROOT)


def get_backups_dir():
    return _cfg_path("backups_dir", _DEFAULT_BACKUPS_DIR)


def get_export_dir(category='questions'):
    default_dir = os.path.join(get_exports_root(), category)
    return _cfg_path(f"exports_{category}_dir", default_dir)


def refresh_paths():
    """Sync module-level path constants from app_config."""
    global ROOT_DIR, TRASH_DIR, DOWNLOAD_DIR, EXPORTS_ROOT
    ROOT_DIR = get_root_dir()
    TRASH_DIR = get_trash_dir()
    DOWNLOAD_DIR = get_download_dir()
    EXPORTS_ROOT = get_exports_root()
    for cat in list(_EXPORT_CATEGORIES.keys()):
        _EXPORT_CATEGORIES[cat] = get_export_dir(cat)


def resolve_export_path(filename, category='questions'):
    """
    Turn a possibly-bare filename into a full path under exports/<category>/.
    Creates the directory if needed. Absolute paths and paths containing a
    directory separator are returned unchanged.
    """
    if not filename:
        return filename
    if os.path.isabs(filename) or os.sep in filename or '/' in filename:
        return filename
    folder = _EXPORT_CATEGORIES.get(category, _EXPORT_CATEGORIES['questions'])
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, filename)


def resolve_import_path(filename, category='questions'):
    """
    Look up a possibly-bare filename: try exports/<category>/ first, then
    CWD. Returns a full path (may not exist — caller reports the error).
    """
    if not filename:
        return filename
    if os.path.isabs(filename) or os.sep in filename or '/' in filename:
        return filename
    folder = _EXPORT_CATEGORIES.get(category, _EXPORT_CATEGORIES['questions'])
    candidate = os.path.join(folder, filename)
    if os.path.exists(candidate):
        return candidate
    if os.path.exists(filename):
        return filename
    return candidate   # nothing exists — caller reports "not found: <this path>"


def export_default_hint(category, filename):
    """Return a display path like 'exports/questions/foo.csv' for prompts."""
    folder = _EXPORT_CATEGORIES.get(category, _EXPORT_CATEGORIES['questions'])
    return os.path.relpath(os.path.join(folder, filename), PROJECT_ROOT)

# ---------- HTML → terminal rendering ----------
def _wrap_inline(node, ctx, open_code, close_code):
    """Wrap the rendered children of an inline tag with ANSI codes."""
    inner = ''.join(_walk_html(c, ctx) for c in node.children)
    if not inner.strip():
        return inner
    return f"{open_code}{inner}{close_code}"


def _walk_html(node, ctx):
    """Recursively render an HTML node to terminal text."""
    S = ctx['S']

    if isinstance(node, NavigableString):
        raw = str(node).replace('\xa0', ' ')
        if ctx.get('in_pre'):
            return raw
        return re.sub(r'[ \t\r\n]+', ' ', raw)

    if not isinstance(node, Tag):
        return ""

    name = node.name.lower()

    # Tags with no display value
    if name in ('script', 'style', 'noscript', 'head', 'meta', 'link', 'title'):
        return ""

    # -------- Inline --------
    if name in ('b', 'strong'):
        return _wrap_inline(node, ctx, S['bold'], S['reset'])
    if name in ('i', 'em'):
        return _wrap_inline(node, ctx, S['italic'], S['reset'])
    if name == 'u':
        return _wrap_inline(node, ctx, S['underline'], S['reset'])
    if name in ('s', 'strike', 'del'):
        return _wrap_inline(node, ctx, S['strike'], S['reset'])
    if name == 'code':
        return _wrap_inline(node, ctx, S['code'], S['reset'])

    if name == 'br':
        return "\n"
    if name == 'hr':
        return "\n" + S['hr'] + "\n"
    if name == 'img':
        alt = (node.get('alt') or '').strip()
        return f"[Image: {alt}]" if alt else "[Image]"
    if name == 'a':
        inner = ''.join(_walk_html(c, ctx) for c in node.children).strip()
        href = (node.get('href') or '').strip()
        if href and inner and href != inner and not href.startswith('#'):
            return f"{inner} ({S['link']}{href}{S['reset']})"
        if not inner and href:
            return f"{S['link']}{href}{S['reset']}"
        return inner

    # -------- Headings --------
    if name in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
        inner = ''.join(_walk_html(c, ctx) for c in node.children).strip()
        if not inner:
            return ""
        style = S.get(name, S['bold'])
        return f"\n{style}{inner}{S['reset']}\n"

    # -------- Paragraph --------
    if name == 'p':
        inner = ''.join(_walk_html(c, ctx) for c in node.children).strip()
        return inner + "\n\n" if inner else ""

    # -------- Blockquote --------
    if name == 'blockquote':
        inner = ''.join(_walk_html(c, ctx) for c in node.children).strip()
        if not inner:
            return ""
        bar = S['quote_bar']
        lines = inner.split('\n')
        body = "\n".join((bar + ln) if ln.strip() else bar.rstrip() for ln in lines)
        return "\n" + body + "\n\n"

    # -------- Lists --------
    if name in ('ul', 'ol'):
        ctx['list_stack'].append(name)
        ctx['ol_counters'].append(0)
        try:
            pieces = []
            for child in node.children:
                if isinstance(child, Tag) and child.name == 'li':
                    pieces.append(_walk_html(child, ctx))
        finally:
            ctx['list_stack'].pop()
            ctx['ol_counters'].pop()
        joined = "".join(pieces)
        if not ctx['list_stack']:
            joined += "\n"
        return joined

    if name == 'li':
        direct_chunks, nested_chunks = [], []
        for c in node.children:
            if isinstance(c, Tag) and c.name in ('ul', 'ol'):
                nested_chunks.append(c)
            else:
                direct_chunks.append(_walk_html(c, ctx))
        direct = "".join(direct_chunks).strip()

        depth = max(0, len(ctx['list_stack']) - 1)
        indent = "   " * depth
        if ctx['list_stack'] and ctx['list_stack'][-1] == 'ol':
            ctx['ol_counters'][-1] += 1
            bullet = f"{ctx['ol_counters'][-1]}."
        else:
            bullet = "•"
        marker = f"{S['bold']}{bullet}{S['reset']}" if S['bold'] else bullet
        result = f"{indent}{marker} {direct}\n"
        for n in nested_chunks:
            result += _walk_html(n, ctx)
        return result

    # -------- Definition lists --------
    if name == 'dt':
        inner = ''.join(_walk_html(c, ctx) for c in node.children).strip()
        if not inner:
            return ""
        return f"\n{S['bold']}{inner}{S['reset']}\n"

    if name == 'dd':
        inner = ''.join(_walk_html(c, ctx) for c in node.children).strip()
        if not inner:
            return ""
        lines = inner.split('\n')
        return "\n".join(("    " + ln) if ln else ln for ln in lines) + "\n"

    # -------- Pre --------
    if name == 'pre':
        ctx['in_pre'] = True
        try:
            inner = ''.join(_walk_html(c, ctx) for c in node.children)
        finally:
            ctx['in_pre'] = False
        return "\n" + inner.rstrip() + "\n"

    # -------- Table --------
    if name == 'table':
        return "\n" + _render_html_table(node, use_color=ctx.get('use_color', False)) + "\n"

    # -------- Inline / block containers --------
    INLINE_CONTAINERS = {
        'span', 'font', 'small', 'sup', 'sub', 'abbr', 'cite', 'q',
        'mark', 'time', 'label', 'bdi', 'bdo', 'var', 'samp', 'kbd',
        'ruby', 'rt', 'rp',
    }
    BLOCK_CONTAINERS = {
        'div', 'section', 'article', 'main', 'aside', 'header',
        'footer', 'nav', 'figure', 'figcaption', 'details', 'summary',
        'fieldset', 'form', 'address',
    }
    TABLE_PARTS = {'thead', 'tbody', 'tfoot', 'tr'}

    if name in INLINE_CONTAINERS:
        return ''.join(_walk_html(c, ctx) for c in node.children)

    if name in BLOCK_CONTAINERS:
        inner = ''.join(_walk_html(c, ctx) for c in node.children).strip()
        return (inner + "\n") if inner else ""

    if name in TABLE_PARTS:
        return ''.join(_walk_html(c, ctx) for c in node.children)

    # Fallback: recurse into children
    return ''.join(_walk_html(c, ctx) for c in node.children)


def _render_html_table(table, use_color=False):
    """
    Render an HTML <table> to terminal-friendly text using tabulate.

    Unlike the old version, this:
      • prefers <thead> / <th> for the header
      • only falls back to a heuristic when there's a strong signal
      • never blindly drops the first column — only an obvious row-number column
      • handles ragged rows
    """
    # ---- Header from <thead> ----
    header = []
    thead = table.find('thead')
    if thead:
        head_tr = thead.find('tr')
        if head_tr:
            header = [c.get_text(strip=True) for c in head_tr.find_all(['th', 'td'])]

    # ---- Body rows ----
    body_rows = []
    for tr in table.find_all('tr'):
        if thead and tr.find_parent('thead'):
            continue
        cells = tr.find_all(['td', 'th'])
        if not cells:
            continue
        body_rows.append([c.get_text(strip=True) for c in cells])

    # ---- Header from <th> in the first body row ----
    if not header and body_rows:
        first_tr = table.find('tr')
        if first_tr:
            first_cells = first_tr.find_all(['td', 'th'])
            if first_cells and all(c.name == 'th' for c in first_cells):
                header = body_rows.pop(0)

    # ---- Heuristic header (only when strong signal) ----
    if not header and len(body_rows) > 1:
        first = body_rows[0]
        looks_like_header = (
            all(c.strip() and len(c) < 40 and not re.search(r'\d', c) for c in first)
            if first else False
        )
        if looks_like_header:
            header = body_rows.pop(0)

    # ---- Drop a leading row-number column only when obvious ----
    if body_rows:
        first_col = [(r[0] if r else '') for r in body_rows]
        n_cols = max(len(r) for r in body_rows)
        is_row_num_col = (
            len(first_col) >= 2
            and n_cols > 1
            and all(re.fullmatch(r'\d{1,3}', (c or '').strip()) for c in first_col)
        )
        if is_row_num_col:
            body_rows = [r[1:] for r in body_rows]
            if header:
                h0 = (header[0] or '').strip()
                if not h0 or (len(h0) == 1 and h0.isalpha()):
                    header = header[1:]

    # ---- Drop an "A B C D" style header ----
    if header and len(header) > 1:
        if all((c or '').strip() and len(c.strip()) == 1 and c.strip().isalpha()
               for c in header):
            header = [c for c in header if c.strip() not in ('A', 'B', 'C', 'D')]

    if not body_rows and not header:
        return ""

    # ---- Normalize ragged rows ----
    n_cols = max([len(header)] + [len(r) for r in body_rows] + [0])
    if n_cols == 0:
        return ""
    header = list(header) + [''] * (n_cols - len(header))
    body_rows = [r + [''] * (n_cols - len(r)) for r in body_rows]

    # ---- Render ----
    try:
        if header and any(h.strip() for h in header):
            return tabulate(body_rows, headers=header, tablefmt='simple')
        return tabulate(body_rows, tablefmt='simple')
    except Exception:
        lines = []
        if header and any(h.strip() for h in header):
            lines.append(" | ".join(header))
            lines.append("-" * 40)
        for r in body_rows:
            lines.append(" | ".join(r))
        return "\n".join(lines)


def html_to_terminal(html_content, use_color=None):
    """
    Convert HTML (as stored from Moodle / LibreOffice / Word) into plain
    text suitable for terminal display, preserving structure.

    Preserves:
      • Headings       — proportionally weighted (bold + colour)
      • Paragraphs     — blank-line separation
      • Lists          — bullets / numbers, nested with indent
      • Tables         — header detection, box-drawing
      • Blockquotes    — indented with a vertical bar prefix
      • Horizontal rules
      • Pre / code     — whitespace kept verbatim
      • Inline styling — bold, italic, underline (ANSI)
      • Links          — "text (url)" when they differ

    ANSI colour is enabled automatically when stdout is a TTY, and can be
    forced with `use_color=True/False`. When disabled, the function returns
    clean plain text.
    """
    if not html_content:
        return ""

    # Fast path: no tags at all → return as-is
    if not re.search(r'<\s*\w', html_content):
        return html_content

    # Decide whether to emit ANSI codes
    if use_color is None:
        try:
            use_color = sys.stdout.isatty()
        except Exception:
            use_color = False

    # ANSI palette (empty strings when colour is off)
    if use_color:
        try:
            _cols = os.get_terminal_size().columns
        except Exception:
            _cols = 80
        hr_len = max(20, min(60, _cols - 8))
        S = {
            'bold':      "\033[1m",
            'italic':    "\033[3m",
            'underline': "\033[4m",
            'strike':    "\033[9m",
            'reset':     "\033[0m",
            'blue':      "\033[94m",
            'cyan':      "\033[96m",
            'green':     "\033[92m",
            'yellow':    "\033[93m",
            'magenta':   "\033[95m",
            'grey':      "\033[90m",
            'white':     "\033[97m",
            'h1':        "\033[1;96m",
            'h2':        "\033[1;94m",
            'h3':        "\033[1;92m",
            'h4':        "\033[1;93m",
            'h5':        "\033[1;95m",
            'h6':        "\033[1m",
            'code':      "\033[38;5;215m",
            'hr':        "\033[90m" + "─" * hr_len + "\033[0m",
            'quote_bar': "\033[96m│\033[0m ",
            'link':      "\033[4;94m",
        }
    else:
        S = {k: "" for k in (
            'bold', 'italic', 'underline', 'strike', 'reset',
            'blue', 'cyan', 'green', 'yellow', 'magenta', 'grey', 'white',
            'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'code', 'link',
        )}
        S['hr'] = "─" * 50
        S['quote_bar'] = "│ "

    ctx = {
        'S': S,
        'use_color': use_color,
        'list_stack': [],
        'ol_counters': [],
        'in_pre': False,
    }

    try:
        soup = BeautifulSoup(html_content, 'html.parser')
        text = _walk_html(soup, ctx)
    except Exception:
        # Fallback: original-ish behaviour
        try:
            soup = BeautifulSoup(html_content, 'html.parser')
            for br in soup.find_all('br'):
                br.replace_with('\n')
            text = soup.get_text()
        except Exception:
            return html_content

    # ---- Tidy up ----
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'[ \t]+\n', '\n', text)    # trailing spaces on lines
    text = re.sub(r'\n{3,}', '\n\n', text)    # collapse 3+ blank lines
    return text.strip()

# This function should be placed after ROOT_DIR is defined
def get_file_path_for_record(record):
    """
    Locate the video file for a given record.
    Uses hash_cache first, then falls back to target directory, then whole ROOT_DIR.
    """
    from .db import get_connection  # local import to avoid circular dependency
    import glob
    from .file_manager import get_target_path  # local import

    file_hash = record.get('file_hash')
    if file_hash:
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT file_path FROM hash_cache WHERE file_hash = %s AND status = 'active'", (file_hash,))
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        if row and os.path.exists(row['file_path']):
            return row['file_path']
        else:
            target_dir, _ = get_target_path(record, interactive=False)
            if target_dir and os.path.exists(target_dir):
                pattern = os.path.join(target_dir, file_hash + '.*')
                matches = glob.glob(pattern)
                if matches:
                    return matches[0]
    # Fallback: search whole ROOT_DIR by video_id in filename
    for root, _, files in os.walk(ROOT_DIR):
        for f in files:
            if f.lower().endswith(('.mp4','.mkv','.webm','.avi','.mov')):
                if record['video_id'] in f:
                    return os.path.join(root, f)
    return None

def normalize_syllabus_id(raw):
    """
    Convert syllabus ID to a standard format: XX.XX.XX (with optional -n suffix).
    Examples:
        '4.2.5'       -> '04.02.05'
        '04.02.05'    -> '04.02.05'
        '4.02.5-1'    -> '04.02.05-1'
        '04.2.05-2'   -> '04.02.05-2'
        '4.2'         -> '04.02'  (if only two parts)
        '4'           -> '04'
    """
    if not raw:
        return raw
    raw = raw.strip()
    # Split off optional suffix like -1, -2
    suffix = ''
    if '-' in raw:
        raw, suffix = raw.split('-', 1)
        suffix = '-' + suffix
    parts = raw.split('.')
    # Pad each part to 2 digits
    padded = []
    for p in parts:
        if p.isdigit():
            padded.append(p.zfill(2))
        else:
            padded.append(p)   # Keep non‑numeric as‑is (unlikely)
    return '.'.join(padded) + suffix

def color_text(text, color=None, bold=False):
    """
    Wrap text with ANSI color codes.
    color: string key from COLOR_MAP or a direct ANSI code.
    bold: boolean.
    """
    if not sys.stdout.isatty():
        return text
    if color is None:
        color = ''
    elif color in COLOR_MAP:
        color = COLOR_MAP[color]
    prefix = ''
    if bold:
        prefix += COLORS.BOLD
    if color:
        prefix += color
    suffix = COLORS.RESET
    return f"{prefix}{text}{suffix}"

def print_colored(text, color=None, bold=False):
    print(color_text(text, color, bold))

def sanitize_for_json(obj):
    """Convert Decimal to int/float, and convert date/datetime to isoformat."""
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if hasattr(obj, 'isoformat'):  # datetime/date
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_for_json(v) for v in obj]
    return obj

def looks_like_syllabus_code(s):
    """
    Return True only if `s` matches a recognizable syllabus code form:
      - Numeric:     04, 04.02, 04.02.03, 04.02-1
      - Legacy:      P1-B6.3, P3-C3.10
    Rejects everything else (Tippani, KYC, English, NBA, ...).
    """
    if not s:
        return False
    s = str(s).strip()
    if re.fullmatch(r'\d{1,2}(?:\.\d{1,2}){0,2}(?:-\d+)?', s):
        return True
    if re.fullmatch(r'P\d-[A-C]\d+\.\d+', s, re.IGNORECASE):
        return True
    return False

def normalize_syllabus_code(raw):
    """
    Convert a legacy syllabus code to the numeric XX.YY form the resolver
    expects. Leaves already-numeric codes untouched. Returns the input
    unchanged if nothing matches.

    Examples:
        'P1-B6.3'   → '06.03'
        'P2-A1.5'   → '01.05'
        'P3-C3.10'  → '03.10'
        '06.03'     → '06.03'   (already numeric, passes through)
        '4.2'       → '04.02'   (numeric but not padded)
        'garbage'   → 'garbage' (unknown, untouched)
    """
    if not raw:
        return raw
    s = str(raw).strip()

    # Legacy format: P{n}-{L}{S}.{C}  e.g. P1-B6.3
    m = re.match(r'^P\d+-([A-C])(\d+)\.(\d+)$', s, re.IGNORECASE)
    if m:
        subj = int(m.group(2))
        chap = int(m.group(3))
        return f"{subj:02d}.{chap:02d}"

    # Already numeric: XX.YY, X.Y, or X.YY — pad to 2+2
    m = re.match(r'^(\d{1,2})\.(\d{1,2})$', s)
    if m:
        return f"{int(m.group(1)):02d}.{int(m.group(2)):02d}"

    # Three-part numeric (subject.chapter.part) — keep first two, pad
    m = re.match(r'^(\d{1,2})\.(\d{1,2})\.(\d{1,2})', s)
    if m:
        return f"{int(m.group(1)):02d}.{int(m.group(2)):02d}"

    # Unknown format — return as-is
    return s

def sanitize_filename(text):
    text = re.sub(r'[\\/*?"<>]', '', text)
    text = re.sub(r'[\x00-\x1f\x7f]', '', text)
    text = text.strip()
    return text

def clean_field(text):
    return text.strip() if text else ""

def get_display_title(record):
    chapter = clean_field(record.get('chapter', ''))
    topic = clean_field(record.get('topic', ''))

    if chapter and topic:
        # Don't duplicate when the lecturer genuinely covered the same
        # topic as the chapter title (e.g. "National Income Accounting"
        # as both chapter and topic) — a single copy reads better.
        if topic.lower() == chapter.lower():
            return chapter
        return f"{chapter} - {topic}"
    return chapter or topic or clean_field(record.get('subject', ''))

def parse_lecture_title(title):
    if not title:
        return None

    # 1. Clean up separators. Convert standalone 'II' (roman numeral 2) and '|' to '||'
    # We use \bII\b to avoid replacing 'II' inside words.
    cleaned = re.sub(r'\bII\b', '||', title, flags=re.IGNORECASE)
    cleaned = cleaned.replace('|', '||')

    # 2. Extract Date (YYYY-MM-DD)
    date_match = re.search(r'\b(\d{4}-\d{2}-\d{2})\b', cleaned)
    nepali_date = date_match.group(1) if date_match else ""

    # 3. Extract Time (robustly)
    time_str = ""
    # Pattern: 1-2 digits, optional colon/dot/space, 2 digits, optional space, AM/PM
    time_match = re.search(r'\b(\d{1,2})[:\.\s](\d{2})\s*([AaPp][Mm])\b', cleaned, re.IGNORECASE)
    if time_match:
        hour = int(time_match.group(1))
        minute = time_match.group(2)
        ampm = time_match.group(3).upper()
        time_str = f"{hour:02d}:{minute} {ampm}"
    else:
        # Fallback: If no AM/PM, but it looks like HH:MM, pad it.
        time_match2 = re.search(r'\b(\d{1,2}):(\d{2})\b', cleaned)
        if time_match2:
             time_str = f"{int(time_match2.group(1)):02d}:{time_match2.group(2)}"

    # 4. Remove date and time from the string so they don't confuse the name/subject parser
    text_only = re.sub(r'\b\d{4}-\d{2}-\d{2}\b', '', cleaned)
    text_only = re.sub(r'\b\d{1,2}[:\.\s]\d{2}\s*[AaPp][Mm]\b', '', text_only, flags=re.IGNORECASE)
    text_only = re.sub(r'\b\d{1,2}:\d{2}\b', '', text_only)

    # 5. Split by || into clean parts
    parts = [p.strip() for p in text_only.split('||') if p.strip()]

    # 6. Identify Lecturer and Subject using Smart Filtering
    lecturer = ""
    subject_parts = []

    # Common boilerplate words that are NOT the specific topic
    BOILERPLATE = {"ECONOMICS", "ENGLISH MEDIUM", "NEPALI MEDIUM", "MANAGEMENT", "ACCOUNT", "FINANCE"}
    # Titles that indicate the lecturer
    TITLES = {"SIR", "MADAM", "MR", "MRS", "MS", "PROF", "DR", "TEACHER", "GURU"}

    for part in parts:
        part_upper = part.upper()
        # Check if this part is the lecturer
        if any(re.search(r'\b' + t + r'\b', part_upper) for t in TITLES):
            lecturer = part.title()  # e.g., "Tilak Sir"
        else:
            # Check if it's just boilerplate noise
            is_boiler = False
            for b in BOILERPLATE:
                if b in part_upper:
                    is_boiler = True
                    break
            if not is_boiler:
                subject_parts.append(part)

    # 7. Determine the final Subject
    if subject_parts:
        # If we found a specific topic (e.g., "TERM STRUCTURE OF INTEREST RATE"), use it.
        subject = " ".join(subject_parts)
    elif parts:
        # If no specific topic was found, fallback to the first word (e.g., "ECONOMICS")
        subject = parts[0].title()
    else:
        subject = "Unknown"

    return {
        'subject': subject,
        'lecturer': lecturer or "Unknown",
        'nepali_date': nepali_date,
        'time': time_str
    }

def clear_screen():
    """Clear the terminal screen (optional, not used automatically)."""
    os.system('cls' if os.name == 'nt' else 'clear')

def compute_md5(file_path, chunk_size=8192):
    """Compute MD5 hash of a file."""
    hash_md5 = hashlib.md5()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            hash_md5.update(chunk)
    return hash_md5.hexdigest()

def build_original_filename(record):
    """
    Build the original filename from record fields.
    Returns a string like: "syllabus || chapter || subject || lecturer || date || time"
    or None if all fields are empty.
    """
    parts = [
        record.get('syllabus_id', ''),
        get_display_title(record),
        record.get('subject', ''),
        record.get('lecturer', ''),
        record.get('nepali_date', ''),
        record.get('time', '')
    ]
    # Filter empty parts
    parts = [str(p).strip() for p in parts if p and str(p).strip()]
    return DISPLAY_SEPARATOR.join(parts) if parts else None

def build_youtube_title(record, max_length=100):
    """
    Build a concise title for YouTube uploads (max 100 chars).
    Uses the same DISPLAY_SEPARATOR as local files.
    Includes: subject, lecturer, nepali_date, time.
    Drops: syllabus_id, chapter.
    """
    from .constants import DISPLAY_SEPARATOR

    parts = [
        record.get('subject', ''),
        record.get('lecturer', ''),
        record.get('nepali_date', ''),
        record.get('time', '')
    ]
    # Filter empty parts and strip whitespace
    parts = [str(p).strip() for p in parts if p and str(p).strip()]

    if not parts:
        # Fallback to video_id or syllabus_id
        fallback = record.get('video_id', '') or record.get('syllabus_id', '')
        return fallback[:max_length]

    # Join with the global diamond separator
    title = DISPLAY_SEPARATOR.join(parts)

    # Truncate to max_length (with ellipsis)
    if len(title) > max_length:
        title = title[:max_length - 3] + "..."

    return title
def normalize_time_str(time_str):
    """
    Normalizes a time string to 'HH:MM AM/PM'.
    - '6:30AM'  -> '06:30 AM'
    - '6.30 pm' -> '06:30 PM'
    - '12:15am' -> '12:15 AM'
    If no valid time pattern is found, returns the original string untouched.
    """
    if not time_str:
        return time_str

    time_str = str(time_str).strip()

    # Look for: 1-2 digits, a separator (: or . or space), 2 digits, AM/PM
    match = re.search(r'(\d{1,2})[:\.\s](\d{2})\s*([AaPp][Mm])', time_str)
    if match:
        hour = int(match.group(1))
        minute = match.group(2)
        ampm = match.group(3).upper()
        return f"{hour:02d}:{minute} {ampm}"

    return time_str

def normalize_title_case(text):
    """
    Converts messy text into Title Case.
    - Fixes typos.
    - Keeps acronyms (like NRB, GDP, FS) uppercase.
    - Keeps small words (of, in, the) lowercase in the middle.
    """
    if not text:
        return text

    text = str(text).strip()

    TYPO_MAP = {
        'PLOICY': 'POLICY',
        'DIFFRERENT': 'DIFFERENT',
        'MANAGMENT': 'MANAGEMENT',
        'ECONMICS': 'ECONOMICS',
    }

    lowercase_words = {'a', 'an', 'the', 'and', 'but', 'or', 'for', 'nor',
                       'on', 'at', 'to', 'from', 'by', 'of', 'in', 'with',
                       'without', 'via', ':'}

    words = text.split()
    normalized = []

    for i, word in enumerate(words):
        clean_word = word.strip('.,!?"\'()[]{}')
        upper_clean = clean_word.upper()

        if upper_clean in TYPO_MAP:
            clean_word = TYPO_MAP[upper_clean]
            word = word.replace(word.strip('.,!?"\'()[]{}'), clean_word)

        # Keep acronyms uppercase (e.g., NRB, GDP, FS)
        if clean_word.isupper() and len(clean_word) <= 4 and clean_word.lower() not in lowercase_words:
            normalized.append(word)
        # Keep small words lowercase in the middle
        elif 0 < i < len(words) - 1 and clean_word.lower() in lowercase_words:
            normalized.append(word.lower())
        # Title case everything else
        else:
            normalized.append(word.capitalize())

    return " ".join(normalized)
