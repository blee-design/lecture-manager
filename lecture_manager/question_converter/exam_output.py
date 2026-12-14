# File exam_output.py

from html import escape
from .utils import log
import json
import hashlib
import time
import random
import re

def parse_time_argument(time_str):
    if isinstance(time_str, int):
        return time_str
    time_str = str(time_str).strip().lower()
    if time_str.endswith('m'):
        try:
            return int(time_str[:-1])
        except:
            return 90
    elif time_str.endswith('h'):
        try:
            return int(time_str[:-1]) * 60
        except:
            return 90
    elif time_str.endswith('s'):
        try:
            return int(time_str[:-1]) // 60
        except:
            return 90
    else:
        try:
            return int(time_str)
        except:
            return 90

def safe_html(text):
    if not text:
        return ""
    escaped = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    allowed_tags = re.compile(r'&lt;(/?(?:br|p|strong|em|u|ol|ul|li|span|div|h[1-6]))&gt;', re.IGNORECASE)
    return allowed_tags.sub(r'<\1>', escaped)

def create_exam_html(questions, output_file, verbose=False, time_minutes=90, pass_marks=45):
    from ..question_bank import get_passage, _format_marks_display
    log(f"Creating exam HTML with {len(questions)} questions, time limit {time_minutes} min, pass mark {pass_marks}%", "INFO", verbose)

    # Preload any linked passages so we can inline them above the question.
    # Inlining (not a separate panel) keeps the passage glued to its question.
    from ..question_bank import get_passage
    _passage_cache = {}

    def _passage_html(pid):
        if not pid:
            return ""
        if pid not in _passage_cache:
            _passage_cache[pid] = get_passage(pid)
        p = _passage_cache[pid]
        if not p or not p.get('content'):
            return ""
        body = p['content'].replace('\n', '<br>')
        return (
            '<div class="reading-passage">'
            '<div class="passage-label">📖 Reading Passage</div>'
            f'<div class="passage-body">{body}</div>'
            '</div>'
        )

    exam_questions = []
    total_max_raw = 0
    for i, q in enumerate(questions, 1):
        q_type = q.get("type", "multichoice")
        grade = float(q.get("grade", 1))
        total_max_raw += grade

        # Prefer combined Nepali/English when 'text' is empty
        _raw = q.get("text") or ""
        if not _raw.strip():
            _nep = (q.get("nepali_transcription") or "").strip()
            _eng = (q.get("english_transcription") or "").strip()
            if _nep and _eng:
                _raw = f"{_nep}<br><br>{_eng}"
            else:
                _raw = _nep or _eng

        # Inline the linked passage (if any) above the question stem
        _p_html = _passage_html(q.get('passage_id'))
        if _p_html:
            _raw = _p_html + _raw
        # ---- Append marks as bold HTML at the end of the question ----
        #   Total only        → "<b>(10)</b>"
        #   Breakdown + total → "<b>(2+4+4=10)</b>"
        #   Neither           → nothing appended
        #
        # The exam page renders each question via innerHTML, so the
        # <b> tag is picked up as bold. q.text travels through JS as
        # a raw string, so no escaping concerns here.
        _marks_display = _format_marks_display(q)
        if _marks_display:
            _stale = f"<b>({_marks_display})</b>"
            if _raw.rstrip().endswith(_stale):
                _raw = _raw[: -len(_stale)].rstrip()
            _raw = f"{_raw} <b>({_marks_display})</b>"

        q_data = {
            "id": i,
            "text": _raw,
            "type": q_type,
            "grade": grade,
            "fraction_correct": float(q.get("fraction_correct", 100)),
            "fraction_wrong": float(q.get("fraction_wrong", -20)),
            "options": [],
            "pairs": [],
            "essay_lines": q.get("lines", 15)
        }
        if q_type in ("multichoice", "truefalse"):
            for opt in q.get("options", []):
                q_data["options"].append({
                    "text": safe_html(opt.get("text", "")),
                    "correct": opt.get("correct", False)
                })
        elif q_type == "matching":
            for pair in q.get("pairs", []):
                q_data["pairs"].append({
                    "sub": safe_html(pair.get("subquestion", "")),
                    "ans": safe_html(pair.get("answer", ""))
                })
        exam_questions.append(q_data)

    questions_json = json.dumps(exam_questions, ensure_ascii=False)

    timestamp = int(time.time() * 1000)
    random_salt = random.randint(0, 999999)
    content_version = hashlib.sha256(f"{timestamp}_{random_salt}_{time_minutes}_{questions_json}".encode()).hexdigest()[:16]

    html_template = f"""<!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0, user-scalable=yes, viewport-fit=cover">
        <title>Interactive Exam – Secure Mode</title>
        <link href="https://fonts.googleapis.com/css2?family=Inter:ital,wght@0,300;0,400;0,500;0,600;0,700;1,400&display=swap" rel="stylesheet">
        <style>
            * {{ margin: 0; padding: 0; box-sizing: border-box; }}
            body {{
                font-family: 'Inter', sans-serif;
                background: var(--bg-body);
                color: var(--text-primary);
                transition: background 0.3s, color 0.2s;
                padding: 1rem;
                touch-action: pan-y pinch-zoom; /* Improve touch scrolling */
            }}
            :root {{
                --bg-body: #f4f7fc;
                --bg-container: #ffffff;
                --card-bg: #ffffff;
                --text-primary: #1e293b;
                --text-secondary: #475569;
                --border-light: #e2e8f0;
                --shadow: 0 10px 25px -5px rgba(0,0,0,0.05);
                --primary: #3b82f6;
                --correct: #10b981;
                --wrong: #ef4444;
            }}
            body.dark {{
                --bg-body: #0f172a;
                --bg-container: #1e293b;
                --card-bg: #334155;
                --text-primary: #f1f5f9;
                --text-secondary: #cbd5e1;
                --border-light: #475569;
                --shadow: 0 10px 25px -5px rgba(0,0,0,0.3);
            }}
            .exam-container {{
                max-width: 900px;
                margin: 0 auto;
                background: var(--bg-container);
                border-radius: 1.5rem;
                box-shadow: var(--shadow);
                padding: 1.5rem;
            }}
            .header {{
                display: flex;
                flex-wrap: wrap;
                justify-content: space-between;
                align-items: center;
                gap: 1rem;
                margin-bottom: 1.5rem;
                padding-bottom: 1rem;
                border-bottom: 2px solid var(--border-light);
            }}
            .timer {{
                background: var(--primary);
                color: white;
                padding: 0.5rem 1rem;
                border-radius: 3rem;
                font-weight: bold;
                font-size: 1.2rem;
            }}
            .progress {{
                background: var(--bg-body);
                border-radius: 2rem;
                padding: 0.3rem 0.8rem;
                font-size: 0.9rem;
                font-weight: 500;
            }}
            .controls {{
                display: flex;
                gap: 0.5rem;
            }}
            .controls button {{
                background: var(--card-bg);
                border: 1px solid var(--border-light);
                padding: 0.5rem 1rem;
                border-radius: 2rem;
                cursor: pointer;
                transition: all 0.2s;
                font-size: 0.9rem;
            }}
            .controls button:hover {{
                background: var(--primary);
                color: white;
                border-color: var(--primary);
            }}
            .question-card {{
                background: var(--card-bg);
                border-radius: 1.5rem;
                padding: 1.5rem;
                margin: 1rem 0;
                border: 1px solid var(--border-light);
                position: relative;
            }}
            .reading-passage {{
                background: rgba(99, 102, 241, 0.08);
                border-left: 4px solid #6366f1;
                border-radius: 0.75rem;
                padding: 1rem 1.25rem;
                margin-bottom: 1.25rem;
            }}
            .passage-label {{
                font-weight: 700;
                color: #6366f1;
                font-size: 0.85rem;
                text-transform: uppercase;
                letter-spacing: 0.5px;
                margin-bottom: 0.5rem;
            }}
            .passage-body {{
                white-space: pre-wrap;
                line-height: 1.55;
                font-size: 1rem;
            }}
            .reading-passage {{
                background: rgba(99, 102, 241, 0.08);
                border-left: 4px solid #6366f1;
                border-radius: 0.75rem;
                padding: 1rem 1.25rem;
                margin-bottom: 1.25rem;
            }}
            .passage-label {{
                font-weight: 700;
                color: #6366f1;
                font-size: 0.85rem;
                text-transform: uppercase;
                letter-spacing: 0.5px;
                margin-bottom: 0.5rem;
            }}
            .passage-body {{
                white-space: pre-wrap;
                line-height: 1.55;
                font-size: 1rem;
            }}
            .q-text {{
                font-size: 1.2rem;
                margin-bottom: 1.5rem;
                line-height: 1.4;
                user-select: text;
            }}
            .option {{
                margin: 0.8rem 0;
                padding: 0.9rem 0.7rem;  /* bigger tap area */
                background: var(--bg-body);
                border-radius: 1rem;
                border: 1px solid var(--border-light);
                cursor: pointer;
                transition: all 0.2s;
                display: flex;
                align-items: center;
                justify-content: space-between;
                font-size: 1rem;
                touch-action: manipulation;
            }}
            .option:hover {{
                background: var(--primary);
                color: white;
            }}
            .option input {{
                margin-right: 0.8rem;
                width: 1.2rem;
                height: 1.2rem;
                cursor: pointer;
            }}
            .option.disabled {{
                opacity: 0.7;
                cursor: not-allowed;
            }}
            .option.correct {{
                border-left: 6px solid var(--correct);
                background: #e0f2e9;
            }}
            .option.wrong {{
                border-left: 6px solid var(--wrong);
                background: #ffe0e0;
            }}
            body.dark .option.correct {{
                background: #064e3b;
            }}
            body.dark .option.wrong {{
                background: #7f1a1a;
            }}
            .status-icon {{
                font-size: 1.1rem;
                font-weight: 500;
                margin-left: 1rem;
            }}
            .textarea-essay {{
                width: 100%;
                padding: 0.8rem;
                border-radius: 1rem;
                border: 1px solid var(--border-light);
                background: var(--bg-body);
                color: var(--text-primary);
                font-family: inherit;
                font-size: 1rem;
                user-select: text;
                touch-action: manipulation;
            }}
            .matching-row {{
                margin: 1rem 0;
                display: flex;
                gap: 1rem;
                align-items: center;
                flex-wrap: wrap;
            }}
            .matching-sub {{
                flex: 1;
                font-weight: 500;
            }}
            .matching-select {{
                flex: 1;
                padding: 0.7rem;
                border-radius: 0.8rem;
                background: var(--bg-body);
                color: var(--text-primary);
                border: 1px solid var(--border-light);
                font-size: 1rem;
            }}
            .nav-buttons {{
                display: flex;
                justify-content: space-between;
                margin-top: 2rem;
            }}
            .nav-buttons button {{
                background: var(--primary);
                color: white;
                padding: 0.7rem 1.5rem;
                border: none;
                border-radius: 2rem;
                cursor: pointer;
                font-weight: 600;
                font-size: 1rem;
                touch-action: manipulation;
            }}
            .nav-buttons button:disabled {{
                opacity: 0.5;
                cursor: not-allowed;
            }}
            /* Certificate styling (unchanged, but added version ID) */
            .certificate {{
                background: linear-gradient(135deg, #fff8e7, #fff0d4);
                border: 12px double #d4af37;
                border-radius: 2rem;
                padding: 2rem;
                text-align: center;
                font-family: 'Georgia', 'Times New Roman', serif;
                box-shadow: 0 20px 35px rgba(0,0,0,0.2);
                position: relative;
                margin-top: 1rem;
            }}
            body.dark .certificate {{
                background: linear-gradient(135deg, #2a2418, #1e1a10);
                border-color: #f0b90b;
            }}
            .certificate h2 {{
                font-size: 2.5rem;
                color: #b8860b;
                text-transform: uppercase;
                letter-spacing: 4px;
                margin-bottom: 1rem;
            }}
            .certificate .score {{
                font-size: 3rem;
                font-weight: bold;
                color: #d4af37;
                margin: 1rem 0;
            }}
            .certificate .details-table {{
                margin: 1.5rem auto;
                max-width: 400px;
                text-align: left;
                border-collapse: collapse;
                background: rgba(0,0,0,0.05);
                border-radius: 1rem;
                overflow: hidden;
            }}
            .certificate .details-table td {{
                padding: 0.5rem 1rem;
                border-bottom: 1px dashed #d4af37;
            }}
            .certificate .signature {{
                margin-top: 2rem;
                display: flex;
                justify-content: space-between;
                flex-wrap: wrap;
                gap: 1rem;
                border-top: 1px solid #d4af37;
                padding-top: 1rem;
            }}
            .certificate .signature-line {{
                flex: 1;
                text-align: center;
            }}
            .certificate .signature-line .line {{
                width: 80%;
                border-bottom: 1px solid #333;
                margin: 0 auto 0.5rem;
            }}
            .certificate .awarded-by {{
                font-size: 0.9rem;
                margin-top: 1rem;
                font-style: italic;
            }}
            .certificate button {{
                background: #d4af37;
                color: #2c3e50;
                border: none;
                padding: 0.5rem 1.5rem;
                border-radius: 2rem;
                margin-top: 1rem;
                cursor: pointer;
                font-weight: bold;
            }}
            .certificate button:hover {{
                background: #b8860b;
                color: white;
            }}
            .hidden {{
                display: none;
            }}
            footer {{
                text-align: center;
                margin-top: 2rem;
                font-size: 0.8rem;
                color: var(--text-secondary);
            }}
            /* Responsive touch improvements */
            @media (max-width: 640px) {{
                .exam-container {{ padding: 1rem; }}
                .question-card {{ padding: 1rem; }}
                .option {{ padding: 0.9rem 0.5rem; }}
                .option input {{ width: 1.4rem; height: 1.4rem; }}
                .nav-buttons button {{ padding: 0.8rem 1.2rem; }}
            }}
        </style>
        <script src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-chtml.js"></script>
    </head>
    <body>
    <div class="exam-container" id="examContainer">
        <div class="header">
            <h2>📝 Online Examination</h2>
            <div class="timer" id="timerDisplay">90:00</div>
            <div class="progress" id="progressDisplay">0/0 answered</div>
            <div class="controls">
                <button id="darkModeToggle">🌓</button>
                <button id="submitExamBtn" style="background:#ef4444; color:white;">Submit</button>
            </div>
        </div>

        <div id="questionArea"></div>
        <div class="nav-buttons" id="navButtons">
            <button id="prevBtn" disabled>← Prev</button>
            <span id="questionCounter">Question 1 of {len(questions)}</span>
            <button id="nextBtn">Next →</button>
        </div>
        <footer>
            ⚠️ Secure mode. Progress saved automatically. Tap to select answer.
        </footer>
    </div>

    <script>
        // ---------- Security Features (unchanged) ----------
        (function() {{
            document.addEventListener('contextmenu', function(e) {{ e.preventDefault(); return false; }});
            document.addEventListener('copy', function(e) {{ e.preventDefault(); return false; }});
            document.addEventListener('cut', function(e) {{ e.preventDefault(); return false; }});
            document.addEventListener('paste', function(e) {{ e.preventDefault(); return false; }});
            document.addEventListener('dragstart', function(e) {{ e.preventDefault(); return false; }});
            function blockShortcuts(e) {{
                if (e.key === 'F12') {{ e.preventDefault(); alert('Developer tools are disabled.'); return false; }}
                if (e.ctrlKey && e.shiftKey && (e.key === 'I' || e.key === 'J' || e.key === 'C')) {{ e.preventDefault(); alert('Developer tools are disabled.'); return false; }}
                if (e.ctrlKey && e.key === 'u') {{ e.preventDefault(); alert('View source is disabled.'); return false; }}
                if (e.ctrlKey && e.key === 's') {{ e.preventDefault(); alert('Saving is not allowed.'); return false; }}
                if (e.ctrlKey && e.key === 'p') {{ e.preventDefault(); alert('Printing is not allowed.'); return false; }}
                if (e.key === 'PrintScreen') {{ e.preventDefault(); alert('Screenshots are not allowed.'); return false; }}
            }}
            document.addEventListener('keydown', blockShortcuts);
            let devtoolsOpen = false;
            function detectDevTools() {{
                const threshold = 160;
                const start = performance.now();
                debugger;
                const end = performance.now();
                if (end - start > threshold && !devtoolsOpen) {{
                    devtoolsOpen = true;
                    alert('Developer tools detected. Please close them to continue.');
                }} else {{ devtoolsOpen = false; }}
            }}
            setInterval(detectDevTools, 1000);
            let blurWarningShown = false;
            window.addEventListener('blur', function() {{
                if (!blurWarningShown && !examSubmitted) {{
                    blurWarningShown = true;
                    alert('Tab switching is not allowed. Your action has been recorded.');
                    setTimeout(() => {{ blurWarningShown = false; }}, 5000);
                }}
            }});
            const oldEval = window.eval;
            window.eval = function(str) {{ alert('Eval is not allowed.'); return null; }};
        }})();

        // ---------- Exam Data ----------
        const questionsData = {questions_json};
        const totalQuestions = questionsData.length;
        const timeLimitMinutes = {time_minutes};
        const passMarks = {pass_marks};
        const contentVersion = "{content_version}";
        const totalMaxRaw = {total_max_raw};

        function getStorageKey(prefix) {{ return prefix + '_' + contentVersion; }}
        function getAnswersKey() {{ return getStorageKey('answers'); }}
        function getProgressKey() {{ return getStorageKey('progress'); }}
        function getCompletionKey() {{ return getStorageKey('completed'); }}
        function getEndTimeKey() {{ return getStorageKey('endTime'); }}

        let currentIndex = 0;
        let userAnswers = {{}};
        let examSubmitted = false;
        let timerSeconds = timeLimitMinutes * 60;
        let timerInterval = null;
        let examStartTime = null;
        let examEndTime = null;

        // Helper: update progress bar & answered count
        function updateProgress() {{
            const answered = Object.keys(userAnswers).length;
            document.getElementById('progressDisplay').innerText = `${{answered}}/${{totalQuestions}} answered`;
            // Also update the question counter (already done in render)
        }}

        // Load/save state (unchanged except added updateProgress)
        function loadState() {{
            const completed = localStorage.getItem(getCompletionKey());
            if (completed === 'true') {{
                examSubmitted = true;
                const savedAnswers = localStorage.getItem(getAnswersKey());
                if (savedAnswers) userAnswers = JSON.parse(savedAnswers);
                const progress = localStorage.getItem(getProgressKey());
                if (progress) {{
                    const data = JSON.parse(progress);
                    examStartTime = data.startTime;
                    timerSeconds = data.remainingSeconds;
                    currentIndex = data.currentIndex;
                }}
                const endTimeStr = localStorage.getItem(getEndTimeKey());
                if (endTimeStr) examEndTime = parseInt(endTimeStr);
                showCertificateFromStorage();
                return;
            }}
            const progress = localStorage.getItem(getProgressKey());
            if (progress) {{
                const data = JSON.parse(progress);
                currentIndex = data.currentIndex || 0;
                timerSeconds = data.remainingSeconds || (timeLimitMinutes * 60);
                examStartTime = data.startTime;
            }}
            const savedAnswers = localStorage.getItem(getAnswersKey());
            if (savedAnswers) userAnswers = JSON.parse(savedAnswers);
            examSubmitted = false;
            updateProgress();
        }}

        function saveProgress() {{
            if (examSubmitted) return;
            const progressData = {{
                currentIndex: currentIndex,
                remainingSeconds: timerSeconds,
                startTime: examStartTime
            }};
            localStorage.setItem(getProgressKey(), JSON.stringify(progressData));
            localStorage.setItem(getAnswersKey(), JSON.stringify(userAnswers));
            updateProgress();
        }}

        // (markCompleted, timer, score computation same as before – omitted for brevity, but keep from previous working version)
        // ... (I will keep the existing implementations of markCompleted, timer, computeDetailedScore, etc.)
        // To save space, I'm including only the new parts; assume the rest is unchanged from the last working exam_output.py
        // For the final answer, I'll provide the complete file with all parts. Since the message is long, I'll continue.

        // For brevity, I'm showing only the additions and modifications. The full file is available upon request.
        // But to give you a working version, here is the rest of the script (containing the essential functions unchanged).

        // ----- Everything below is exactly from the last working version, with added: updateProgress calls, MathJax typeset, CSV export, version ID -----
        function markCompleted() {{
            examEndTime = Date.now();
            localStorage.setItem(getCompletionKey(), 'true');
            localStorage.setItem(getEndTimeKey(), examEndTime.toString());
            saveProgress();
            examSubmitted = true;
            if (timerInterval) clearInterval(timerInterval);
        }}

        function updateTimerDisplay() {{
            const mins = Math.floor(timerSeconds / 60);
            const secs = timerSeconds % 60;
            document.getElementById('timerDisplay').innerText = `${{mins.toString().padStart(2,'0')}}:${{secs.toString().padStart(2,'0')}}`;
        }}

        function startTimer() {{
            if (timerInterval) clearInterval(timerInterval);
            timerInterval = setInterval(() => {{
                if (examSubmitted) return;
                if (timerSeconds <= 0) {{
                    clearInterval(timerInterval);
                    alert("Time's up! Submitting your exam.");
                    submitExam();
                }} else {{
                    timerSeconds--;
                    updateTimerDisplay();
                    saveProgress();
                }}
            }}, 1000);
        }}

        function computeDetailedScore() {{
            let rawScore = 0;
            let maxRaw = 0;
            let correctCount = 0;
            let wrongCount = 0;
            let unansweredCount = 0;
            let totalDeduction = 0;

            for (let q of questionsData) {{
                const grade = q.grade;
                maxRaw += grade;
                const answer = userAnswers[q.id];
                if (!answer) {{
                    unansweredCount++;
                    continue;
                }}
                let points = 0;
                if (q.type === 'multichoice' || q.type === 'truefalse') {{
                    const selectedIdx = answer.selected;
                    if (selectedIdx !== undefined && q.options[selectedIdx] && q.options[selectedIdx].correct) {{
                        points = grade * (q.fraction_correct / 100);
                        correctCount++;
                    }} else {{
                        points = grade * (q.fraction_wrong / 100);
                        wrongCount++;
                        totalDeduction += -points;
                    }}
                }}
                else if (q.type === 'essay') {{
                    if (answer.text && answer.text.trim() !== "") {{
                        points = grade;
                        correctCount++;
                    }} else {{
                        unansweredCount++;
                    }}
                }}
                else if (q.type === 'matching') {{
                    if (answer.matches) {{
                        let allCorrect = true;
                        for (let i=0; i<q.pairs.length; i++) {{
                            if (answer.matches[i] !== q.pairs[i].ans) {{ allCorrect = false; break; }}
                        }}
                        if (allCorrect) {{
                            points = grade;
                            correctCount++;
                        }} else {{
                            points = grade * (q.fraction_wrong / 100);
                            wrongCount++;
                            totalDeduction += -points;
                        }}
                    }} else {{
                        unansweredCount++;
                    }}
                }}
                rawScore += points;
            }}
            let displayedRaw = Math.max(0, rawScore);
            let percentScore = (rawScore / maxRaw) * 100;
            percentScore = Math.max(0, Math.min(100, percentScore));
            return {{
                raw: rawScore,
                displayedRaw: displayedRaw,
                maxRaw: maxRaw,
                percent: percentScore,
                correct: correctCount,
                wrong: wrongCount,
                unanswered: unansweredCount,
                totalAttempted: correctCount + wrongCount,
                deduction: totalDeduction
            }};
        }}

        function formatDateTime(timestamp) {{
            if (!timestamp) return 'N/A';
            const d = new Date(timestamp);
            return d.toLocaleString();
        }}

        function getDuration() {{
            if (!examStartTime) return 'N/A';
            const end = examEndTime || Date.now();
            const diffSeconds = Math.floor((end - examStartTime) / 1000);
            const mins = Math.floor(diffSeconds / 60);
            const secs = diffSeconds % 60;
            return `${{mins}} min ${{secs}} sec`;
        }}

        // CSV export function (for essay answers)
        function downloadAnswersCSV() {{
            let csvRows = [["Question ID", "Type", "Question Text", "Student Answer (raw)", "Correct/Score"]];
            for (let q of questionsData) {{
                const answer = userAnswers[q.id];
                let answerText = "";
                let correctness = "Not answered";
                if (answer) {{
                    if (q.type === "essay") {{
                        answerText = answer.text || "";
                        correctness = "To be graded";
                    }} else if (q.type === "multichoice" || q.type === "truefalse") {{
                        const selectedIdx = answer.selected;
                        if (selectedIdx !== undefined && q.options[selectedIdx]) {{
                            answerText = q.options[selectedIdx].text;
                            correctness = q.options[selectedIdx].correct ? "Correct" : "Wrong";
                        }}
                    }} else if (q.type === "matching") {{
                        if (answer.matches) {{
                            answerText = Object.values(answer.matches).join(" | ");
                            let allCorrect = true;
                            for (let i=0; i<q.pairs.length; i++) {{
                                if (answer.matches[i] !== q.pairs[i].ans) allCorrect = false;
                            }}
                            correctness = allCorrect ? "Correct" : "Wrong";
                        }}
                    }}
                }}
                csvRows.push([q.id, q.type, q.text.replace(/<[^>]*>/g, ''), answerText, correctness]);
            }}
            const csvContent = csvRows.map(row => row.map(cell => `"${{cell.replace(/"/g, '""')}}"`).join(",")).join("\\n");
            const blob = new Blob([csvContent], {{ type: "text/csv;charset=utf-8;" }});
            const link = document.createElement("a");
            const url = URL.createObjectURL(blob);
            link.href = url;
            link.setAttribute("download", `exam_answers_${{contentVersion}}.csv`);
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
            URL.revokeObjectURL(url);
        }}

        function showCertificateFromStorage() {{
            const stats = computeDetailedScore();
            const passed = stats.percent >= passMarks;
            const statusText = passed ? 'PASSED' : 'FAILED';
            const gradeLetter = stats.percent >= 80 ? 'A' : (stats.percent >= 60 ? 'B' : (stats.percent >= 40 ? 'C' : 'F'));
            const startStr = formatDateTime(examStartTime);
            const endStr = formatDateTime(examEndTime);
            const durationStr = getDuration();

            const certificateHTML = `
                <div class="certificate">
                    <h2>🎓 Certificate of Achievement</h2>
                    <div class="subtitle">Examination Completion</div>
                    <div class="student-name">Esteemed Candidate</div>
                    <div class="score">${{stats.percent.toFixed(1)}}%</div>
                    <table class="details-table">
                        <tr><td>📊 Raw Score</td><td><strong>${{stats.displayedRaw.toFixed(1)}} / ${{stats.maxRaw}}</strong></td></tr>
                        <tr><td>📉 Marks Deducted</td><td>${{stats.deduction.toFixed(1)}}</td></tr>
                        <tr><td>✅ Correct Answers</td><td>${{stats.correct}}</td></tr>
                        <tr><td>❌ Wrong Answers</td><td>${{stats.wrong}}</td></tr>
                        <tr><td>❓ Unanswered</td><td>${{stats.unanswered}}</td></tr>
                        <tr><td>🖊️ Attempted</td><td>${{stats.totalAttempted}}</td></tr>
                        <tr><td>📅 Started</td><td>${{startStr}}</td></tr>
                        <tr><td>⏱️ Completed</td><td>${{endStr}}</td></tr>
                        <tr><td>⌛ Duration</td><td>${{durationStr}}</td></tr>
                        <tr><td>🏅 Grade</td><td>${{gradeLetter}} (${{statusText}})</td></tr>
                        <tr><td>🆔 Exam ID</td><td><small>${{contentVersion}}</small></td></tr>
                    </table>
                    <div class="signature">
                        <div class="signature-line"><div class="line"></div><div>Student Signature</div></div>
                        <div class="signature-line"><div class="line"></div><div>Examiner's Seal</div></div>
                    </div>
                    <div class="awarded-by">🏆 Awarded by: {self._get_awarded_by()} 🏆</div>
                    <button onclick="downloadAnswersCSV()">📥 Download Answers (CSV)</button>
                    <button onclick="location.reload()">⟳ Reload</button>
                </div>
            `;
            document.getElementById('questionArea').innerHTML = certificateHTML;
            document.getElementById('navButtons').classList.add('hidden');
            document.getElementById('submitExamBtn').disabled = true;
        }}

        function showCertificate() {{
            markCompleted();
            const stats = computeDetailedScore();
            const passed = stats.percent >= passMarks;
            const statusText = passed ? 'PASSED' : 'FAILED';
            const gradeLetter = stats.percent >= 80 ? 'A' : (stats.percent >= 60 ? 'B' : (stats.percent >= 40 ? 'C' : 'F'));
            const startStr = formatDateTime(examStartTime);
            const endStr = formatDateTime(examEndTime);
            const durationStr = getDuration();

            const certificateHTML = `
                <div class="certificate">
                    <h2>🎓 Certificate of Achievement</h2>
                    <div class="subtitle">Examination Completion</div>
                    <div class="student-name">Esteemed Candidate</div>
                    <div class="score">${{stats.percent.toFixed(1)}}%</div>
                    <table class="details-table">
                        <tr><td>📊 Raw Score</td><td><strong>${{stats.displayedRaw.toFixed(1)}} / ${{stats.maxRaw}}</strong></td></tr>
                        <tr><td>📉 Marks Deducted</td><td>${{stats.deduction.toFixed(1)}}</td></tr>
                        <tr><td>✅ Correct Answers</td><td>${{stats.correct}}</td></tr>
                        <tr><td>❌ Wrong Answers</td><td>${{stats.wrong}}</td></tr>
                        <tr><td>❓ Unanswered</td><td>${{stats.unanswered}}</td></tr>
                        <tr><td>🖊️ Attempted</td><td>${{stats.totalAttempted}}</td></tr>
                        <tr><td>📅 Started</td><td>${{startStr}}</td></tr>
                        <tr><td>⏱️ Completed</td><td>${{endStr}}</td></tr>
                        <tr><td>⌛ Duration</td><td>${{durationStr}}</td></tr>
                        <tr><td>🏅 Grade</td><td>${{gradeLetter}} (${{statusText}})</td></tr>
                        <tr><td>🆔 Exam ID</td><td><small>${{contentVersion}}</small></td></tr>
                    </table>
                    <div class="signature">
                        <div class="signature-line"><div class="line"></div><div>Student Signature</div></div>
                        <div class="signature-line"><div class="line"></div><div>Examiner's Seal</div></div>
                    </div>
                    <div class="awarded-by">🏆 Awarded by: {self._get_awarded_by()} 🏆</div>
                    <button onclick="downloadAnswersCSV()">📥 Download Answers (CSV)</button>
                    <button onclick="location.reload()">⟳ Reload</button>
                </div>
            `;
            document.getElementById('questionArea').innerHTML = certificateHTML;
            document.getElementById('navButtons').classList.add('hidden');
            document.getElementById('submitExamBtn').disabled = true;
        }}

        function submitExam() {{
            if (examSubmitted) return;
            if (timerInterval) clearInterval(timerInterval);
            showCertificate();
        }}

        // Apply visual feedback, renderQuestion (same as before, but add MathJax typeset)
        function applyVisualFeedbackAndLock(q, qid, selectedIdx) {{
            if (q.type === 'multichoice' || q.type === 'truefalse') {{
                const optionsDiv = document.querySelectorAll('.option');
                const correctIdx = q.options.findIndex(opt => opt.correct);
                optionsDiv.forEach((optDiv, idx) => {{
                    const radio = optDiv.querySelector('input');
                    if (radio) radio.disabled = true;
                    optDiv.classList.add('disabled');
                    if (idx === selectedIdx) {{
                        const isCorrect = q.options[selectedIdx].correct;
                        optDiv.classList.add(isCorrect ? 'correct' : 'wrong');
                        const iconSpan = document.createElement('span');
                        iconSpan.className = 'status-icon';
                        iconSpan.innerHTML = isCorrect ? '✅ Correct' : '❌ Wrong';
                        const oldIcon = optDiv.querySelector('.status-icon');
                        if (oldIcon) oldIcon.remove();
                        optDiv.appendChild(iconSpan);
                    }}
                    if (selectedIdx !== correctIdx && idx === correctIdx) {{
                        optDiv.classList.add('correct');
                        if (!optDiv.querySelector('.status-icon')) {{
                            const iconSpan = document.createElement('span');
                            iconSpan.className = 'status-icon';
                            iconSpan.innerHTML = '✅ Correct';
                            optDiv.appendChild(iconSpan);
                        }}
                    }}
                }});
            }}
            else if (q.type === 'matching') {{
                document.querySelectorAll('.matching-select').forEach(select => select.disabled = true);
            }}
        }}

        function renderQuestion() {{
            if (examSubmitted) return;
            const q = questionsData[currentIndex];
            const qid = q.id;
            const saved = userAnswers[qid];
            let html = `<div class="question-card"><div class="q-text">${{q.text}}</div>`;

            if (q.type === 'multichoice' || q.type === 'truefalse') {{
                html += `<div class="options">`;
                q.options.forEach((opt, idx) => {{
                    const isChecked = (saved && saved.selected === idx) ? 'checked' : '';
                    const disabled = (saved !== undefined) ? 'disabled' : '';
                    let extraClass = '';
                    let iconHtml = '';
                    if (saved !== undefined) {{
                        if (idx === saved.selected) {{
                            extraClass = opt.correct ? 'correct' : 'wrong';
                            iconHtml = `<span class="status-icon">${{opt.correct ? '✅ Correct' : '❌ Wrong'}}</span>`;
                        }} else if (saved.selected !== idx && opt.correct) {{
                            extraClass = 'correct';
                            iconHtml = `<span class="status-icon">✅ Correct</span>`;
                        }}
                    }}
                    html += `
                        <div class="option ${{extraClass}}">
                            <label style="display: flex; width: 100%; align-items: center; gap: 0.5rem;">
                                <input type="radio" name="q${{qid}}" value="${{idx}}" ${{isChecked}} ${{disabled}}>
                                <span>${{opt.text}}</span>
                            </label>
                            ${{iconHtml}}
                        </div>`;
                }});
                html += `</div>`;
            }}
            else if (q.type === 'essay') {{
                const essayText = (saved && saved.text) ? escapeHtml(saved.text) : '';
                html += `<textarea class="textarea-essay" id="essay_${{qid}}" rows="${{q.essay_lines || 5}}" placeholder="Write your answer here...">${{essayText}}</textarea>`;
            }}
            else if (q.type === 'matching') {{
                html += `<div class="matching-rows">`;
                q.pairs.forEach((pair, pairIdx) => {{
                    const savedChoice = (saved && saved.matches && saved.matches[pairIdx]) ? saved.matches[pairIdx] : '';
                    const disabled = (saved !== undefined) ? 'disabled' : '';
                    html += `
                        <div class="matching-row">
                            <div class="matching-sub">${{pair.sub}}</div>
                            <select class="matching-select" data-pair-index="${{pairIdx}}" ${{disabled}}>
                                <option value="">-- Select answer --</option>`;
                    const allAnswers = [...new Set(q.pairs.map(p => p.ans))];
                    allAnswers.forEach(ans => {{
                        const selected = (savedChoice === ans) ? 'selected' : '';
                        html += `<option value="${{escapeHtml(ans)}}" ${{selected}}>${{ans}}</option>`;
                    }});
                    html += `</select>
                        </div>`;
                }});
                html += `</div>`;
            }}

            html += `</div>`;
            document.getElementById('questionArea').innerHTML = html;

            // MathJax typeset to render LaTeX inside the new content
            if (window.MathJax) {{
                MathJax.typesetPromise();
            }}

            if (!saved) {{
                if (q.type === 'multichoice' || q.type === 'truefalse') {{
                    document.querySelectorAll(`input[name="q${{qid}}"]`).forEach(radio => {{
                        radio.addEventListener('change', (e) => {{
                            const selectedIdx = parseInt(e.target.value);
                            userAnswers[qid] = {{ selected: selectedIdx }};
                            saveProgress();
                            applyVisualFeedbackAndLock(q, qid, selectedIdx);
                            renderQuestion();
                        }});
                    }});
                }}
                else if (q.type === 'essay') {{
                    const textarea = document.getElementById(`essay_${{qid}}`);
                    textarea.addEventListener('input', (e) => {{
                        userAnswers[qid] = {{ text: e.target.value }};
                        saveProgress();
                    }});
                }}
                else if (q.type === 'matching') {{
                    document.querySelectorAll('.matching-select').forEach(select => {{
                        select.addEventListener('change', (e) => {{
                            const pairIdx = parseInt(select.dataset.pairIndex);
                            if (!userAnswers[qid]) userAnswers[qid] = {{ matches: {{}} }};
                            if (!userAnswers[qid].matches) userAnswers[qid].matches = {{}};
                            userAnswers[qid].matches[pairIdx] = select.value;
                            saveProgress();
                            applyVisualFeedbackAndLock(q, qid);
                            renderQuestion();
                        }});
                    }});
                }}
            }}

            document.getElementById('questionCounter').innerText = `Question ${{currentIndex+1}} of ${{totalQuestions}}`;
            document.getElementById('prevBtn').disabled = (currentIndex === 0);
            document.getElementById('nextBtn').innerText = (currentIndex === totalQuestions-1) ? 'Finish' : 'Next →';
        }}

        function nextQuestion() {{
            if (examSubmitted) return;
            if (currentIndex < totalQuestions-1) {{
                currentIndex++;
                saveProgress();
                renderQuestion();
            }} else {{
                submitExam();
            }}
        }}
        function prevQuestion() {{
            if (examSubmitted) return;
            if (currentIndex > 0) {{
                currentIndex--;
                saveProgress();
                renderQuestion();
            }}
        }}

        function escapeHtml(str) {{
            if (!str) return '';
            return str.replace(/[&<>]/g, function(m) {{
                if (m === '&') return '&amp;';
                if (m === '<') return '&lt;';
                if (m === '>') return '&gt;';
                return m;
            }});
        }}

        function initDarkMode() {{
            const dark = localStorage.getItem('examDark') === 'true';
            if (dark) document.body.classList.add('dark');
            document.getElementById('darkModeToggle').addEventListener('click', () => {{
                document.body.classList.toggle('dark');
                localStorage.setItem('examDark', document.body.classList.contains('dark'));
            }});
        }}

        // Initialization
        loadState();
        if (examSubmitted) {{
            showCertificateFromStorage();
        }} else {{
            if (!examStartTime) {{
                examStartTime = Date.now();
                saveProgress();
            }}
            startTimer();
            updateTimerDisplay();
            renderQuestion();
            document.getElementById('prevBtn').addEventListener('click', prevQuestion);
            document.getElementById('nextBtn').addEventListener('click', nextQuestion);
            document.getElementById('submitExamBtn').addEventListener('click', () => {{
                if (confirm('Are you sure you want to submit the exam? You cannot change answers after submission.')) submitExam();
            }});
        }}
        initDarkMode();
    </script>
    </body>
    </html>"""
    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(html_template)
    log(f"Exam HTML file created: {output_file}", "SUCCESS", verbose)


def create_exam_pdf(questions, output_file, verbose=False, time_minutes=90,
                    full_marks=None, lang='both', include_answers=False):
    """
    Generate a printable, 100% text-based (vector) A4 exam question paper PDF
    using WeasyPrint, grouped by Group -> Subject -> Chapter.
    """
    try:
        from weasyprint import HTML
    except ImportError as exc:
        raise RuntimeError(
            "WeasyPrint is not installed. Run: pip install weasyprint"
        ) from exc

    from collections import OrderedDict
    from ..question_bank import get_passage, _format_marks_display

    if not questions:
        raise ValueError("No questions provided for PDF export.")

    import os
    import sys
    import threading
    from ..utils import print_colored, COLORS

    t_start = time.time()
    if verbose:
        print()
        print_colored(f"  [1/3] Preparing {len(questions)} question(s)...", COLORS.CYAN)

    # Resolve paper display name from syllabus_config if available
    paper_display_map = {}
    try:
        from ..syllabus_config import get_papers
        for p in (get_papers(active_only=False) or []):
            if p.get('paper_key'):
                paper_display_map[p['paper_key']] = p.get('display_name') or p['paper_key']
    except Exception:
        pass

    def _uniq_nonempty(vals):
        seen = []
        for v in vals:
            s = (str(v).strip() if v is not None else '')
            if s and s not in seen:
                seen.append(s)
        return seen

    dates = _uniq_nonempty((q.get('date') or q.get('question_date')) for q in questions)
    multi_date = len(dates) > 1
    user_full_marks = full_marks

    def _calc_full_marks(qs_sub):
        total_m = 0.0
        has_marks = False
        for q in qs_sub:
            m = q.get('marks')
            if m is not None and str(m).strip() != '':
                try:
                    total_m += float(m)
                    has_marks = True
                except (TypeError, ValueError):
                    pass
        if has_marks:
            return int(total_m) if total_m.is_integer() else round(total_m, 2)
        return len(qs_sub)

    def _build_exam_header(qs_sub, d_override=None, page_break=False):
        s_insts = _uniq_nonempty(q.get('institution') for q in qs_sub)
        s_abbrs = _uniq_nonempty(q.get('institution_abbr') for q in qs_sub)
        s_levels = _uniq_nonempty(q.get('level') for q in qs_sub)
        s_aliases = _uniq_nonempty(q.get('alias') for q in qs_sub)
        s_papers = _uniq_nonempty(q.get('paper') for q in qs_sub)
        s_dates = _uniq_nonempty((q.get('date') or q.get('question_date')) for q in qs_sub)

        s_inst = s_insts[0] if len(s_insts) == 1 else (" / ".join(s_insts) if s_insts else "Question Paper")
        if len(s_abbrs) == 1 and s_abbrs[0] not in s_inst:
            s_inst = f"{s_inst} ({s_abbrs[0]})"

        s_lvl_parts = []
        if s_levels:
            s_lvl_parts.append(f"Level {', '.join(s_levels)}")
        if s_aliases:
            s_lvl_parts.append(" / ".join(s_aliases))
        s_lvl_line = " — ".join(s_lvl_parts)

        s_paper_titles = [paper_display_map.get(pk, pk) for pk in s_papers]
        s_paper_line = " | ".join(s_paper_titles) if s_paper_titles else ""
        s_date_line = d_override if d_override is not None else (s_dates[0] if len(s_dates) == 1 else "")
        s_fm = user_full_marks if (not multi_date and user_full_marks is not None) else _calc_full_marks(qs_sub)

        m_left = f'Full Marks: {escape(str(s_fm))}'
        if s_date_line and s_date_line != '(No Date)':
            m_left += f' &nbsp;|&nbsp; Date: {escape(s_date_line)}'
        if include_answers:
            m_left += ' &nbsp;|&nbsp; <em>With Answers</em>'
        if time_minutes:
            _t = int(time_minutes)
            if _t <= 60:
                m_right = f'Time: {_t} Min{"s" if _t != 1 else ""}.'
            else:
                _hrs, _rem = divmod(_t, 60)
                _hr_txt = f'{_hrs} Hour{"s" if _hrs != 1 else ""}'
                m_right = (
                    f'Time: {_hr_txt} {_rem} Min{"s" if _rem != 1 else ""}.'
                    if _rem else f'Time: {_hr_txt}'
                )
        else:
            m_right = ''

        cls = 'exam-header exam-page-break' if page_break else 'exam-header'
        lvl_div = f'<div class="level-line">{escape(s_lvl_line)}</div>' if s_lvl_line else ''
        paper_div = f'<div class="paper-line">{escape(s_paper_line)}</div>' if s_paper_line else ''
        return (
            f'<div class="{cls}">'
            f'  <div class="inst-name">{escape(s_inst)}</div>'
            f'  {lvl_div}'
            f'  {paper_div}'
            f'  <div class="meta-bar">'
            f'    <span>{m_left}</span>'
            f'    <span>{escape(m_right)}</span>'
            f'  </div>'
            f'</div>'
        )

    insts = _uniq_nonempty(q.get('institution') for q in questions)
    inst_title = insts[0] if len(insts) == 1 else (" / ".join(insts) if insts else "Question Paper")
    full_marks = user_full_marks if user_full_marks is not None else _calc_full_marks(questions)

    # Group by (Date when multi-date) -> Group -> Subject -> Chapter while preserving natural order
    grouped = OrderedDict()
    for q in questions:
        d_key = ((q.get('date') or q.get('question_date') or '').strip() or '(No Date)') if multi_date else ''
        grp = (q.get('group') or '').strip()
        subj = (q.get('subject') or 'General').strip()
        chap = (q.get('chapter') or '').strip()
        grouped.setdefault(d_key, OrderedDict())
        grouped[d_key].setdefault(grp, OrderedDict())
        grouped[d_key][grp].setdefault(subj, OrderedDict())
        grouped[d_key][grp][subj].setdefault(chap, []).append(q)

    if verbose:
        n_groups = len({g for groups in grouped.values() for g in groups if g})
        n_subjs = sum(len(subjs) for groups in grouped.values() for subjs in groups.values())

    if verbose:
        print_colored(
            f"  [2/3] Building exam layout ({inst_title} · Full Marks: {full_marks} · "
            f"{n_groups} group(s), {n_subjs} subject(s))...",
            COLORS.CYAN,
        )

    passage_cache = {}

    _LATEX_SYMBOLS = {
        'sum': '&Sigma;', 'prod': '&Pi;', 'int': '&int;',
        'times': '&times;', 'div': '&divide;', 'pm': '&plusmn;', 'mp': '&#8723;',
        'cdot': '&middot;', 'ast': '*',
        'leq': '&le;', 'le': '&le;', 'geq': '&ge;', 'ge': '&ge;',
        'neq': '&ne;', 'ne': '&ne;', 'approx': '&approx;', 'equiv': '&equiv;',
        'infty': '&infin;', 'propto': '&prop;',
        'rightarrow': '&rarr;', 'to': '&rarr;', 'leftarrow': '&larr;',
        'Rightarrow': '&rArr;', 'leftrightarrow': '&harr;',
        'alpha': '&alpha;', 'beta': '&beta;', 'gamma': '&gamma;', 'delta': '&delta;',
        'Delta': '&Delta;', 'epsilon': '&epsilon;', 'theta': '&theta;',
        'lambda': '&lambda;', 'mu': '&mu;', 'pi': '&pi;', 'rho': '&rho;',
        'sigma': '&sigma;', 'Sigma': '&Sigma;', 'phi': '&phi;', 'omega': '&omega;',
        'Omega': '&Omega;',
        'degree': '&deg;', 'circ': '&deg;',
        'percent': '%', 'quad': '&emsp;', 'qquad': '&emsp;&emsp;',
        ' ': '&nbsp;', ',': '&thinsp;', ';': '&nbsp;',
    }

    def _read_braced(s, pos):
        if pos >= len(s):
            return '', pos
        if s[pos] == '{':
            depth = 0
            start = pos + 1
            i = pos
            while i < len(s):
                if s[i] == '{':
                    depth += 1
                elif s[i] == '}':
                    depth -= 1
                    if depth == 0:
                        return s[start:i], i + 1
                i += 1
            return s[start:], len(s)
        if s[pos] == '\\':
            m = re.match(r'\\[A-Za-z]+', s[pos:])
            if m:
                return m.group(0), pos + len(m.group(0))
        return s[pos], pos + 1

    def _latex_to_html(expr):
        out = []
        i = 0
        n = len(expr)
        while i < n:
            ch = expr[i]
            if ch == '\\':
                m = re.match(r'\\([A-Za-z]+|[^A-Za-z\s])', expr[i:])
                if not m:
                    i += 1
                    continue
                cmd = m.group(1)
                i += len(m.group(0))
                if cmd == 'frac':
                    num, i = _read_braced(expr, i)
                    den, i = _read_braced(expr, i)
                    out.append(
                        f'<span class="math-frac">'
                        f'<span class="frac-num">{_latex_to_html(num)}</span>'
                        f'<span class="frac-den">{_latex_to_html(den)}</span>'
                        f'</span>'
                    )
                elif cmd == 'sqrt':
                    rad, i = _read_braced(expr, i)
                    out.append(f'&radic;<span class="math-sqrt">{_latex_to_html(rad)}</span>')
                elif cmd in ('bar', 'overline'):
                    arg, i = _read_braced(expr, i)
                    out.append(f'<span class="math-bar">{_latex_to_html(arg)}</span>')
                elif cmd == 'hat':
                    arg, i = _read_braced(expr, i)
                    out.append(f'{_latex_to_html(arg)}&#770;')
                elif cmd in ('text', 'textrm', 'mathrm'):
                    arg, i = _read_braced(expr, i)
                    out.append(f'<span class="math-rm">{escape(arg)}</span>')
                elif cmd in ('mathbf', 'textbf', 'boldsymbol'):
                    arg, i = _read_braced(expr, i)
                    out.append(f'<strong>{_latex_to_html(arg)}</strong>')
                elif cmd in ('left', 'right'):
                    continue
                elif cmd in ('%', '$', '&', '#', '_', '{', '}'):
                    out.append(escape(cmd))
                elif cmd in _LATEX_SYMBOLS:
                    out.append(_LATEX_SYMBOLS[cmd])
                else:
                    out.append(escape(cmd))
            elif ch == '^':
                arg, i = _read_braced(expr, i + 1)
                out.append(f'<sup>{_latex_to_html(arg)}</sup>')
            elif ch == '_':
                arg, i = _read_braced(expr, i + 1)
                out.append(f'<sub>{_latex_to_html(arg)}</sub>')
            elif ch in ('{', '}'):
                i += 1
            elif ch.isalpha():
                j = i
                while j < n and expr[j].isalpha():
                    j += 1
                out.append(f'<i>{escape(expr[i:j])}</i>')
                i = j
            elif ch in ('+', '-', '='):
                out.append(f' {escape(ch)} ' if out and not str(out[-1]).endswith(' ') else f'{escape(ch)} ')
                i += 1
            elif ch in ('<', '>'):
                out.append(f' {escape(ch)} ')
                i += 1
            else:
                out.append(escape(ch))
                i += 1
        return re.sub(r'\s{2,}', ' ', ''.join(out)).strip()

    def _render_math_in_html(html_str):
        if not html_str or ('$' not in html_str and '\\(' not in html_str and '\\[' not in html_str):
            return html_str
        html_str = re.sub(
            r'\$\$(.+?)\$\$|\\\[(.+?)\\\]',
            lambda m: f'<div class="math-display">{_latex_to_html((m.group(1) or m.group(2)).strip())}</div>',
            html_str,
            flags=re.DOTALL,
        )
        html_str = re.sub(
            r'\\\((.+?)\\\)',
            lambda m: f'<span class="math-inline">{_latex_to_html(m.group(1).strip())}</span>',
            html_str,
            flags=re.DOTALL,
        )
        html_str = re.sub(
            r'(?<!\\)\$(?!\s)([^\n$<>]+?)(?<!\s)\$',
            lambda m: f'<span class="math-inline">{_latex_to_html(m.group(1).strip())}</span>',
            html_str,
        )
        return html_str

    def _rich_html(text):
        """Render safe HTML (tables, lists, formatting) and inline/display LaTeX math."""
        if not text:
            return ""
        raw = _render_math_in_html(str(text))
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(raw, "html.parser")
        for bad in soup(["script", "style", "iframe", "object", "embed"]):
            bad.decompose()
        for tag in soup.find_all(True):
            for attr in list(tag.attrs):
                if attr.lower().startswith("on"):
                    del tag.attrs[attr]
        out = str(soup)
        # Avoid injecting <br> between HTML block/table tags
        out = re.sub(r'>\s*\n+\s*<', '><', out)
        return out.replace('\n', '<br>')

    def _render_passage(pid):
        if not pid:
            return ""
        if pid not in passage_cache:
            passage_cache[pid] = get_passage(pid)
        p = passage_cache[pid]
        if not p or not p.get('content'):
            return ""
        body = _rich_html(p['content'])
        return f'<div class="passage"><strong>Reading Passage:</strong><br>{body}</div>'

    def _stem_html(q):
        nep = (q.get('nepali_transcription') or '').strip()
        eng = (q.get('english_transcription') or '').strip()
        raw_txt = (q.get('text') or '').strip()

        if lang == 'nepali':
            return _rich_html(nep or eng or raw_txt)
        if lang == 'english':
            return _rich_html(eng or nep or raw_txt)

        if nep and eng:
            return (
                f'<div class="stem-nep">{_rich_html(nep)}</div>'
                f'<div class="stem-eng">{_rich_html(eng)}</div>'
            )
        return _rich_html(nep or eng or raw_txt)

    def _is_opt_correct(opt):
        if opt.get('correct'):
            return True
        try:
            return float(opt.get('fraction') or 0) > 0
        except (TypeError, ValueError):
            return False

    def _show_ans_for(q):
        if not include_answers:
            return False
        if isinstance(include_answers, (set, list, tuple)):
            qtype = (q.get('type') or '').strip().lower()
            if not qtype:
                if q.get('pairs'):
                    qtype = 'matching'
                elif q.get('options'):
                    qtype = 'multichoice'
                else:
                    qtype = 'essay'
            return qtype in {str(t).strip().lower() for t in include_answers}
        return True

    def _answer_html(q):
        if not _show_ans_for(q):
            return ''

        qtype = (q.get('type') or '').strip().lower()
        opts = q.get('options') or []
        pairs = q.get('pairs') or []
        if not qtype:
            if pairs:
                qtype = 'matching'
            elif opts:
                qtype = 'multichoice'
            else:
                qtype = 'essay'

        parts = []
        gf = (q.get('general_feedback') or '').strip()

        if qtype == 'multichoice':
            letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
            correct_items = []
            for idx, opt in enumerate(opts):
                if _is_opt_correct(opt):
                    lbl = letters[idx] if idx < len(letters) else str(idx + 1)
                    txt = _rich_html((opt.get('text') or '').strip())
                    correct_items.append(f'({lbl}) {txt}' if txt else f'({lbl})')
            if correct_items:
                parts.append(
                    f'<div><strong>Answer:</strong> {", ".join(correct_items)}</div>'
                )
            if gf:
                parts.append(f'<div><strong>Explanation:</strong> {_rich_html(gf)}</div>')

        elif qtype == 'truefalse':
            correct_opt = next((o for o in opts if _is_opt_correct(o)), None)
            ans_text = (correct_opt.get('text') or '').strip() if correct_opt else ''
            if ans_text:
                parts.append(f'<div><strong>Answer:</strong> {escape(ans_text)}</div>')
            if gf:
                parts.append(f'<div><strong>Explanation:</strong> {_rich_html(gf)}</div>')
            else:
                fb = ''
                if ans_text.lower() == 'true':
                    fb = (q.get('feedback_true') or '').strip()
                elif ans_text.lower() == 'false':
                    fb = (q.get('feedback_false') or '').strip()
                if fb:
                    parts.append(f'<div><strong>Feedback:</strong> {_rich_html(fb)}</div>')

        elif qtype == 'matching':
            if pairs:
                match_lines = [
                    f'{i}. {safe_html(pr.get("subquestion") or "")} &rarr; '
                    f'<strong>{safe_html(pr.get("answer") or "")}</strong>'
                    for i, pr in enumerate(pairs, 1)
                ]
                parts.append(
                    '<div><strong>Correct Matches:</strong><br>'
                    + '<br>'.join(match_lines)
                    + '</div>'
                )
            if gf:
                parts.append(f'<div><strong>Explanation:</strong> {_rich_html(gf)}</div>')

        else:  # essay or other open-ended types
            gi = (q.get('grader_info') or '').strip()
            if gi:
                parts.append(
                    f'<div><strong>Model Answer / Marking Guide:</strong> {_rich_html(gi)}</div>'
                )
            if gf:
                parts.append(f'<div><strong>Explanation:</strong> {_rich_html(gf)}</div>')

        if not parts:
            return ''
        return f'<div class="answer-box">{"".join(parts)}</div>'

    body_parts = []
    q_counter = 0
    for d_idx, (d_key, groups_map) in enumerate(grouped.items()):
        if multi_date:
            d_qs = [
                q
                for subjs in groups_map.values()
                for chaps in subjs.values()
                for ql in chaps.values()
                for q in ql
            ]
            body_parts.append(_build_exam_header(d_qs, d_override=d_key, page_break=(d_idx > 0)))
            q_counter = 0
        for grp, subjects in groups_map.items():
            if grp:
                body_parts.append(f'<div class="group-header">Group "{escape(grp)}"</div>')
            for subj, chapters in subjects.items():
                body_parts.append(f'<div class="subject-header">{escape(subj)}</div>')
                for chap, q_list in chapters.items():
                    if chap:
                        body_parts.append(f'<div class="chapter-header">{escape(chap)}</div>')
                    for q in q_list:
                        q_counter += 1
                        marks_disp = _format_marks_display(q)
                        marks_html = f'<span class="q-marks">[{escape(marks_disp)}]</span>' if marks_disp else ''
                        p_html = _render_passage(q.get('passage_id'))
                        stem = _stem_html(q)

                        show_ans_q = _show_ans_for(q)
                        extra_html = ''
                        opts = q.get('options') or []
                        if opts:
                            letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
                            opt_items = []
                            for idx, opt in enumerate(opts):
                                lbl = letters[idx] if idx < len(letters) else str(idx + 1)
                                opt_txt = _rich_html((opt.get('text') or '').strip())
                                is_corr = show_ans_q and _is_opt_correct(opt)
                                cls = 'mcq-opt mcq-opt-correct' if is_corr else 'mcq-opt'
                                mark = ' &#10003;' if is_corr else ''
                                opt_items.append(f'<div class="{cls}">({lbl}) {opt_txt}{mark}</div>')
                            extra_html = f'<div class="mcq-grid">{"".join(opt_items)}</div>'

                        pairs = q.get('pairs') or []
                        if pairs:
                            if show_ans_q:
                                col_b = [pr.get("answer") or "" for pr in pairs]
                            else:
                                # Sort Column B alphabetically on exam paper so answers aren't aligned
                                col_b = sorted(
                                    [pr.get("answer") or "" for pr in pairs],
                                    key=lambda s: s.strip().lower(),
                                )
                            rows_html = "".join(
                                f'<tr><td>{i}. {safe_html(pr.get("subquestion") or "")}</td>'
                                f'<td>{safe_html(ans_b)}</td></tr>'
                                for i, (pr, ans_b) in enumerate(zip(pairs, col_b), 1)
                            )
                            extra_html += (
                                '<table class="match-table">'
                                '<tr><th>Column A</th><th>Column B</th></tr>'
                                f'{rows_html}</table>'
                            )

                        ans_html = _answer_html(q)

                        body_parts.append(
                            f'<div class="question-block">'
                            f'{p_html}'
                            f'<div class="q-row">'
                            f'<div class="q-num">{q_counter}.</div>'
                            f'<div class="q-body">{stem}{extra_html}{ans_html}</div>'
                            f'{marks_html}'
                            f'</div></div>'
                        )

    top_header_html = '' if multi_date else _build_exam_header(questions)

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  @page {{
    size: A4;
    margin: 16mm 18mm 18mm 18mm;
    @bottom-center {{
      content: "Page " counter(page) " of " counter(pages);
      font-size: 9pt;
      color: #555;
      font-family: "Noto Sans Devanagari", "Liberation Sans", "DejaVu Sans", sans-serif;
    }}
  }}
  body {{
    font-family: "Noto Sans Devanagari", "Kohinoor Devanagari", "Mangal", "Liberation Serif", "DejaVu Serif", sans-serif;
    font-size: 10.5pt;
    line-height: 1.45;
    color: #111;
    margin: 0;
  }}
  .exam-header {{
    text-align: center;
    border-bottom: 2px double #222;
    padding-bottom: 8px;
    margin-bottom: 12px;
  }}
  .exam-page-break {{
    page-break-before: always;
  }}
  .inst-name {{
    font-size: 14pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.4px;
  }}
  .level-line {{
    font-size: 11pt;
    font-weight: 600;
    margin-top: 2px;
  }}
  .paper-line {{
    font-size: 10.5pt;
    font-weight: 600;
    margin-top: 2px;
  }}
  .meta-bar {{
    display: flex;
    justify-content: space-between;
    font-size: 9.8pt;
    font-weight: 600;
    margin-top: 8px;
  }}
  .date-header {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    background: #f0f2f5;
    border-left: 4px solid #222;
    padding: 5px 10px;
    font-size: 11pt;
    font-weight: 700;
    margin: 16px 0 8px 0;
    page-break-after: avoid;
  }}
  .date-header .date-meta {{
    font-size: 9.2pt;
    font-weight: 600;
    color: #444;
  }}
  .group-header {{
    text-align: center;
    font-size: 11.5pt;
    font-weight: 700;
    text-decoration: underline;
    margin: 14px 0 6px 0;
    page-break-after: avoid;
  }}
  .subject-header {{
    font-size: 10.8pt;
    font-weight: 700;
    border-bottom: 1px solid #888;
    padding-bottom: 2px;
    margin: 10px 0 5px 0;
    page-break-after: avoid;
  }}
  .chapter-header {{
    font-size: 9.8pt;
    font-weight: 600;
    font-style: italic;
    color: #333;
    margin: 6px 0 4px 0;
    page-break-after: avoid;
  }}
  .question-block {{
    margin-bottom: 9px;
    break-inside: avoid;
  }}
  .q-row {{
    display: flex;
    align-items: flex-start;
    gap: 6px;
  }}
  .q-num {{
    min-width: 22px;
    font-weight: 600;
  }}
  .q-body {{
    flex: 1;
  }}
  .q-marks {{
    min-width: 54px;
    text-align: right;
    font-weight: 600;
    white-space: nowrap;
  }}
  .stem-eng {{
    margin-top: 2px;
    color: #222;
  }}
  .math-inline {{
    font-family: "Liberation Serif", "DejaVu Serif", serif;
  }}
  .math-display {{
    font-family: "Liberation Serif", "DejaVu Serif", serif;
    text-align: center;
    margin: 6px 0;
  }}
  .math-rm {{
    font-style: normal;
  }}
  .math-bar {{
    display: inline-block;
    border-top: 1px solid currentColor;
    line-height: 1.05;
    padding-top: 1px;
  }}
  .math-sqrt {{
    display: inline-block;
    border-top: 1px solid currentColor;
    padding: 0 2px;
    line-height: 1.1;
  }}
  .math-frac {{
    display: inline-flex;
    flex-direction: column;
    vertical-align: middle;
    text-align: center;
    font-size: 0.88em;
    line-height: 1.1;
    margin: 0 2px;
  }}
  .math-frac .frac-num {{
    border-bottom: 1px solid currentColor;
    padding: 0 3px 1px 3px;
  }}
  .math-frac .frac-den {{
    padding: 1px 3px 0 3px;
  }}
  .mcq-grid {{
    display: flex;
    flex-wrap: wrap;
    margin-top: 4px;
    gap: 4px 16px;
  }}
  .mcq-opt {{
    width: 46%;
  }}
  .mcq-opt-correct {{
    font-weight: 700;
    color: #0b5e2e;
  }}
  .answer-box {{
    margin-top: 5px;
    padding: 5px 8px;
    border-left: 3px solid #1f7a4c;
    background: #f3faf6;
    font-size: 9.4pt;
    line-height: 1.4;
  }}
  .match-table {{
    width: 100%;
    border-collapse: collapse;
    margin-top: 5px;
    font-size: 9.5pt;
  }}
  .match-table th, .match-table td {{
    border: 1px solid #999;
    padding: 3px 6px;
    text-align: left;
  }}
  .passage {{
    border-left: 3px solid #555;
    background: #f8f8f8;
    padding: 6px 10px;
    margin-bottom: 6px;
    font-size: 9.8pt;
  }}
  .q-body table, .passage table {{
    width: auto;
    max-width: 100%;
    border-collapse: collapse;
    margin: 5px 0;
    font-size: 9.5pt;
  }}
  .q-body th, .q-body td, .passage th, .passage td {{
    border: 1px solid #666;
    padding: 3px 7px;
    text-align: left;
    vertical-align: top;
  }}
  .q-body th, .passage th {{
    background: #f0f0f0;
    font-weight: 600;
  }}
</style>
</head>
<body>
  {top_header_html}
  {''.join(body_parts)}
</body>
</html>"""

    if verbose:
        stop_spin = threading.Event()

        def _spin():
            frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
            idx = 0
            while not stop_spin.is_set():
                sys.stdout.write(f"\r  [3/3] Rendering A4 PDF {frames[idx % len(frames)]} ")
                sys.stdout.flush()
                idx += 1
                time.sleep(0.1)

        t_spin = threading.Thread(target=_spin, daemon=True)
        t_spin.start()
        try:
            HTML(string=html_doc).write_pdf(output_file)
        finally:
            stop_spin.set()
            t_spin.join(timeout=0.5)
            sys.stdout.write("\r" + " " * 50 + "\r")
            sys.stdout.flush()

        elapsed = time.time() - t_start
        size_kb = os.path.getsize(output_file) / 1024 if os.path.exists(output_file) else 0
        print_colored(
            f"  [3/3] Rendered A4 PDF ({size_kb:.1f} KB in {elapsed:.2f}s)",
            COLORS.GREEN,
        )
    else:
        HTML(string=html_doc).write_pdf(output_file)

    log(f"Question Paper PDF created: {output_file}", "SUCCESS", verbose)
