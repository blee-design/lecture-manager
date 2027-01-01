import math
import matplotlib.pyplot as plt
import matplotlib.transforms as mtransforms
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from datetime import datetime, timedelta
import calendar
import tkinter as tk
import random
import customtkinter as ctk
from tkinter import ttk, messagebox, scrolledtext, simpledialog, filedialog

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")
from datetime import datetime
import os
import re
from .db import get_connection
from .utils import print_colored, COLORS
import signal
signal.signal(signal.SIGINT, signal.SIG_IGN)

print("🚀 LOADING POMODORO MODULE")

from .app_config import get_setting, set_setting
from . import study_planner as sp

DEFAULT_SESSION_TYPES = [
    "study",
    "class",
    "revision",
    "pretest",
    "exam",
    "quiz",
    "newspaper",
]

def get_session_types():
    types = get_setting("pomodoro_session_types", DEFAULT_SESSION_TYPES)
    return types if types else list(DEFAULT_SESSION_TYPES)

SESSION_TYPES = get_session_types()

def load_quotes():
    """Load unique quotes from quotes.txt. Return empty list if file not found or empty."""
    quotes_file = os.path.join(os.path.dirname(__file__), '..', 'quotes.txt')
    try:
        with open(quotes_file, 'r', encoding='utf-8') as f:
            seen = set()
            unique = []
            for line in f:
                q = line.strip()
                if q and q.lower() not in seen:
                    seen.add(q.lower())
                    unique.append(q)
            return unique
    except FileNotFoundError:
        print("[WARN] quotes.txt not found. No quotes available.")
        return []

QUOTES = load_quotes()
_QUOTE_DECK = []
_LAST_QUOTE = None


def get_next_quote():
    """Return the next quote from a shuffled deck so none repeat until all are seen."""
    global _QUOTE_DECK, _LAST_QUOTE
    if not QUOTES:
        return "Great work!"
    if not _QUOTE_DECK:
        _QUOTE_DECK = list(QUOTES)
        random.shuffle(_QUOTE_DECK)
        if len(_QUOTE_DECK) > 1 and _QUOTE_DECK[-1] == _LAST_QUOTE:
            _QUOTE_DECK[0], _QUOTE_DECK[-1] = _QUOTE_DECK[-1], _QUOTE_DECK[0]
    _LAST_QUOTE = _QUOTE_DECK.pop()
    return _LAST_QUOTE


def _strip_number_prefix(name):
    """Remove a leading '1. ' / '01 - ' / '1) ' / '1:' style number
    from a subject name so the UI can re-number it per paper."""
    if not name:
        return ''
    return re.sub(r'^\s*\d+\s*[.)\-:]\s*', '', str(name)).strip()

# ====================== STYLE CONFIGURATION ======================
# ---- Modern palette (module-level so other functions can reuse) ----
PALETTE = {
    'bg':            '#0f1117',   # deep near-black
    'card':          '#1a1d28',   # card surface
    'card_hover':    '#232734',   # card hover / raised
    'border':        '#2a2e3d',   # subtle divider
    'text':          '#e8eaf0',   # primary text
    'text_muted':    '#8b92a5',   # secondary text
    'accent':        '#6366f1',   # indigo — primary action
    'accent_hover':  '#7c7ff2',
    'success':       '#10b981',
    'warning':       '#f59e0b',
    'danger':        '#ef4444',
    'info':          '#06b6d4',
}

def _strip_syllabus_tag(text):
    """Remove a leading '[XX] ' prefix used for display in the subject dropdown."""
    import re as _re
    return _re.sub(r'^\[[^\]]+\]\s*', '', (text or '')).strip()

def configure_styles():
    style = ttk.Style()
    style.theme_use('clam')

    bg      = PALETTE['bg']
    card    = PALETTE['card']
    border  = PALETTE['border']
    text    = PALETTE['text']
    muted   = PALETTE['text_muted']
    accent  = PALETTE['accent']
    acc_h   = PALETTE['accent_hover']

    # ---- Base ----
    style.configure('.', background=bg, foreground=text,
                    fieldbackground=card, borderwidth=0, focuscolor=bg)
    style.configure('TFrame',       background=bg)
    style.configure('TLabel',       background=bg, foreground=text)
    style.configure('Muted.TLabel', background=bg, foreground=muted)
    style.configure('Card.TFrame',  background=card)
    style.configure('Card.TLabel',  background=card, foreground=text)

    # ---- Borderless LabelFrame (kept for any leftover usage) ----
    style.configure('TLabelframe',
                    background=card, foreground=text,
                    bordercolor=card, borderwidth=0, relief='flat')
    style.configure('TLabelframe.Label',
                    background=card, foreground=muted,
                    font=('Helvetica Neue', 9))

    # ---- Buttons ----
    style.configure('TButton',
                    background=card, foreground=text,
                    bordercolor=border, focuscolor=bg,
                    borderwidth=0, relief='flat',
                    padding=(14, 8))
    style.map('TButton',
              background=[('active', PALETTE['card_hover']),
                          ('pressed', PALETTE['border'])],
              foreground=[('disabled', muted)])

    # Primary (accent) button — for ▶ Start / Save Log
    style.configure('Accent.TButton',
                    background=accent, foreground='white',
                    borderwidth=0, relief='flat', padding=(18, 10))
    style.map('Accent.TButton',
              background=[('active', acc_h), ('pressed', accent)])

    # Ghost button — for secondary controls
    style.configure('Ghost.TButton',
                    background=card, foreground=muted,
                    borderwidth=0, relief='flat', padding=(10, 6))
    style.map('Ghost.TButton',
              background=[('active', PALETTE['card_hover'])],
              foreground=[('active', text)])

    # ---- Inputs ----
    style.configure('TEntry',
                    fieldbackground=PALETTE['card_hover'],
                    foreground=text, insertcolor=text,
                    bordercolor=border, borderwidth=1, relief='flat',
                    padding=6)
    style.configure('TCombobox',
                    fieldbackground=PALETTE['card_hover'],
                    foreground=text, background=card,
                    arrowcolor=muted, bordercolor=border,
                    borderwidth=1, relief='flat', padding=6)
    style.map('TCombobox',
              fieldbackground=[('readonly', PALETTE['card_hover'])],
              bordercolor=[('focus', accent)])
    style.configure('TCombobox.listbox',
                    background=card, foreground=text,
                    selectbackground=accent, selectforeground='white',
                    borderwidth=0)

    # ---- Progressbar ----
    style.configure('TProgressbar',
                    background=accent, troughcolor=PALETTE['card_hover'],
                    bordercolor=card, borderwidth=0, thickness=6)

    # ---- Notebook (stats dialog) ----
    style.configure('TNotebook', background=bg, bordercolor=border,
                    borderwidth=0)
    style.configure('TNotebook.Tab',
                    background=card, foreground=muted,
                    padding=[14, 8], borderwidth=0)
    style.map('TNotebook.Tab',
              background=[('selected', PALETTE['card_hover'])],
              foreground=[('selected', text)])

    # ---- Scrollbar ----
    style.configure('Vertical.TScrollbar',
                    background=card, troughcolor=bg,
                    bordercolor=bg, arrowcolor=muted, borderwidth=0)
    style.map('Vertical.TScrollbar',
              background=[('active', PALETTE['card_hover'])])

    # ---- Treeview ----
    style.configure('Treeview',
                    background=card, foreground=text,
                    fieldbackground=card, bordercolor=border,
                    borderwidth=0, rowheight=28)
    style.configure('Treeview.Heading',
                    background=bg, foreground=muted,
                    borderwidth=0, relief='flat', padding=(8, 6))
    style.map('Treeview',
              background=[('selected', accent)],
              foreground=[('selected', 'white')])
    style.map('Treeview.Heading',
              background=[('active', PALETTE['card_hover'])],
              foreground=[('active', text)])

    # ---- Badge frames ----
    style.configure('Earned.TFrame', background=PALETTE['success'],
                    borderwidth=0, relief='flat')
    style.configure('Locked.TFrame', background=PALETTE['card_hover'],
                    borderwidth=0, relief='flat')

def make_card(parent, title, **grid_kw):
    """
    Rounded modern card surface with a subtle 1px border and title row.
    Returns (card_frame, content_frame). Put child widgets inside content.
    """
    card = ctk.CTkFrame(
        parent,
        fg_color=PALETTE['card'],
        corner_radius=14,
        border_width=1,
        border_color=PALETTE['border'],
    )
    if grid_kw:
        card.grid(**grid_kw)

    tk.Label(card, text=title, bg=PALETTE['card'],
             fg=PALETTE['text_muted'],
             font=('Helvetica Neue', 10, 'bold'),
             anchor='w', padx=14, pady=6).pack(fill='x', padx=2, pady=(8, 4))

    tk.Frame(card, bg=PALETTE['border'], height=1).pack(fill='x', padx=14)

    content = tk.Frame(card, bg=PALETTE['card'], padx=14, pady=10)
    content.pack(fill='both', expand=True, padx=2, pady=(0, 4))
    return card, content

# ====================== PIE CHART HELPER ======================
def _render_pie_chart(ax, data, labels, title):
    """
    Dark-themed donut chart with a side legend and a Hollywood-style
    hover effect: the slice under the cursor lifts, its outline brightens,
    and a small tooltip shows label + minutes + percentage.
    """
    # ---- Filter out zero/negative values ----
    pairs = [(str(lbl), val) for lbl, val in zip(labels, data) if val and val > 0]

    ax.set_facecolor('#2c3e50')
    ax.figure.patch.set_facecolor('#2c3e50')

    if not pairs:
        ax.text(0.5, 0.5, "No data", ha='center', va='center',
                color='#ecf0f1', fontsize=12)
        ax.set_xticks([]); ax.set_yticks([])
        ax.set_title(title, color='#ecf0f1', fontsize=12, weight='bold', pad=10)
        return

    labels_clean, values = zip(*pairs)
    total = sum(values)
    pcts = [(v / total) * 100 for v in values]

    palette = [
        '#3498db', '#9b59b6', '#e67e22', '#16a085', '#e74c3c',
        '#f1c40f', '#2ecc71', '#1abc9c', '#e84393', '#d35400',
        '#8e44ad', '#2980b9', '#c0392b', '#27ae60', '#f39c12',
    ]
    colors = [palette[i % len(palette)] for i in range(len(values))]

    wedges, _texts, autotexts = ax.pie(
        values,
        labels=None,
        colors=colors,
        autopct=lambda p: f'{p:.1f}%',
        startangle=90,
        counterclock=False,
        pctdistance=0.79,
        wedgeprops=dict(width=0.40, edgecolor='#1e2a3a', linewidth=1.6),
        textprops=dict(color='white', fontsize=9, weight='bold'),
    )
    for t in autotexts:
        t.set_color('white')

    ax.text(0, 0, f"{int(total)}\nmin", ha='center', va='center',
            color='#ecf0f1', fontsize=13, weight='bold')

    order = sorted(range(len(values)), key=lambda i: values[i], reverse=True)
    legend_labels = [
        f"{labels_clean[i]}  —  {int(values[i])}m  ({pcts[i]:.1f}%)"
        for i in order
    ]
    legend_handles = [wedges[i] for i in order]
    ax.legend(legend_handles, legend_labels,
              loc='center left', bbox_to_anchor=(1.02, 0.5),
              fontsize=9, frameon=False, labelcolor='#ecf0f1')

    ax.set_title(title, color='#ecf0f1', fontsize=12, weight='bold', pad=15)
    ax.axis('equal')

    # =========================================================
    #  HOVER LAYER  —  "Hollywood" explode + tooltip
    # =========================================================
    original_transforms = [w.get_transform() for w in wedges]
    hover_state = {'idx': None}

    # Tooltip text object anchored at figure top-left
    tooltip = ax.figure.text(
        0.02, 0.97, '',
        ha='left', va='top',
        fontsize=10, color='#ecf0f1', weight='bold',
        bbox=dict(boxstyle='round,pad=0.45',
                  facecolor='#1e2a3a',
                  edgecolor='#3498db',
                  linewidth=1.2,
                  alpha=0.95),
        zorder=20,
    )
    tooltip.set_visible(False)

    def _restore(idx):
        wedges[idx].set_transform(original_transforms[idx])
        wedges[idx].set_linewidth(1.6)
        wedges[idx].set_edgecolor('#1e2a3a')

    def _highlight(idx):
        w = wedges[idx]
        theta_mid = math.radians((w.theta1 + w.theta2) / 2.0)
        offset = 0.09                       # ~9% of radius — the "lift"
        dx = offset * math.cos(theta_mid)
        dy = offset * math.sin(theta_mid)
        new_tr = mtransforms.Affine2D().translate(dx, dy) + original_transforms[idx]
        w.set_transform(new_tr)
        w.set_linewidth(2.4)
        w.set_edgecolor('white')

    def _wedge_at(event):
        # Test against original positions regardless of current explode state
        for i, w in enumerate(wedges):
            current = w.get_transform()
            w.set_transform(original_transforms[i])
            try:
                inside, _ = w.contains(event)
            except Exception:
                inside = False
            w.set_transform(current)
            if inside:
                return i
        return None

    def on_hover(event):
        if event.inaxes != ax:
            if hover_state['idx'] is not None:
                _restore(hover_state['idx'])
                hover_state['idx'] = None
                tooltip.set_visible(False)
                ax.figure.canvas.draw_idle()
            return

        new_idx = _wedge_at(event)
        if new_idx == hover_state['idx']:
            return

        if hover_state['idx'] is not None:
            _restore(hover_state['idx'])

        if new_idx is not None:
            _highlight(new_idx)
            label = labels_clean[new_idx]
            val = values[new_idx]
            pct = pcts[new_idx]
            tooltip.set_text(f"  {label}\n  {int(val)} min  •  {pct:.1f}%  ")
            tooltip.set_visible(True)
        else:
            tooltip.set_visible(False)

        hover_state['idx'] = new_idx
        ax.figure.canvas.draw_idle()

    def on_leave(_event):
        if hover_state['idx'] is not None:
            _restore(hover_state['idx'])
            hover_state['idx'] = None
        tooltip.set_visible(False)
        ax.figure.canvas.draw_idle()

    # Store refs on the axes so they survive until the figure is destroyed
    ax._hover_cids = (
        ax.figure.canvas.mpl_connect('motion_notify_event', on_hover),
        ax.figure.canvas.mpl_connect('figure_leave_event', on_leave),
    )
    ax._hover_tooltip = tooltip

class PomodoroApp:
    def __init__(self, root):
        self.root = root
        self.root.title("🍅 Pomodoro Study Timer")
        self.root.geometry("1000x780")
        self.root.minsize(850, 680)
        self.root.configure(bg="#0f1117")
        configure_styles()

        self.config = self.load_config()
        self.tasks = self.load_tasks()
        self.current_task_id = None

        self.log = self.load_log()
        self.today_count = self.count_today_pomodoros()

        self.remaining_seconds = 0
        self.timer_running = False
        self.paused = False
        self.current_phase = "work"

        # Initialize the cycle count from today's completed work logs.
        # A restored session will load its saved cycle state separately.
        self.cycles_completed = self.today_count

        self._after_id = None
        self.task_var = tk.StringVar()
        self._subject_label_to_name = {}
        self._syllabus_task_cache = {}  # <-- NEW: Cache for fast task display

        # pause tracking
        self.pauses = []
        self.pause_start_time = None

        self.edit_log_var = tk.BooleanVar(value=False)
        self.save_log_btn = None

        self.sound_func = self._beep

        self.build_ui()
        self.update_streak_display()
        self.update_display()
        # Defer restore until the window has been drawn. Otherwise the
        # askyesno dialog can appear behind the main window or be skipped.
        self.root.after(300, self.restore_state_if_any)
        self.refresh_task_list()
        self.refresh_log()
        self.update_progress()
        self.update_task_combo()

        self.schedule_state_save()

        # ---- NEW: midnight rollover detection ----
        self._today_date = datetime.now().date()
        self._rollover_after_id = None
        self._schedule_day_rollover_check()

        # ---- Auto-refresh timetable every 30s ----
        self._timetable_after_id = None
        self._last_timetable_sig = None
        self._schedule_timetable_sync()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # ----- AUTOMATIC BADGE REFRESH ON STARTUP -----
        self.root.after(1000, self.refresh_badges)

    def edit_task(self):
        """Edit the text of the selected task."""
        selection = self.task_listbox.curselection()
        if not selection:
            messagebox.showinfo("Info", "Select a task to edit.")
            return

        index = selection[0]
        task_id = self.task_listbox_task_ids[index]
        task = next((t for t in self.tasks if t['id'] == task_id), None)
        if not task:
            return

        current_text = task['task_text']
        new_text = simpledialog.askstring(
            "Edit Task",
            f"Edit task:\n\nCurrent: {current_text}",
            initialvalue=current_text
        )
        if new_text is None:          # user cancelled
            return
        new_text = new_text.strip()
        if not new_text:
            messagebox.showwarning("Empty", "Task text cannot be empty.")
            return

        # Update database
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE pomodoro_tasks SET task_text = %s WHERE id = %s", (new_text, task_id))
        conn.commit()
        cursor.close()
        conn.close()

        # Refresh UI
        self.tasks = self.load_tasks()
        self.refresh_task_list()
        self.update_task_combo()
        messagebox.showinfo("Task Updated", "Task text updated successfully.")

    def export_log_csv(self):
        import csv
        from tkinter import filedialog
        filename = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV files", "*.csv")])
        if not filename:
            return
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT timestamp, phase, duration_min, subject, session_type, notes,
                pause_count, pause_total_sec, task_id
            FROM pomodoro_log
            WHERE phase = 'work'
            ORDER BY timestamp
        """)
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
        if not rows:
            messagebox.showinfo("No data", "No work sessions to export.")
            return
        with open(filename, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        messagebox.showinfo("Export", f"Exported {len(rows)} sessions to {filename}")

    def check_and_award_badges(self):
        from .db import get_connection
        import random

        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # Total work sessions
        cursor.execute("SELECT COUNT(*) as total FROM pomodoro_log WHERE phase = 'work'")
        total_sessions = cursor.fetchone()['total']

        # Days with at least one session
        cursor.execute("SELECT COUNT(DISTINCT DATE(timestamp)) as days FROM pomodoro_log WHERE phase = 'work'")
        days_active = cursor.fetchone()['days']

        # Current streak (use your existing streak logic)
        streak = self.get_current_streak()

        # Early bird / Night owl
        cursor.execute("SELECT COUNT(*) as early FROM pomodoro_log WHERE phase='work' AND TIME(timestamp) < '08:00:00'")
        early_bird = cursor.fetchone()['early'] > 0
        cursor.execute("SELECT COUNT(*) as late FROM pomodoro_log WHERE phase='work' AND TIME(timestamp) > '22:00:00'")
        night_owl = cursor.fetchone()['late'] > 0

        # Subject specialist (≥5h on one subject)
        cursor.execute("""
            SELECT subject, SUM(duration_min) as total FROM pomodoro_log
            WHERE phase='work' AND subject IS NOT NULL AND subject != ''
            GROUP BY subject HAVING total >= 300 LIMIT 1
        """)
        specialist = cursor.fetchone() is not None

        # Balanced learner (3+ subjects this week)
        week_start = datetime.now() - timedelta(days=datetime.now().weekday())
        week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0)
        cursor.execute("""
            SELECT COUNT(DISTINCT subject) as distinct_subjects
            FROM pomodoro_log
            WHERE phase='work' AND subject IS NOT NULL AND subject != ''
            AND timestamp >= %s
        """, (week_start,))
        distinct = cursor.fetchone()['distinct_subjects']
        balanced = distinct >= 3

        cursor.close()
        conn.close()

        # Determine which badges to award
        earned = []
        if total_sessions >= 1:
            earned.append('first_pomodoro')
        if total_sessions >= 10:
            earned.append('ten_sessions')
        if total_sessions >= 50:
            earned.append('fifty_sessions')
        if total_sessions >= 100:
            earned.append('hundred_sessions')
        if streak >= 5:
            earned.append('five_day_streak')
        if streak >= 10:
            earned.append('ten_day_streak')
        if early_bird and total_sessions >= 5:
            earned.append('early_bird')
        if night_owl and total_sessions >= 5:
            earned.append('night_owl')
        if specialist:
            earned.append('subject_specialist')
        if balanced:
            earned.append('balanced_learner')

        # Insert into user_badges if not already present
        conn = get_connection()
        cursor = conn.cursor()

        # ---- Inside check_and_award_badges ----
        newly_earned = []
        for b in earned:
            # Check if already earned
            cursor.execute("SELECT id FROM user_badges WHERE badge_name = %s", (b,))
            if not cursor.fetchone():
                cursor.execute("INSERT INTO user_badges (badge_name) VALUES (%s)", (b,))
                newly_earned.append(b)

        conn.commit()
        cursor.close()
        conn.close()

        # Show notification for newly-earned badges
        if newly_earned:
            conn = get_connection()
            cursor = conn.cursor(dictionary=True)
            placeholders = ','.join(['%s'] * len(newly_earned))
            cursor.execute(
                f"SELECT badge_name, description, icon "
                f"FROM pomodoro_badges WHERE badge_name IN ({placeholders})",
                newly_earned,
            )
            badge_info = cursor.fetchall()
            cursor.close()
            conn.close()

            n = len(badge_info)
            title = ("🏆  New Badge Unlocked!"
                     if n == 1 else
                     f"🏆  {n} New Badges Unlocked!")

            lines = []
            for b in badge_info:
                name = b['badge_name'].replace('_', ' ').title()
                lines.append(f"{b['icon']}  {name}")
                if b.get('description'):
                    lines.append(f"     {b['description']}")
                lines.append("")
            msg = "\n".join(lines).rstrip()

            messagebox.showinfo(title, msg)

    def _create_scrollable_container(self):
        self.scrollable_frame = ctk.CTkScrollableFrame(
            self.root,
            fg_color=PALETTE['bg'],
            scrollbar_button_color=PALETTE['border'],
            scrollbar_button_hover_color=PALETTE['accent'],
        )
        self.scrollable_frame.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.canvas = self.scrollable_frame._parent_canvas
        self._bind_mousewheel()
        return self.scrollable_frame

    def _is_inner_scrollable(self, widget):
        """Return True if mouse is over an inner scrollable widget or Combobox dropdown."""
        w = widget
        while w is not None:
            if isinstance(w, (tk.Listbox, tk.Text, ttk.Treeview)):
                return True
            if 'popdown' in str(w).lower():
                return True
            w = getattr(w, 'master', None)
        return False

    def _bind_mousewheel(self):
        self._scroll_pending = 0
        self._scroll_job = None
        try:
            self.canvas.configure(yscrollincrement=2)
        except Exception:
            pass

        # Clear any built-in CTkScrollableFrame wheel bindings on the frame/canvas
        for w in (self.scrollable_frame,
                  getattr(self.scrollable_frame, '_parent_frame', None),
                  self.canvas):
            if w is not None:
                for seq in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
                    try:
                        w.unbind(seq)
                    except Exception:
                        pass

        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind_all("<Button-4>", lambda e: self._on_linux_scroll(e, -1))
        self.canvas.bind_all("<Button-5>", lambda e: self._on_linux_scroll(e, 1))

    def _queue_smooth_scroll(self, units):
        self._scroll_pending = getattr(self, '_scroll_pending', 0) + units
        if getattr(self, '_scroll_job', None) is None:
            self._smooth_scroll_tick()

    def _smooth_scroll_tick(self):
        pending = getattr(self, '_scroll_pending', 0)
        if abs(pending) < 1:
            self._scroll_pending = 0
            self._scroll_job = None
            return
        step = int(pending * 0.28)
        if step == 0:
            step = 1 if pending > 0 else -1
        self._scroll_pending -= step
        try:
            self.canvas.yview_scroll(step, "units")
        except Exception:
            self._scroll_pending = 0
            self._scroll_job = None
            return
        self._scroll_job = self.root.after(12, self._smooth_scroll_tick)

    def _on_linux_scroll(self, event, direction):
        if self._is_inner_scrollable(event.widget):
            return
        self._queue_smooth_scroll(direction * 18)  # 36px eased per notch
        return "break"

    def _on_mousewheel(self, event):
        if self._is_inner_scrollable(event.widget):
            return
        delta = -1 * (event.delta / 120) if abs(event.delta) >= 120 else (-1 if event.delta > 0 else 1)
        self._queue_smooth_scroll(int(delta * 18))
        return "break"

    def build_ui(self):
        # Fix Ctrl+A (Select All) across all Text and Entry widgets on Linux
        def _select_all_text(e):
            e.widget.tag_add("sel", "1.0", "end-1c")
            e.widget.mark_set("insert", "1.0")
            e.widget.see("insert")
            return "break"

        def _select_all_entry(e):
            e.widget.select_range(0, "end")
            e.widget.icursor("end")
            return "break"

        for seq in ("<Control-a>", "<Control-A>"):
            self.root.bind_class("Text", seq, _select_all_text)
            self.root.bind_class("Entry", seq, _select_all_entry)
            self.root.bind_class("TEntry", seq, _select_all_entry)

        main = self._create_scrollable_container()
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        # --- Settings StringVars (used by the settings dialog) ---
        self.work_var         = tk.StringVar(value=str(self.config["work_min"]))
        self.short_var        = tk.StringVar(value=str(self.config["short_break_min"]))
        self.long_var         = tk.StringVar(value=str(self.config["long_break_min"]))
        self.cycles_var       = tk.StringVar(value=str(self.config["cycles_before_long"]))
        self.goal_var         = tk.StringVar(value=str(self.config["daily_goal"]))
        self.weekly_goal_var  = tk.StringVar(value=str(self.config["weekly_goal_hours"]))
        self.monthly_goal_var = tk.StringVar(value=str(self.config["monthly_goal_hours"]))

        # ==============================================================
        # LEFT COLUMN: Timer · Session Type · Task · Notes
        # ==============================================================
        left = tk.Frame(main, bg=PALETTE['bg'])
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        left.rowconfigure(0, weight=0)
        left.rowconfigure(1, weight=0)
        left.rowconfigure(2, weight=0)
        left.rowconfigure(3, weight=1)
        left.columnconfigure(0, weight=1)

        # ---------- Timer card ----------
        _, tc = make_card(left, "⏱️  TIMER",
                          row=0, column=0, sticky='ew', pady=(0, 8))
        tc.columnconfigure(0, weight=1)

        self.timer_canvas = tk.Canvas(
            tc, width=220, height=220,
            bg=PALETTE['card'], bd=0, highlightthickness=0
        )
        self.timer_canvas.grid(row=0, column=0, pady=(2, 6))

        # Background track ring + active progress arc
        self._ring_track = self.timer_canvas.create_oval(
            14, 14, 206, 206,
            outline=PALETTE['border'], width=10
        )
        self._ring_arc = self.timer_canvas.create_arc(
            14, 14, 206, 206,
            start=90, extent=0, style='arc',
            outline=PALETTE['accent'], width=10
        )
        self._ring_time = self.timer_canvas.create_text(
            110, 96, text="25:00",
            fill=PALETTE['text'],
            font=('Helvetica Neue', 38, 'bold')
        )
        self._ring_sub = self.timer_canvas.create_text(
            110, 138, text="Ready to focus",
            fill=PALETTE['text_muted'],
            font=('Helvetica Neue', 10)
        )

        self.phase_label = tk.Label(
            tc, text="Work",
            bg=PALETTE['card'], fg=PALETTE['accent'],
            font=('Helvetica Neue', 11, 'bold')
        )
        self.phase_label.grid(row=1, column=0, pady=(0, 6))

        ctrl = tk.Frame(tc, bg=PALETTE['card'])
        ctrl.grid(row=2, column=0, pady=(0, 8))
        self.start_btn = ctk.CTkButton(
            ctrl, text="▶  Start", width=96, height=34, corner_radius=18,
            fg_color=PALETTE['accent'], hover_color=PALETTE['accent_hover'],
            font=('Helvetica Neue', 12, 'bold'),
            command=self.start_timer,
        )
        self.start_btn.pack(side='left', padx=4)
        self.pause_btn = ctk.CTkButton(
            ctrl, text="⏸  Pause", width=96, height=34, corner_radius=18,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            border_width=1, border_color=PALETTE['border'],
            font=('Helvetica Neue', 12, 'bold'),
            command=self.pause_timer, state='disabled',
        )
        self.pause_btn.pack(side='left', padx=4)
        self.reset_btn = ctk.CTkButton(
            ctrl, text="⟳  Reset", width=90, height=34, corner_radius=18,
            fg_color='transparent', hover_color=PALETTE['card_hover'],
            border_width=1, border_color=PALETTE['border'],
            text_color=PALETTE['text_muted'],
            font=('Helvetica Neue', 12),
            command=self.reset_timer,
        )
        self.reset_btn.pack(side='left', padx=4)
        ctk.CTkButton(
            ctrl, text="⚙", width=36, height=34, corner_radius=17,
            fg_color='transparent', hover_color=PALETTE['card_hover'],
            border_width=1, border_color=PALETTE['border'],
            text_color=PALETTE['text_muted'],
            command=self.open_settings_dialog,
        ).pack(side='left', padx=4)

        # Daily progress row
        daily = tk.Frame(tc, bg=PALETTE['card'])
        daily.grid(row=3, column=0, sticky='ew', pady=(2, 2))
        self.progress_label = tk.Label(daily, text="Today: 0 / 12",
                                       bg=PALETTE['card'], fg=PALETTE['text'],
                                       font=('Helvetica Neue', 10))
        self.progress_label.pack(side='left', padx=(4, 8))
        self.daily_bar = ttk.Progressbar(daily, orient='horizontal',
                                         length=200, mode='determinate',
                                         maximum=self.config["daily_goal"])
        self.daily_bar.pack(side='left', padx=(0, 8), fill='x', expand=True)
        ctk.CTkButton(
            daily, text="📊", width=34, height=28, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2',
            command=self.show_today_summary
        ).pack(side='left', padx=2)
        ctk.CTkButton(
            daily, text="📈", width=34, height=28, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2',
            command=self.show_overall_stats
        ).pack(side='left', padx=2)

        # Inline stats strip (streak + week bar + month bar)
        stats = tk.Frame(tc, bg=PALETTE['card'])
        stats.grid(row=4, column=0, sticky='ew', pady=(6, 2))

        self.streak_label = tk.Label(stats, text="🔥 0-day",
                                     bg=PALETTE['card'],
                                     fg=PALETTE['warning'],
                                     font=('Helvetica Neue', 10, 'bold'))
        self.streak_label.pack(side='left', padx=(4, 14))

        tk.Label(stats, text="📅", bg=PALETTE['card'],
                 fg=PALETTE['text_muted']).pack(side='left')
        self.week_fill_lbl = tk.Label(stats, text="",
                                      fg=PALETTE['danger'], bg=PALETTE['card'],
                                      font=('DejaVu Sans Mono', 11, 'bold'))
        self.week_fill_lbl.pack(side='left', padx=(3, 0))
        self.week_empty_lbl = tk.Label(stats, text="",
                                       fg=PALETTE['border'], bg=PALETTE['card'],
                                       font=('DejaVu Sans Mono', 11, 'bold'))
        self.week_empty_lbl.pack(side='left')
        self.weekly_label = tk.Label(stats, text=" 0h/10h",
                                     bg=PALETTE['card'],
                                     fg=PALETTE['text_muted'],
                                     font=('Helvetica Neue', 10))
        self.weekly_label.pack(side='left', padx=(4, 14))

        tk.Label(stats, text="🗓️", bg=PALETTE['card'],
                 fg=PALETTE['text_muted']).pack(side='left')
        self.month_fill_lbl = tk.Label(stats, text="",
                                       fg=PALETTE['danger'], bg=PALETTE['card'],
                                       font=('DejaVu Sans Mono', 11, 'bold'))
        self.month_fill_lbl.pack(side='left', padx=(3, 0))
        self.month_empty_lbl = tk.Label(stats, text="",
                                        fg=PALETTE['border'], bg=PALETTE['card'],
                                        font=('DejaVu Sans Mono', 11, 'bold'))
        self.month_empty_lbl.pack(side='left')
        self.monthly_label = tk.Label(stats, text=" 0h/40h",
                                      bg=PALETTE['card'],
                                      fg=PALETTE['text_muted'],
                                      font=('Helvetica Neue', 10))
        self.monthly_label.pack(side='left', padx=(4, 4))

        # Hidden progress bars (kept for compatibility, occupy zero pixels)
        self.weekly_bar = ttk.Progressbar(left, mode='determinate')
        self.monthly_bar = ttk.Progressbar(left, mode='determinate')

        # Timetable status bar
        tt_bar = tk.Frame(tc, bg=PALETTE['card'])
        tt_bar.grid(row=5, column=0, sticky='ew', pady=(6, 0))
        self._active_timetable_slot_id = None
        self.timetable_status_lbl = tk.Label(
            tt_bar, text="📅 Timetable: checking...",
            bg=PALETTE['card'], fg=PALETTE['text_muted'],
            font=('Helvetica Neue', 9), anchor='w'
        )
        self.timetable_status_lbl.pack(side='left', fill='x', expand=True, padx=(4, 6))
        ctk.CTkButton(
            tt_bar, text="🔄", width=30, height=26, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2',
            command=lambda: self.sync_timetable_slot(auto=False)
        ).pack(side='left', padx=2)
        ctk.CTkButton(
            tt_bar, text="📅 Timetable", width=105, height=26, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], font=('Helvetica Neue', 11),
            cursor='hand2', command=self.open_timetable_dialog
        ).pack(side='left', padx=(2, 0))

        # ---------- Session Type (One-Click Pills) ----------
        _, stc = make_card(left, "📌  SESSION TYPE",
                           row=1, column=0, sticky='ew', pady=(0, 8))
        stc.columnconfigure(0, weight=1)
        self.type_var = tk.StringVar(value="study")
        self._type_pills = {}

        pills_wrap = tk.Frame(stc, bg=PALETTE['card'])
        pills_wrap.grid(row=0, column=0, sticky='ew')

        def _refresh_type_pills(*_):
            current = self.type_var.get()
            for stype, btn in self._type_pills.items():
                if stype == current:
                    btn.configure(
                        fg_color=PALETTE['accent'],
                        hover_color=PALETTE['accent_hover'],
                        text_color='white',
                        border_color=PALETTE['accent'],
                    )
                else:
                    btn.configure(
                        fg_color=PALETTE['card_hover'],
                        hover_color=PALETTE['border'],
                        text_color=PALETTE['text_muted'],
                        border_color=PALETTE['border'],
                    )

        for idx, stype in enumerate(SESSION_TYPES):
            btn = ctk.CTkButton(
                pills_wrap, text=stype.capitalize(),
                width=0, height=28, corner_radius=14,
                border_width=1,
                font=('Helvetica Neue', 11, 'bold'),
                command=lambda s=stype: self.type_var.set(s),
            )
            btn.pack(side='left', padx=(0, 6), pady=2)
            self._type_pills[stype] = btn

        self.type_var.trace_add('write', _refresh_type_pills)
        _refresh_type_pills()

        # ---------- Current Task ----------
        _, tkc = make_card(left, "🎯  CURRENT TASK",
                           row=2, column=0, sticky='ew', pady=(0, 8))
        tkc.columnconfigure(0, weight=1)
        self.task_combo = ttk.Combobox(tkc, textvariable=self.task_var,
                                       state='readonly', width=50,
                                       height=15) # <-- Show 15 items, then scroll
        self.root.option_add('*TCombobox*Listbox.background', PALETTE['card'])
        self.root.option_add('*TCombobox*Listbox.foreground', PALETTE['text'])
        self.task_combo.grid(row=0, column=0, sticky='ew')
        self.task_combo.bind('<<ComboboxSelected>>', self.on_task_combo_select)

        # ---------- Notes ----------
        _, nc = make_card(left, "📝  NOTES FOR THIS SESSION",
                          row=3, column=0, sticky='nsew', pady=(0, 0))
        nc.columnconfigure(0, weight=1)
        nc.rowconfigure(0, weight=1)
        self.notes_text = ctk.CTkTextbox(
            nc, height=150, wrap='word',
            corner_radius=10, border_width=1, border_color=PALETTE['border'],
            fg_color=PALETTE['card_hover'], text_color=PALETTE['text'],
            font=('Helvetica Neue', 12),
        )
        self.notes_text.grid(row=0, column=0, sticky='nsew')

        # ==============================================================
        # RIGHT COLUMN: Subject · Task List · Study Log
        # ==============================================================
        right = tk.Frame(main, bg=PALETTE['bg'])
        right.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
        right.rowconfigure(0, weight=0)
        right.rowconfigure(1, weight=1)
        right.rowconfigure(2, weight=1)
        right.columnconfigure(0, weight=1)

        # ---------- Subject ----------
        _, sc = make_card(right, "📌  SUBJECT",
                          row=0, column=0, sticky='ew', pady=(0, 8))
        sc.columnconfigure(0, weight=1)

        tk.Label(sc, text="Syllabus", bg=PALETTE['card'],
                 fg=PALETTE['text_muted'], font=('Helvetica Neue', 9),
                 anchor='w').grid(row=0, column=0, sticky='ew', pady=(0, 2))
        self.syllabus_var = tk.StringVar()
        self.syllabus_combo = ttk.Combobox(sc, textvariable=self.syllabus_var,
                                           state='readonly')
        self.syllabus_combo.grid(row=1, column=0, sticky='ew', pady=(0, 8))
        self.syllabus_combo.bind('<<ComboboxSelected>>',
                                 lambda e: self.on_syllabus_change())
        self._syllabus_map = {}

        tk.Label(sc, text="Subject", bg=PALETTE['card'],
                 fg=PALETTE['text_muted'], font=('Helvetica Neue', 9),
                 anchor='w').grid(row=2, column=0, sticky='ew', pady=(0, 2))
        self.subject_var = tk.StringVar()
        self.subject_combo = ttk.Combobox(sc, textvariable=self.subject_var,
                                          state='readonly')
        self.subject_combo.grid(row=3, column=0, sticky='ew')
        self.subject_combo.bind('<<ComboboxSelected>>',
                                self.on_subject_combo_select)

        self.load_syllabus_list()
        self._build_syllabus_cache()   # <-- NEW: Build cache immediately on startup
        self.refresh_subject_list()

        # ---------- Task List ----------
        _, tlc = make_card(right, "📋  TASK LIST",
                           row=1, column=0, sticky='nsew', pady=(0, 8))
        tlc.columnconfigure(0, weight=1)
        tlc.rowconfigure(2, weight=1)

        add = tk.Frame(tlc, bg=PALETTE['card'])
        add.grid(row=0, column=0, sticky='ew', pady=(0, 6))
        self.task_entry = ctk.CTkEntry(
            add, placeholder_text="Add a task...", height=32, corner_radius=8,
            fg_color=PALETTE['card_hover'], border_color=PALETTE['border'],
            border_width=1, text_color=PALETTE['text'],
            placeholder_text_color=PALETTE['text_muted']
        )
        self.task_entry.pack(side='left', fill='x', expand=True, padx=(0, 6))
        self.task_entry.bind('<Return>', lambda e: self.add_task())

        # Global shortcuts (ignored when typing in Entry/Text)
        def _on_space(e):
            if e.widget.winfo_class() in ('Entry', 'TEntry', 'Text', 'Spinbox', 'TSpinbox'):
                return
            if self.timer_running and not self.paused:
                self.pause_timer()
            else:
                self.start_timer()
            return "break"

        self.root.bind('<space>', _on_space)
        self.root.bind('<Control-r>', lambda e: self.reset_timer())
        self.root.bind('<Control-s>', lambda e: self.show_overall_stats())
        ctk.CTkButton(
            add, text="➕", width=34, height=32, corner_radius=8,
            fg_color=PALETTE['accent'], hover_color=PALETTE['accent_hover'],
            text_color='white', cursor='hand2',
            command=self.add_task
        ).pack(side='left', padx=2)
        ctk.CTkButton(
            add, text="📋", width=34, height=32, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2',
            command=self.bulk_add_tasks
        ).pack(side='left', padx=2)

        pri = tk.Frame(tlc, bg=PALETTE['card'])
        pri.grid(row=1, column=0, sticky='ew', pady=(0, 6))
        tk.Label(pri, text="Priority", bg=PALETTE['card'],
                 fg=PALETTE['text_muted'], font=('Helvetica Neue', 9)
                 ).pack(side='left', padx=(0, 6))
        self.priority_var = tk.StringVar(value="3")
        ttk.Spinbox(pri, from_=0, to=9, textvariable=self.priority_var,
                    width=4).pack(side='left', padx=(0, 6))
        tk.Label(pri, text="(1=high, 9=low, 0=lowest)",
                 bg=PALETTE['card'], fg=PALETTE['text_muted'],
                 font=('Helvetica Neue', 8)).pack(side='left')

        lb_wrap = tk.Frame(tlc, bg=PALETTE['card'])
        lb_wrap.grid(row=2, column=0, sticky='nsew', pady=(0, 6))
        lb_wrap.columnconfigure(0, weight=1)
        lb_wrap.rowconfigure(0, weight=1)

        self.task_listbox = tk.Listbox(
            lb_wrap, height=6,
            bg=PALETTE['card_hover'], fg=PALETTE['text'],
            selectbackground=PALETTE['accent'], selectforeground='white',
            relief='flat', borderwidth=0, highlightthickness=0,
            activestyle='none')
        self.task_listbox.grid(row=0, column=0, sticky='nsew')
        sb2 = ttk.Scrollbar(lb_wrap, orient='vertical',
                            command=self.task_listbox.yview)
        sb2.grid(row=0, column=1, sticky='ns')
        self.task_listbox.config(yscrollcommand=sb2.set)
        self.task_listbox.bind('<<ListboxSelect>>', self.on_task_select)
        self.task_listbox.bind('<Double-Button-1>', lambda e: self.edit_task())

        btns = tk.Frame(tlc, bg=PALETTE['card'])
        btns.grid(row=3, column=0, sticky='ew')
        for txt, cmd in [
            ("🗑", self.remove_task),
            ("✏️", self.edit_task),
            ("✅", self.toggle_complete),
            ("🔢", self.set_priority),
            ("🧹", self.clear_all_tasks),
        ]:
            ctk.CTkButton(
                btns, text=txt, width=36, height=30, corner_radius=8,
                fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
                text_color=PALETTE['text'], cursor='hand2',
                command=cmd
            ).pack(side='left', padx=2)
        self.show_completed_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            btns, text="Show done",
            variable=self.show_completed_var,
            command=self.refresh_task_list,
            checkbox_width=18, checkbox_height=18, corner_radius=5,
            fg_color=PALETTE['accent'], hover_color=PALETTE['accent_hover'],
            border_color=PALETTE['border'], text_color=PALETTE['text_muted'],
            font=('Helvetica Neue', 11)
        ).pack(side='right', padx=4)

        # ---------- Study Log ----------
        _, lc = make_card(right, "📜  STUDY LOG",
                          row=2, column=0, sticky='nsew')
        lc.columnconfigure(0, weight=1)
        lc.rowconfigure(1, weight=1)

        head = tk.Frame(lc, bg=PALETTE['card'])
        head.grid(row=0, column=0, sticky='ew', pady=(0, 6))
        tk.Label(head, text="Double-click an entry to edit",
                 bg=PALETTE['card'], fg=PALETTE['text_muted'],
                 font=('Helvetica Neue', 8)).pack(side='left')
        ctk.CTkButton(
            head, text="✏️ Edit Entry", width=100, height=28, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], font=('Helvetica Neue', 11),
            cursor='hand2', command=self.open_edit_log_dialog
        ).pack(side='right')

        self.log_text = scrolledtext.ScrolledText(
            lc, height=8, wrap='word', state='disabled',
            bg=PALETTE['card_hover'], fg=PALETTE['text'],
            relief='flat', borderwidth=0, padx=8, pady=6, cursor='hand2')
        self.log_text.grid(row=1, column=0, sticky='nsew')
        self.log_text.bind('<Double-Button-1>', self._on_log_double_click)

        self._apply_hand_cursors(self.root)

    def _apply_hand_cursors(self, root_widget):
        """Show hand pointer on all clickable buttons, dropdowns, checkboxes, and lists."""
        interactive_types = (
            ttk.Button, tk.Button, ttk.Checkbutton,
            ttk.Combobox, ttk.Spinbox, tk.Listbox,
            ctk.CTkButton, ctk.CTkCheckBox, ctk.CTkComboBox,
            ctk.CTkOptionMenu, ctk.CTkSwitch, ctk.CTkSegmentedButton,
        )

        def _walk(w, force=False):
            is_interactive = force or isinstance(w, interactive_types)
            if is_interactive:
                try:
                    w.configure(cursor='hand2')
                except Exception:
                    pass
            for child in w.winfo_children():
                _walk(child, force=is_interactive)

        _walk(root_widget, force=False)

    # ---------- TASK MANAGEMENT (unchanged from original) ----------
    def load_tasks(self):
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT id, task_text, priority, completed FROM pomodoro_tasks
            ORDER BY
                CASE priority WHEN 1 THEN 0 WHEN 0 THEN 2 ELSE 1 END,
                priority,
                task_text ASC   -- <-- added alphabetical sorting
        """)
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
        return rows

    def save_tasks(self, tasks):
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM pomodoro_tasks")
        for task in tasks:
            cursor.execute("INSERT INTO pomodoro_tasks (id, task_text, priority, completed) VALUES (%s, %s, %s, %s)",
                           (task['id'], task['task_text'], task['priority'], task['completed']))
        conn.commit()
        cursor.close()
        conn.close()

    def add_task(self):
        text = self.task_entry.get().strip()
        if not text:
            return
        try:
            priority = int(self.priority_var.get())
            if priority < 0 or priority > 9:
                priority = 3
        except:
            priority = 3
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("INSERT INTO pomodoro_tasks (task_text, priority, completed) VALUES (%s, %s, 0)", (text, priority))
        conn.commit()
        cursor.close()
        conn.close()
        self.task_entry.delete(0, tk.END)
        self.tasks = self.load_tasks()
        self.refresh_task_list()
        self.update_task_combo()

    def bulk_add_tasks(self):
        bulk_win = tk.Toplevel(self.root)
        bulk_win.title("Bulk Add Tasks")
        bulk_win.geometry("400x350")
        bulk_win.resizable(True, True)
        bulk_win.configure(bg="#1e2a3a")

        ttk.Label(bulk_win, text="Enter one task per line:", font=("Helvetica", 10)).pack(pady=5)
        ttk.Label(bulk_win, text="Priority will be applied to all tasks.", font=("Helvetica", 9)).pack()

        text_area = scrolledtext.ScrolledText(bulk_win, height=10, wrap=tk.WORD)
        text_area.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        bulk_priority_frame = ttk.Frame(bulk_win)
        bulk_priority_frame.pack(pady=5)
        ttk.Label(bulk_priority_frame, text="Priority for all:").pack(side=tk.LEFT, padx=5)
        bulk_priority_var = tk.StringVar(value="3")
        ttk.Spinbox(bulk_priority_frame, from_=0, to=9, textvariable=bulk_priority_var, width=5).pack(side=tk.LEFT, padx=5)
        ttk.Label(bulk_priority_frame, text="(1=Highest, 9=High, 0=Lowest)").pack(side=tk.LEFT, padx=5)

        def do_bulk_add():
            text = text_area.get("1.0", tk.END).strip()
            if not text:
                return
            try:
                priority = int(bulk_priority_var.get())
                if priority < 0 or priority > 9:
                    priority = 3
            except:
                priority = 3
            lines = [line.strip() for line in text.split('\n') if line.strip()]
            if not lines:
                return
            conn = get_connection()
            cursor = conn.cursor()
            for line in lines:
                cursor.execute("INSERT INTO pomodoro_tasks (task_text, priority, completed) VALUES (%s, %s, 0)",
                               (line, priority))
            conn.commit()
            cursor.close()
            conn.close()
            self.tasks = self.load_tasks()
            self.refresh_task_list()
            self.update_task_combo()
            bulk_win.destroy()
            messagebox.showinfo("Bulk Add", f"Added {len(lines)} tasks.")

        btn_frame = ttk.Frame(bulk_win)
        btn_frame.pack(pady=5)
        ttk.Button(btn_frame, text="Add All", command=do_bulk_add).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="Cancel", command=bulk_win.destroy).pack(side=tk.LEFT, padx=5)

    def remove_task(self):
        selection = self.task_listbox.curselection()
        if not selection:
            return
        index = selection[0]
        task_id = self.task_listbox_task_ids[index]
        task = next((t for t in self.tasks if t['id'] == task_id), None)
        if not task:
            return

        # Check if this task has any log entries
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM pomodoro_log WHERE task_id = %s", (task_id,))
        log_count = cursor.fetchone()[0]
        cursor.close()
        conn.close()

        if log_count > 0:
            msg = (f"This task has {log_count} log entries.\n"
                "If you delete it, those sessions will become 'Uncategorized'.\n\n"
                "Do you want to reassign these logs to another task?")
            answer = messagebox.askyesnocancel("Task has history", msg)
            if answer is None:   # Cancel
                return
            if answer:           # Yes – reassign
                # Get list of other active tasks (excluding the one being deleted)
                other_tasks = [t for t in self.tasks if t['id'] != task_id and not t['completed']]
                if not other_tasks:
                    messagebox.showinfo("No other tasks", "There are no other active tasks. The logs will be set to NULL (Uncategorized).")
                    new_task_id = None
                else:
                    # Show a simple dialog to choose a task
                    task_names = [f"[P{t['priority']}] {t['task_text']}" for t in other_tasks]
                    import tkinter.simpledialog
                    choice = tkinter.simpledialog.askinteger(
                        "Reassign logs",
                        "Select a task to reassign the logs to:\n\n" +
                        "\n".join(f"{i+1}. {name}" for i, name in enumerate(task_names)) +
                        "\n\nEnter 0 to set logs to NULL (Uncategorized).",
                        minvalue=0, maxvalue=len(other_tasks)
                    )
                    if choice is None or choice == 0:
                        new_task_id = None
                    else:
                        new_task_id = other_tasks[choice-1]['id']

                # Update logs
                conn = get_connection()
                cursor = conn.cursor()
                cursor.execute("UPDATE pomodoro_log SET task_id = %s WHERE task_id = %s", (new_task_id, task_id))
                conn.commit()
                cursor.close()
                conn.close()
            else:   # No – delete anyway, leaving logs uncategorized
                pass  # fall through to deletion

        # Proceed with deletion
        confirm = messagebox.askyesno("Remove Task", "Delete this task permanently?")
        if not confirm:
            return

        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM pomodoro_tasks WHERE id = %s", (task_id,))
        conn.commit()
        cursor.close()
        conn.close()

        self.tasks = self.load_tasks()
        self.refresh_task_list()
        self.update_task_combo()

    def save_log_changes(self):
        """Parse the log text and update only changed entries."""
        content = self.log_text.get("1.0", tk.END).strip()
        if not content:
            messagebox.showinfo("No content", "The log is empty. Nothing to save.")
            return

        if not messagebox.askyesno("Save Log",
                                "This will update only the changed entries.\n"
                                "Any entry missing a valid ID will be skipped.\n\n"
                                "Continue?"):
            return

        import re

        # Split by the separator line
        blocks = content.split("-" * 40 + "\n")
        updated = 0
        inserted = 0
        unchanged = 0
        errors = []

        for block in blocks:
            block = block.strip()
            if not block:
                continue
            lines = block.split('\n')
            if not lines:
                continue

            # First line: "[#87] 2024-01-01 10:00:00 - 25 min ..."
            first_line = lines[0].strip()

            # Extract log ID
            id_match = re.search(r'^\[#(\d+)\]', first_line)
            log_id = int(id_match.group(1)) if id_match else None

            # Extract timestamp and duration
            match = re.match(r'^(?:\[\#\d+\]\s*)?(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) - (\d+) min', first_line)
            if not match:
                errors.append(f"Invalid format in block: {first_line[:50]}...")
                continue
            timestamp_str = match.group(1)
            duration = int(match.group(2))

            # Optional task, subject, session type
            task_name = None
            subject = None
            session_type = "study"

            task_match = re.search(r'\[Task:\s*(.*?)\]', first_line)
            if task_match:
                task_name = task_match.group(1).strip()

            subject_match = re.search(r'\[Subject:\s*(.*?)\]', first_line)
            if subject_match:
                subject = _strip_syllabus_tag(subject_match.group(1))

            type_match = re.search(r'\((\w+)\)', first_line)
            if type_match:
                session_type = type_match.group(1)

            # Trust whatever session type is in the log text.
            # The database column is VARCHAR(50), so it accepts custom types
            # like 'class' or 'newspaper' safely.
            if not session_type:
                session_type = 'study'

            # Notes
            notes_lines = []
            for line in lines[1:]:
                if line.strip().startswith("-" * 40):
                    break
                if line.strip().startswith("Notes:"):
                    notes_lines.append(line.strip()[6:].strip())
                elif notes_lines:
                    notes_lines.append(line.strip())
            notes = "\n".join(notes_lines) if notes_lines else None

            # Resolve task_id from task_name
            task_id = None
            if task_name:
                conn = get_connection()
                cursor = conn.cursor(buffered=True)  # <-- ADD buffered=True
                cursor.execute("SELECT id FROM pomodoro_tasks WHERE task_text = %s", (task_name,))
                row = cursor.fetchone()
                if row:
                    task_id = row[0]
                else:
                    messagebox.showwarning("Task not found", f"Task '{task_name}' not found. It will be set to NULL.")
                cursor.close()
                conn.close()

            # Resolve subject_id from subject text (self-healing)
            subject_id = None
            resolved_subject_name = subject  # what we actually store
            if subject:
                conn = get_connection()
                cursor = conn.cursor(dictionary=True, buffered=True)  # <-- ADD buffered=True

                # 1. Exact match
                cursor.execute(
                    "SELECT id, name FROM subjects WHERE name = %s",
                    (subject,)
                )
                row = cursor.fetchone()

                # 2. Normalized match — strip "N. " prefix, compare case-insensitively
                if not row:
                    import re as _re
                    def _norm(s):
                        return _re.sub(r'^\d+\.\s*', '', s or '').strip().lower()
                    target = _norm(subject)
                    cursor.execute(
                        "SELECT id, name FROM subjects WHERE active = 1"
                    )
                    for c in cursor.fetchall():
                        if _norm(c['name']) == target:
                            row = c
                            break

                if row:
                    subject_id = row['id']
                    resolved_subject_name = row['name']  # canonical spelling
                else:
                    messagebox.showwarning(
                        "Subject not found",
                        f"Subject '{subject}' not found. It will be set to NULL.\n\n"
                        f"Tip: add this subject to your syllabus, or rename "
                        f"the log entry manually."
                    )
                cursor.close()
                conn.close()

            # Now update ONLY. Never insert from the editor.
            conn = get_connection()
            cursor = conn.cursor(buffered=True)
            if log_id:
                cursor.execute("SELECT id FROM pomodoro_log WHERE id = %s", (log_id,))
                if cursor.fetchone():
                    cursor.execute("""
                        UPDATE pomodoro_log
                        SET timestamp = %s, duration_min = %s, subject = %s, subject_id = %s,
                            notes = %s, task_id = %s, session_type = %s
                        WHERE id = %s
                    """, (timestamp_str, duration, resolved_subject_name, subject_id, notes, task_id, session_type, log_id))
                    if cursor.rowcount > 0:
                        updated += 1
                    else:
                        unchanged += 1
                else:
                    errors.append(f"Log ID #{log_id} not found in the database. Entry skipped.")
            else:
                # If there is no ID at all, skip it safely.
                errors.append(f"Entry missing ID, skipped: {first_line[:40]}...")
            conn.commit()
            cursor.close()
            conn.close()

        # Show errors if any (indented correctly)
        if errors:
            messagebox.showerror("Errors", f"Encountered errors:\n" + "\n".join(errors[:5]))

        # Refresh log display
        self.log = self.load_log()
        self.refresh_log()
        # Turn off edit mode
        self.edit_log_var.set(False)
        self.toggle_edit_mode()

        # --- Natural language summary ---
        if updated == 0 and inserted == 0:
            msg = "No changes were made. Everything is already up to date."
        else:
            parts = []
            if updated > 0:
                parts.append(f"updated {updated} entr{'y' if updated == 1 else 'ies'}")
            if inserted > 0:
                parts.append(f"added {inserted} new entr{'y' if inserted == 1 else 'ies'}")
            msg = "Successfully " + " and ".join(parts) + "."

        if self.root.winfo_exists():
            messagebox.showinfo("Done", msg)

    def _on_log_double_click(self, event=None):
        """Detect the [#ID] of the clicked log block and open the structured editor."""
        if not self.log:
            return
        try:
            idx = self.log_text.index(f"@{event.x},{event.y}") if event else self.log_text.index("insert")
            line_no = int(idx.split(".")[0])
            for ln in range(line_no, 0, -1):
                line_text = self.log_text.get(f"{ln}.0", f"{ln}.end")
                m = re.match(r'^\[#(\d+)\]', line_text.strip())
                if m:
                    self.open_edit_log_dialog(log_id=int(m.group(1)))
                    return
                if line_text.strip().startswith("-" * 20) and ln < line_no:
                    break
        except Exception:
            pass
        self.open_edit_log_dialog()

    def open_edit_log_dialog(self, log_id=None):
        """Structured modal editor for study log entries (zero regex fragility)."""
        if not self.log:
            messagebox.showinfo("Study Log", "No study sessions logged yet.")
            return

        recent = self.log[:50]
        entry_by_label = {}
        entry_labels = []
        default_label = None

        for e in recent:
            subj = e.get('subject') or 'No Subject'
            stype = e.get('session_type') or 'study'
            lbl = f"[#{e['id']}] {e['timestamp']} • {e['duration_min']}m • {subj} ({stype})"
            entry_labels.append(lbl)
            entry_by_label[lbl] = e
            if log_id is not None and e['id'] == log_id:
                default_label = lbl

        if not default_label and entry_labels:
            default_label = entry_labels[0]

        # Load syllabi + subjects grouped by syllabus & paper (just like Pomodoro's main UI)
        from collections import OrderedDict
        conn = get_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("""
            SELECT s.id, s.name,
                   p.paper_key, p.display_name AS paper_display,
                   sy.display_name AS syllabus_display
            FROM subjects s
            JOIN papers p   ON p.paper_key = s.paper
            JOIN syllabi sy ON sy.id = p.syllabus_id
            WHERE s.active = 1 AND p.active = 1 AND sy.active = 1
            ORDER BY sy.display_order, sy.display_name,
                     p.display_order, p.display_name,
                     s.chapter, s.name
        """)
        subj_rows = cur.fetchall()
        cur.close()
        conn.close()

        syll_list = list(OrderedDict.fromkeys(r['syllabus_display'] for r in subj_rows))
        subj_name_to_syll = {}
        subj_name_to_id = {}
        for r in subj_rows:
            subj_name_to_syll.setdefault(r['name'], r['syllabus_display'])
            subj_name_to_id.setdefault(r['name'], r['id'])

        win = tk.Toplevel(self.root)
        win.title("✏️ Edit Study Log")
        win.geometry("580x560")
        win.minsize(520, 500)
        win.configure(bg=PALETTE['bg'])
        win.transient(self.root)

        def _safe_grab():
            if win.winfo_exists():
                try:
                    win.wait_visibility()
                    win.grab_set()
                except tk.TclError:
                    pass

        win.after(10, _safe_grab)

        card = tk.Frame(win, bg=PALETTE['card'], padx=18, pady=16)
        card.pack(fill='both', expand=True, padx=14, pady=14)
        card.columnconfigure(1, weight=1)

        def _lbl(row, text):
            tk.Label(card, text=text, bg=PALETTE['card'], fg=PALETTE['text_muted'],
                     font=('Helvetica Neue', 9, 'bold'), anchor='w'
                     ).grid(row=row, column=0, sticky='w', pady=5, padx=(0, 12))

        _lbl(0, "Log Entry")
        entry_var = tk.StringVar(value=default_label)
        entry_combo = ttk.Combobox(card, textvariable=entry_var, values=entry_labels, state='readonly')
        entry_combo.grid(row=0, column=1, sticky='ew', pady=5)

        _lbl(1, "Timestamp")
        ts_var = tk.StringVar()
        ttk.Entry(card, textvariable=ts_var).grid(row=1, column=1, sticky='ew', pady=5)

        _lbl(2, "Duration (min)")
        dur_var = tk.StringVar()
        ttk.Spinbox(card, from_=1, to=300, textvariable=dur_var, width=10).grid(row=2, column=1, sticky='w', pady=5)

        _lbl(3, "Session Type")
        stype_var = tk.StringVar()
        ttk.Combobox(card, textvariable=stype_var, values=SESSION_TYPES).grid(row=3, column=1, sticky='ew', pady=5)

        _lbl(4, "Syllabus")
        syll_var = tk.StringVar()
        syll_combo = ttk.Combobox(card, textvariable=syll_var, values=syll_list, state='readonly')
        syll_combo.grid(row=4, column=1, sticky='ew', pady=5)

        _lbl(5, "Subject")
        subj_var = tk.StringVar()
        subj_combo = ttk.Combobox(card, textvariable=subj_var, state='readonly')
        subj_combo.grid(row=5, column=1, sticky='ew', pady=5)

        _lbl(6, "Task")
        task_var = tk.StringVar()
        task_combo = ttk.Combobox(card, textvariable=task_var, state='readonly')
        task_combo.grid(row=6, column=1, sticky='ew', pady=5)

        _lbl(7, "Notes")
        notes_box = scrolledtext.ScrolledText(
            card, height=5, wrap='word',
            bg=PALETTE['card_hover'], fg=PALETTE['text'],
            insertbackground=PALETTE['text'], relief='flat', borderwidth=0, padx=8, pady=6
        )
        notes_box.grid(row=7, column=1, sticky='nsew', pady=5)
        card.rowconfigure(7, weight=1)

        active_id = {'id': None}
        modal_subj_map = {}   # display_label -> (id, canonical_name)
        modal_task_map = {"(None)": None}

        def _refresh_modal_subjects(preserve_name=None):
            modal_subj_map.clear()
            sel_syll = syll_var.get()
            by_paper = OrderedDict()
            for r in subj_rows:
                if sel_syll and r['syllabus_display'] != sel_syll:
                    continue
                by_paper.setdefault(r['paper_key'], {
                    'display': r['paper_display'],
                    'subjects': [],
                })['subjects'].append(r)

            opts = ["(None)"]
            chosen_lbl = "(None)"
            for _, bucket in by_paper.items():
                opts.append(f"── {bucket['display']} ──")
                for idx, s in enumerate(bucket['subjects'], 1):
                    bare = _strip_number_prefix(s['name'])
                    lbl = f"   {idx:>2}. {bare}"
                    opts.append(lbl)
                    modal_subj_map[lbl] = (s['id'], s['name'])
                    if preserve_name and s['name'] == preserve_name:
                        chosen_lbl = lbl

            if preserve_name and chosen_lbl == "(None)":
                opts.append(preserve_name)
                modal_subj_map[preserve_name] = (subj_name_to_id.get(preserve_name), preserve_name)
                chosen_lbl = preserve_name

            subj_combo['values'] = opts
            subj_var.set(chosen_lbl)
            _refresh_modal_tasks()

        def _refresh_modal_tasks(preserve_task_id=None):
            modal_task_map.clear()
            modal_task_map["(None)"] = None
            opts = ["(None)"]

            sel_lbl = subj_var.get()
            sel_info = modal_subj_map.get(sel_lbl)
            sel_subj = sel_info[1] if sel_info else (None if sel_lbl == "(None)" else sel_lbl)

            chosen_task = "(None)"
            for t in self.tasks:
                raw_text = t['task_text']
                resolved = self._resolve_task_text(raw_text)
                is_syll_task = raw_text.startswith('Pretest') or bool(re.match(r'^P\d+-', raw_text))
                if sel_subj and is_syll_task and sel_subj not in resolved:
                    if preserve_task_id is None or t['id'] != preserve_task_id:
                        continue
                tlbl = f"[P{t['priority']}] {resolved}"
                opts.append(tlbl)
                modal_task_map[tlbl] = t['id']
                if preserve_task_id is not None and t['id'] == preserve_task_id:
                    chosen_task = tlbl

            task_combo['values'] = opts
            if preserve_task_id is not None:
                task_var.set(chosen_task)
            elif task_var.get() not in opts:
                task_var.set("(None)")

        def _on_modal_syll_change(_e=None):
            _refresh_modal_subjects()

        def _on_modal_subj_change(_e=None):
            lbl = subj_var.get()
            if lbl and lbl.startswith("──"):
                vals = list(subj_combo['values'])
                try:
                    i = vals.index(lbl)
                    for v in vals[i + 1:]:
                        if not v.startswith("──"):
                            subj_var.set(v)
                            break
                except ValueError:
                    pass
            _refresh_modal_tasks()

        syll_combo.bind('<<ComboboxSelected>>', _on_modal_syll_change)
        subj_combo.bind('<<ComboboxSelected>>', _on_modal_subj_change)

        def _populate(*_):
            e = entry_by_label.get(entry_var.get())
            if not e:
                return
            active_id['id'] = e['id']
            ts_var.set(e['timestamp'])
            dur_var.set(str(e['duration_min']))
            stype_var.set(e.get('session_type') or 'study')

            s_val = e.get('subject') or ""
            target_syll = subj_name_to_syll.get(s_val) or self.syllabus_var.get() or (syll_list[0] if syll_list else "")
            if target_syll:
                syll_var.set(target_syll)
            _refresh_modal_subjects(preserve_name=s_val or None)
            _refresh_modal_tasks(preserve_task_id=e.get('task_id'))

            notes_box.delete("1.0", tk.END)
            notes_box.insert("1.0", e.get('notes') or "")

        entry_combo.bind('<<ComboboxSelected>>', _populate)
        _populate()

        def _save():
            eid = active_id['id']
            if not eid:
                return
            ts_str = ts_var.get().strip()
            try:
                datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
                dur_val = int(dur_var.get().strip())
                if dur_val <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Invalid Input",
                                     "Enter a valid timestamp (YYYY-MM-DD HH:MM:SS) and positive duration.",
                                     parent=win)
                return

            stype_val = stype_var.get().strip() or 'study'
            s_choice = subj_var.get()
            if s_choice in ("(None)", "") or s_choice.startswith("──"):
                subj_val, subj_id_val = None, None
            elif s_choice in modal_subj_map:
                subj_id_val, subj_val = modal_subj_map[s_choice]
            else:
                subj_val = s_choice
                subj_id_val = subj_name_to_id.get(subj_val)
            t_id_val = modal_task_map.get(task_var.get())
            notes_val = notes_box.get("1.0", tk.END).strip() or None

            c = get_connection()
            cur2 = c.cursor()
            cur2.execute("""
                UPDATE pomodoro_log
                SET timestamp = %s, duration_min = %s, subject = %s, subject_id = %s,
                    notes = %s, task_id = %s, session_type = %s
                WHERE id = %s
            """, (ts_str, dur_val, subj_val, subj_id_val, notes_val, t_id_val, stype_val, eid))
            c.commit()
            cur2.close()
            c.close()

            self.log = self.load_log()
            self.today_count = self.count_today_pomodoros()
            self.refresh_log()
            self.update_progress()
            self.refresh_badges()
            win.destroy()

        def _delete():
            eid = active_id['id']
            if not eid:
                return
            if not messagebox.askyesno("Delete Log Entry",
                                       f"Permanently delete log entry #{eid}?",
                                       parent=win):
                return
            c = get_connection()
            cur2 = c.cursor()
            cur2.execute("DELETE FROM pomodoro_log WHERE id = %s", (eid,))
            c.commit()
            cur2.close()
            c.close()

            self.log = self.load_log()
            self.today_count = self.count_today_pomodoros()
            self.refresh_log()
            self.update_progress()
            self.refresh_badges()
            win.destroy()

        btns = tk.Frame(card, bg=PALETTE['card'])
        btns.grid(row=8, column=0, columnspan=2, sticky='ew', pady=(12, 0))
        ttk.Button(btns, text="🗑 Delete", style='Ghost.TButton', command=_delete).pack(side='left')
        ttk.Button(btns, text="Cancel", style='Ghost.TButton', command=win.destroy).pack(side='right', padx=(6, 0))
        ttk.Button(btns, text="💾 Save Changes", style='Accent.TButton', command=_save).pack(side='right')

    def toggle_edit_mode(self):
        """Enable/disable editing of the study log."""
        if self.edit_log_var.get():
            # Enable editing
            self.log_text.config(state=tk.NORMAL)
            self.save_log_btn.grid()          # show save button
        else:
            # Disable editing and hide save button
            self.log_text.config(state=tk.DISABLED)
            self.save_log_btn.grid_remove()   # hide save button

    def toggle_complete(self):
        selection = self.task_listbox.curselection()
        if not selection:
            messagebox.showinfo("Info", "Select a task first.")
            return
        index = selection[0]
        task_id = self.task_listbox_task_ids[index]
        task = next((t for t in self.tasks if t['id'] == task_id), None)
        if not task:
            return
        new_status = 0 if task['completed'] else 1
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE pomodoro_tasks SET completed = %s WHERE id = %s", (new_status, task_id))
        conn.commit()
        cursor.close()
        conn.close()
        self.tasks = self.load_tasks()
        self.refresh_task_list()
        self.update_task_combo()
        status_text = "Un-completed" if new_status == 0 else "Completed"
        messagebox.showinfo("Task Updated", f"Task {status_text}!")

    def set_priority(self):
        selection = self.task_listbox.curselection()
        if not selection:
            messagebox.showinfo("Info", "Select a task first.")
            return
        index = selection[0]
        task_id = self.task_listbox_task_ids[index]
        task = next((t for t in self.tasks if t['id'] == task_id), None)
        if not task:
            return

        new_priority = simpledialog.askinteger(
            "Set Priority",
            f"Enter new priority (0-9) for:\n{task['task_text']}\n\n"
            "1 = Highest, 9 = High, 0 = Lowest\n"
            f"Current: {task['priority']}",
            minvalue=0, maxvalue=9,
            initialvalue=task['priority']
        )
        if new_priority is None:
            return
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE pomodoro_tasks SET priority = %s WHERE id = %s", (new_priority, task_id))
        conn.commit()
        cursor.close()
        conn.close()
        self.tasks = self.load_tasks()
        self.refresh_task_list()
        self.update_task_combo()
        messagebox.showinfo("Priority Updated", f"Priority set to {new_priority}.")

    def clear_all_tasks(self):
        if not self.tasks:
            return
        confirm = messagebox.askyesno("Clear All", "Delete all tasks?")
        if not confirm:
            return
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM pomodoro_tasks")
        conn.commit()
        cursor.close()
        conn.close()
        self.tasks = self.load_tasks()
        self.refresh_task_list()
        self.update_task_combo()

    def _build_syllabus_cache(self):
        """Fetch all papers/chapters ONCE and store them in memory for instant lookup."""
        self._syllabus_task_cache = {}
        self._subject_to_paper = {}  # <-- NEW: Maps subject name to paper
        syllabus_key = self._syllabus_map.get(self.syllabus_var.get())
        if not syllabus_key:
            return

        try:
            conn = get_connection()
            cursor = conn.cursor(dictionary=True)

            # 1. Get all papers for this syllabus
            cursor.execute("""
                SELECT p.paper_key FROM papers p
                JOIN syllabi sy ON p.syllabus_id = sy.id
                WHERE sy.syllabus_key = %s
                ORDER BY p.display_order, p.display_name
            """, (syllabus_key,))
            papers = cursor.fetchall()

            paper_map = {}
            pretest_paper = None
            for i, p in enumerate(papers, 1):
                pk = p['paper_key']
                if 'pretest' in pk:
                    pretest_paper = pk
                else:
                    paper_map[i] = pk

            # 2. Get all chapters and subjects in one big query
            cursor.execute("""
                SELECT s.paper, s.chapter AS subj, c.chapter_code AS chap,
                       s.name AS subj_name, c.name AS chap_name
                FROM chapters c
                JOIN subjects s ON c.subject_id = s.id
                WHERE s.paper IN (
                    SELECT paper_key FROM papers p
                    JOIN syllabi sy ON p.syllabus_id = sy.id
                    WHERE sy.syllabus_key = %s
                )
            """, (syllabus_key,))

            # 3. Build the lookup dictionary
            for row in cursor.fetchall():
                paper = row['paper']
                subj = str(int(row['subj']))
                chap = str(int(row['chap']))
                name = f"({row['subj_name']} - {row['chap_name']})"

                if paper == pretest_paper:
                    self._syllabus_task_cache[f"Pretest {subj}.{chap}"] = name
                    self._subject_to_paper[row['subj_name']] = 'Pretest'  # <-- NEW
                else:
                    for p_num, pk in paper_map.items():
                        if pk == paper:
                            self._syllabus_task_cache[f"P{p_num}-{subj}.{chap}"] = name
                            self._subject_to_paper[row['subj_name']] = f"P{p_num}"  # <-- NEW
                            break

            cursor.close()
            conn.close()
        except Exception as e:
            print(f"[Cache Build Error] {e}")

    def _resolve_task_text(self, text):
        """Translates codes using the in-memory cache (0.00s execution)."""
        if not text or not self._syllabus_task_cache:
            return text

        text_stripped = text.strip()

        # Standard: P1-A1.1
        match = re.match(r'^P(\d+)-([A-Za-z]*)(\d+)\.(\d+)$', text_stripped, re.IGNORECASE)
        if match:
            p_num = match.group(1)
            subj = str(int(match.group(3)))  # Removes leading zeros
            chap = str(int(match.group(4)))
            key = f"P{p_num}-{subj}.{chap}"
            if key in self._syllabus_task_cache:
                return f"{text} {self._syllabus_task_cache[key]}"
            return text

        # Pretest: Pretest 01.2 or pretest-1.2
        pt_match = re.match(r'^[Pp]retest[\s-]+(\d+)\.(\d+)$', text_stripped, re.IGNORECASE)
        if pt_match:
            subj = str(int(pt_match.group(1)))
            chap = str(int(pt_match.group(2)))
            key = f"Pretest {subj}.{chap}"
            if key in self._syllabus_task_cache:
                return f"{text} {self._syllabus_task_cache[key]}"
            return text

        return text

    def refresh_task_list(self):
        self.task_listbox.delete(0, tk.END)
        self.task_listbox_task_ids = []
        show_completed = self.show_completed_var.get()
        for task in self.tasks:
            if not show_completed and task['completed']:
                continue
            priority = task['priority']
            if priority == 1:
                icon = '🔴'
            elif priority in (2, 3):
                icon = '🟧'
            elif priority in (4, 5, 6):
                icon = '🟨'
            elif priority in (7, 8, 9):
                icon = '🟩'
            else:
                icon = '⬜'
            display_text = self._resolve_task_text(task['task_text'])
            label = f"[P{priority}] {icon} {display_text}"
            if task['completed']:
                label += " ✓"
            self.task_listbox.insert(tk.END, label)
            self.task_listbox_task_ids.append(task['id'])
        self.update_task_combo()

    def refresh_subject_list(self):
        """
        Load subjects for the currently selected syllabus, grouped by
        paper. Each paper's subjects are re-numbered from 1 in the
        dropdown — independently of whatever number is baked into the
        stored name.
        """
        from collections import OrderedDict

        syllabus_key = self._syllabus_map.get(self.syllabus_var.get())

        if not syllabus_key:
            self.subject_combo['values'] = []
            self.subject_var.set('')
            self._subject_label_to_name = {}
            return

        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT
                p.paper_key,
                p.display_name  AS paper_display,
                s.chapter       AS subject_code,
                s.name          AS subject_name
            FROM subjects s
            JOIN papers p   ON p.paper_key = s.paper
            JOIN syllabi sy ON sy.id       = p.syllabus_id
            WHERE s.active = 1
              AND sy.syllabus_key = %s
            ORDER BY p.display_order, p.display_name,
                     s.chapter, s.name
        """, (syllabus_key,))
        rows = cursor.fetchall()
        cursor.close()
        conn.close()

        # Group rows by paper, preserving query order
        by_paper = OrderedDict()
        for r in rows:
            by_paper.setdefault(r['paper_key'], {
                'display':  r['paper_display'],
                'subjects': [],
            })['subjects'].append(r)

        values = []
        label_to_name = {}

        for paper_key, bucket in by_paper.items():
            # Visual header — not a real subject
            header = f"── {bucket['display']} ──"
            values.append(header)

            for idx, subj in enumerate(bucket['subjects'], 1):
                bare = _strip_number_prefix(subj['subject_name'])
                label = f"   {idx:>2}. {bare}"
                values.append(label)
                label_to_name[label] = subj['subject_name']   # canonical DB name

        self.subject_combo['values'] = values
        self._subject_label_to_name = label_to_name

        # Auto-select the first real subject (skip the header row)
        first_real = next((v for v in values if not v.startswith('──')), None)
        self.subject_var.set(first_real or '')

    def load_syllabus_list(self):
        """Populate the syllabus dropdown with all active syllabi."""
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT syllabus_key, display_name, level
            FROM syllabi
            WHERE active = 1
            ORDER BY display_order, display_name
        """)
        syllabi = cursor.fetchall()
        cursor.close()
        conn.close()

        self._syllabus_map = {
            s['display_name']: s['syllabus_key'] for s in syllabi
        }
        values = [s['display_name'] for s in syllabi]
        self.syllabus_combo['values'] = values
        if values:
            self.syllabus_var.set(values[0])

    def on_syllabus_change(self):
        """Reload the subject list when the syllabus selection changes."""
        self.subject_var.set('')
        self.refresh_subject_list()

        # --- NEW: Build the fast cache for the new syllabus ---
        self._build_syllabus_cache()

        if hasattr(self, 'task_listbox'):
            self.refresh_task_list()
            self.update_task_combo()

    def on_subject_combo_select(self, event=None):
        """
        If the user picks a paper header row, jump to that paper's first
        real subject. Otherwise, just update the task list filter.
        """
        label = self.subject_var.get()

        # If it's a header row (── Paper ──), auto-select the first real subject under it
        if label and label.startswith('──'):
            values = list(self.subject_combo['values'])
            try:
                idx = values.index(label)
            except ValueError:
                return
            for v in values[idx + 1:]:
                if not v.startswith('──'):
                    self.subject_var.set(v)
                    break

        # --- NEW: Refresh the task dropdown based on the new subject ---
        self.update_task_combo()

    def update_task_combo(self):
        self.combo_label_to_id = {}
        options = []

        # Get the exact subject name (e.g., "Microeconomics")
        selected_subject = self._subject_label_to_name.get(self.subject_var.get())

        for task in self.tasks:
            if task['completed']:
                continue

            raw_text = task['task_text']
            display_text = self._resolve_task_text(raw_text)

            # --- NEW: Strict Subject Filtering ---
            if selected_subject:
                # 1. Is this a syllabus task? (Starts with P1-, P2-, or Pretest)
                is_syllabus_task = False
                if raw_text.startswith('Pretest') or re.match(r'^P\d+-', raw_text):
                    is_syllabus_task = True

                # 2. If it IS a syllabus task, it MUST belong to the selected subject
                if is_syllabus_task:
                    # The resolver outputs: "P2-A1.1 (General Management - ...)"
                    # If the selected subject isn't in that string, hide it.
                    if selected_subject not in display_text:
                        continue

            # If it passes (or is a generic task like 'exam'), add it
            label = f"[P{task['priority']}] {display_text}"
            options.append(label)
            self.combo_label_to_id[label] = task['id']

        self.task_combo['values'] = options

        # Ensure the current selection is valid
        if options:
            if self.task_var.get() not in options:
                self.task_var.set(options[0])
                self.current_task_id = self.combo_label_to_id.get(options[0])
        else:
            self.task_var.set("")
            self.current_task_id = None

    def _render_inline_bar(self, pct, fill_lbl, empty_lbl, width=10):
        """
        Update an inline Unicode block bar. The bar is `width` characters
        wide (each `█` = filled block, each `░` = empty block). The filled
        portion's colour shifts as progress increases:

            < 33%  red      — barely started
            < 66%  orange   — making progress
            < 100% blue     — nearly there
            >= 100% green   — goal reached
        """
        pct = max(0, min(100, float(pct)))
        filled = int(round(width * pct / 100.0))
        empty = width - filled

        if pct >= 100:
            color = "#2ecc71"   # green
        elif pct >= 66:
            color = "#3498db"   # blue
        elif pct >= 33:
            color = "#f39c12"   # orange
        else:
            color = "#e74c3c"   # red

        fill_lbl.config(text="█" * filled, fg=color)
        empty_lbl.config(text="░" * empty)

    def update_weekly_monthly_progress(self):
        now = datetime.now()
        # ---- Weekly: Sunday start ----
        # DAYOFWEEK: 1=Sunday, 2=Monday, ... 7=Saturday
        # Subtract (DAYOFWEEK(CURDATE()) - 1) days to get the most recent Sunday
        week_start_sql = "DATE_SUB(CURDATE(), INTERVAL (DAYOFWEEK(CURDATE()) - 1) DAY)"

        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT SUM(duration_min)
            FROM pomodoro_log
            WHERE phase='work'
            AND DATE(timestamp) >= {week_start_sql}
        """)
        weekly = cursor.fetchone()[0] or 0

        # ---- Monthly: 1st of month ----
        month_start_sql = "DATE_FORMAT(CURDATE(), '%Y-%m-01')"
        cursor.execute(f"""
            SELECT SUM(duration_min)
            FROM pomodoro_log
            WHERE phase='work'
            AND DATE(timestamp) >= {month_start_sql}
        """)
        monthly = cursor.fetchone()[0] or 0
        cursor.close()
        conn.close()

        week_goal  = self.config.get('weekly_goal_hours', 10) * 60
        month_goal = self.config.get('monthly_goal_hours', 40) * 60

        # Keep the hidden bars in sync (harmless, useful for any external reader)
        self.weekly_bar['maximum'] = week_goal
        self.weekly_bar['value'] = min(weekly, week_goal)
        self.monthly_bar['maximum'] = month_goal
        self.monthly_bar['value'] = min(monthly, month_goal)

        # Percent complete
        weekly_f  = float(weekly  or 0)
        monthly_f = float(monthly or 0)
        week_pct  = (weekly_f  / week_goal  * 100.0) if week_goal  > 0 else 0.0
        month_pct = (monthly_f / month_goal * 100.0) if month_goal > 0 else 0.0

        # Refresh the inline block bars
        self._render_inline_bar(week_pct,
                                self.week_fill_lbl, self.week_empty_lbl)
        self._render_inline_bar(month_pct,
                                self.month_fill_lbl, self.month_empty_lbl)

        # Refresh the numeric text next to each bar
        wh, wm = divmod(int(weekly_f), 60)
        mh, mm = divmod(int(monthly_f), 60)
        self.weekly_label.config(
            text=f" {wh}h {wm}m/{week_goal//60}h")
        self.monthly_label.config(
            text=f" {mh}h {mm}m/{month_goal//60}h")

    def get_weekly_daily_totals(self):
        """Return a dict mapping weekday names to minutes studied for the current week (Sun-Sat)."""
        conn = get_connection()
        cursor = conn.cursor()
        # Group by day of week (0=Sunday, 1=Monday, ..., 6=Saturday)
        cursor.execute("""
            SELECT
                DAYOFWEEK(timestamp) - 1 AS dow,   -- 0=Sunday
                SUM(duration_min) AS total_min
            FROM pomodoro_log
            WHERE phase='work'
            AND DATE(timestamp) >= DATE_SUB(CURDATE(), INTERVAL (DAYOFWEEK(CURDATE()) - 1) DAY)
            GROUP BY dow
            ORDER BY dow
        """)
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
        # Initialize all days with 0
        days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
        totals = {day: 0 for day in days}
        for dow, total in rows:
            totals[days[dow]] = total or 0
        return totals

    def on_task_combo_select(self, event):
        label = self.task_var.get()
        print(f"[DEBUG] on_task_combo_select: label='{label}'")   # debug
        if not label:
            self.current_task_id = None
            return

        # Directly look up the task ID
        task_id = None
        if label in self.combo_label_to_id:
            task_id = self.combo_label_to_id[label]
            print(f"[DEBUG] Exact match found: task_id={task_id}")
        else:
            # Fuzzy match
            import re
            match = re.match(r'^\[P\d+\]\s*(.*)$', label)
            if match:
                task_text = match.group(1).strip()
                print(f"[DEBUG] Fuzzy matching task_text='{task_text}'")
                for lbl, tid in self.combo_label_to_id.items():
                    m = re.match(r'^\[P\d+\]\s*(.*)$', lbl)
                    if m and m.group(1).strip().lower() == task_text.lower():
                        task_id = tid
                        print(f"[DEBUG] Fuzzy match found: task_id={task_id}")
                        break

        if task_id is not None:
            self.current_task_id = task_id
            # Update priority spinbox
            task = next((t for t in self.tasks if t['id'] == task_id), None)
            if task:
                self.priority_var.set(str(task['priority']))
        else:
            self.current_task_id = None

    def on_task_select(self, event):
        selection = self.task_listbox.curselection()
        if selection:
            index = selection[0]
            task_id = self.task_listbox_task_ids[index]
            task = next((t for t in self.tasks if t['id'] == task_id), None)
            if task:
                # Update the priority spinbox to show the selected task's priority
                self.priority_var.set(str(task['priority']))

                if task['completed']:
                    print_colored(f"  [Task Selected] '{task['task_text']}' (Completed ✓)", COLORS.YELLOW)
                else:
                    resolved = self._resolve_task_text(task['task_text'])
                    # Auto-sync matching subject if this is a syllabus task
                    for lbl, cname in self._subject_label_to_name.items():
                        if cname and cname in resolved and self.subject_var.get() != lbl:
                            self.subject_var.set(lbl)
                            self.update_task_combo()
                            break

                    label = f"[P{task['priority']}] {resolved}"
                    self.task_var.set(label)
                    self.current_task_id = task['id']

                    # --- New Terminal Output ---
                    print_colored(f"  🎯 Task Selected: {label}", COLORS.GREEN)

    def show_context_menu(self, event):
        index = self.task_listbox.nearest(event.y)
        if index != -1:
            self.task_listbox.selection_clear(0, tk.END)
            self.task_listbox.selection_set(index)
            self.task_listbox.activate(index)
            self.task_menu.post(event.x_root, event.y_root)

    def get_week_stats(self):
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT
                COALESCE(SUM(duration_min), 0) AS total_min,
                COUNT(*) AS sessions
            FROM pomodoro_log
            WHERE phase='work'
            AND DATE(timestamp) >= DATE_SUB(CURDATE(), INTERVAL (DAYOFWEEK(CURDATE()) - 1) DAY)
        """)
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        return row or {'total_min': 0, 'sessions': 0}

    def get_month_stats(self):
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT
                COALESCE(SUM(duration_min), 0) AS total_min,
                COUNT(*) AS sessions
            FROM pomodoro_log
            WHERE phase='work'
            AND DATE(timestamp) >= DATE_FORMAT(CURDATE(), '%Y-%m-01')
        """)
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        return row or {'total_min': 0, 'sessions': 0}

    def get_current_task_id(self):
        label = self.task_var.get()
        if not label:
            return None
        # Try exact match from combo_label_to_id
        if label in self.combo_label_to_id:
            return self.combo_label_to_id[label]
        # Fallback: fuzzy match (same as in log_session)
        import re
        match = re.match(r'^\[P\d+\]\s*(.*)$', label)
        if match:
            task_text = match.group(1).strip()
            for lbl, tid in self.combo_label_to_id.items():
                m = re.match(r'^\[P\d+\]\s*(.*)$', lbl)
                if m and m.group(1).strip().lower() == task_text.lower():
                    return tid
        return None

    def get_current_streak(self):
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT DISTINCT DATE(timestamp) as date FROM pomodoro_log WHERE phase='work' ORDER BY date DESC")
        dates = [row[0] for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        if not dates:
            return 0
        streak = 0
        check = datetime.now().date()
        while check in dates:
            streak += 1
            check -= timedelta(days=1)
        return streak

    def update_streak_display(self):
        if not self.root.winfo_exists(): return
        streak = self.get_current_streak()
        if streak == 0:
            self.streak_label.config(text="🔥 0-day")
        else:
            self.streak_label.config(text=f"🔥 {streak}-day")
    # ---------- DATABASE HELPERS ----------
    def load_config(self):
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM pomodoro_settings WHERE id = 1")
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        if row:
            return {
                "work_min": row["work_min"],
                "short_break_min": row["short_break_min"],
                "long_break_min": row["long_break_min"],
                "cycles_before_long": row["cycles_before_long"],
                "daily_goal": row["daily_goal"],
                "weekly_goal_hours": row.get("weekly_goal_hours", 10),   # new
                "monthly_goal_hours": row.get("monthly_goal_hours", 40), # new
            }
        return {
            "work_min": int(get_setting("pomodoro_default_work_min", 25)),
            "short_break_min": 5, "long_break_min": 15,
            "cycles_before_long": 4, "daily_goal": 12,
            "weekly_goal_hours": 10, "monthly_goal_hours": 40,
        }

    def save_config(self, config):
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE pomodoro_settings
            SET work_min=%s, short_break_min=%s, long_break_min=%s,
                cycles_before_long=%s, daily_goal=%s,
                weekly_goal_hours=%s, monthly_goal_hours=%s
            WHERE id=1
        """, (config["work_min"], config["short_break_min"],
            config["long_break_min"], config["cycles_before_long"],
            config["daily_goal"], config["weekly_goal_hours"],
            config["monthly_goal_hours"]))
        conn.commit()
        cursor.close()
        conn.close()
        set_setting("pomodoro_default_work_min", int(config["work_min"]))

    def load_log(self):
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT l.id, l.timestamp, l.phase, l.duration_min, l.subject, l.session_type,
                l.notes, l.task_id, t.task_text
            FROM pomodoro_log l
            LEFT JOIN pomodoro_tasks t ON l.task_id = t.id
            ORDER BY l.id DESC
        """)
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
        log = []
        for row in rows:
            log.append({
                "id": row["id"],
                "timestamp": row["timestamp"].strftime("%Y-%m-%d %H:%M:%S"),
                "phase": row["phase"],
                "duration_min": row["duration_min"],
                "subject": row.get("subject", ""),
                "notes": row["notes"],
                "task_id": row.get("task_id"),
                "task_name": row.get("task_text", "") if row.get("task_text") else None,
                "session_type": row.get("session_type", "study")
            })
        return log

    def add_log_entry(self, entry):
        conn = get_connection()
        cursor = conn.cursor()
        subject_name = entry.get('subject')
        subject_id = None
        if subject_name:
            try:
                cur = conn.cursor()
                cur.execute("SELECT id FROM subjects WHERE name = %s", (subject_name,))
                row = cur.fetchone()
                if row:
                    subject_id = row[0]
                cur.close()
            except Exception:
                pass
        cursor.execute("""
            INSERT INTO pomodoro_log (timestamp, phase, duration_min, subject, subject_id, notes, task_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (entry["timestamp"], entry["phase"], entry["duration_min"],
            subject_name, subject_id, entry.get("notes"), entry.get("task_id")))
        conn.commit()
        cursor.close()
        conn.close()

    def log_session(self):
        """Fallback: log a work session without pause tracking."""
        subject_name = _strip_syllabus_tag(self.subject_var.get())
        subject_id = None
        if subject_name:
            try:
                conn = get_connection()
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM subjects WHERE name = %s", (subject_name,))
                row = cursor.fetchone()
                if row:
                    subject_id = row[0]
                cursor.close()
                conn.close()
            except Exception as e:
                print(f"[DEBUG] Subject lookup error: {e}")

        # Get task ID from combobox
        label = self.task_var.get().strip()
        print(f"[DEBUG] log_session task label: '{label}'")
        task_id = None
        if label:
            # Try exact match from combo_label_to_id
            if label in self.combo_label_to_id:
                task_id = self.combo_label_to_id[label]
                print(f"[DEBUG] Exact match: {task_id}")
            else:
                # Fuzzy match
                import re
                match = re.match(r'^\[P\d+\]\s*(.*)$', label)
                if match:
                    task_text = match.group(1).strip()
                    print(f"[DEBUG] Fuzzy task_text: '{task_text}'")
                    for lbl, tid in self.combo_label_to_id.items():
                        m = re.match(r'^\[P\d+\]\s*(.*)$', lbl)
                        if m and m.group(1).strip().lower() == task_text.lower():
                            task_id = tid
                            print(f"[DEBUG] Fuzzy match: {task_id}")
                            break
                    # If still None, try direct DB lookup
                    if task_id is None:
                        conn = get_connection()
                        cursor = conn.cursor()
                        cursor.execute("SELECT id FROM pomodoro_tasks WHERE task_text = %s", (task_text,))
                        row = cursor.fetchone()
                        if row:
                            task_id = row[0]
                            print(f"[DEBUG] DB lookup found task_id={task_id}")
                        cursor.close()
                        conn.close()

        # If task_id remains None, we log without a task
        notes = self.notes_text.get("1.0", tk.END).strip()
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO pomodoro_log (timestamp, phase, duration_min, subject, subject_id, notes, task_id)
            VALUES (NOW(), 'work', %s, %s, %s, %s, %s)
        """, (self.config["work_min"], subject_name, subject_id, notes, task_id))
        conn.commit()
        cursor.close()
        conn.close()
        print(f"[DEBUG] Inserted log with task_id={task_id}")

    def count_today_pomodoros(self):
        today = datetime.now().date().isoformat()
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT COUNT(*) FROM pomodoro_log
            WHERE DATE(timestamp) = %s AND phase = 'work'
        """, (today,))
        count = cursor.fetchone()[0]
        cursor.close()
        conn.close()
        return count

    def get_today_summary(self):
        """Return task‑based summary for today."""
        today = datetime.now().date().isoformat()
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                COALESCE(t.task_text, 'Uncategorized') AS task,
                SUM(l.duration_min) AS total_minutes,
                COUNT(*) AS sessions
            FROM pomodoro_log l
            LEFT JOIN pomodoro_tasks t ON l.task_id = t.id
            WHERE DATE(l.timestamp) = %s AND l.phase = 'work'
            GROUP BY task
            ORDER BY total_minutes DESC
        """, (today,))
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
        return rows

    def get_today_summary_by_type(self):
        """Return session‑type summary for today."""
        today = datetime.now().date().isoformat()
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                session_type,
                SUM(duration_min) AS total_minutes,
                COUNT(*) AS sessions
            FROM pomodoro_log
            WHERE DATE(timestamp) = %s AND phase = 'work'
            GROUP BY session_type
            ORDER BY total_minutes DESC
        """, (today,))
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
        return rows

    def show_today_summary(self):
        # Task breakdown (existing)
        task_rows = self.get_today_summary()
        # Type breakdown (new)
        type_rows = self.get_today_summary_by_type()

        if not task_rows and not type_rows:
            messagebox.showinfo("Today's Summary", "No study sessions logged today yet.")
            return

        summary_win = tk.Toplevel(self.root)
        summary_win.title("Today's Study Summary")
        summary_win.geometry("700x500")
        summary_win.resizable(False, False)
        summary_win.configure(bg="#1e2a3a")

        ttk.Label(summary_win, text=f"Summary for {datetime.now().strftime('%Y-%m-%d')}",
                font=("Helvetica", 14, "bold")).pack(pady=10)

        # Notebook for two tabs
        notebook = ttk.Notebook(summary_win)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # ----- Tab 1: Tasks -----
        tab1 = ttk.Frame(notebook, padding="10")
        notebook.add(tab1, text="📋 By Task")

        if task_rows:
            columns = ("Task", "Time (min)", "Sessions")
            tree = ttk.Treeview(tab1, columns=columns, show="headings", height=10)
            tree.heading("Task", text="Task")
            tree.heading("Time (min)", text="Time (min)")
            tree.heading("Sessions", text="Sessions")
            tree.column("Task", width=250)
            tree.column("Time (min)", width=100, anchor=tk.CENTER)
            tree.column("Sessions", width=80, anchor=tk.CENTER)

            total_time = 0
            total_sessions = 0
            for task, minutes, sessions in task_rows:
                tree.insert("", tk.END, values=(task, minutes, sessions))
                total_time += minutes
                total_sessions += sessions
            tree.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
            scrollbar = ttk.Scrollbar(tab1, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=scrollbar.set)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

            total_hours = total_time // 60
            total_mins = total_time % 60
            footer = f"Total: {total_hours}h {total_mins}m  |  Sessions: {total_sessions}"
            ttk.Label(tab1, text=footer, font=("Helvetica", 10, "bold")).pack(pady=5)
        else:
            ttk.Label(tab1, text="No task data for today.").pack(pady=50)

        # ----- Tab 2: Session Types -----
        tab2 = ttk.Frame(notebook, padding="10")
        notebook.add(tab2, text="📊 By Session Type")

        if type_rows:
            columns = ("Type", "Time (min)", "Sessions")
            tree2 = ttk.Treeview(tab2, columns=columns, show="headings", height=10)
            tree2.heading("Type", text="Type")
            tree2.heading("Time (min)", text="Time (min)")
            tree2.heading("Sessions", text="Sessions")
            tree2.column("Type", width=150)
            tree2.column("Time (min)", width=100, anchor=tk.CENTER)
            tree2.column("Sessions", width=80, anchor=tk.CENTER)

            total_time2 = 0
            total_sessions2 = 0
            for stype, minutes, sessions in type_rows:
                display_type = stype if stype else "Unspecified"
                tree2.insert("", tk.END, values=(display_type, minutes, sessions))
                total_time2 += minutes
                total_sessions2 += sessions
            tree2.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

            total_hours2 = total_time2 // 60
            total_mins2 = total_time2 % 60
            footer2 = f"Total: {total_hours2}h {total_mins2}m  |  Sessions: {total_sessions2}"
            ttk.Label(tab2, text=footer2, font=("Helvetica", 10, "bold")).pack(pady=5)
        else:
            ttk.Label(tab2, text="No session type data for today.").pack(pady=50)

        ttk.Button(summary_win, text="Close", command=summary_win.destroy).pack(pady=5)

    def start_timer(self):
        # ----- If resuming from pause -----
        if self.paused:
            self.paused = False
            self.pause_btn.configure(text="⏸  Pause")
            self.start_btn.configure(state=tk.DISABLED)
            self.timer_running = True
            self.update_timer()
            self.save_state()
            return

        # reset pause tracking for a fresh session
        self.pauses = []
        self.pause_start_time = None

        # ----- Auto-sync active timetable slot before starting work -----
        if self.current_phase == "work":
            try:
                self.sync_timetable_slot(auto=False)
            except Exception as e:
                print(f"[timetable] start sync failed: {e}")

        # ----- Set duration for the phase -----
        if self.current_phase == "work":
            minutes = self.config["work_min"]
        elif self.current_phase == "short_break":
            minutes = self.config["short_break_min"]
        else:
            minutes = self.config["long_break_min"]

        self.remaining_seconds = minutes * 60
        self.timer_running = True
        self.paused = False
        self.start_btn.configure(state=tk.DISABLED)
        self.pause_btn.configure(state=tk.NORMAL, text="⏸  Pause")
        self.update_display()
        self.update_timer()
        self.save_state()

    def update_timer(self):
        if not self.root.winfo_exists():
            return
        if not self.timer_running or self.paused:
            return
        if self.remaining_seconds <= 0:
            self.timer_complete()
            return
        self.remaining_seconds -= 1
        self.update_display()
        # Store the after ID so we can cancel it later
        self._timer_after_id = self.root.after(1000, self.update_timer)

    def pause_timer(self):
        if self.timer_running and not self.paused:
            # Pausing
            self.paused = True
            self.pause_btn.configure(text="▶  Resume")
            self.start_btn.configure(state=tk.NORMAL)
            self.pause_start_time = datetime.now()   # record pause start
            self.save_state()
        elif self.paused:
            # Resuming: record pause end and duration
            if self.pause_start_time:
                pause_end = datetime.now()
                duration = (pause_end - self.pause_start_time).total_seconds()
                self.pauses.append((self.pause_start_time, pause_end, duration))
                self.pause_start_time = None
            self.paused = False
            self.pause_btn.configure(text="⏸  Pause")
            self.start_btn.configure(state=tk.DISABLED)
            self.timer_running = True
            self.save_state()
            self.update_timer()

    def reset_timer(self):
        if self.timer_running or self.paused:
            confirm = messagebox.askyesno("Reset Timer",
                                        "Are you sure you want to reset?\n\n"
                                        "This will discard the current session progress.")
            if not confirm:
                return

        self.timer_running = False
        self.paused = False
        self.start_btn.configure(state=tk.NORMAL)
        self.pause_btn.configure(state=tk.DISABLED, text="⏸  Pause")
        self.current_phase = "work"
        self.remaining_seconds = self.config["work_min"] * 60
        self.phase_label.config(text="Work")
        self.update_display()
        self.clear_state()

    def show_completion_popup(self, completed_phase):
        """Custom attractive popup for when a session finishes (Auto-sizing)."""
        import random

        popup = tk.Toplevel(self.root)
        popup.overrideredirect(True) # Removes the ugly OS title bar and borders
        popup.configure(bg="#1a1d28")
        popup.attributes('-topmost', True) # Force it to the front

        # Set a minimum width so the text wraps nicely
        popup.minsize(450, 200)

        # --- Add a nice glowing border ---
        border_frame = tk.Frame(popup, bg="#6366f1", bd=1)
        border_frame.pack(fill=tk.BOTH, expand=True, padx=2, pady=2)

        main_frame = tk.Frame(border_frame, bg="#1a1d28")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # --- Icon and Title ---
        tk.Label(main_frame, text="🍅", font=("Helvetica", 48), bg="#1a1d28").pack(pady=(20, 5))

        title = "Break Complete!" if completed_phase != "work" else "Session Complete!"
        tk.Label(main_frame, text=title, font=("Helvetica Neue", 22, "bold"),
                 bg="#1a1d28", fg="#e8eaf0").pack()

        # --- Subtitle ---
        session_type = self.type_var.get().strip() or 'study'
        sub_text = f"Back to work!" if completed_phase != "work" else f"Type: {session_type.capitalize()}   •   {self.config['work_min']} mins"
        tk.Label(main_frame, text=sub_text, font=("Helvetica Neue", 12),
                 bg="#1a1d28", fg="#8b92a5").pack(pady=(5, 15))

        # --- Quote Box ---
        quote = get_next_quote()
        quote_frame = tk.Frame(main_frame, bg="#232734", padx=15, pady=15)
        quote_frame.pack(fill=tk.X, padx=40)

        tk.Label(quote_frame, text=f"“{quote}”", font=("Helvetica Neue", 11, "italic"),
                 bg="#232734", fg="#a5b4fc", wraplength=340, justify=tk.CENTER).pack()

        # --- Close / Continue Button ---
        btn_frame = tk.Frame(main_frame, bg="#1a1d28")
        btn_frame.pack(pady=20)

        def close_popup():
            popup.destroy()
            # Ensure the main window regains focus
            self.root.focus_force()
            self.root.lift()

        continue_btn = tk.Button(btn_frame, text="Awesome! Continue", command=close_popup,
                                 font=("Helvetica Neue", 11, "bold"), bg="#6366f1", fg="white",
                                 activebackground="#7c7ff2", activeforeground="white",
                                 relief="flat", bd=0, padx=25, pady=8, cursor="hand2")
        continue_btn.pack()

        # Allow pressing Enter to close
        popup.bind('<Return>', lambda e: close_popup())

        # --- DYNAMIC AUTO-SIZING & CENTERING ---
        popup.update_idletasks() # Let Tkinter calculate the real required size based on the quote length

        width = popup.winfo_reqwidth()
        height = popup.winfo_reqheight()

        # Center based on the calculated size
        x = self.root.winfo_rootx() + (self.root.winfo_width() // 2) - (width // 2)
        y = self.root.winfo_rooty() + (self.root.winfo_height() // 2) - (height // 2)

        popup.geometry(f"{width}x{height}+{x}+{y}")

        # Grab focus
        popup.focus_force()
        continue_btn.focus_set()

        # This pauses the timer thread logic until the user clicks the button
        self.root.wait_window(popup)

    def timer_complete(self):
        self.timer_running = False
        self.start_btn.configure(state=tk.NORMAL)
        self.pause_btn.configure(state=tk.DISABLED, text="Pause")

        # Beep (ignore errors)
        try:
            self.sound_func()
        except Exception:
            pass

        completed_phase = self.current_phase
        print(f"[DEBUG] Timer complete. Phase: {completed_phase}")

        try:
            if completed_phase == "work":
                # ============================================================
                # 1. PERSIST FIRST — before any blocking modal.
                #    If the user closes the window (or walks away) before
                #    clicking OK on the notification, the session must already
                #    be in the DB.
                # ============================================================

                # Midnight rollover check (updates today_count from DB)
                self._check_day_rollover()

                # Insert the log row NOW
                self.log_work_session()

                # Refresh the on-screen log so it shows the new row immediately
                self.log = self.load_log()
                self.refresh_log()
                self.log_text.update_idletasks()

                # ============================================================
                # 2. NOW show the completion notification
                # ============================================================
                self.show_completion_popup(completed_phase)

                # ============================================================
                # 3. Post-notification: badges, counters, phase switch
                # ============================================================
                try:
                    self.check_and_award_badges()
                except Exception as e:
                    print(f"[DEBUG] Badge error: {e}")

                self.cycles_completed += 1
                self.today_count += 1
                self.update_progress()

                # Which break next?
                if self.cycles_completed % self.config["cycles_before_long"] == 0:
                    self.current_phase = "long_break"
                    self.remaining_seconds = self.config["long_break_min"] * 60
                    self.phase_label.config(text="Long Break")
                else:
                    self.current_phase = "short_break"
                    self.remaining_seconds = self.config["short_break_min"] * 60
                    self.phase_label.config(text="Short Break")

                print(f"[DEBUG] New phase: {self.current_phase}")

            else:
                # Break complete – go back to work
                self.current_phase = "work"
                self.remaining_seconds = self.config["work_min"] * 60
                self.phase_label.config(text="Work")
                try:
                    self.sync_timetable_slot(auto=True)
                except Exception as e:
                    print(f"[timetable] break-end sync failed: {e}")

            self.update_display()
            self.save_state()

            # Only show the popup for BREAKS.
            if completed_phase != "work":
                self.show_completion_popup(completed_phase)

        except Exception as e:
            print(f"[ERROR] timer_complete() crashed: {e}")
            import traceback
            traceback.print_exc()
            if self.root.winfo_exists():
                self.current_phase = "work"
                self.remaining_seconds = self.config["work_min"] * 60
                self.phase_label.config(text="Work")
                self.update_display()
                self.save_state()
                messagebox.showerror("Error", f"Timer completion failed: {e}\nReset to work phase.")

    def log_work_session(self):
        """Insert a log entry for a completed work session."""
        label = self.subject_var.get()
        # Map the display label back to the canonical DB name
        subject_name = self._subject_label_to_name.get(label)
        if not subject_name:
            subject_name = _strip_number_prefix(
                _strip_syllabus_tag(label)
            )
        subject_id = None
        if subject_name:
            try:
                import re as _re
                conn = get_connection()
                cursor = conn.cursor(dictionary=True)
                cursor.execute(
                    "SELECT id, name FROM subjects WHERE name = %s",
                    (subject_name,)
                )
                row = cursor.fetchone()
                if not row:
                    def _norm(s):
                        return _re.sub(r'^\d+\.\s*', '', s or '').strip().lower()
                    target = _norm(subject_name)
                    cursor.execute(
                        "SELECT id, name FROM subjects WHERE active = 1"
                    )
                    for c in cursor.fetchall():
                        if _norm(c['name']) == target:
                            row = c
                            break
                if row:
                    subject_id = row['id']
                    subject_name = row['name']  # canonical
                cursor.close()
                conn.close()
            except Exception:
                pass

        # Get task ID
        label = self.task_var.get().strip()
        task_id = None
        if label:
            if label in self.combo_label_to_id:
                task_id = self.combo_label_to_id[label]
            else:
                import re
                match = re.match(r'^\[P\d+\]\s*(.*)$', label)
                if match:
                    task_text = match.group(1).strip()
                    for lbl, tid in self.combo_label_to_id.items():
                        m = re.match(r'^\[P\d+\]\s*(.*)$', lbl)
                        if m and m.group(1).strip().lower() == task_text.lower():
                            task_id = tid
                            break

        notes = self.notes_text.get("1.0", tk.END).strip()
        session_type = self.type_var.get().strip()   # e.g., "study", "revision", etc.

        conn = get_connection()
        cursor = conn.cursor()
        slot_id = getattr(self, "_active_timetable_slot_id", None)
        cursor.execute("""
            INSERT INTO pomodoro_log (timestamp, phase, duration_min, subject, subject_id, notes, task_id, session_type, timetable_slot_id)
            VALUES (NOW(), 'work', %s, %s, %s, %s, %s, %s, %s)
        """, (self.config["work_min"], subject_name, subject_id, notes, task_id, session_type, slot_id))
        conn.commit()
        cursor.close()
        conn.close()

    def update_display(self):
        if not self.root.winfo_exists():
            return

        if self.current_phase == "work":
            total_seconds = self.config["work_min"] * 60
            phase_color = PALETTE['accent']
            phase_name = "Work"
        elif self.current_phase == "short_break":
            total_seconds = self.config["short_break_min"] * 60
            phase_color = PALETTE['success']
            phase_name = "Short Break"
        else:
            total_seconds = self.config["long_break_min"] * 60
            phase_color = PALETTE['info']
            phase_name = "Long Break"

        # Show configured work duration cleanly when idle
        display_secs = (
            total_seconds
            if (not self.timer_running and not self.paused and self.remaining_seconds == 0)
            else self.remaining_seconds
        )
        mins, secs = divmod(max(0, display_secs), 60)
        time_str = f"{mins:02d}:{secs:02d}"

        # Progress arc (-360 sweeps clockwise from 12 o'clock)
        if total_seconds > 0 and (self.timer_running or self.paused or self.remaining_seconds > 0):
            ratio = max(0.0, min(1.0, (total_seconds - display_secs) / total_seconds))
        else:
            ratio = 0.0
        extent = -360.0 * ratio

        if self.paused:
            ring_color = PALETTE['warning']
            sub_text = "⏸ Paused"
            self.root.title(f"⏸ {time_str} • {phase_name} — Pomodoro")
        elif self.timer_running:
            ring_color = phase_color
            end_at = (datetime.now() + timedelta(seconds=display_secs)).strftime("%I:%M %p").lstrip("0")
            sub_text = f"Ends at {end_at}"
            self.root.title(f"▶ {time_str} • {phase_name} — Pomodoro")
        else:
            ring_color = phase_color
            cycle_total = max(1, self.config.get("cycles_before_long", 4))
            cycle_pos = (self.cycles_completed % cycle_total) + 1
            sub_text = f"Cycle {cycle_pos}/{cycle_total} • Ready"
            self.root.title("🍅 Pomodoro Study Timer")

        self.timer_canvas.itemconfig(self._ring_arc, extent=extent, outline=ring_color)
        self.timer_canvas.itemconfig(self._ring_time, text=time_str)
        self.timer_canvas.itemconfig(self._ring_sub, text=sub_text)
        self.phase_label.config(text=phase_name, fg=ring_color)

    def update_progress(self):
        if not self.root.winfo_exists(): return
        self.update_streak_display()
        goal = self.config["daily_goal"]
        self.progress_label.config(text=f"Today: {self.today_count} / {goal} Pomodoros")
        self.daily_bar['maximum'] = goal
        self.daily_bar['value'] = self.today_count
        self.update_weekly_monthly_progress()

    def _check_day_rollover(self):
        """
        Detect when the calendar date has changed (midnight crossing).
        When it does, re-query the DB so 'Today' counters reset cleanly,
        without needing an app restart.
        Returns True if a rollover happened.
        """
        current_date = datetime.now().date()
        if getattr(self, '_today_date', None) == current_date:
            return False

        self._today_date = current_date

        # Recompute from the database (now points at the new day's data)
        new_today = self.count_today_pomodoros()
        self.today_count = new_today
        self.cycles_completed = new_today

        # Persist the new cycle count so state saves stay consistent
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE pomodoro_state SET cycles_completed = %s WHERE id = 1",
                (new_today,)
            )
            conn.commit()
            cursor.close()
            conn.close()
        except Exception:
            pass

        # Refresh the UI bars/labels
        self.update_progress()
        return True


    def _schedule_day_rollover_check(self):
        """Run the rollover check every 30 seconds, forever."""
        self._check_day_rollover()
        self._rollover_after_id = self.root.after(30_000, self._schedule_day_rollover_check)

    def open_settings_dialog(self):
        """Open Pomodoro settings in a modal dialog."""
        win = tk.Toplevel(self.root)
        win.title("⚙️ Pomodoro Settings")
        win.geometry("480x500")
        win.minsize(440, 460)
        win.resizable(True, True)
        win.configure(bg=PALETTE['bg'])
        win.transient(self.root)

        def _safe_grab():
            if win.winfo_exists():
                try:
                    win.wait_visibility()
                    win.grab_set()
                except tk.TclError:
                    pass

        win.after(10, _safe_grab)

        outer = ttk.LabelFrame(win, text="⚙️ Settings", padding="15")
        outer.pack(fill=tk.BOTH, expand=True, padx=15, pady=15)
        outer.columnconfigure(1, weight=1)

        # Working copies of the values so Cancel is truly a cancel
        d_work   = tk.StringVar(value=str(self.config["work_min"]))
        d_short  = tk.StringVar(value=str(self.config["short_break_min"]))
        d_long   = tk.StringVar(value=str(self.config["long_break_min"]))
        d_cycles = tk.StringVar(value=str(self.config["cycles_before_long"]))
        d_goal   = tk.StringVar(value=str(self.config["daily_goal"]))
        d_weekly = tk.StringVar(value=str(self.config["weekly_goal_hours"]))
        d_month  = tk.StringVar(value=str(self.config["monthly_goal_hours"]))

        row = 0
        def _add(label, var):
            nonlocal row
            ttk.Label(outer, text=label).grid(row=row, column=0,
                                              sticky=tk.W, pady=4, padx=(0, 15))
            ttk.Entry(outer, textvariable=var, width=10).grid(
                row=row, column=1, sticky=tk.W, pady=4)
            row += 1

        _add("Work (min):", d_work)
        _add("Short break (min):", d_short)
        _add("Long break (min):", d_long)
        _add("Cycles before long:", d_cycles)
        _add("Daily goal:", d_goal)
        _add("Weekly goal (hours):", d_weekly)
        _add("Monthly goal (hours):", d_month)

        def save_and_close():
            try:
                work   = int(d_work.get())
                short  = int(d_short.get())
                long_  = int(d_long.get())
                cycles = int(d_cycles.get())
                goal   = int(d_goal.get())
                weekly = int(d_weekly.get())
                month  = int(d_month.get())
                if min(work, short, long_, cycles, goal, weekly, month) <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Error",
                                     "Please enter valid positive integers.")
                return

            self.config.update({
                "work_min": work,
                "short_break_min": short,
                "long_break_min": long_,
                "cycles_before_long": cycles,
                "daily_goal": goal,
                "weekly_goal_hours": weekly,
                "monthly_goal_hours": month,
            })
            self.save_config(self.config)

            # Live-update anything the timer shows (respecting current phase & pause state)
            if not self.timer_running and not self.paused:
                if self.current_phase == "work":
                    self.remaining_seconds = work * 60
                elif self.current_phase == "short_break":
                    self.remaining_seconds = short * 60
                else:
                    self.remaining_seconds = long_ * 60
                self.update_display()
            self.daily_bar['maximum'] = goal
            self.daily_bar['value'] = self.today_count
            self.update_progress()

            messagebox.showinfo("Settings", "Settings saved successfully.")
            win.destroy()

        btn_frame = ttk.Frame(outer)
        btn_frame.grid(row=row, column=0, columnspan=2, pady=(20, 0))
        ttk.Button(btn_frame, text="💾 Save",
                   command=save_and_close).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="Cancel",
                   command=win.destroy).pack(side=tk.LEFT, padx=5)

    # ---------- SETTINGS ----------
    def save_settings(self):
        try:
            work = int(self.work_var.get())
            short = int(self.short_var.get())
            long_ = int(self.long_var.get())
            cycles = int(self.cycles_var.get())
            goal = int(self.goal_var.get())
            if work <= 0 or short <= 0 or long_ <= 0 or cycles <= 0 or goal <= 0:
                raise ValueError
            self.config.update({
                "work_min": work,
                "short_break_min": short,
                "long_break_min": long_,
                "cycles_before_long": cycles,
                "daily_goal": goal,
                "weekly_goal_hours": int(self.weekly_goal_var.get()),
                "monthly_goal_hours": int(self.monthly_goal_var.get()),
            })
            self.save_config(self.config)
            if not self.timer_running and not self.paused:
                if self.current_phase == "work":
                    self.remaining_seconds = work * 60
                elif self.current_phase == "short_break":
                    self.remaining_seconds = short * 60
                else:
                    self.remaining_seconds = long_ * 60
                self.update_display()
            self.daily_bar['maximum'] = goal
            self.daily_bar['value'] = self.today_count
            # ----- ADD THIS LINE -----
            self.update_progress()
            # ---------------------------
            messagebox.showinfo("Settings", "Settings saved successfully!")
        except:
            messagebox.showerror("Error", "Please enter valid positive integers.")

    def refresh_log(self):
        self.log_text.config(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)

        if not self.log:
            self.log_text.insert(tk.END, "No study sessions logged yet.")
        else:
            # for entry in reversed(self.log):        # all entries, newest first, no limit
            for entry in reversed(self.log[:50]):
                line = f"[#{entry['id']}] {entry['timestamp']} - {entry['duration_min']} min"
                if entry.get('task_name'):
                    line += f" [Task: {entry['task_name']}]"
                if entry.get('subject'):
                    line += f" [Subject: {entry['subject']}]"
                if entry.get('session_type'):
                    line += f" ({entry['session_type']})"
                self.log_text.insert(tk.END, line + "\n")
                if entry['notes']:
                    self.log_text.insert(tk.END, f"  Notes: {entry['notes']}\n")
                self.log_text.insert(tk.END, "-" * 40 + "\n")

        self.log_text.config(state=tk.NORMAL if self.edit_log_var.get() else tk.DISABLED)
        self.log_text.see(tk.END)
        self.log_text.update_idletasks()

    def _beep(self):
        """Cross‑platform beep – works on Windows, macOS, and Linux."""
        import sys, subprocess, os, platform, shutil, tempfile, wave, struct, math

        # ----- 1. Terminal bell (non‑blocking) -----
        try:
            sys.stdout.write('\a')
            sys.stdout.flush()
        except Exception:
            pass

        system = platform.system()

        # ----- 2. Windows: winsound -----
        if system == 'Windows':
            try:
                import winsound
                winsound.Beep(440, 300)
                return
            except Exception:
                pass
            try:
                winsound.MessageBeep()
                return
            except Exception:
                pass

        # ----- 3. macOS: afplay with system sounds -----
        if system == 'Darwin':
            sounds = [
                '/System/Library/Sounds/Glass.aiff',
                '/System/Library/Sounds/Ping.aiff',
                '/System/Library/Sounds/Bottle.aiff',
                '/System/Library/Sounds/Tink.aiff',
            ]
            for s in sounds:
                if os.path.exists(s) and shutil.which('afplay'):
                    try:
                        subprocess.run(['afplay', s], check=False, timeout=1,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return
                    except Exception:
                        continue
            # Fallback: use 'say' to produce a tone
            try:
                if shutil.which('say'):
                    subprocess.run(['say', 'beep'], check=False, timeout=1,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
            except Exception:
                pass

        # ----- 4. Linux / other Unix: try system sounds with mplayer/paplay -----
        # (This also runs on other Unices if they have the files)
        system_sounds = [
            '/usr/share/sounds/freedesktop/stereo/bell.oga',
            '/usr/share/sounds/alsa/Noise.wav',
            '/usr/share/sounds/gnome/default/alerts/glass.ogg',
            '/usr/share/sounds/ubuntu/stereo/bell.ogg',
        ]
        players = [
            ('mplayer', ['mplayer']),
            ('paplay', ['paplay']),
            ('play', ['play']),
            ('ffplay', ['ffplay', '-nodisp', '-autoexit']),
        ]
        for sound in system_sounds:
            if os.path.exists(sound):
                for name, base_cmd in players:
                    if shutil.which(name):
                        try:
                            subprocess.run(base_cmd + [sound], check=False, timeout=2,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                            return
                        except Exception:
                            continue

        # ----- 5. Generate sine WAV and try common players (Linux / generic) -----
        try:
            freq, duration, sample_rate = 440, 0.3, 44100
            num_samples = int(sample_rate * duration)
            amplitude = 16000
            with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as tmp:
                wf = wave.open(tmp, 'wb')
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                for i in range(num_samples):
                    value = int(amplitude * math.sin(2 * math.pi * freq * i / sample_rate))
                    wf.writeframesraw(struct.pack('<h', value))
                wf.close()
                tmp_path = tmp.name

            for name, cmd in [
                ('mplayer', ['mplayer', tmp_path]),
                ('paplay', ['paplay', tmp_path]),
                ('aplay', ['aplay', tmp_path]),
                ('play', ['play', tmp_path]),
                ('ffplay', ['ffplay', '-nodisp', '-autoexit', tmp_path]),
            ]:
                if shutil.which(name):
                    try:
                        subprocess.run(cmd, check=False, timeout=2,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        os.unlink(tmp_path)
                        return
                    except Exception:
                        continue
            os.unlink(tmp_path)
        except Exception:
            pass

        # ----- 6. Tkinter bell (may not work on Wayland / some systems) -----
        try:
            self.root.bell()
        except Exception:
            pass

        # ----- 7. Visual fallback (flash window title + popup) -----
        try:
            original_title = self.root.title()
            self.root.title("🔔 TIME'S UP! 🔔")
            self.root.after(3000, lambda: self.root.title(original_title))
            popup = tk.Toplevel(self.root)
            popup.title("Pomodoro")
            popup.geometry("300x100")
            popup.resizable(False, False)
            popup.attributes('-topmost', True)
            ttk.Label(popup, text="⏰ Time's up!", font=("Helvetica", 18)).pack(pady=20)
            popup.after(3000, popup.destroy)
            popup.lift()
            popup.focus_force()
        except Exception:
            pass

        # ----- 8. Last resort: plain message box -----
        try:
            messagebox.showinfo("Pomodoro", "⏰ Time's up! (no sound available)")
        except Exception:
            pass

    # ---------- STATE PERSISTENCE ----------
    def _current_canonical_subject(self):
        """Return the DB-canonical subject name for the current selection."""
        label = self.subject_var.get()
        if not label or label.startswith('──'):
            return ''
        canonical = self._subject_label_to_name.get(label)
        if canonical:
            return canonical
        return _strip_number_prefix(_strip_syllabus_tag(label))

    def save_state(self):
        try:
            conn = get_connection()
            cursor = conn.cursor()
            current_task_id = self.get_current_task_id()  # helper to get selected task ID
            cursor.execute("""
                REPLACE INTO pomodoro_state
                (id, current_phase, remaining_seconds, notes, subject, syllabus, cycles_completed,
                session_type, task_id)
                VALUES (1, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                self.current_phase,
                self.remaining_seconds,
                self.notes_text.get("1.0", tk.END).strip(),
                self._current_canonical_subject(),
                self.syllabus_var.get(),       # <-- NEW: Save syllabus
                self.cycles_completed,
                self.type_var.get().strip(),
                current_task_id
            ))
            conn.commit()
            cursor.close()
            conn.close()
        except Exception:
            pass

    def clear_state(self):
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE pomodoro_state
                SET remaining_seconds = 0, updated_at = NOW()
                WHERE id = 1
            """)
            conn.commit()
            cursor.close()
            conn.close()
        except Exception:
            pass

    def load_state(self):
        try:
            conn = get_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT * FROM pomodoro_state WHERE id = 1")
            row = cursor.fetchone()
            cursor.close()
            conn.close()
            if not row:
                print("[Pomodoro] No state row — nothing to resume.")
                return None
            if row['remaining_seconds'] <= 0:
                print(f"[Pomodoro] remaining_seconds={row['remaining_seconds']} "
                      f"— nothing to resume.")
                return None
            updated = row['updated_at']
            age = (datetime.now() - updated).total_seconds() if updated else None
            # Keep saved sessions resumable for up to 2 hours.
            if age is None or age >= 7200:
                print(f"[Pomodoro] state is {int(age)}s old (≥7200) — expired.")
                return None
            print(f"[Pomodoro] Loaded state: phase={row['current_phase']}, "
                  f"remaining={row['remaining_seconds']}s, age={int(age)}s")
            return row
        except Exception as e:
            print(f"[Pomodoro] load_state failed: {e}")
            return None

    def restore_state_if_any(self):
        state = self.load_state()
        if not state:
            self.sync_timetable_slot(auto=True)
            return

        msg = (f"Resume previous session?\n\n"
            f"Phase: {state['current_phase'].capitalize()}\n"
            f"Remaining: {state['remaining_seconds']//60}m {state['remaining_seconds']%60}s\n"
            f"Subject: {state.get('subject', '') or '(none)'}\n"
            f"Cycles completed: {state['cycles_completed']}\n\n"
            f"Notes: {state.get('notes', '')[:100]}...")
        answer = messagebox.askyesno("Resume Session", msg)
        if answer:
            # Restore core state
            self.current_phase = state['current_phase']
            self.remaining_seconds = state['remaining_seconds']
            # Recalculate today's completed Pomodoros from the log.
            # Do not reuse yesterday's saved cycle count.
            self.today_count = self.count_today_pomodoros()
            self.cycles_completed = self.today_count

            # --- NEW: Restore Syllabus FIRST ---
            saved_syllabus = state.get('syllabus')
            if saved_syllabus and saved_syllabus in self._syllabus_map:
                self.syllabus_var.set(saved_syllabus)
                self.on_syllabus_change()  # Reloads subjects for this syllabus

            if state.get('subject'):
                canonical = state['subject'].strip()
                chosen = None
                # 1. Exact match via the label map
                for label, name in self._subject_label_to_name.items():
                    if name == canonical:
                        chosen = label
                        break
                # 2. Fallback: match by stripping the number prefix
                if not chosen:
                    bare = _strip_number_prefix(
                        _strip_syllabus_tag(canonical)
                    )
                    for label in self.subject_combo['values']:
                        if label.startswith('──'):
                            continue
                        if _strip_number_prefix(
                                _strip_syllabus_tag(label)) == bare:
                            chosen = label
                            break
                self.subject_var.set(chosen or canonical)
            else:
                self.subject_var.set('')

            # --- NEW: Refresh the task dropdown for the restored subject! ---
            self.update_task_combo()

            # ---------- NEW: Restore session type ----------
            if state.get('session_type'):
                self.type_var.set(state['session_type'])
            else:
                self.type_var.set('study')  # default

            # ---------- NEW: Restore task ----------
            task_id = state.get('task_id')
            if task_id:
                # Find the task in self.tasks (which should be already loaded)
                task = next((t for t in self.tasks if t['id'] == task_id), None)
                if task:
                    display_text = self._resolve_task_text(task['task_text']) # <-- Use resolver
                    label = f"[P{task['priority']}] {display_text}"
                    self.task_var.set(label)
                    self.current_task_id = task_id
                else:
                    # Task may have been deleted; leave as default
                    self.current_task_id = None
            else:
                self.current_task_id = None

            # Restore notes
            self.notes_text.delete("1.0", tk.END)
            self.notes_text.insert("1.0", state.get('notes', ''))
            self.phase_label.config(text=self.current_phase.capitalize())
            self.update_display()

            # Set timer as paused (ready to resume when user clicks Start)
            self.paused = True
            self.timer_running = False
            self.start_btn.configure(state=tk.NORMAL)
            self.pause_btn.configure(state=tk.NORMAL, text="▶  Resume")

            self.sync_timetable_slot(auto=True)
            messagebox.showinfo("Restored", "Session restored. Click Start to resume.")
        else:
            # User declines – clear old state and reset cycles to today's count
            self.clear_state()
            self.today_count = self.count_today_pomodoros()
            self.cycles_completed = self.today_count
            self.current_phase = "work"
            self.remaining_seconds = self.config["work_min"] * 60
            self.phase_label.config(text="Work")
            self.update_display()
            self.update_progress()

            # --- NEW: Force a hard reset of the dropdowns ---
            if self.syllabus_combo['values']:
                self.syllabus_var.set(self.syllabus_combo['values'][0])
                self.on_syllabus_change()  # Rebuilds subjects, cache, and tasks

            self.task_var.set('')
            self.current_task_id = None
            self.update_task_combo()
            self.sync_timetable_slot(auto=True)

    def _schedule_timetable_sync(self):
        """Periodically refresh timetable status and auto-apply slot changes every 30s."""
        if hasattr(self, "root") and self.root.winfo_exists():
            try:
                self.sync_timetable_slot(auto=True)
            except Exception as e:
                print(f"[timetable] auto-refresh failed: {e}")
            self._timetable_after_id = self.root.after(30_000, self._schedule_timetable_sync)

    def sync_timetable_slot(self, auto=True):
        """Sync Pomodoro dropdowns from active Study Timetable slot (never touches notes)."""
        info = sp.get_current_and_next_slot(work_min=self.config.get("work_min", 25))
        if not info["enabled"]:
            self._active_timetable_slot_id = None
            self._last_timetable_sig = None
            if hasattr(self, "timetable_status_lbl"):
                self.timetable_status_lbl.config(text="📅 Timetable: Off (enable in Config or Timetable)")
            return

        cur = info["current"]
        nxt = info["next"]

        if cur is None:
            self._active_timetable_slot_id = None
            if hasattr(self, "timetable_status_lbl"):
                if nxt:
                    lbl = nxt["subject_display"] or nxt["title"] or nxt["session_type"]
                    self.timetable_status_lbl.config(
                        text=f"⏳ Next {nxt['start_str']}: {lbl} ({nxt['duration_min']}m)"
                    )
                else:
                    self.timetable_status_lbl.config(text=f"📅 Timetable ({info['plan']}): No more slots today")
            if not (nxt and info["within_preview"]):
                if not auto:
                    self._last_timetable_sig = None
                return
            slot = nxt
        else:
            slot = cur
            if hasattr(self, "timetable_status_lbl"):
                lbl = slot["subject_display"] or slot["title"] or slot["session_type"]
                code_part = f" [{slot['syllabus_code']}]" if slot.get("syllabus_code") else ""
                self.timetable_status_lbl.config(
                    text=f"📅 {slot['start_str']}–{slot['end_str']}: {lbl}{code_part} (~{slot['est_pomodoros']}p)"
                )

        if auto and self.timer_running:
            return

        sig = (slot["id"], str(slot.get("updated_at") or ""))
        if auto and sig == getattr(self, "_last_timetable_sig", None):
            return

        self._last_timetable_sig = sig
        print(f"[timetable] {'auto' if auto else 'manual'}-loaded slot #{slot['id']} ({slot['start_str']}–{slot['end_str']})")
        self._apply_timetable_slot(slot)

    def _apply_timetable_slot(self, slot):
        """Populate session_type, syllabus, subject, and task from slot without touching notes."""
        self._active_timetable_slot_id = slot["id"]

        stype = (slot.get("session_type") or "").strip()
        if stype and stype in SESSION_TYPES:
            self.type_var.set(stype)

        skey = slot.get("syllabus_key")
        if skey and hasattr(self, "_syllabus_map"):
            for disp, key in self._syllabus_map.items():
                if key == skey:
                    if self.syllabus_var.get() != disp:
                        self.syllabus_var.set(disp)
                        self.on_syllabus_change()
                    break

        sub_name = (slot.get("subject_display") or "").strip()
        if sub_name and hasattr(self, "_subject_label_to_name"):
            for lbl, raw_name in self._subject_label_to_name.items():
                if raw_name and raw_name.strip().lower() == sub_name.lower():
                    self.subject_var.set(lbl)
                    self.on_subject_combo_select()
                    break

        tid = slot.get("task_id")
        ttitle = (slot.get("task_display") or "").strip().lower()
        scode = (slot.get("syllabus_code") or "").strip().lower()
        if hasattr(self, "combo_label_to_id"):
            for lbl, cid in self.combo_label_to_id.items():
                low = lbl.lower()
                if (tid and cid == tid) or (ttitle and ttitle in low) or (scode and scode in low):
                    self.task_var.set(lbl)
                    self.current_task_id = cid
                    break

    def open_timetable_dialog(self):
        """Open Study Timetable manager dialog (shared with CLI via study_planner)."""
        win = ctk.CTkToplevel(self.root)
        win.title("📅 Study Timetable")
        win.geometry("760x560")
        win.configure(fg_color=PALETTE['bg'])
        win.transient(self.root)

        top = ctk.CTkFrame(win, fg_color=PALETTE['card'], corner_radius=12, border_width=1, border_color=PALETTE['border'])
        top.pack(fill='x', padx=14, pady=(14, 8))

        enabled_var = tk.BooleanVar(value=sp.is_timetable_enabled())
        plan_var = tk.StringVar(value=sp.get_active_plan())
        day_var = tk.StringVar(value="Today")

        def _toggle_enabled():
            set_setting("pomodoro_timetable_enabled", enabled_var.get())
            self.sync_timetable_slot(auto=False)

        ctk.CTkSwitch(
            top, text="Autoload into Pomodoro", variable=enabled_var,
            command=_toggle_enabled, progress_color=PALETTE['accent'],
            button_color='white', text_color=PALETTE['text']
        ).pack(side='left', padx=12, pady=10)

        plans = sp.list_plans()
        plan_cb = ctk.CTkComboBox(
            top, values=plans, variable=plan_var, width=140,
            fg_color=PALETTE['card_hover'], border_color=PALETTE['border'],
            button_color=PALETTE['accent'], text_color=PALETTE['text'],
            command=lambda val: (set_setting("pomodoro_timetable_plan", val), _refresh(), self.sync_timetable_slot(auto=False))
        )
        plan_cb.pack(side='left', padx=6, pady=10)

        day_opts = ["All Days", "Today", "Tomorrow", "Daily"] + sp.DAY_NAMES
        day_cb = ctk.CTkComboBox(
            top, values=day_opts, variable=day_var, width=130,
            fg_color=PALETTE['card_hover'], border_color=PALETTE['border'],
            button_color=PALETTE['accent'], text_color=PALETTE['text'],
            command=lambda _v: _refresh()
        )
        day_cb.pack(side='right', padx=12, pady=10)

        # Slot list
        mid = ctk.CTkFrame(win, fg_color=PALETTE['card'], corner_radius=12, border_width=1, border_color=PALETTE['border'])
        mid.pack(fill='both', expand=True, padx=14, pady=6)

        listbox = tk.Listbox(
            mid, bg=PALETTE['card_hover'], fg=PALETTE['text'],
            selectbackground=PALETTE['accent'], selectforeground='white',
            relief='flat', borderwidth=0, highlightthickness=0,
            font=('DejaVu Sans Mono', 10), cursor='hand2'
        )
        listbox.pack(fill='both', expand=True, padx=10, pady=10)
        slot_ids = []

        def _selected_day_and_date():
            v = (day_var.get() or "").strip()
            if v == "All Days":
                return "ALL", None
            if v == "Daily":
                return None, None
            if v in sp.DAY_NAMES:
                return sp.DAY_NAMES.index(v), None
            try:
                return sp.parse_day_or_date(v)
            except ValueError:
                return None, datetime.now().date()

        slots_by_id = {}

        def _refresh():
            listbox.delete(0, tk.END)
            slot_ids.clear()
            slots_by_id.clear()
            dow, sdate = _selected_day_and_date()
            wm = self.config.get("work_min", 25)
            if sdate is not None:
                rows, is_ov = sp.get_effective_slots_for_date(
                    sdate, plan_name=plan_var.get(), include_inactive=True, work_min=wm
                )
                header = (
                    f"── {sdate} (Custom Date Override) ──"
                    if is_ov
                    else f"── {sdate} (Showing weekly routine — add slot to override) ──"
                )
                listbox.insert(tk.END, header)
                slot_ids.append(None)
            else:
                rows = sp.list_slots(plan_name=plan_var.get(), day_of_week=dow, include_inactive=True, work_min=wm)
            for s in rows:
                flag = "✓" if s["is_active"] else "⏸"
                parts = [x for x in (s.get("syllabus_display"), s.get("paper_display"), s.get("subject_display") or s.get("title")) if x]
                meta = " · ".join(parts) or "(no subject)"
                code_part = f" [{s['syllabus_code']}]" if s.get("syllabus_code") else ""
                task_part = f" | 🎯 {s['task_display']}" if s.get("task_display") else ""
                brk_part = ""
                if s.get("long_break_min"):
                    nxt_b = sp.fmt_time(sp.compute_end_time(s["end_time"], int(s["long_break_min"])))
                    brk_part = f" | +{int(s['long_break_min'])}m LB → {nxt_b}"
                elif s.get("short_break_min"):
                    nxt_b = sp.fmt_time(sp.compute_end_time(s["end_time"], int(s["short_break_min"])))
                    brk_part = f" | +{int(s['short_break_min'])}m SB → {nxt_b}"
                line = f"[{flag}] {s['day_label']:<9} {s['start_str']}–{s['end_str']} ({s['duration_min']:>3}m ~{s['est_pomodoros']}p) | {s['session_type']:<9} | {meta}{code_part}{task_part}{brk_part}"
                listbox.insert(tk.END, line)
                slot_ids.append(s["id"])
                slots_by_id[s["id"]] = s

        # Quick add bar (uses currently selected Pomodoro session type, syllabus, subject, task)
        add_bar = ctk.CTkFrame(win, fg_color=PALETTE['card'], corner_radius=12, border_width=1, border_color=PALETTE['border'])
        add_bar.pack(fill='x', padx=14, pady=(6, 14))

        start_entry = ctk.CTkEntry(add_bar, width=80, placeholder_text="HH:MM", fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
        start_entry.pack(side='left', padx=(10, 4), pady=10)
        dur_entry = ctk.CTkEntry(add_bar, width=70, placeholder_text="Mins", fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
        dur_entry.insert(0, "60")
        dur_entry.pack(side='left', padx=4, pady=10)

        def _prefill_chain():
            dow, sdate = _selected_day_and_date()
            if dow == "ALL":
                dow, sdate = None, datetime.now().date()
            nxt_t = sp.fmt_time(sp.get_next_start_time(plan_var.get(), dow, sdate))
            start_entry.delete(0, tk.END)
            start_entry.insert(0, nxt_t)

        def _add_from_current():
            dow, sdate = _selected_day_and_date()
            if dow == "ALL":
                dow, sdate = None, datetime.now().date()
            st = start_entry.get().strip() or None
            try:
                dur = int(dur_entry.get().strip() or "60")
                skey = self._syllabus_map.get(self.syllabus_var.get()) if hasattr(self, "_syllabus_map") else None
                sub_name = self._subject_label_to_name.get(self.subject_var.get()) if hasattr(self, "_subject_label_to_name") else None
                tid = self.get_current_task_id()
                t_obj = next((t for t in self.tasks if t["id"] == tid), None) if tid else None
                t_title = t_obj["task_text"] if t_obj else None
                brk_info = sp.get_next_break_info(plan_var.get(), dow, sdate)
                short_brk = brk_info["default_min"] if brk_info["break_kind"] == "short" else None
                long_brk = brk_info["default_min"] if brk_info["break_kind"] == "long" else None
                sp.add_slot(
                    duration_min=dur,
                    start_time=st,
                    plan_name=plan_var.get(),
                    day_of_week=dow,
                    specific_date=sdate,
                    session_type=self.type_var.get(),
                    syllabus_key=skey,
                    subject_name=sub_name,
                    task_id=tid,
                    task_title=t_title,
                    short_break_min=short_brk,
                    long_break_min=long_brk,
                )
                _refresh()
                _prefill_chain()
                self.sync_timetable_slot(auto=False)
            except ValueError as e:
                messagebox.showerror("Timetable", str(e), parent=win)

        def _edit_sel():
            sel = listbox.curselection()
            if not sel:
                return
            sid = slot_ids[sel[0]]
            if sid is None:
                return
            s = slots_by_id.get(sid)
            if not s:
                return

            ewin = ctk.CTkToplevel(win)
            ewin.title(f"✏️ Edit Slot #{sid}")
            ewin.geometry("540x565")
            ewin.configure(fg_color=PALETTE['bg'])
            ewin.transient(win)

            card = ctk.CTkFrame(ewin, fg_color=PALETTE['card'], corner_radius=12, border_width=1, border_color=PALETTE['border'])
            card.pack(fill='both', expand=True, padx=14, pady=14)
            card.columnconfigure(1, weight=1)

            def _elbl(r, txt):
                tk.Label(card, text=txt, bg=PALETTE['card'], fg=PALETTE['text_muted'], font=('Helvetica Neue', 9, 'bold'), anchor='w').grid(row=r, column=0, sticky='w', padx=(14, 10), pady=6)

            conn = get_connection()
            cur = conn.cursor(dictionary=True)
            cur.execute("""
                SELECT sy.syllabus_key, sy.display_name AS syllabus_display,
                       p.paper_key, p.display_name AS paper_name,
                       s.id AS subject_id, s.name AS subject_name
                FROM subjects s
                JOIN papers p ON p.paper_key = s.paper
                JOIN syllabi sy ON sy.id = p.syllabus_id
                WHERE s.active = 1 AND p.active = 1 AND sy.active = 1
                ORDER BY sy.display_order, sy.display_name, p.display_order, p.display_name, s.chapter, s.name
            """)
            all_rows = cur.fetchall()
            cur.close()
            conn.close()

            syll_disp_to_key = {"(None)": None}
            syll_key_to_disp = {}
            for r in all_rows:
                syll_disp_to_key[r["syllabus_display"]] = r["syllabus_key"]
                syll_key_to_disp[r["syllabus_key"]] = r["syllabus_display"]

            _elbl(0, "Day / Date")
            e_day = tk.StringVar(value=s["day_label"] or "Today")
            ctk.CTkComboBox(card, values=["Today", "Tomorrow", "Daily"] + sp.DAY_NAMES, variable=e_day, fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text']).grid(row=0, column=1, sticky='ew', padx=(0, 14), pady=6)

            _elbl(1, "Start (HH:MM)")
            e_start = ctk.CTkEntry(card, fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
            e_start.insert(0, s["start_str"])
            e_start.grid(row=1, column=1, sticky='ew', padx=(0, 14), pady=6)

            _elbl(2, "Duration (min)")
            e_dur = ctk.CTkEntry(card, fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
            e_dur.insert(0, str(s["duration_min"]))
            e_dur.grid(row=2, column=1, sticky='ew', padx=(0, 14), pady=6)

            _elbl(3, "Session Type")
            e_type = tk.StringVar(value=s.get("session_type") or SESSION_TYPES[0])
            ctk.CTkComboBox(card, values=SESSION_TYPES, variable=e_type, fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text']).grid(row=3, column=1, sticky='ew', padx=(0, 14), pady=6)

            _elbl(4, "Syllabus")
            e_syll = tk.StringVar(value=syll_key_to_disp.get(s.get("syllabus_key"), "(None)"))
            syll_cb = ctk.CTkComboBox(card, values=list(syll_disp_to_key.keys()), variable=e_syll, fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
            syll_cb.grid(row=4, column=1, sticky='ew', padx=(0, 14), pady=6)

            _elbl(5, "Paper")
            e_paper = tk.StringVar(value="(None)")
            paper_cb = ctk.CTkComboBox(card, values=["(None)"], variable=e_paper, fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
            paper_cb.grid(row=5, column=1, sticky='ew', padx=(0, 14), pady=6)

            _elbl(6, "Subject")
            e_subj = tk.StringVar(value="(None)")
            subj_cb = ctk.CTkComboBox(card, values=["(None)"], variable=e_subj, fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
            subj_cb.grid(row=6, column=1, sticky='ew', padx=(0, 14), pady=6)

            _elbl(7, "Syllabus Code")
            code_row = tk.Frame(card, bg=PALETTE['card'])
            code_row.grid(row=7, column=1, sticky='ew', padx=(0, 14), pady=6)
            e_code = ctk.CTkEntry(code_row, placeholder_text="e.g. P1-05.02 or 05.02", fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
            if s.get("syllabus_code"):
                e_code.insert(0, s["syllabus_code"])
            e_code.pack(side='left', fill='x', expand=True, padx=(0, 6))

            _elbl(8, "Title")
            e_title = ctk.CTkEntry(card, placeholder_text="Optional label", fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
            if s.get("title"):
                e_title.insert(0, s["title"])
            e_title.grid(row=8, column=1, sticky='ew', padx=(0, 14), pady=6)

            _elbl(9, "Task")
            task_map = {"(None)": None}
            e_task = tk.StringVar(value="(None)")
            task_cb = ctk.CTkComboBox(card, values=["(None)"], variable=e_task, fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
            task_cb.grid(row=9, column=1, sticky='ew', padx=(0, 14), pady=6)

            is_long_cur = bool(s.get("long_break_min"))
            brk_lbl = "Long break (min)" if is_long_cur else "Short break (min)"
            cur_brk_val = s.get("long_break_min") if is_long_cur else s.get("short_break_min")
            _elbl(10, brk_lbl)
            e_brk = ctk.CTkEntry(card, placeholder_text="0 = none", fg_color=PALETTE['card_hover'], border_color=PALETTE['border'], text_color=PALETTE['text'])
            if cur_brk_val:
                e_brk.insert(0, str(int(cur_brk_val)))
            e_brk.grid(row=10, column=1, sticky='ew', padx=(0, 14), pady=6)

            def _sync_edit_tasks(keep_task_id=None, keep_task_disp=None):
                task_map.clear()
                task_map["(None)"] = None
                opts = ["(None)"]
                sel_subj = None if e_subj.get() == "(None)" else e_subj.get()
                chosen_t = "(None)"
                for tk_row in self.tasks:
                    if tk_row["completed"] and tk_row["id"] != keep_task_id:
                        continue
                    raw = tk_row["task_text"]
                    resolved = self._resolve_task_text(raw)
                    is_syll_task = raw.startswith("Pretest") or bool(re.match(r'^P\d+-', raw))
                    if sel_subj and is_syll_task and sel_subj not in resolved and tk_row["id"] != keep_task_id:
                        continue
                    lbl_t = f"[P{tk_row['priority']}] {resolved}"
                    opts.append(lbl_t)
                    task_map[lbl_t] = (tk_row["id"], raw)
                    if keep_task_id and tk_row["id"] == keep_task_id:
                        chosen_t = lbl_t
                if chosen_t == "(None)" and keep_task_disp:
                    opts.append(keep_task_disp)
                    task_map[keep_task_disp] = (None, keep_task_disp)
                    chosen_t = keep_task_disp
                task_cb.configure(values=opts)
                if keep_task_id or keep_task_disp:
                    e_task.set(chosen_t)
                elif e_task.get() not in opts:
                    e_task.set("(None)")

            paper_map = {"(None)": None}
            subj_map = {"(None)": None}

            def _sync_papers(keep_paper_key=None, keep_subj_name=None):
                paper_map.clear()
                paper_map["(None)"] = None
                skey_sel = syll_disp_to_key.get(e_syll.get())
                p_opts = ["(None)"]
                chosen_p = "(None)"
                for r in all_rows:
                    if skey_sel and r["syllabus_key"] != skey_sel:
                        continue
                    if r["paper_name"] not in paper_map:
                        p_opts.append(r["paper_name"])
                        paper_map[r["paper_name"]] = r["paper_key"]
                        if keep_paper_key and r["paper_key"] == keep_paper_key:
                            chosen_p = r["paper_name"]
                paper_cb.configure(values=p_opts)
                e_paper.set(chosen_p)
                _sync_subjects(keep_subj_name=keep_subj_name)

            def _sync_subjects(keep_subj_name=None):
                subj_map.clear()
                subj_map["(None)"] = None
                skey_sel = syll_disp_to_key.get(e_syll.get())
                pkey_sel = paper_map.get(e_paper.get())
                s_opts = ["(None)"]
                chosen_s = "(None)"
                for r in all_rows:
                    if skey_sel and r["syllabus_key"] != skey_sel:
                        continue
                    if pkey_sel and r["paper_key"] != pkey_sel:
                        continue
                    if r["subject_name"] not in subj_map:
                        s_opts.append(r["subject_name"])
                        subj_map[r["subject_name"]] = r["subject_id"]
                        if keep_subj_name and r["subject_name"].lower() == keep_subj_name.lower():
                            chosen_s = r["subject_name"]
                subj_cb.configure(values=s_opts)
                e_subj.set(chosen_s)
                _sync_edit_tasks()

            syll_cb.configure(command=lambda _v: _sync_papers())
            paper_cb.configure(command=lambda _v: _sync_subjects())
            subj_cb.configure(command=lambda _v: _sync_edit_tasks())
            _sync_papers(keep_paper_key=s.get("paper_key"), keep_subj_name=s.get("subject_display"))
            _sync_edit_tasks(keep_task_id=s.get("task_id"), keep_task_disp=s.get("task_display"))

            resolved_extra = {"chapter_id": s.get("chapter_id"), "chapter_name": s.get("chapter_name"), "code_resolved": False}

            def _resolve_code():
                skey_sel = syll_disp_to_key.get(e_syll.get())
                c_val = e_code.get().strip()
                if not skey_sel or not c_val:
                    return
                pkey_sel = paper_map.get(e_paper.get())
                res = sp.resolve_syllabus_code(skey_sel, c_val, paper_key=pkey_sel)
                if not res and pkey_sel:
                    res = sp.resolve_syllabus_code(skey_sel, c_val)
                if not res:
                    messagebox.showwarning("Code Not Found", f"Could not resolve '{c_val}' in selected syllabus.", parent=ewin)
                    return
                _sync_papers(keep_paper_key=res.get("paper_key"), keep_subj_name=res.get("subject_name"))
                resolved_extra["chapter_id"] = res.get("chapter_id")
                resolved_extra["chapter_name"] = res.get("chapter_name")
                resolved_extra["code_resolved"] = True

            ctk.CTkButton(code_row, text="Resolve", width=74, height=28, corner_radius=8, fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'], text_color=PALETTE['text'], cursor='hand2', command=_resolve_code).pack(side='left')

            def _save_edit():
                try:
                    dow_val, sdate_val = sp.parse_day_or_date(e_day.get())
                    st_val = e_start.get().strip()
                    dur_val = int(e_dur.get().strip())
                    skey_val = syll_disp_to_key.get(e_syll.get())
                    pkey_val = paper_map.get(e_paper.get())
                    pname_val = None if e_paper.get() == "(None)" else e_paper.get()
                    sub_name_val = None if e_subj.get() == "(None)" else e_subj.get()
                    sub_id_val = subj_map.get(e_subj.get())
                    code_val = e_code.get().strip() or None
                    t_sel = e_task.get().strip()
                    tk_info = task_map.get(t_sel)
                    if tk_info is not None:
                        tk_id_val, tk_title_val = tk_info
                    elif t_sel and t_sel != "(None)":
                        tk_id_val, tk_title_val = None, t_sel
                    else:
                        tk_id_val, tk_title_val = None, None

                    brk_raw = e_brk.get().strip()
                    brk_val = int(brk_raw) if brk_raw else 0
                    if brk_val < 0:
                        raise ValueError("Break minutes cannot be negative.")
                    upd = {
                        "day_of_week": dow_val,
                        "specific_date": sdate_val,
                        "start_time": st_val,
                        "duration_min": dur_val,
                        "session_type": e_type.get().strip() or "study",
                        "syllabus_key": skey_val,
                        "paper_key": pkey_val,
                        "paper_name": pname_val,
                        "subject_id": sub_id_val,
                        "subject_name": sub_name_val,
                        "syllabus_code": code_val,
                        "title": e_title.get().strip() or None,
                        "task_id": tk_id_val,
                        "task_title": tk_title_val,
                        "short_break_min": None if is_long_cur else (brk_val or None),
                        "long_break_min": (brk_val or None) if is_long_cur else None,
                    }
                    if not resolved_extra["code_resolved"] and code_val != s.get("syllabus_code"):
                        upd["chapter_id"] = None
                        upd["chapter_name"] = None
                    elif resolved_extra["code_resolved"]:
                        upd["chapter_id"] = resolved_extra["chapter_id"]
                        upd["chapter_name"] = resolved_extra["chapter_name"]

                    sp.update_slot(sid, **upd)
                    _refresh()
                    _prefill_chain()
                    self.sync_timetable_slot(auto=False)
                    ewin.destroy()
                except ValueError as err:
                    messagebox.showerror("Edit Slot", str(err), parent=ewin)

            btn_row = tk.Frame(card, bg=PALETTE['card'])
            btn_row.grid(row=11, column=0, columnspan=2, sticky='ew', padx=14, pady=(12, 14))
            ctk.CTkButton(btn_row, text="Cancel", width=90, height=32, corner_radius=8, fg_color='transparent', hover_color=PALETTE['card_hover'], border_width=1, border_color=PALETTE['border'], text_color=PALETTE['text_muted'], command=ewin.destroy).pack(side='right', padx=(6, 0))
            ctk.CTkButton(btn_row, text="💾 Save", width=100, height=32, corner_radius=8, fg_color=PALETTE['accent'], hover_color=PALETTE['accent_hover'], text_color='white', command=_save_edit).pack(side='right')

        listbox.bind('<Double-Button-1>', lambda _e: _edit_sel())

        def _toggle_sel():
            sel = listbox.curselection()
            if not sel or slot_ids[sel[0]] is None:
                return
            sp.toggle_slot(slot_ids[sel[0]])
            _refresh()
            self.sync_timetable_slot(auto=False)

        def _delete_sel():
            sel = listbox.curselection()
            if not sel or slot_ids[sel[0]] is None:
                return
            sp.delete_slot(slot_ids[sel[0]])
            _refresh()
            _prefill_chain()
            self.sync_timetable_slot(auto=False)

        def _copy_sun():
            cnt = sp.copy_day(0, [1, 2, 3, 4, 5], plan_name=plan_var.get(), overwrite=False)
            _refresh()
            messagebox.showinfo("Copy Sunday", f"Copied {cnt} slot(s) from Sunday to Mon–Fri.", parent=win)

        ctk.CTkButton(
            add_bar, text="➕ Add (Use Current)", height=30, corner_radius=8,
            fg_color=PALETTE['accent'], hover_color=PALETTE['accent_hover'],
            text_color='white', cursor='hand2', command=_add_from_current
        ).pack(side='left', padx=6, pady=10)
        ctk.CTkButton(
            add_bar, text="✏️", width=36, height=30, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2', command=_edit_sel
        ).pack(side='left', padx=2, pady=10)
        ctk.CTkButton(
            add_bar, text="⏯", width=36, height=30, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2', command=_toggle_sel
        ).pack(side='left', padx=2, pady=10)
        ctk.CTkButton(
            add_bar, text="🗑", width=36, height=30, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2', command=_delete_sel
        ).pack(side='left', padx=2, pady=10)
        def _export_backup():
            full = messagebox.askyesno(
                "Export Timetable",
                "Export FULL backup of all plans?\n\nYes = All plans (Full Backup)\nNo = Current plan only",
                parent=win,
            )
            target = None if full else plan_var.get()
            default_path = sp.get_default_export_path(plan_name=target)
            path = filedialog.asksaveasfilename(
                parent=win, defaultextension=".json",
                initialdir=os.path.dirname(default_path),
                initialfile=os.path.basename(default_path),
                filetypes=[("JSON files", "*.json"), ("All files", "*.*")]
            )
            if not path:
                return
            try:
                cnt = sp.export_timetable(path, plan_name=target)
                messagebox.showinfo("Export Complete", f"Exported {cnt} slot(s) to:\n{path}", parent=win)
            except Exception as e:
                messagebox.showerror("Export Failed", str(e), parent=win)

        def _import_backup():
            edir = sp._exports_dir()
            os.makedirs(edir, exist_ok=True)
            path = filedialog.askopenfilename(
                parent=win, initialdir=edir,
                filetypes=[("JSON files", "*.json"), ("All files", "*.*")]
            )
            if not path:
                return
            replace = messagebox.askyesno(
                "Import Mode",
                "Replace existing slots in matching plan(s)?\n\nYes = Replace\nNo = Merge (skip overlaps)",
                parent=win,
            )
            try:
                res = sp.import_timetable(path, replace=replace)
                plan_cb.configure(values=sp.list_plans())
                _refresh()
                _prefill_chain()
                self.sync_timetable_slot(auto=False)
                messagebox.showinfo(
                    "Import Complete",
                    f"Imported {res['imported']} slot(s) into: {', '.join(res['plans'])}\n"
                    f"Skipped overlapping: {res['skipped']}",
                    parent=win,
                )
            except Exception as e:
                messagebox.showerror("Import Failed", str(e), parent=win)

        ctk.CTkButton(
            add_bar, text="📥", width=36, height=30, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2', command=_import_backup
        ).pack(side='right', padx=(2, 10), pady=10)
        ctk.CTkButton(
            add_bar, text="📤", width=36, height=30, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2', command=_export_backup
        ).pack(side='right', padx=2, pady=10)
        ctk.CTkButton(
            add_bar, text="📋 Sun→Fri", width=90, height=30, corner_radius=8,
            fg_color=PALETTE['card_hover'], hover_color=PALETTE['border'],
            text_color=PALETTE['text'], cursor='hand2', command=_copy_sun
        ).pack(side='right', padx=4, pady=10)

        _refresh()
        _prefill_chain()

    def schedule_state_save(self):
        if self.timer_running or self.paused:
            self.save_state()
        if hasattr(self, 'root') and self.root.winfo_exists():
            self._after_id = self.root.after(5000, self.schedule_state_save)

    def refresh_badges(self):
        """Recalculate badges from current logs and remove those that no longer qualify."""
        from .db import get_connection
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # Get current totals
        cursor.execute("SELECT COUNT(*) as total FROM pomodoro_log WHERE phase = 'work'")
        total_sessions = cursor.fetchone()['total']

        cursor.execute("SELECT COUNT(DISTINCT DATE(timestamp)) as days FROM pomodoro_log WHERE phase = 'work'")
        days_active = cursor.fetchone()['days']

        # Streak
        streak = self.get_current_streak()

        cursor.execute("SELECT COUNT(*) as early FROM pomodoro_log WHERE phase='work' AND TIME(timestamp) < '08:00:00'")
        early_bird = cursor.fetchone()['early'] > 0
        cursor.execute("SELECT COUNT(*) as late FROM pomodoro_log WHERE phase='work' AND TIME(timestamp) > '22:00:00'")
        night_owl = cursor.fetchone()['late'] > 0

        cursor.execute("""
            SELECT subject, SUM(duration_min) as total FROM pomodoro_log
            WHERE phase='work' AND subject IS NOT NULL AND subject != ''
            GROUP BY subject HAVING total >= 300 LIMIT 1
        """)
        specialist = cursor.fetchone() is not None

        week_start = datetime.now() - timedelta(days=datetime.now().weekday())
        week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0)
        cursor.execute("""
            SELECT COUNT(DISTINCT subject) as distinct_subjects
            FROM pomodoro_log
            WHERE phase='work' AND subject IS NOT NULL AND subject != ''
            AND timestamp >= %s
        """, (week_start,))
        distinct = cursor.fetchone()['distinct_subjects']
        balanced = distinct >= 3

        # Determine which badges should be earned
        earned = []
        if total_sessions >= 1:     earned.append('first_pomodoro')
        if total_sessions >= 10:    earned.append('ten_sessions')
        if total_sessions >= 50:    earned.append('fifty_sessions')
        if total_sessions >= 100:   earned.append('hundred_sessions')
        if streak >= 5:             earned.append('five_day_streak')
        if streak >= 10:            earned.append('ten_day_streak')
        if early_bird and total_sessions >= 5:   earned.append('early_bird')
        if night_owl  and total_sessions >= 5:   earned.append('night_owl')
        if specialist:              earned.append('subject_specialist')
        if balanced:                earned.append('balanced_learner')

        # Add-only: never DELETE. Insert any qualifying badge not yet
        # recorded. This preserves earned_at and prevents re-firing a
        # badge that was already unlocked.
        for b in earned:
            cursor.execute(
                "INSERT IGNORE INTO user_badges (badge_name) VALUES (%s)",
                (b,),
            )
        conn.commit()
        cursor.close()
        conn.close()

    # ---------- OVERALL STATS ----------
    def show_overall_stats(self):
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        print("\n" + "═" * 60)
        print_colored("  📊 POMODORO STATS ENGINE STARTING", COLORS.CYAN, bold=True)
        print("═" * 60)

        print_colored("[DB] Fetching lifetime totals...", COLORS.BLUE)
        cursor.execute("""
            SELECT COUNT(*) as total_sessions, SUM(duration_min) as total_minutes, AVG(duration_min) as avg_session
            FROM pomodoro_log WHERE phase = 'work'
        """)
        totals = cursor.fetchone() or {'total_sessions': 0, 'total_minutes': 0, 'avg_session': 0}

        print_colored("[DB] Fetching active study days for streak...", COLORS.BLUE)
        cursor.execute("SELECT DISTINCT DATE(timestamp) as date FROM pomodoro_log WHERE phase = 'work' ORDER BY date DESC")
        days_list = [row['date'] for row in cursor.fetchall()]
        cursor.close()
        conn.close()

        streak = 0
        if days_list:
            current = datetime.now().date()
            if current in days_list or (current - timedelta(days=1)) in days_list:
                streak = 1
                check_date = current - timedelta(days=1)
                while check_date in days_list:
                    streak += 1
                    check_date -= timedelta(days=1)

        print_colored("[UI] Building statistics window...", COLORS.GREEN)
        stats_win = tk.Toplevel(self.root)
        stats_win.title("📊 Overall Study Analytics")
        stats_win.geometry("1000x700")
        stats_win.configure(bg="#1e2a3a")

        figures = []
        def close_figures():
            for fig in figures:
                plt.close(fig)
        stats_win.bind('<Destroy>', lambda e: close_figures())

        notebook = ttk.Notebook(stats_win)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        def make_tab(name):
            frame = ttk.Frame(notebook)
            notebook.add(frame, text=name)
            lbl = ttk.Label(frame, text="Waiting to load...", font=("Helvetica", 12), foreground="#8b92a5")
            lbl.pack(expand=True)
            return frame, lbl

        def set_status(lbl, text, terminal_color=COLORS.CYAN):
            """Updates the UI label and prints to terminal simultaneously."""
            try:
                lbl.config(text=text)
                lbl.update_idletasks() # Force the GUI to redraw instantly
            except tk.TclError:
                pass # Label was destroyed
            print_colored(f"      ↳ {text}", terminal_color)

        tab_badge, lbl_badge = make_tab("🏅 Badges")
        tab_summary, lbl_summary = make_tab("🔥 Summary & Streak")
        tab_week, lbl_week = make_tab("📅 Week/Month")
        tab2, lbl_30day = make_tab("📈 30-Day Trend")
        tab_monthly, lbl_monthly = make_tab("📆 Monthly Breakdown")
        tab3, lbl_subject = make_tab("🧠 Subject Breakdown")
        tab_type, lbl_type = make_tab("📊 Session Types")
        tab4, lbl_task = make_tab("📋 Top Tasks")
        tab5, lbl_peak = make_tab("⏰ Peak Hours")
        tab6, lbl_insights = make_tab("💡 Insights")

        # ---- RENDER FUNCTIONS ----

        def render_badge_tab():
            set_status(lbl_badge, "Querying earned badges from database...", COLORS.BLUE)
            conn = get_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT b.badge_name, b.description, b.icon, (u.id IS NOT NULL) as earned
                FROM pomodoro_badges b LEFT JOIN user_badges u ON b.badge_name = u.badge_name ORDER BY b.badge_name
            """)
            badge_rows = cursor.fetchall()
            cursor.close(); conn.close()

            set_status(lbl_badge, f"Rendering {len(badge_rows)} badges...", COLORS.GREEN)
            for w in tab_badge.winfo_children(): w.destroy()

            badge_frame = ttk.Frame(tab_badge, padding="10")
            badge_frame.pack(fill=tk.BOTH, expand=True)
            r, c = 0, 0
            for b in badge_rows:
                style_name = 'Earned.TFrame' if b['earned'] else 'Locked.TFrame'
                frame = ttk.Frame(badge_frame, relief="solid", borderwidth=1, style=style_name)
                frame.grid(row=r, column=c, padx=5, pady=5, sticky="nsew")
                ttk.Label(frame, text=b['icon'], font=("Helvetica", 24)).pack(pady=2)
                ttk.Label(frame, text=b['badge_name'].replace('_', ' ').title(), font=("Helvetica", 10, "bold")).pack()
                ttk.Label(frame, text=b['description'], font=("Helvetica", 8), wraplength=120).pack(pady=2)
                c += 1
                if c >= 4: c = 0; r += 1

        def render_summary_tab():
            set_status(lbl_summary, "Calculating lifetime summary and daily progress...", COLORS.BLUE)
            set_status(lbl_summary, "Rendering summary UI...", COLORS.GREEN)
            for w in tab_summary.winfo_children(): w.destroy()

            summary_text = f"""
            🏆 CURRENT STUDY STREAK: {streak} days!
            {'🔥 Keep going! You are on fire!' if streak >= 5 else '💪 Consistency is key. Start a new streak today!'}

            📊 LIFETIME TOTALS:
            • Total Sessions : {totals['total_sessions']}
            • Total Time     : {totals['total_minutes'] // 60}h {totals['total_minutes'] % 60}m
            • Avg Session    : {totals['avg_session']:.0f} minutes
            """
            ttk.Label(tab_summary, text=summary_text, font=("Helvetica", 12), justify=tk.LEFT).pack(anchor=tk.W, padx=20, pady=20)

            goal = self.config.get("daily_goal", 12)
            today_count = self.count_today_pomodoros()
            progress_pct = min(100, (today_count / goal) * 100) if goal > 0 else 0

            ttk.Label(tab_summary, text=f"🎯 Today's Progress: {today_count} / {goal} Pomodoros", font=("Helvetica", 11)).pack(anchor=tk.W, padx=20)
            progress_bar = ttk.Progressbar(tab_summary, length=400, mode='determinate', maximum=goal, value=today_count)
            progress_bar.pack(anchor=tk.W, padx=20, pady=10)
            ttk.Label(tab_summary, text=f"{progress_pct:.0f}% Complete", font=("Helvetica", 10)).pack(anchor=tk.W, padx=20)

        def render_week_tab():
            set_status(lbl_week, "Querying this week's daily totals...", COLORS.BLUE)
            daily = self.get_weekly_daily_totals()
            week_days = list(daily.keys())
            week_minutes = list(daily.values())

            set_status(lbl_week, "Drawing weekly bar chart...", COLORS.GREEN)
            for w in tab_week.winfo_children(): w.destroy()

            fig_week, ax_week = plt.subplots(figsize=(8, 4))
            figures.append(fig_week)
            ax_week.bar(week_days, week_minutes, color='#4CAF50')
            ax_week.set_title('Daily Study Time (Current Week)')
            ax_week.set_ylabel('Minutes')
            for i, v in enumerate(week_minutes):
                if v > 0: ax_week.text(i, v + 2, str(v), ha='center', fontsize=9)

            canvas_week = FigureCanvasTkAgg(fig_week, master=tab_week)
            canvas_week.draw()
            canvas_week.get_tk_widget().pack(fill=tk.BOTH, expand=True)

            week = self.get_week_stats()
            month = self.get_month_stats()
            week_h = (week['total_min'] or 0) // 60; week_m = (week['total_min'] or 0) % 60
            month_h = (month['total_min'] or 0) // 60; month_m = (month['total_min'] or 0) % 60
            summary = f"📊 WEEK (Sun–Sat): {week_h}h {week_m}m | {week['sessions']} sessions\n📆 MONTH: {month_h}h {month_m}m | {month['sessions']} sessions"
            ttk.Label(tab_week, text=summary, font=("Helvetica", 10), justify=tk.LEFT).pack(anchor=tk.W, padx=20, pady=10)

        def render_30day_tab():
            set_status(lbl_30day, "Querying 30-day trend data...", COLORS.BLUE)
            conn = get_connection(); cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT DATE(timestamp) as date, SUM(duration_min) as total_min
                FROM pomodoro_log WHERE phase = 'work' AND timestamp >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
                GROUP BY DATE(timestamp) ORDER BY date
            """)
            trend = cursor.fetchall(); cursor.close(); conn.close()

            if trend:
                set_status(lbl_30day, f"Plotting {len(trend)} days of data...", COLORS.GREEN)
                for w in tab2.winfo_children(): w.destroy()

                dates = [r['date'].strftime('%m-%d') for r in trend]
                mins = [float(r['total_min']) for r in trend]
                fig1, ax1 = plt.subplots(figsize=(10, 4))
                figures.append(fig1)
                ax1.bar(dates, mins, color='#4CAF50')
                ax1.set_title('Daily Study Time (Last 30 Days)'); ax1.set_ylabel('Minutes')
                plt.xticks(rotation=45)
                canvas1 = FigureCanvasTkAgg(fig1, master=tab2)
                canvas1.draw(); canvas1.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            else:
                set_status(lbl_30day, "No data found for the last 30 days.", COLORS.YELLOW)

        def render_monthly_tab():
            set_status(lbl_monthly, "Aggregating monthly study data...", COLORS.BLUE)
            conn = get_connection(); cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT DATE_FORMAT(timestamp, '%Y-%m') AS month, SUM(duration_min) AS total_min,
                COUNT(*) AS sessions, COUNT(DISTINCT DATE(timestamp)) AS days_active
                FROM pomodoro_log WHERE phase = 'work' GROUP BY month ORDER BY month
            """)
            monthly_data = cursor.fetchall(); cursor.close(); conn.close()

            if monthly_data and any(r['total_min'] > 0 for r in monthly_data):
                set_status(lbl_monthly, f"Rendering {len(monthly_data)} months of data...", COLORS.GREEN)
                for w in tab_monthly.winfo_children(): w.destroy()

                # --- NEW: Sort newest first ---
                monthly_data_sorted = sorted(monthly_data, key=lambda x: x['month'], reverse=True)

                # Plot the graph (keep chronological order for the graph)
                months = [r['month'] for r in monthly_data]
                hrs = [r['total_min'] / 60 for r in monthly_data]
                fig_monthly, ax_monthly = plt.subplots(figsize=(10, 4))
                figures.append(fig_monthly)
                ax_monthly.bar(months, hrs, color='#FFA500')
                ax_monthly.set_title('Total Study Time per Month'); ax_monthly.set_ylabel('Hours')
                plt.xticks(rotation=45)
                canvas_monthly = FigureCanvasTkAgg(fig_monthly, master=tab_monthly)
                canvas_monthly.draw(); canvas_monthly.get_tk_widget().pack(fill=tk.BOTH, expand=True)

                # --- NEW: Build summary text with newest at top ---
                summary = "📊 Monthly Summary:\n"
                for r in monthly_data_sorted:
                    avg = r['total_min'] / r['days_active'] if r['days_active'] else 0
                    summary += f"  {r['month']}: {r['total_min']//60}h {r['total_min']%60}m | {r['sessions']} sess | {r['days_active']} days | avg {avg:.0f} min/d\n"

                # --- NEW: Scrollable Text Widget ---
                text_frame = ttk.Frame(tab_monthly)
                text_frame.pack(fill=tk.X, padx=20, pady=10)

                # height=6 shows exactly the header + 5 rows (approx 4-5 months).
                # This prevents the window from resizing dynamically.
                text_widget = tk.Text(text_frame, font=("Helvetica", 10), wrap=tk.NONE,
                                      height=6, bg="#2c3e50", fg="#ecf0f1",
                                      relief=tk.FLAT, borderwidth=0)
                text_widget.insert(tk.END, summary)
                text_widget.config(state=tk.DISABLED)  # Make read-only

                scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=text_widget.yview)
                text_widget.configure(yscrollcommand=scrollbar.set)

                text_widget.pack(side=tk.LEFT, fill=tk.X, expand=True)
                scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

            else:
                set_status(lbl_monthly, "No monthly data available yet.", COLORS.YELLOW)

        def render_subject_tab():
            set_status(lbl_subject, "Querying subject breakdown...", COLORS.BLUE)
            conn = get_connection(); cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT COALESCE(s.name, l.subject) AS subject, SUM(l.duration_min) AS total_min
                FROM pomodoro_log l LEFT JOIN subjects s ON s.id = l.subject_id
                WHERE l.phase = 'work' AND (l.subject IS NOT NULL AND l.subject != '')
                GROUP BY COALESCE(s.name, l.subject) ORDER BY total_min DESC
            """)
            data = cursor.fetchall(); cursor.close(); conn.close()

            if data:
                set_status(lbl_subject, "Drawing subject pie chart...", COLORS.GREEN)
                for w in tab3.winfo_children(): w.destroy()

                subs = [r['subject'] for r in data]
                mins = [float(r['total_min']) for r in data]
                fig2, ax2 = plt.subplots(figsize=(9, 5.5))
                figures.append(fig2)
                _render_pie_chart(ax2, mins, subs, title='Total Study Time by Subject')
                fig2.tight_layout()
                canvas2 = FigureCanvasTkAgg(fig2, master=tab3)
                canvas2.draw(); canvas2.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            else:
                set_status(lbl_subject, "No subject data available.", COLORS.YELLOW)

        def render_session_type_tab():
            set_status(lbl_type, "Querying session types...", COLORS.BLUE)
            conn = get_connection(); cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT session_type, SUM(duration_min) AS total_min FROM pomodoro_log WHERE phase = 'work' GROUP BY session_type ORDER BY total_min DESC")
            data = cursor.fetchall(); cursor.close(); conn.close()

            if data:
                set_status(lbl_type, "Drawing session types pie chart...", COLORS.GREEN)
                for w in tab_type.winfo_children(): w.destroy()

                types = [(r['session_type'] or 'Unspecified') for r in data]
                mins = [float(r['total_min'] or 0) for r in data]
                fig_type, ax_type = plt.subplots(figsize=(9, 5.5))
                figures.append(fig_type)
                _render_pie_chart(ax_type, mins, types, title='Total Study Time by Session Type')
                fig_type.tight_layout()
                canvas_type = FigureCanvasTkAgg(fig_type, master=tab_type)
                canvas_type.draw(); canvas_type.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            else:
                set_status(lbl_type, "No session type data available.", COLORS.YELLOW)

        def render_top_tasks_tab():
            set_status(lbl_task, "Querying top 5 tasks...", COLORS.BLUE)
            conn = get_connection(); cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT COALESCE(t.task_text, 'Uncategorized Task') as task_text, SUM(l.duration_min) as total_min
                FROM pomodoro_log l LEFT JOIN pomodoro_tasks t ON l.task_id = t.id
                WHERE l.phase = 'work' GROUP BY l.task_id ORDER BY total_min DESC LIMIT 10
            """)
            data = cursor.fetchall(); cursor.close(); conn.close()

            if data:
                set_status(lbl_task, "Drawing task bar chart...", COLORS.GREEN)
                for w in tab4.winfo_children(): w.destroy()

                tasks = [r['task_text'] for r in data]
                mins = [float(r['total_min']) for r in data]
                fig3, ax3 = plt.subplots(figsize=(8, 4))
                figures.append(fig3)
                ax3.barh(tasks, mins, color='#2196F3')
                ax3.set_title('Top 10 Tasks (Time Spent)'); ax3.set_xlabel('Minutes')
                canvas3 = FigureCanvasTkAgg(fig3, master=tab4)
                canvas3.draw(); canvas3.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            else:
                set_status(lbl_task, "No task data available.", COLORS.YELLOW)

        def render_peak_hours_tab():
            set_status(lbl_peak, "Querying peak productivity hours...", COLORS.BLUE)
            conn = get_connection(); cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT HOUR(timestamp) as hour, COUNT(*) as sessions FROM pomodoro_log WHERE phase = 'work' GROUP BY HOUR(timestamp) ORDER BY hour")
            data = cursor.fetchall(); cursor.close(); conn.close()

            if data:
                set_status(lbl_peak, "Drawing hourly bar chart...", COLORS.GREEN)
                for w in tab5.winfo_children(): w.destroy()

                hours = [f"{r['hour']}:00" for r in data]
                counts = [r['sessions'] for r in data]
                fig4, ax4 = plt.subplots(figsize=(10, 4))
                figures.append(fig4)
                ax4.bar(hours, counts, color='#FF9800')
                ax4.set_title('Pomodoro Sessions by Hour of Day'); ax4.set_ylabel('Sessions')
                plt.xticks(rotation=45)
                canvas4 = FigureCanvasTkAgg(fig4, master=tab5)
                canvas4.draw(); canvas4.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            else:
                set_status(lbl_peak, "No hourly data available.", COLORS.YELLOW)

        def render_insights_tab():
            set_status(lbl_insights, "Analyzing data for smart insights...", COLORS.BLUE)
            conn = get_connection(); cursor = conn.cursor(dictionary=True)

            # 1. Most studied task/subject
            cursor.execute("""
                SELECT COALESCE(t.task_text, 'Uncategorized') as task_text, SUM(l.duration_min) as total_min
                FROM pomodoro_log l LEFT JOIN pomodoro_tasks t ON l.task_id = t.id
                WHERE l.phase = 'work' GROUP BY l.task_id ORDER BY total_min DESC LIMIT 1
            """)
            top_task = cursor.fetchone()

            # 2. Most productive day of week
            cursor.execute("""
                SELECT DAYNAME(timestamp) as day_name, SUM(duration_min) as total_min
                FROM pomodoro_log WHERE phase = 'work' GROUP BY day_name ORDER BY total_min DESC LIMIT 1
            """)
            top_day = cursor.fetchone()

            # 3. Peak hour
            cursor.execute("""
                SELECT HOUR(timestamp) as hour, COUNT(*) as sessions
                FROM pomodoro_log WHERE phase = 'work' GROUP BY HOUR(timestamp) ORDER BY sessions DESC LIMIT 1
            """)
            peak_hour = cursor.fetchone()

            # 4. Avg daily time
            cursor.execute("""
                SELECT SUM(duration_min) / COUNT(DISTINCT DATE(timestamp)) as avg_daily
                FROM pomodoro_log WHERE phase = 'work'
            """)
            avg_daily_row = cursor.fetchone()
            avg_daily = avg_daily_row['avg_daily'] if avg_daily_row else 0

            # 5. Best month
            cursor.execute("""
                SELECT DATE_FORMAT(timestamp, '%Y-%m') as month, SUM(duration_min) as total_min
                FROM pomodoro_log WHERE phase = 'work' GROUP BY month ORDER BY total_min DESC LIMIT 1
            """)
            top_month = cursor.fetchone()

            # 6. Total lifetime minutes
            cursor.execute("SELECT SUM(duration_min) as total_min FROM pomodoro_log WHERE phase = 'work'")
            total_row = cursor.fetchone()
            total_mins = total_row['total_min'] if total_row and total_row['total_min'] else 0

            cursor.close(); conn.close()

            set_status(lbl_insights, "Rendering insights...", COLORS.GREEN)
            for w in tab6.winfo_children(): w.destroy()

            insights = "📌 **DYNAMIC INSIGHTS BASED ON YOUR DATA**\n\n"

            if total_mins > 0:
                hrs = total_mins // 60
                mins = total_mins % 60
                insights += f"⏱️ **Total Study Time:** You have logged an incredible **{hrs}h {mins}m** of deep work.\n\n"

                if top_task and top_task.get('task_text'):
                    t_hrs = top_task['total_min'] // 60
                    t_mins = top_task['total_min'] % 60
                    insights += f"🏆 **Top Focus Area:** You spent the most time on **{top_task['task_text']}** ({t_hrs}h {t_mins}m).\n\n"

                if top_day:
                    insights += f"📅 **Most Productive Day:** You tend to study the most on **{top_day['day_name']}s**.\n\n"

                if peak_hour:
                    h = peak_hour['hour']
                    ampm = "AM" if h < 12 else "PM"
                    disp_h = h if 0 < h <= 12 else abs(h - 12)
                    if disp_h == 0: disp_h = 12
                    insights += f"⚡ **Peak Productivity:** Your brain is most active around **{disp_h}:00 {ampm}**.\n\n"

                insights += f"📊 **Daily Average:** You average **{int(avg_daily)} minutes** of focused study per active day.\n\n"

                if top_month and top_month.get('month'):
                    insights += f"📈 **Best Month:** **{top_month['month']}** was your strongest month with {top_month['total_min']//60} hours logged.\n\n"

            if streak >= 5:
                insights += f"🔥 **Streak Alert:** You are on a **{streak}-day streak!** This is your prime time to build momentum. Don't break the chain!"
            else:
                insights += f"🔄 **Streak Status:** You are on a {streak}-day streak. Start a new streak today! Just 1 Pomodoro is enough."

            # Use a scrollable Text widget so it never breaks the window size
            text_frame = ttk.Frame(tab6)
            text_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=20)

            text_widget = tk.Text(text_frame, font=("Helvetica", 12), wrap=tk.WORD,
                                  bg="#2c3e50", fg="#ecf0f1", relief=tk.FLAT, borderwidth=0)
            text_widget.insert(tk.END, insights)
            text_widget.config(state=tk.DISABLED)  # Read-only

            scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=text_widget.yview)
            text_widget.configure(yscrollcommand=scrollbar.set)

            text_widget.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # ---- Lazy Loading Router ----
        rendered_tabs = set()
        render_map = {
            str(tab_badge): render_badge_tab,
            str(tab_summary): render_summary_tab,
            str(tab_week): render_week_tab,
            str(tab2): render_30day_tab,
            str(tab_monthly): render_monthly_tab,
            str(tab3): render_subject_tab,
            str(tab_type): render_session_type_tab,
            str(tab4): render_top_tasks_tab,
            str(tab5): render_peak_hours_tab,
            str(tab6): render_insights_tab,
        }

        def on_tab_changed(event):
            selected_tab = notebook.nametowidget(notebook.select())
            tab_id = str(selected_tab)
            if tab_id not in rendered_tabs and tab_id in render_map:
                render_map[tab_id]()
                rendered_tabs.add(tab_id)

        notebook.bind("<<NotebookTabChanged>>", on_tab_changed)

        stats_win.update_idletasks()
        render_badge_tab()
        rendered_tabs.add(str(tab_badge))
        print("═" * 60 + "\n")

    # ---------- ON CLOSE (with error handling) ----------
    def on_close(self):
        # 1. Stop the timer immediately
        self.timer_running = False
        self.paused = False

        # 2. Cancel the timer's after callback
        if hasattr(self, '_timer_after_id') and self._timer_after_id:
            try:
                self.root.after_cancel(self._timer_after_id)
            except Exception:
                pass
            self._timer_after_id = None

        # 3. Cancel the state‑save after callback
        if hasattr(self, '_after_id') and self._after_id:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

        # 3b. Cancel the day-rollover after callback
        if getattr(self, '_rollover_after_id', None):
            try:
                self.root.after_cancel(self._rollover_after_id)
            except Exception:
                pass
            self._rollover_after_id = None

        # 3c. Cancel the timetable auto-sync callback
        if getattr(self, '_timetable_after_id', None):
            try:
                self.root.after_cancel(self._timetable_after_id)
            except Exception:
                pass
            self._timetable_after_id = None

        # 4. Save state (if remaining time > 0)
        try:
            if self.remaining_seconds > 0:
                self.save_state()
            else:
                self.clear_state()
        except Exception as e:
            print(f"[Pomodoro] State save error: {e}")

        # 5. Save settings and tasks
        try:
            self.save_config(self.config)
        except Exception as e:
            print(f"[Pomodoro] Config save error: {e}")

        try:
            self.save_tasks(self.tasks)
        except Exception as e:
            print(f"[Pomodoro] Tasks save error: {e}")

        # 6. Destroy the window
        self.root.destroy()

    def run(self):
        self.root.mainloop()

# ---------- ENTRY POINT ----------
def main():
    root = ctk.CTk()
    app = PomodoroApp(root)
    app.run()

if __name__ == "__main__":
    main()
