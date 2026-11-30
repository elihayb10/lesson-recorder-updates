# -*- coding: utf-8 -*-
"""מקליט שיעורים – הלוגיקה.

מקליט את הסאונד שיוצא מהמחשב (הזום של המרצה) ואת המיקרופון של המשתמש/ת, מערבב,
חותך לקטעים של דקה ומתמלל כל קטע בעברית תוך כדי השיעור (מודל ivrit-ai, על המחשב).
כל כמה דקות Claude מתקן את התמליל לפי חומר הקורס ומעדכן סיכום חי עם הצלבות לחומר
(תצוגה חיה בדפדפן). בסוף – תמליל מלא וסיכום סופי. ההקלטה עצמה לא נשמרת.

התוצרים נשמרים בתיקיית הקורס:  <סמסטר>\\<קורס>\\זום\\<תאריך - נושא>\\
    סיכום.docx, סיכום.md, תמליל.txt
קבצי עבודה זמניים: %LOCALAPPDATA%\\lesson-recorder\\<מזהה>\\ (נמחקים אחרי סיכום מוצלח).
"""
import os, re, json, time, glob, queue, shutil, hashlib, threading, subprocess, datetime, traceback

import numpy as np

APP_DIR = os.path.dirname(os.path.abspath(__file__))
# ברירת מחדל לתיקיית הקורסים: רק כשהתוכנה יושבת בתוך תיקיית סמסטר (תיקייה ששמה מתחיל ב-_).
# בהתקנה רגילה – אין ברירת מחדל, והתוכנה מבקשת לבחור את התיקייה פעם אחת.
SEMESTER_DIR = os.environ.get('LESSON_SEMESTER_DIR') or (
    os.path.dirname(APP_DIR) if os.path.basename(APP_DIR).startswith('_') else '')
WORK_ROOT = os.environ.get('LESSON_WORK_ROOT') or os.path.join(
    os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'lesson-recorder')
MODELS = os.path.join(os.path.expanduser('~'), '.cache', 'whisper-models')
MODEL = 'ivrit-large-v3-turbo.bin'
CHUNK_SEC = int(os.environ.get('LESSON_CHUNK_SEC', '30'))   # קטע תמלול = חצי דקה, כדי שהתמליל החי יתעדכן כמעט בזמן אמת
LIVE_EVERY = int(os.environ.get('LESSON_LIVE_SEC', '0')) or None   # None = לפי claude.json (ברירת מחדל 45)
MAX_LIVE_LINES = 400
RATE = 16000
NO_WINDOW = 0x08000000
LESSONS_SUB = 'זום'
SOUND_RMS = 0.003      # מעל זה נחשב "יש קול"
DUCK_RMS = 0.02        # כשהזום מדבר מעל זה – המיקרופון מונמך (מונע הד מהרמקולים)
DUCK_GAIN = 0.25
SILENT_CHUNK_RMS = 0.002  # קטע שקט לגמרי לא נשלח לתמלול (מונע "הזיות" של המודל)

os.makedirs(WORK_ROOT, exist_ok=True)


PROFILE_PATH = os.path.join(WORK_ROOT, 'profile.json')


def profile():
    """מי משתמש/ת בתוכנה: {'name', 'about', 'gender': 'm'/'f'}. None אם עוד לא הוגדר."""
    try:
        with open(PROFILE_PATH, encoding='utf-8') as f:
            p = json.load(f)
        return p if p.get('name') else None
    except Exception:
        return None


def save_profile(p):
    with open(PROFILE_PATH, 'w', encoding='utf-8') as f:
        json.dump(p, f, ensure_ascii=False, indent=1)


def pf():
    """מילים לפרומפטים לפי הפרופיל (שם ולשון זכר/נקבה)."""
    p = profile() or {'name': 'הסטודנט', 'about': 'סטודנט', 'gender': 'm'}
    f = p.get('gender') == 'f'
    return {'user': p['name'], 'about': p.get('about') or ('סטודנטית' if f else 'סטודנט'),
            'can': 'יכולה' if f else 'יכול', 'he_is': 'היא נמצאת' if f else 'הוא נמצא',
            'asks': 'שואלת' if f else 'שואל', 'spoke': 'דיברה' if f else 'דיבר',
            'wrote': 'רשמה' if f else 'רשם', 'said': 'אמרה' if f else 'אמר', 'his': 'שלה' if f else 'שלו'}


def log(msg):
    try:
        with open(os.path.join(WORK_ROOT, 'log.txt'), 'a', encoding='utf-8') as f:
            f.write(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n')
    except Exception:
        pass


def find_ffmpeg():
    p = shutil.which('ffmpeg')
    if p:
        return p
    hits = glob.glob(os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Microsoft', 'WinGet', 'Packages',
                                  'Gyan.FFmpeg*', '*', 'bin', 'ffmpeg.exe'))
    return hits[0] if hits else None


def find_claude():
    p = shutil.which('claude')
    if p:
        return p
    c = os.path.join(os.path.expanduser('~'), '.local', 'bin', 'claude.exe')
    return c if os.path.exists(c) else None


def app_version():
    try:
        with open(os.path.join(APP_DIR, 'version.txt'), encoding='utf-8') as f:
            return f.read().strip() or '0'
    except Exception:
        return '0'


def write_startup_ok():
    """סימן למפעיל (launcher.pyw) שהגרסה הזו עלתה בהצלחה – בלי זה הוא מחזיר לגרסה הקודמת."""
    try:
        with open(os.path.join(WORK_ROOT, 'startup_ok.txt'), 'w', encoding='utf-8') as f:
            f.write(app_version())
    except Exception:
        pass


def take_update_note():
    """אם התוכנה עודכנה זה עתה – מחזיר הודעה קצרה (פעם אחת בלבד)."""
    p = os.path.join(WORK_ROOT, 'update_state.json')
    try:
        with open(p, encoding='utf-8') as f:
            st = json.load(f)
        if st.get('shown') or st.get('to') != app_version():
            return ''
        st['shown'] = True
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(st, f, ensure_ascii=False)
        msg = f'התוכנה עודכנה לגרסה {st["to"]}.'
        return msg + (f' {st["notes"]}' if st.get('notes') else '')
    except Exception:
        return ''


def check_setup():
    """מחזיר רשימת בעיות (ריקה = הכול מוכן)."""
    problems = []
    if not find_ffmpeg():
        problems.append('ffmpeg לא מותקן במחשב הזה')
    if not os.path.exists(os.path.join(MODELS, MODEL)):
        problems.append(f'מודל התמלול {MODEL} חסר בתיקייה {MODELS}')
    try:
        import pyaudiowpatch  # noqa: F401
    except Exception:
        problems.append('חסרה הספרייה PyAudioWPatch (התקנה: python -m pip install --user PyAudioWPatch)')
    return problems


def courses(sem=None):
    sem = sem or SEMESTER_DIR
    out = []
    try:
        names = sorted(os.listdir(sem))
    except Exception:
        return out
    for n in names:
        if os.path.isdir(os.path.join(sem, n)) and not n.startswith(('_', '.')):
            out.append(n)
    return out


def sem_dir(meta):
    return meta.get('semester_dir') or SEMESTER_DIR


def fmt_t(sec):
    sec = int(sec)
    return f'{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}'


DATE_DIR = re.compile(r'^\d{4}-\d{2}-\d{2}')   # תיקיית שיעור מתחילה בתאריך


def lessons_sub():
    """איפה נשמרים השיעורים בתוך תיקיית הקורס: 'זום' (תת-תיקייה) או '' (ישירות בתיקיית הקורס).
    נקבע בהגדרות. בלי הגדרה: אם כבר יש תת-תיקיות 'זום' – ממשיכים כך; אחרת ישירות בתיקיית הקורס."""
    try:
        with open(os.path.join(WORK_ROOT, 'settings.json'), encoding='utf-8') as f:
            st = json.load(f)
    except Exception:
        st = {}
    if 'lessons_sub' in st:
        return st['lessons_sub'] or ''
    sem = st.get('semester') or SEMESTER_DIR
    if sem and any(os.path.isdir(os.path.join(sem, c, 'זום')) for c in courses(sem)):
        return 'זום'
    return ''


def lsub(meta):
    return meta.get('lessons_sub', 'זום')     # שיעורים ישנים (לפני ההגדרה) – תמיד 'זום'


def create_course(sem, name):
    """יוצר תיקייה לקורס חדש בתוך התיקייה הראשית ומחזיר את השם הסופי."""
    name = safe_name(name)
    if not name or name.startswith(('_', '.')):
        raise ValueError('שם קורס לא תקין')
    os.makedirs(os.path.join(sem, name), exist_ok=True)
    return name


def similar_course(name, existing):
    """קורס קיים עם שם דומה (למשל 'סטטיסטקה' מול 'סטטיסטיקה'), או None."""
    import difflib
    n = ' '.join(name.split())
    for c in existing:
        if c.strip() == n:
            return None
    part = [c for c in existing if len(n) >= 3 and n in c]   # חלק מהשם, למשל "סטטיס"
    if len(part) == 1:
        return part[0]
    hit = difflib.get_close_matches(n, existing, n=1, cutoff=0.75)
    return hit[0] if hit else None


def safe_name(s):
    return re.sub(r'[<>:"/\\|?*\n\r\t]', ' ', s).strip().rstrip('.')[:60]


# ---------- מטא-דאטה של שיעור ----------

def save_meta(work, meta):
    tmp = os.path.join(work, 'meta.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(work, 'meta.json'))


def load_meta(work):
    with open(os.path.join(work, 'meta.json'), encoding='utf-8') as f:
        return json.load(f)


def new_lesson(course, topic, sem=None, mic=True, live=True):
    now = datetime.datetime.now()
    lid = now.strftime('%Y%m%d_%H%M%S')
    work = os.path.join(WORK_ROOT, lid)
    os.makedirs(work, exist_ok=True)
    meta = dict(id=lid, course=course, topic=topic.strip(), date=now.strftime('%Y-%m-%d'),
                semester_dir=sem or SEMESTER_DIR, mic=bool(mic), live=bool(live), chunk_sec=CHUNK_SEC,
                lessons_sub=lessons_sub(),
                started=now.isoformat(timespec='seconds'), status='recording')
    save_meta(work, meta)
    log(f'new lesson {lid} course={course!r} topic={topic!r}')
    return work, meta


def pending_lessons():
    """שיעורים שהעיבוד שלהם לא הסתיים (נסגר באמצע, נפל, או הסיכום נכשל)."""
    out = []
    for d in sorted(glob.glob(os.path.join(WORK_ROOT, '*'))):
        if os.path.isdir(d) and os.path.exists(os.path.join(d, 'meta.json')):
            try:
                m = load_meta(d)
            except Exception:
                continue
            if m.get('status') != 'done' and glob.glob(os.path.join(d, 'chunk_*.wav')):
                out.append((d, m))
    return out


def lesson_dir(meta):
    if meta.get('lesson_dir'):
        return meta['lesson_dir']
    base = os.path.join(sem_dir(meta), meta['course'], lsub(meta)) if lsub(meta) else os.path.join(sem_dir(meta), meta['course'])
    name = meta['date'] + (f' - {safe_name(meta["topic"])}' if meta.get('topic') else '')
    d, i = os.path.join(base, name), 2
    while os.path.exists(d):
        d, i = os.path.join(base, f'{name} ({i})'), i + 1
    meta['lesson_dir'] = d
    return d


# ---------- הקלטה ----------

def to16k(data, rate, ch):
    x = np.frombuffer(data, dtype='<i2').astype(np.float32) / 32768.0
    if ch > 1:
        n = len(x) // ch * ch
        x = x[:n].reshape(-1, ch).mean(axis=1)
    if rate == RATE:
        return x
    if rate % RATE == 0:
        k = rate // RATE
        n = len(x) // k * k
        return x[:n].reshape(-1, k).mean(axis=1)
    m = int(round(len(x) * RATE / rate))
    if m <= 0:
        return np.zeros(0, np.float32)
    return np.interp(np.linspace(0, len(x) - 1, m), np.arange(len(x)), x).astype(np.float32)


_PA_LOCK = threading.Lock()   # PortAudio לא בטוח לאתחול/סגירה במקביל משני threads


class _Source:
    def __init__(self, kind):
        self.kind = kind            # 'loopback' = הסאונד של המחשב (הזום), 'mic' = המיקרופון
        self.q = queue.Queue()
        self.buf = np.zeros(0, np.float32)
        self.last_data = time.time()
        self.device = ''


class Recorder:
    """מקליט את הסאונד של המחשב (loopback) ואת המיקרופון, מערבב ל-16kHz מונו וחותך לקטעי WAV.

    - מחברים אוזניות באמצע / ההתקן נעלם – ההקלטה נפתחת מחדש לבד על ההתקן החדש.
    - השעון של השיעור קובע: מקור ששותק מרופד בשקט, כך שהזמנים בתמליל תואמים לשעון.
    - כשהזום מדבר, המיקרופון מונמך – כדי שהקול מהרמקולים לא ייקלט פעמיים (הד).
    - mic_on אפשר לשנות באמצע ההקלטה (כיבוי = מה שנקלט במיקרופון נזרק).
    """
    LAT = 0.6  # שניות השהיה, כדי ששני המקורות יספיקו להגיע לפני הערבוב

    def __init__(self, work, use_mic=True):
        self.work = work
        self.stop_evt = threading.Event()
        self.mic_on = use_mic
        self.loop, self.mic = _Source('loopback'), _Source('mic')
        self.level = 0.0
        self.last_sound = time.time()
        self.err = None
        self.mic_err = None
        self.finished = False
        self.t0 = None

    def start(self):
        ff = find_ffmpeg()
        self._fflog = open(os.path.join(self.work, 'ffmpeg_rec.log'), 'wb')
        self._elog = open(os.path.join(self.work, 'energy.txt'), 'a', encoding='ascii', buffering=1)
        self.ff = subprocess.Popen(
            [ff, '-v', 'error', '-y', '-f', 's16le', '-ar', str(RATE), '-ac', '1', '-i', 'pipe:0',
             '-f', 'segment', '-segment_time', str(CHUNK_SEC), '-reset_timestamps', '1',
             '-c:a', 'pcm_s16le', 'chunk_%03d.wav'],
            cwd=self.work, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._fflog,
            creationflags=NO_WINDOW)
        self.t0 = time.time()
        self.last_sound = self.t0
        for src in (self.loop, self.mic):
            threading.Thread(target=self._capture, args=(src,), daemon=True).start()
        threading.Thread(target=self._mixer, daemon=True).start()

    def stop(self):
        self.stop_evt.set()

    def elapsed(self):
        return 0 if self.t0 is None else time.time() - self.t0

    def _capture(self, src):
        import pyaudiowpatch as pa
        p = s = None
        fails = 0

        def close():
            nonlocal p, s
            with _PA_LOCK:
                try:
                    if s is not None:
                        s.stop_stream()
                        s.close()
                except Exception:
                    pass
                try:
                    if p is not None:
                        p.terminate()
                except Exception:
                    pass
                p = s = None

        def open_():
            with _PA_LOCK:
                _open_locked()

        def _open_locked():
            nonlocal p, s
            p = pa.PyAudio()
            if src.kind == 'loopback':
                d = p.get_default_wasapi_loopback()
            else:
                idx = p.get_host_api_info_by_type(pa.paWASAPI)['defaultInputDevice']
                if idx is None or idx < 0:
                    raise RuntimeError('אין מיקרופון מוגדר במחשב')
                d = p.get_device_info_by_index(idx)
            rate, ch = int(d['defaultSampleRate']), max(1, int(d['maxInputChannels']))

            def cb(data, frames, ti, status):
                src.last_data = time.time()
                src.q.put((data, rate, ch))
                return (None, pa.paContinue)

            s = p.open(format=pa.paInt16, channels=ch, rate=rate, input=True,
                       input_device_index=d['index'], frames_per_buffer=max(256, rate // 10),
                       stream_callback=cb)
            s.start_stream()
            name = d['name'].replace(' [Loopback]', '')
            if name != src.device:
                log(f'{src.kind}: {name} ({rate}Hz x{ch})')
            src.device = name
            src.last_data = time.time()

        while not self.stop_evt.is_set():
            if s is None:
                try:
                    open_()
                    fails = 0
                    if src.kind == 'loopback':
                        self.err = None
                    else:
                        self.mic_err = None
                except Exception as e:
                    close()
                    fails += 1
                    if fails in (1, 3) or fails % 20 == 0:
                        log(f'open {src.kind} failed ({fails}): {e}')
                    if fails >= 3:
                        if src.kind == 'loopback':
                            self.err = 'לא מצליח להקליט את הסאונד של המחשב. בדוק שיש רמקולים או אוזניות מחוברים.'
                        else:
                            self.mic_err = 'המיקרופון לא זמין – מקליט רק את הזום.'
                    self.stop_evt.wait(3 if fails < 5 else 15)
                    continue
            if self.stop_evt.wait(2):
                break
            # 8 שניות בלי נתונים = ההתקן לא פעיל (למשל עברו לאוזניות) – פותחים מחדש על ברירת המחדל
            if time.time() - src.last_data > 8 or not s.is_active():
                close()
        close()

    def _drain(self, src):
        parts = []
        while True:
            try:
                data, rate, ch = src.q.get_nowait()
            except queue.Empty:
                break
            parts.append(to16k(data, rate, ch))
        if parts:
            src.buf = np.concatenate([src.buf] + parts)
        if len(src.buf) > RATE * 2:  # מקור שהשעון שלו ממהר – זורקים עודף ישן
            src.buf = src.buf[-int(RATE * self.LAT):]

    @staticmethod
    def _take(src, n):
        seg = src.buf[:n]
        src.buf = src.buf[n:]
        if len(seg) < n:
            seg = np.concatenate([seg, np.zeros(n - len(seg), np.float32)])
        return seg

    def _mixer(self):
        written = 0
        try:
            while True:
                stop = self.stop_evt.is_set()
                self._drain(self.loop)
                self._drain(self.mic)
                if not self.mic_on:
                    self.mic.buf = self.mic.buf[:0]
                if stop:
                    n = min(RATE * 2, max(len(self.loop.buf), len(self.mic.buf)))
                else:
                    n = int((time.time() - self.t0 - self.LAT) * RATE) - written
                if n > 0:
                    a = self._take(self.loop, n)
                    b = self._take(self.mic, n)
                    ra = float(np.sqrt(np.mean(a * a)))
                    rb = float(np.sqrt(np.mean(b * b)))
                    try:   # מי דיבר: זום מול מיקרופון, לפני ההנמכה
                        self._elog.write(f'{written / RATE:.2f} {ra:.4f} {rb:.4f}\n')
                    except Exception:
                        pass
                    if ra > DUCK_RMS:
                        b *= DUCK_GAIN
                    y = np.clip(a + b, -1, 1)
                    self.level = float(np.sqrt(np.mean(y * y)))
                    if ra > SOUND_RMS:
                        self.last_sound = time.time()
                    self.ff.stdin.write((y * 32767).astype('<i2').tobytes())
                    written += n
                if stop:
                    break
                time.sleep(0.1)
        except Exception:
            log('mixer error: ' + traceback.format_exc())
        finally:
            try:
                self.ff.stdin.close()
            except Exception:
                pass
            try:
                self.ff.wait(timeout=60)
            except Exception:
                self.ff.kill()
            for fh in (self._fflog, self._elog):
                try:
                    fh.close()
                except Exception:
                    pass
            log(f'recording stopped, {written / RATE:.0f}s written')
            self.finished = True


# ---------- Claude ----------
# הגדרות (אופציונלי): %LOCALAPPDATA%\lesson-recorder\claude.json
#   {"live_model": "haiku", "ask_model": "haiku", "final_model": "sonnet", "live_every": 180}
# מפתח API (אופציונלי): %LOCALAPPDATA%\lesson-recorder\claude_key.txt – אם קיים, כל הקריאות עוברות דרכו (--bare),
# בלי התחברות לחשבון, והחיוב לפי שימוש בחשבון ה-API של בעל המפתח.
CFG_PATH = os.path.join(WORK_ROOT, 'claude.json')
KEY_PATH = os.path.join(WORK_ROOT, 'claude_key.txt')
USAGE_PATH = os.path.join(WORK_ROOT, 'usage.jsonl')


def claude_cfg():
    d = {'live_model': 'sonnet', 'ask_model': 'sonnet', 'final_model': None, 'live_every': 45}
    try:
        with open(CFG_PATH, encoding='utf-8') as f:
            d.update(json.load(f))
    except Exception:
        pass
    return d


def api_key():
    try:
        with open(KEY_PATH, encoding='utf-8') as f:
            k = f.read().strip()
        return k or None
    except Exception:
        return None


_READY = {'t': 0, 'v': None}


def claude_ready():
    """האם יש חיבור ל-Claude: מפתח API, או Claude Code שמחובר לחשבון. נבדק לכל היותר פעם ב-10 דקות."""
    if api_key():
        return True
    if _READY['v'] is not None and time.time() - _READY['t'] < 600:
        return _READY['v']
    ok = False
    c = find_claude()
    if c:
        try:
            r = subprocess.run([c, 'auth', 'status'], capture_output=True, text=True, encoding='utf-8',
                               errors='replace', creationflags=NO_WINDOW, timeout=30)
            ok = bool(json.loads(r.stdout or '{}').get('loggedIn'))
        except Exception:
            ok = False
    _READY.update(t=time.time(), v=ok)
    return ok


LEAN_SYSTEM = ('אתה עוזר לימודי שעובד עם תמלילים של שיעורים אקדמיים בעברית. '
               'ענה תמיד בעברית, בדיוק בפורמט שמתבקש, בלי הקדמות. אל תמציא עובדות.')


def run_claude(prompt, cwd, model=None, tools=None, timeout=900, purpose='', on_cost=None):
    """מריץ claude -p בצורה רזה: בלי מחברים, סקילים והנחיות כלליות של Claude Code (חוסך כ-90% מהטוקנים).
    tools=None → בלי כלים; 'Read,Glob,Grep' → קריאת קבצים בתיקייה. מחזיר את הטקסט ורושם עלות ב-usage.jsonl."""
    claude = find_claude()
    if not claude:
        raise RuntimeError('Claude Code לא נמצא במחשב')
    cmd = [claude, '-p', '--output-format', 'json', '--no-session-persistence',
           '--strict-mcp-config', '--disable-slash-commands', '--system-prompt', LEAN_SYSTEM,
           '--tools', tools or '']
    if tools:
        cmd += ['--allowedTools', tools]
    if model:
        cmd += ['--model', model]
    env = os.environ.copy()
    key = api_key()
    if key:
        env['ANTHROPIC_API_KEY'] = key
        cmd.append('--bare')
    r = subprocess.run(cmd, input=prompt, cwd=cwd, capture_output=True, text=True, encoding='utf-8',
                       errors='replace', creationflags=NO_WINDOW, timeout=timeout, env=env)
    try:
        d = json.loads(r.stdout)
    except Exception:
        d = {}
    out = str(d.get('result') or '').strip()
    if r.returncode != 0 or d.get('is_error') or not out:
        log(f'claude failed rc={r.returncode} purpose={purpose} out={(r.stdout or "")[:300]!r} err={(r.stderr or "")[-600:]!r}')
        raise RuntimeError('Claude לא החזיר תשובה (פרטים ב-log.txt)')
    cost = float(d.get('total_cost_usd') or 0)
    u = d.get('usage') or {}
    try:
        with open(USAGE_PATH, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'t': datetime.datetime.now().isoformat(timespec='seconds'), 'purpose': purpose,
                                'model': ','.join((d.get('modelUsage') or {}).keys()), 'api_key': bool(key),
                                'cost_usd': round(cost, 5), 'out_tokens': u.get('output_tokens'),
                                'in_tokens': (u.get('input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0)
                                + (u.get('cache_read_input_tokens') or 0)}, ensure_ascii=False) + '\n')
    except Exception:
        pass
    if on_cost:
        on_cost(cost)
    return out


# ---------- Gemini (חלופה חינמית) ----------
# מפתח: %LOCALAPPDATA%\lesson-recorder\gemini_key.txt (נוצר בחינם ב-aistudio.google.com, בחשבון גוגל של המשתמש/ת).
# אם יש חיבור ל-Claude – הוא קודם. Gemini משמש רק כשאין Claude.
GEMINI_KEY_PATH = os.path.join(WORK_ROOT, 'gemini_key.txt')
GEMINI_URL = 'https://generativelanguage.googleapis.com/v1beta'
_GMODELS = {'t': 0, 'v': None}


def gemini_key():
    try:
        with open(GEMINI_KEY_PATH, encoding='utf-8') as f:
            return f.read().strip() or None
    except Exception:
        return None


def ai_backend():
    """'claude' / 'gemini' / None (תמליל בלבד)."""
    if claude_ready():
        return 'claude'
    if gemini_key():
        return 'gemini'
    return None


def ai_ready():
    return ai_backend() is not None


def _gemini_http(path, body=None, timeout=300):
    import urllib.request, urllib.error, socket
    req = urllib.request.Request(GEMINI_URL + path, method='POST' if body is not None else 'GET',
                                 data=json.dumps(body).encode('utf-8') if body is not None else None,
                                 headers={'Content-Type': 'application/json', 'x-goog-api-key': gemini_key() or ''})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', 'replace')[:300]
        log(f'gemini http {e.code} {path}: {detail!r}')
        if e.code == 429:
            raise RuntimeError('המכסה החינמית של Gemini נגמרה לעכשיו. התמליל ממשיך, והסיכום יתעדכן כשהמכסה תתחדש.')
        raise RuntimeError(f'Gemini החזיר שגיאה {e.code}')
    except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
        log(f'gemini timeout/network {path}: {e}')
        raise RuntimeError('Gemini לא ענה בזמן')


_GBAD = {}   # מודל → מתי נכשל. מודל שנכשל לא מנוסה שוב שעה.


def gemini_models():
    """רשימות מודלים לפי סדר עדיפות: 'live' (Flash-Lite, מהיר ועם מכסה גדולה) ו-'final' (Flash, איכותי יותר)."""
    if _GMODELS['v'] and time.time() - _GMODELS['t'] < 3600:
        return _GMODELS['v']
    names = []
    for m in _gemini_http('/models?pageSize=1000', timeout=30).get('models', []):
        n = m.get('name', '').replace('models/', '')
        if 'generateContent' not in m.get('supportedGenerationMethods', []) or not n.startswith('gemini'):
            continue
        if any(x in n for x in ('image', 'tts', 'audio', 'live', 'embedding', 'thinking', 'exp', 'robotics',
                                'computer', 'transcribe', 'omni', 'customtools')):
            continue
        names.append(n)

    def ver(n):
        m = re.search(r'gemini-(\d+(?:\.\d+)?)', n)
        return ('preview' not in n and 'latest' not in n, float(m.group(1)) if m else 0, -len(n))
    lite = sorted([n for n in names if 'flash-lite' in n], key=ver, reverse=True)
    flash = sorted([n for n in names if 'flash' in n and 'lite' not in n], key=ver, reverse=True)
    v = {'live': lite + flash, 'final': flash + lite}
    log(f'gemini models: live={v["live"][:4]} final={v["final"][:4]}')
    _GMODELS.update(t=time.time(), v=v)
    return v


def run_gemini(prompt, kind='live', purpose='', timeout=300):
    cands = gemini_models()['final' if kind == 'final' else 'live']
    last, tried = None, 0
    for model in cands:
        if time.time() - _GBAD.get(model, 0) < 3600:
            continue
        tried += 1
        try:
            if kind == 'final':   # מודל עמוס יכול לתקוע דקות – קודם בקשת ניסיון זעירה, עד 20 שניות
                _gemini_http(f'/models/{model}:generateContent',
                             {'contents': [{'role': 'user', 'parts': [{'text': 'ענה: כן'}]}]}, timeout=20)
            d = _gemini_http(f'/models/{model}:generateContent', {
                'systemInstruction': {'parts': [{'text': LEAN_SYSTEM}]},
                'contents': [{'role': 'user', 'parts': [{'text': prompt}]}]}, timeout=min(timeout, 240))
            parts = ((d.get('candidates') or [{}])[0].get('content') or {}).get('parts') or []
            out = ''.join(p.get('text', '') for p in parts).strip()
            if not out:
                raise RuntimeError('Gemini החזיר תשובה ריקה')
            try:
                with open(USAGE_PATH, 'a', encoding='utf-8') as f:
                    f.write(json.dumps({'t': datetime.datetime.now().isoformat(timespec='seconds'),
                                        'purpose': purpose, 'model': model, 'backend': 'gemini',
                                        'usage': d.get('usageMetadata')}, ensure_ascii=False) + '\n')
            except Exception:
                pass
            return out
        except RuntimeError as e:
            _GBAD[model] = time.time()     # עמוס / נגמרה המכסה / לא קיים – עוברים למודל הבא
            last = e
            if tried >= 5:
                break
    raise last or RuntimeError('אין כרגע מודל Gemini זמין')


def run_ai(prompt, cwd, kind='live', tools=None, timeout=900, purpose='', on_cost=None):
    """שולח ל-Claude אם יש חיבור, אחרת ל-Gemini. kind: live / ask / final."""
    if ai_backend() == 'gemini':
        return run_gemini(prompt, kind=kind, purpose=purpose, timeout=min(timeout, 600))
    cfg = claude_cfg()
    model = {'live': cfg['live_model'], 'ask': cfg['ask_model']}.get(kind, cfg['final_model'])
    return run_claude(prompt, cwd, model=model, tools=tools, timeout=timeout, purpose=purpose, on_cost=on_cost)


def course_texts(course_dir, limit=60000):
    """טקסט מחומרי הקורס (PDF, Word, טקסט) – בשביל Gemini, שאין לו גישה לקבצים."""
    out, total = [], 0
    for root, dirs, files in os.walk(course_dir):
        dirs[:] = [d for d in dirs if d != 'זום' and not d.startswith('.') and not DATE_DIR.match(d)]
        for fn in sorted(files):
            p = os.path.join(root, fn)
            ext = fn.lower().rsplit('.', 1)[-1]
            txt = ''
            try:
                if ext == 'pdf':
                    import pymupdf
                    with pymupdf.open(p) as doc:
                        txt = '\n'.join(page.get_text() for page in doc)
                elif ext == 'docx':
                    from docx import Document
                    txt = '\n'.join(par.text for par in Document(p).paragraphs)
                elif ext in ('txt', 'md'):
                    txt = open(p, encoding='utf-8', errors='replace').read()
            except Exception:
                log(f'course text failed: {fn}')
            if txt.strip():
                piece = f'\n\n=== קובץ: {os.path.relpath(p, course_dir)} ===\n' + txt.strip()
                out.append(piece[:max(0, limit - total)])
                total += len(piece)
                if total >= limit:
                    return ''.join(out)
    return ''.join(out)


DIGEST_PROMPT = """בתיקייה הנוכחית נמצאים חומרי הקורס "{course}" (סילבוס, מאמרים, ספרים, מצגות). אל תפתח תיקיות של שיעורים מוקלטים: תיקייה בשם "זום" או תיקיות ששמן מתחיל בתאריך.
קרא את החומרים וכתוב תקציר עבודה. התקציר ישמש בזמן השיעור לשני דברים: לתקן מילים שהתמלול האוטומטי שמע לא נכון, ולהצליב בין מה שהמרצה אומר לבין החומר.

מבנה:
## נושאי הקורס
לפי הסדר או לפי שבועות, כפי שמופיע בסילבוס.
## מונחים ושמות
כל מונח חשוב (גם באנגלית), שמות חוקרים, ספרים ומודלים, עם הגדרה קצרה.
## החומרים
לכל קובץ: שם הקובץ, על מה הוא, הטענות והמודלים המרכזיים.
## מטלות ותאריכים
מה שכתוב בסילבוס.

כללים: רק מה שכתוב בחומרים, בלי להמציא. תמציתי, עד 1500 מילים. החזר את התקציר בלבד, בלי הקדמה."""


def _course_sig(course_dir):
    items = []
    for root, dirs, files in os.walk(course_dir):
        dirs[:] = [d for d in dirs if d != 'זום' and not d.startswith('.') and not DATE_DIR.match(d)]
        for fn in files:
            if fn.startswith('_מילון'):
                continue
            p = os.path.join(root, fn)
            try:
                st = os.stat(p)
            except OSError:
                continue
            items.append((os.path.relpath(p, course_dir), st.st_size, int(st.st_mtime)))
    raw = json.dumps(sorted(items), ensure_ascii=False).encode('utf-8')
    return hashlib.sha1(raw).hexdigest(), len(items)


def course_digest(meta):
    """תקציר חומר הקורס – נבנה פעם אחת ונשמר; נבנה מחדש רק כשהחומרים בתיקייה משתנים."""
    course_dir = os.path.join(sem_dir(meta), meta['course'])
    sig, n = _course_sig(course_dir)
    if n == 0:
        return ''
    cache = os.path.join(WORK_ROOT, 'digests', safe_name(meta['course']) + '.json')
    try:
        with open(cache, encoding='utf-8') as f:
            c = json.load(f)
        if c.get('sig') == sig and c.get('text'):
            return c['text']
    except Exception:
        pass
    prompt = DIGEST_PROMPT.format(course=meta['course'])
    if ai_backend() == 'gemini':
        mats = course_texts(course_dir)
        if not mats:
            return ''
        prompt += '\n\nאין לך גישה לקבצים. אלה התכנים של חומרי הקורס:\n' + mats
    text = run_ai(prompt, course_dir, kind='final', tools='Read,Glob,Grep', timeout=1500, purpose='digest')
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(cache, 'w', encoding='utf-8') as f:
        json.dump({'sig': sig, 'text': text, 'date': datetime.date.today().isoformat()}, f, ensure_ascii=False)
    log(f'digest built for {meta["course"]} ({len(text)} chars)')
    return text


def glossary_path(meta):
    return os.path.join(sem_dir(meta), meta['course'], *([lsub(meta)] if lsub(meta) else []), '_מילון תמלול.json')


def load_glossary(meta):
    try:
        with open(glossary_path(meta), encoding='utf-8') as f:
            return dict(json.load(f).get('fixes', {}))
    except Exception:
        return {}


def save_glossary(meta, fixes):
    try:
        path = glossary_path(meta)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'הסבר': 'מילון תיקוני שמיעה של התמלול בקורס הזה. נבנה אוטומטית משיעור לשיעור. '
                                'אפשר למחוק שורה שגויה.', 'fixes': fixes}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        log('glossary save: ' + traceback.format_exc())


def parse_fixes(text):
    out = []
    for line in text.splitlines():
        if '=>' not in line:
            continue
        w, r = (x.strip().strip('-•*"\'«» ').strip() for x in line.split('=>', 1))
        if (3 <= len(w) <= 60 and r and len(r) <= 80 and w != r and '\n' not in w
                and not any(ch in w + r for ch in '()[]')):   # תיקון שמיעה בלבד, לא הערות
            out.append((w, r))
    return out[:30]


def who_line(meta):
    if meta.get('mic', True):
        w = pf()
        return (f'התמליל כולל את מה שנשמע בזום (המרצה וסטודנטים אחרים) וגם את מה ש{w["user"]} {w["said"]} במיקרופון {w["his"]}. '
                f'שורה גולמית שמתחילה ב-"({w["user"]})" נקלטה במיקרופון של {w["user"]}, ולכן בוודאות זה {w["user"]}. כל השאר הגיע מהזום. '
                f'בתמליל המתוקן כל פסקה מסומנת במי שדיבר (המרצה, {w["user"]}, או סטודנט בשמו כשהשם ידוע). '
                'אל תייחס למרצה דברים שאמר סטודנט.')
    return ('התמליל כולל רק את מה שנשמע בזום (המרצה וסטודנטים אחרים). '
            'בתמליל המתוקן כל פסקה מסומנת במי שדיבר (המרצה, או סטודנט בשמו כשהשם ידוע).')


CLOCK_NOTE = ' הזמנים בסוגריים הם השעה בשעון בזמן השיעור, למשל [19:42]. כשאתה מציין זמן, השתמש באותו פורמט.'


LIVE_PROMPT = """אתה עוזר לימודי שעובד בזמן אמת, במהלך שיעור בקורס "{course}" ({date}).{topic_line}
כל כמה דקות אתה מקבל קטע חדש מהתמליל האוטומטי של השיעור. בתמלול יש שגיאות: מילים שנשמעו לא נכון, מונחים ושמות משובשים, מילים שנחתכו בתחילת דקה או בסופה, ולפעמים משפטים שהמודל "שמע" ברגעי שקט.
{who_line}{clock_note}

=== תקציר חומר הקורס ===
{digest}

=== הסיכום החי עד עכשיו ===
{notes}

=== סוף התמליל המתוקן עד עכשיו (להקשר בלבד, לא לפלט) ===
{context}

=== תיקוני שמיעה שנלמדו בקורס הזה (מה שהתמלול שומע => מה שנאמר באמת) ===
{fixes}

=== קטע חדש: תמליל גולמי ===
{raw}

משימה 1: תמליל מתוקן של הקטע החדש בלבד.
- תקן מילים שנשמעו לא נכון לפי ההקשר ולפי חומר הקורס (מונחים, שמות, מספרים). אל תשנה את התוכן, אל תקצר ואל תוסיף.
- חבר את השורות למשפטים ולפסקאות לפי רעיון, והוסף פיסוק. כל פסקה מתחילה בזמן [שש:דד] של השורה הראשונה שלה. שורה ריקה בין פסקאות.
- חבר מילים שנחתכו בין שורות.
- היעזר ברשימת תיקוני השמיעה שנלמדו: אם התמלול שוב שמע את הצורה השגויה, כתוב את הנכונה.
- זהה מי מדבר בכל פסקה, ופתח אותה בשם הדובר מיד אחרי הזמן, למשל: [20:15] **המרצה:** ...
  - שורה שמתחילה ב-"({user})" היא של {user}: **{user}:** (בלי להשאיר את הסימון "({user})").
  - את שאר הדוברים זהה לפי ההקשר: המרצה מסביר ומדבר רוב הזמן; סטודנט שואל, עונה או מגיב בקצרה.
  - אם המרצה פונה למישהו בשמו (למשל "מה נראה לך, דור?") ומיד עונה קול אחר, זה כנראה הוא: **דור:**. שם שהוזכר – רשום אותו.
  - סטודנט ששמו לא ידוע: **סטודנט/ית:**. אם באמת לא ברור מי אמר: **לא ברור מי:**.
  - כשמתחלף דובר, פתח פסקה חדשה.
- מילה שאי אפשר להבין: [?]. השמט "הזיות" ברורות: משפט שלא קשור לשום דבר, או חזרה על אותו משפט.
משימה 2: הסיכום החי המעודכן. כתוב את כל המסמך מחדש, לא רק תוספת.
## על מה מדברים עכשיו
משפט או שניים על הנושא הנוכחי בשיעור.
## נקודות מרכזיות עד עכשיו
לפי סדר השיעור, עם זמן.
## מושגים
המושג – ההגדרה כפי שהוסברה בשיעור.
## הצלבה עם חומר הקורס
- הנקודה מהשיעור ← איפה היא מופיעה בחומר (שם המאמר או הנושא בסילבוס) ומה כתוב שם. אם המרצה מוסיף משהו שאין בחומר, או אומר משהו אחר ממה שכתוב, ציין זאת. רק הצלבות אמיתיות.
## מה המרצה הדגיש
רק מה שהמרצה אמר במפורש שהוא חשוב, למבחן או לעבודה.
## מי השתתף
סטודנטים שדיברו (בשם כשידוע) ומה אמרו או שאלו, בקצרה ועם שעה. רק אם היו.
## משימות ותאריכים
רק אם הוזכרו.
## שאלות שכדאי לשאול
אחת עד שלוש שאלות חכמות ש{user} {can} לשאול עכשיו בשיעור. רק אם באמת יש משהו לא ברור או מעניין.

משימה 3: תיקונים לאחור ולמידה.
אם מההקשר החדש התברר שמילה, מונח או שם בתמליל המתוקן הקודם (בהקשר שלמעלה) נשמעו לא נכון, רשום תיקון. למשל מונח שהמרצה הסביר רק עכשיו, ובהתחלה המודל שמע אותו אחרת. רשום גם טעויות שמיעה שתיקנת בקטע הזה ועלולות לחזור (מונחים של הקורס, שמות).
שורה לכל תיקון: הטקסט השגוי => הטקסט הנכון. רק תיקונים שאתה בטוח בהם, ולא שינויי סגנון. אם אין, השאר ריק.

כללים: עברית. בלי להמציא. בלי אימוג'ים ובלי טבלאות. רשימות עם "-" בלבד.
פורמט הפלט: בדיוק שלושת החלקים, כל אחד מתחיל בשורת הכותרת שלו, ובלי שום טקסט אחר:
===תמליל===
(התמליל המתוקן)
===סיכום===
(הסיכום החי)
===תיקונים===
(התיקונים, או ריק)"""


ASK_PROMPT = """אתה העוזר הלימודי של {user} ({about}). {he_is} עכשיו בשיעור בקורס "{course}" ({date}), ו{asks} אותך שאלה.{topic_line}
{who_line}{clock_note}

המקורות שלך, לפי סדר העדיפות:
1. מה שנאמר בשיעור עד עכשיו: התמליל למטה. [?] מסמן מילה לא ברורה, ושורות אפורות בסוף עדיין לא עברו תיקון.
2. הסיכום החי של השיעור.
3. חומרי הקורס: התקציר למטה. הקבצים עצמם נמצאים בתיקייה הנוכחית (סילבוס, מאמרים, מצגות). אם צריך פרט מדויק מהחומר, פתח את הקובץ הרלוונטי. אל תפתח תיקיות של שיעורים מוקלטים (בשם "זום" או ששמן מתחיל בתאריך).

איך לענות:
- קצר, ברור וישיר, בעברית. קודם התשובה, אחר כך הסבר קצר אם צריך. עד 150 מילים, אלא אם הוא ביקש הרחבה.
- לכל טענה ציין מאיפה היא: זמן בשיעור בפורמט [שש:דד], או שם הקובץ מהחומר.
- אם משהו לא נאמר בשיעור ולא כתוב בחומר, אמור את זה במפורש. אם אתה מוסיף ידע כללי, סמן אותו "(ידע כללי, לא מהשיעור)".
- אל תמציא ציטוטים, מספרים או שמות.
- בלי אימוג'ים ובלי טבלאות. רשימות עם "-" בלבד.

=== תקציר חומר הקורס ===
{digest}

=== הסיכום החי ===
{notes}

=== התמליל עד עכשיו ===
{transcript}

=== שאלות קודמות שלו בשיעור הזה ===
{history}

=== השאלה ===
{q}"""


PROMPT = """אתה מסכם שיעור אקדמי עבור {user} ({about}).

קורס: {course}
תאריך השיעור: {date}{topic_line}
התמליל המלא: {transcript}  (בערך {n_lines} שורות. כל פסקה או שורה מתחילה בזמן בהקלטה [שש:דד])
התמליל אוטומטי. אם עבר תיקון במהלך השיעור, רוב השגיאות כבר תוקנו, אבל עדיין ייתכנו מילים ושמות משובשים ([?] מסמן מילה לא ברורה).
{who_line}{clock_note}
{notes_block}
חומרי הקורס נמצאים בתיקייה הנוכחית (סילבוס, מאמרים, מצגות). סיכומים של שיעורים קודמים נמצאים {lessons_sub}.

שלבי עבודה:
1. קרא את כל התמליל מההתחלה ועד הסוף. אם הוא ארוך, קרא אותו בחלקים עד שתעבור על כולו.
2. עיין בסילבוס ובשמות הקבצים בתיקייה כדי להכיר את מושגי הקורס, ותקן לפיהם מונחים ושמות שהתמלול שיבש. פתח מאמר או מצגת רק אם השיעור עסק בהם.
3. אם יש סיכום של השיעור הקודם, הצץ בו כדי לחבר בין השיעורים.
4. כתוב את הסיכום.

מבנה הסיכום (Markdown, בעברית):
# {course} – שיעור {date}
## בשורה אחת
שניים-שלושה משפטים: על מה היה השיעור ומה הרעיון המרכזי.
## הנקודות המרכזיות
לפי סדר השיעור. כל נקודה: הרעיון, ההסבר שלו במשפט או שניים, וזמן בהקלטה בסוגריים [שש:דד].
## מושגים והגדרות
המושג – ההגדרה כפי שהוסברה בשיעור.
## מה המרצה הדגיש כחשוב
רק דברים שהמרצה אמר במפורש שהם חשובים, שיופיעו במבחן או בעבודה, או שחזר עליהם כמה פעמים. ציטוט קצר וזמן. אם אין – כתוב "לא הודגש במפורש".
## מי השתתף
סטודנטים שדיברו בשיעור, בשם כשהשם ידוע, ו{user} אם {spoke}: מה אמרו או שאלו, ואיך המרצה הגיב. עם שעה. אם רק המרצה דיבר – השמט את הפרק.
## דוגמאות ומקרים מהשיעור
## משימות, הגשות ותאריכים
כל מה שנאמר על מטלות, קריאה לשיעור הבא, מבחנים ותאריכים. אם לא הוזכר – "לא הוזכרו בשיעור".
## הצלבה עם חומרי הקורס
לכל נושא מרכזי בשיעור: איפה הוא מופיע בחומר (מאמר, פרק או נושא בסילבוס), ומה המרצה הוסיף על החומר או אמר אחרת ממנו. רק קשרים אמיתיים.
## קטעים לא ברורים
מקומות שהתמליל משובש, עם זמן. אם אין – השמט את הפרק.

כללים:
- רק מה שנאמר בשיעור. לא להמציא ולא להציג ידע חיצוני כאילו נאמר בשיעור.
- סיכום ללמידה למבחן: ברור, מדויק, תמציתי, בלי חזרות, בלי אימוג'ים ובלי טבלאות.
- רשימות עם "-" בלבד (לא רשימות ממוספרות).
- אם התמליל כמעט ריק או לא קשור לשיעור (למשל לא נקלט קול), כתוב רק את זה בקצרה.
- החזר את הסיכום עצמו בלבד, בלי הקדמה ובלי הערות לפניו או אחריו.
"""


def _topic_line(meta):
    w = pf()
    return f'\nנושא השיעור (כפי ש{w["user"]} {w["wrote"]}): {meta["topic"]}' if meta.get('topic') else ''


class Pipeline(threading.Thread):
    """מתמלל קטעים מוכנים תוך כדי ההקלטה; במקביל (אם הופעל) Claude מתקן את התמליל ומעדכן סיכום חי
    עם הצלבות לחומר הקורס; בסוף – תמליל מלא וסיכום סופי."""

    def __init__(self, work, meta, recorder=None):
        super().__init__(daemon=True)
        self.work, self.meta, self.rec = work, meta, recorder
        self.chunk_sec = int(meta.get('chunk_sec', 300))
        try:
            self._t0 = datetime.datetime.fromisoformat(meta['started'])
        except Exception:
            self._t0 = datetime.datetime.now()
        self.live_on = bool(meta.get('live', False)) and ai_ready()
        self.status = 'ממתין לדקה הראשונה של ההקלטה...'
        self.phase = 'transcribe'   # transcribe -> summarize -> done
        self.n_done = 0
        self.finished = False
        self.ok = False
        self.error = None
        self.summary_docx = None
        self.lesson_dir = None
        self.gpu = True
        self.ff = find_ffmpeg()
        self.lock = threading.Lock()
        self.raw = []            # [(שניות, טקסט)] – התמליל הגולמי בסדר
        self.consumed = 0        # כמה שורות גולמיות כבר עברו תיקון
        self.corrected = []      # פסקאות מתוקנות
        self.notes = ''          # הסיכום החי
        self.chat = []           # שאלות לעוזר: [{'q', 'a', 't', 'err'}]; a=None = עדיין חושב
        self.marks = []          # רגעים שהמשתמש/ת סימן/ה כחשובים: [{'t', 'text'}]
        self.fixes = load_glossary(meta)   # מילון תיקוני שמיעה של הקורס {שגוי: נכון}
        self.rev = 0                       # עולה בכל תיקון לאחור – הדף מצייר מחדש את כל התמליל
        self.cost = float(meta.get('cost_usd', 0))   # עלות Claude בשיעור הזה (בדולרים)
        self.last_fixes, self.last_fixes_at = [], None
        self.digest = None       # תקציר חומר הקורס (None = עדיין לא מוכן)
        self.live_status = 'כבוי' if not self.live_on else 'מחכה לדקות הראשונות של השיעור'
        self.live_updated = None
        self.transcribed_all = False
        self._live_thread = None
        self._load_live()
        self._refresh_raw()

    def ct(self, t):
        """שניות מתחילת ההקלטה ← השעה בשעון (למשל 19:42), כמו השעון במחשב."""
        return (self._t0 + datetime.timedelta(seconds=t)).strftime('%H:%M')

    def _to_clock(self, text):
        """ממיר זמנים ישנים [שש:דד:שש] מתחילת ההקלטה לשעה בשעון (לשיעורים שהתחילו בגרסה הקודמת)."""
        def rep(m):
            h, mi, se = map(int, m.group(1).split(':'))
            return '[' + self.ct(h * 3600 + mi * 60 + se) + ']'
        return re.sub(r'\[(\d\d:\d\d:\d\d)\]', rep, text)

    # --- מצב חי (נשמר לדיסק, כדי שאפשר יהיה להמשיך אחרי סגירה) ---

    def _load_live(self):
        try:
            with open(os.path.join(self.work, 'live.json'), encoding='utf-8') as f:
                d = json.load(f)
            self.consumed, self.corrected, self.notes = d['consumed'], d['corrected'], d['notes']
            self.chat = [c for c in d.get('chat', []) if c.get('a')]
            self.marks = d.get('marks', [])
            self.corrected = [self._to_clock(p) for p in self.corrected]
            self.notes = self._to_clock(self.notes)
        except Exception:
            pass

    def _save_live(self):
        if not os.path.isdir(self.work):
            return
        tmp = os.path.join(self.work, 'live.json.tmp')
        with self.lock:
            d = {'consumed': self.consumed, 'corrected': self.corrected, 'notes': self.notes,
                 'chat': [dict(c) for c in self.chat], 'marks': list(self.marks)}
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(self.work, 'live.json'))

    def snapshot(self):
        with self.lock:
            pend = self.raw[self.consumed:]
            return {
                'corrected': list(self.corrected),
                'pending': [f'[{self.ct(t)}] {x}' for t, x in pend][-300:],
                'notes': self.notes,
                'live_on': self.live_on,
                'live_status': self.live_status,
                'live_updated': (datetime.datetime.fromtimestamp(self.live_updated).strftime('%H:%M')
                                 if self.live_updated else ''),
                'digest_ready': bool(self.digest),
                'minutes': round(self.raw[-1][0] / 60) if self.raw else 0,
                'chat': [dict(c) for c in self.chat],
                'marks': list(self.marks),
                'rev': self.rev,
                'cost': round(self.cost, 3) if api_key() else None,
                'last_fixes': ([f'{w} ← {r}' for w, r in self.last_fixes][-4:]
                               if self.last_fixes_at and time.time() - self.last_fixes_at < 240 else []),
            }

    # --- העוזר: שאלות על השיעור ועל החומר ---

    def ask(self, question):
        """מקבל שאלה ומחזיר מיד. התשובה מגיעה ברקע ומופיעה בתצוגה החיה."""
        q = (question or '').strip()[:2000]
        if not q:
            return {'ok': False}
        if not ai_ready():
            return {'ok': False, 'error': 'העוזר זמין עם חשבון Claude או מפתח Gemini. התמליל ממשיך לעבוד.'}
        entry = {'q': q, 'a': None, 't': datetime.datetime.now().strftime('%H:%M'), 'err': False}
        with self.lock:
            self.chat.append(entry)
        threading.Thread(target=self._answer, args=(entry,), daemon=True).start()
        return {'ok': True}

    def _answer(self, entry):
        with self.lock:
            parts = list(self.corrected)
            pend = self.raw[self.consumed:]
            notes = self.notes
            hist = [c for c in self.chat if c is not entry and c.get('a') and not c.get('err')][-6:]
        if pend:
            parts.append('\n'.join(f'[{self.ct(t)}] {x}' for t, x in pend))
        transcript = '\n\n'.join(parts) or '(עדיין אין תמליל – השיעור רק התחיל)'
        history = '\n\n'.join(f'שאלה: {c["q"]}\nתשובה: {c["a"]}' for c in hist) or '(אין)'
        prompt = ASK_PROMPT.format(**pf(), 
            course=self.meta['course'], date=self.meta['date'], topic_line=_topic_line(self.meta),
            who_line=who_line(self.meta), clock_note=CLOCK_NOTE, digest=(self.digest or '(עדיין לא מוכן)')[:15000],
            notes=notes or '(אין עדיין)', transcript=transcript[-120000:], history=history, q=entry['q'])
        course_dir = os.path.join(sem_dir(self.meta), self.meta['course'])
        try:
            a = run_ai(prompt, course_dir, kind='ask', tools='Read,Glob,Grep', timeout=300,
                       purpose='ask', on_cost=self._add_cost)
        except Exception as e:
            log(f'ask failed: {e}')
            a, entry['err'] = 'לא התקבלה תשובה הפעם. נסה לשאול שוב בעוד רגע.', True
        with self.lock:
            entry['a'] = a
        self._save_live()

    def _add_cost(self, c):
        with self.lock:
            self.cost += c
            self.meta['cost_usd'] = round(self.cost, 5)

    def mark(self, d):
        """מסמן או מבטל סימון של רגע חשוב (פסקה או טקסט שנבחר)."""
        text = ' '.join(str(d.get('text') or '').split())[:600]
        if not text:
            return {'ok': False}
        t = str(d.get('t') or '')[:8]
        with self.lock:
            same = [m for m in self.marks if m['text'] == text]
            if same:
                self.marks.remove(same[0])
                on = False
            else:
                self.marks.append({'t': t, 'text': text})
                self.marks.sort(key=lambda m: m['t'])
                on = True
        self._save_live()
        return {'ok': True, 'on': on}

    def marks_md(self):
        with self.lock:
            ms = list(self.marks)
        if not ms:
            return ''
        out = ['', '## רגעים שסימנת כחשובים']
        out += [f'- [{m["t"]}] {m["text"]}' if m['t'] else f'- {m["text"]}' for m in ms]
        return '\n'.join(out) + '\n'

    def chat_md(self):
        with self.lock:
            done = [c for c in self.chat if c.get('a') and not c.get('err')]
        if not done:
            return ''
        out = ['', '## שאלות ששאלת במהלך השיעור']
        for c in done:
            out += ['', f'**{c["q"]}** ({c["t"]})', '', c['a']]
        return '\n'.join(out) + '\n'

    # --- תמלול ---

    def _who(self, st, en):
        """'me' אם רוב הקול בקטע הזמן הגיע מהמיקרופון של המשתמש/ת (לפי energy.txt של המקליט)."""
        path = os.path.join(self.work, 'energy.txt')
        if not os.path.exists(path):
            return None
        if not hasattr(self, '_e'):
            self._e, self._e_off = [], 0
        try:
            with open(path, encoding='ascii', errors='ignore') as f:
                f.seek(self._e_off)
                chunk = f.read()
                self._e_off = f.tell()
            for line in chunk.splitlines():
                p = line.split()
                if len(p) == 3:
                    self._e.append((float(p[0]), float(p[1]), float(p[2])))
        except Exception:
            return None
        rows = [r for r in self._e if st - 0.2 <= r[0] <= en + 0.2]
        if not rows:
            return None
        ma = sum(r[1] for r in rows) / len(rows)
        mb = sum(r[2] for r in rows) / len(rows)
        return 'me' if (mb > 0.01 and mb > ma * 1.5) else None

    def _chunks(self):
        return sorted(glob.glob(os.path.join(self.work, 'chunk_*.wav')))

    def _rec_running(self):
        return self.rec is not None and not self.rec.finished

    def _refresh_raw(self):
        out, prev = [], None
        me = pf()['user']
        for c in self._chunks():
            j = c[:-4] + '.json'
            if not os.path.exists(j):
                break
            with open(j, encoding='utf-8') as f:
                for s in json.load(f):
                    t = s['text']
                    if not t or t == prev:
                        continue
                    out.append((s['t'], (f'({me}) ' + t) if s.get('who') == 'me' else t))
                    prev = t
        with self.lock:
            self.raw = out

    def run(self):
        try:
            if self.live_on:
                threading.Thread(target=self._digest_worker, daemon=True).start()
                self._live_thread = threading.Thread(target=self._live_loop, daemon=True)
                self._live_thread.start()
            while True:
                running = self._rec_running()
                ch = self._chunks()
                todo = [c for i, c in enumerate(ch)
                        if not os.path.exists(c[:-4] + '.json') and (not running or i < len(ch) - 1)]
                if todo:
                    self._transcribe(todo[0])
                    self._refresh_raw()
                    continue
                self.n_done = sum(os.path.exists(c[:-4] + '.json') for c in ch)
                if not running:
                    break
                mins = round(self.n_done * self.chunk_sec / 60)
                self.status = f'מתמלל תוך כדי: {mins} דקות תומללו' if mins else 'ממתין לדקה הראשונה של ההקלטה...'
                time.sleep(2)
            self.transcribed_all = True
            self._finalize()
        except Exception as e:
            log('pipeline error: ' + traceback.format_exc())
            self.error = str(e)
            self.status = f'שגיאה: {e}\nההקלטה שמורה. פתח את התוכנה שוב כדי לנסות שוב.'
        finally:
            self.transcribed_all = True
            self.finished = True

    def _transcribe(self, chunk):
        idx = int(re.search(r'chunk_(\d+)', chunk).group(1))
        if self.rec is None or self.rec.finished:
            self.status = f'מתמלל את מה שנאמר ב-{self.ct(idx * self.chunk_sec)}...'
        raw = np.fromfile(chunk, dtype='<i2', offset=44).astype(np.float32) / 32768.0
        segs = []
        if raw.size and float(np.sqrt(np.mean(raw * raw))) > SILENT_CHUNK_RMS:
            tag = f'lr_{self.meta["id"]}_{idx:03d}'
            dst = os.path.join(MODELS, tag + '.json')
            for gpu in (['true', 'false'] if self.gpu else ['false']):
                if os.path.exists(dst):
                    os.remove(dst)
                # שמות יחסיים בתוך תיקיית המודלים: מסנן whisper של ffmpeg לא מקבל נתיב עם אות כונן
                r = subprocess.run(
                    [self.ff, '-v', 'error', '-y', '-f', 's16le', '-ar', str(RATE), '-ac', '1', '-i', chunk,
                     '-af', f'whisper=model={MODEL}:language=he:queue=30:destination={tag}.json'
                            f':format=json:use_gpu={gpu}', '-f', 'null', '-'],
                    cwd=MODELS, capture_output=True, creationflags=NO_WINDOW, timeout=3600)
                if r.returncode == 0:
                    break
                log(f'whisper failed gpu={gpu}: {r.stderr[-400:]!r}')
                if gpu == 'true':
                    self.gpu = False
            else:
                raise RuntimeError('התמלול נכשל (פרטים ב-log.txt)')
            if os.path.exists(dst):
                with open(dst, encoding='utf-8', errors='replace') as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            o = json.loads(line)
                        except Exception:
                            m = re.match(r'\{"start":(\d+),"end":\d+,"text":"(.*)"\}$', line)
                            if not m:
                                continue
                            o = {'start': int(m.group(1)), 'text': m.group(2).replace('\\"', '"')}
                        st = idx * self.chunk_sec + o['start'] / 1000.0
                        en = idx * self.chunk_sec + o.get('end', o['start'] + 2000) / 1000.0
                        seg = {'t': st, 'text': o['text'].strip()}
                        if self._who(st, en) == 'me':
                            seg['who'] = 'me'
                        segs.append(seg)
                os.remove(dst)
        with open(chunk[:-4] + '.json', 'w', encoding='utf-8') as f:
            json.dump(segs, f, ensure_ascii=False)

    # --- השכבה החכמה: תיקון תמליל + סיכום חי + הצלבה ---

    def _digest_worker(self):
        prev = self.live_status
        self.live_status = 'קורא את חומר הקורס (פעם ראשונה בקורס הזה לוקח כמה דקות)...'
        try:
            self.digest = course_digest(self.meta)
        except Exception:
            log('digest error: ' + traceback.format_exc())
            self.digest = ''
        if self.live_status.startswith('קורא את חומר'):
            self.live_status = prev

    def _live_loop(self):
        last, fails = 0.0, 0
        while True:
            with self.lock:
                pending = self.raw[self.consumed:]
            final = self.transcribed_all
            if not pending:
                if final:
                    break
                time.sleep(3)
                continue
            span = pending[-1][0] - pending[0][0]
            due = final or (time.time() - last >= (LIVE_EVERY or claude_cfg()['live_every']) and (span >= 20 or len(pending) >= 4))
            if not due:
                time.sleep(3)
                continue
            batch = pending[:MAX_LIVE_LINES]
            last = time.time()
            self.live_status = 'Claude מתקן את התמליל ומעדכן את הסיכום...'
            try:
                self._live_update(batch)
                fails = 0
                self.live_updated = time.time()
                self.live_status = 'מעודכן'
            except Exception as e:
                fails += 1
                log(f'live update failed ({fails}): {e}')
                self.live_status = 'העדכון החי נכשל, מנסה שוב בעוד דקה'
                if fails >= 3 or final:   # לא נתקעים: מעבירים את הקטע כמו שהוא
                    with self.lock:
                        self.corrected.append('\n'.join(f'[{self.ct(t)}] {x}' for t, x in batch))
                        self.consumed += len(batch)
                    self._save_live()
                    fails = 0
                else:
                    last = time.time() - LIVE_EVERY + 60
        self.live_status = 'הסתיים'

    def _live_update(self, batch):
        with self.lock:
            ctx = '\n\n'.join(self.corrected[-3:]) or '(אין עדיין)'
            notes = self.notes or '(השיעור רק התחיל – אין עדיין סיכום)'
        digest = self.digest[:15000] if self.digest else '(עדיין לא מוכן)'
        prompt = LIVE_PROMPT.format(**pf(), 
            course=self.meta['course'], date=self.meta['date'], topic_line=_topic_line(self.meta),
            who_line=who_line(self.meta), clock_note=CLOCK_NOTE, digest=digest, notes=notes, context=ctx,
            fixes='\n'.join(f'{w} => {r}' for w, r in list(self.fixes.items())[-120:]) or '(אין עדיין)',
            raw='\n'.join(f'[{self.ct(t)}] {x}' for t, x in batch))
        out = run_ai(prompt, self.work, kind='live', timeout=600, purpose='live', on_cost=self._add_cost)
        a, b = out.find('===תמליל==='), out.find('===סיכום===')
        if a < 0 or b < 0 or b < a:
            raise RuntimeError(f'פורמט לא צפוי: {out[:200]!r}')
        c = out.find('===תיקונים===')
        tr = out[a + len('===תמליל==='):b].strip()
        new_notes = out[b + len('===סיכום==='):c if c > b else None].strip()
        found = parse_fixes(out[c + len('===תיקונים==='):]) if c > b else []
        paras = [p.strip() for p in re.split(r'\n\s*\n', tr) if p.strip()]
        if not paras or len(new_notes) < 30:
            raise RuntimeError('תשובה ריקה')
        with self.lock:
            self.corrected.extend(paras)
            self.notes = new_notes
            self.consumed += len(batch)
        if found:
            self.apply_fixes(found)
        self._save_live()

    def apply_fixes(self, found):
        """מחיל תיקוני שמיעה גם על פסקאות שכבר הוצגו, ומוסיף אותם למילון של הקורס."""
        changed = []
        with self.lock:
            for w, r in found:
                pat = re.compile(r'(?<!\w)([והלבכמש]{0,2})' + re.escape(w) + r'(?!\w)')
                hit = False
                for i, p in enumerate(self.corrected):
                    q = pat.sub(lambda m: m.group(1) + r, p)
                    if q != p:
                        self.corrected[i], hit = q, True
                if hit:
                    changed.append((w, r))
                self.fixes[w] = r
            if changed:
                self.rev += 1
                self.last_fixes, self.last_fixes_at = changed, time.time()
        save_glossary(self.meta, self.fixes)
        if changed:
            log(f'retro fixes: {changed}')

    # --- סיום ---

    def _finalize(self):
        meta, work = self.meta, self.work
        if self._live_thread is not None and self._live_thread.is_alive():
            self.status = 'Claude מסדר את סוף התמליל...'
            self._live_thread.join(timeout=1500)
        self._refresh_raw()
        with self.lock:
            blocks = list(self.corrected)
            left = self.raw[self.consumed:]
            n_raw = len(self.raw)
            notes = self.notes
        if left:
            blocks.append('\n'.join(f'[{self.ct(t)}] {x}' for t, x in left))
        body = '\n\n'.join(blocks)
        n_lines = body.count('\n') + 1 if body else 0

        ldir = lesson_dir(meta)
        self.lesson_dir = ldir
        save_meta(work, meta)
        os.makedirs(ldir, exist_ok=True)
        tpath = os.path.join(ldir, 'תמליל.txt')
        with open(tpath, 'w', encoding='utf-8') as f:
            f.write(f'{meta["course"]} – שיעור {meta["date"]}' + (f' – {meta["topic"]}' if meta.get('topic') else '') + '\n')
            f.write(('תמלול אוטומטי (ivrit-ai), תוקן בזמן השיעור על ידי Claude. [?] = מילה לא ברורה.'
                     if self.corrected else 'תמלול אוטומטי (ivrit-ai). ייתכנו שגיאות במילים ובשמות.') + '\n\n')
            f.write(body + '\n')

        meta['status'] = 'transcribed'
        save_meta(work, meta)

        if not ai_ready():
            # מצב תמליל בלבד (בלי Claude): התמליל המלא נשמר, ובסוף נפתח הוא עצמו
            self.summary_docx = tpath
            meta['status'] = 'done'
            save_meta(work, meta)
            shutil.rmtree(work, ignore_errors=True)
            self.ok = True
            self.phase = 'done'
            self.status = 'התמליל נשמר בתיקיית הקורס.'
            log(f'done (transcript only) {meta["id"]} -> {ldir}')
            return
        if n_raw < 5:
            md = (f'# {meta["course"]} – שיעור {meta["date"]}\n\n'
                  'כמעט לא נקלט דיבור בהקלטה, ולכן אין סיכום. '
                  'בדוק שהזום מושמע דרך הרמקולים או האוזניות של המחשב הזה.\n')
        else:
            self.phase = 'summarize'
            self.status = 'Claude כותב את הסיכום הסופי... זה לוקח כמה דקות'
            md = summarize(meta, tpath, n_lines, notes, on_cost=self._add_cost)
        md += self.marks_md() + self.chat_md()   # הרגעים שסימנת והשאלות לעוזר – בסוף הסיכום
        with open(os.path.join(ldir, 'סיכום.md'), 'w', encoding='utf-8') as f:
            f.write(md)
        docx = os.path.join(ldir, 'סיכום.docx')
        md_to_docx(md, docx)
        self.summary_docx = docx
        meta['status'] = 'done'
        save_meta(work, meta)
        shutil.rmtree(work, ignore_errors=True)
        self.ok = True
        self.phase = 'done'
        self.status = 'הסיכום מוכן ונשמר בתיקיית הקורס.'
        log(f'done {meta["id"]} -> {ldir}')


def summarize(meta, tpath, n_lines, notes='', on_cost=None):
    course_dir = os.path.join(sem_dir(meta), meta['course'])
    notes_block = ('\nזה הסיכום החי שנכתב במהלך השיעור. זו טיוטה: היעזר בו, אבל כל פרט צריך להתאים לתמליל:\n'
                   '<<<\n' + notes + '\n>>>\n') if notes else ''
    prompt = PROMPT.format(**pf(), 
        course=meta['course'], date=meta['date'], n_lines=n_lines, lessons_sub=(f'בתיקייה "{lsub(meta)}"' if lsub(meta) else 'בתיקיות ששמן מתחיל בתאריך'),
        who_line=who_line(meta), clock_note=CLOCK_NOTE, notes_block=notes_block, topic_line=_topic_line(meta),
        transcript=os.path.relpath(tpath, course_dir))
    if ai_backend() == 'gemini':
        prompt += ('\n\nאין לך גישה לקבצים. כל מה שצריך נמצא כאן.\n=== תקציר חומר הקורס ===\n'
                   + (course_digest(meta) or '(אין)') + '\n\n=== התמליל המלא ===\n'
                   + open(tpath, encoding='utf-8').read())
    out = run_ai(prompt, course_dir, kind='final', tools='Read,Glob,Grep', timeout=3600,
                 purpose='summary', on_cost=on_cost)
    if len(out) < 200:
        log(f'summary too short: {out!r}')
        raise RuntimeError('Claude לא החזיר סיכום (התמליל נשמר; פרטים ב-log.txt)')
    m = re.search(r'^#', out, re.M)
    if m and m.start() > 0:
        out = out[m.start():]
    return out + '\n'


# ---------- תצוגה חיה בדפדפן ----------

class LiveServer:
    """שרת קטן על המחשב בלבד (127.0.0.1) שמגיש את דף התצוגה החיה ואת המצב העדכני כ-JSON."""

    def __init__(self, provider, ask=None, mark=None, port=47821):
        import http.server
        page_path = os.path.join(APP_DIR, 'live_view.html')

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                # שאלה לעוזר. הגנה מאתרים אחרים: רק JSON (דפדפן לא שולח JSON לאתר אחר בלי אישור),
                # ואם יש Origin – רק מהדף שלנו.
                try:
                    origin = self.headers.get('Origin')
                    host = self.headers.get('Host', '')
                    routes = {'/ask': (lambda d: ask(d.get('q', ''))) if ask else None,
                              '/mark': mark}
                    fn = routes.get(self.path)
                    if (fn is None
                            or 'application/json' not in (self.headers.get('Content-Type') or '')
                            or (origin and origin != f'http://{host}')):
                        self.send_error(403)
                        return
                    n = min(int(self.headers.get('Content-Length') or 0), 20000)
                    data = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
                    body = json.dumps(fn(data), ensure_ascii=False).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except Exception:
                    log('live server ask: ' + traceback.format_exc())

            def do_GET(self):
                try:
                    if self.path.startswith('/state'):
                        body = json.dumps(provider(), ensure_ascii=False).encode('utf-8')
                        ctype = 'application/json; charset=utf-8'
                    elif self.path in ('/', '/index.html'):
                        with open(page_path, 'rb') as f:
                            body = f.read()
                        ctype = 'text/html; charset=utf-8'
                    else:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header('Content-Type', ctype)
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except Exception:
                    log('live server: ' + traceback.format_exc())

            def log_message(self, *a):
                pass

        try:
            self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', port), H)
        except OSError:
            self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.url = f'http://127.0.0.1:{self.httpd.server_address[1]}/'
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


# ---------- Word מימין לשמאל ----------

def md_to_docx(md, path):
    from docx import Document
    from docx.shared import Pt
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    # סדר האלמנטים ב-OOXML מחייב; Word מתעלם מאלמנט שלא במקומו (למשל bidi אחרי ind)
    PPR = ['pStyle', 'keepNext', 'keepLines', 'pageBreakBefore', 'framePr', 'widowControl', 'numPr',
           'suppressLineNumbers', 'pBdr', 'shd', 'tabs', 'suppressAutoHyphens', 'kinsoku', 'wordWrap',
           'overflowPunct', 'topLinePunct', 'autoSpaceDE', 'autoSpaceDN', 'bidi', 'adjustRightInd',
           'snapToGrid', 'spacing', 'ind', 'contextualSpacing', 'mirrorIndents', 'suppressOverlap', 'jc',
           'textDirection', 'textAlignment', 'textboxTightWrap', 'outlineLvl', 'divId', 'cnfStyle', 'rPr',
           'sectPr', 'pPrChange']
    RPR = ['rStyle', 'rFonts', 'b', 'bCs', 'i', 'iCs', 'caps', 'smallCaps', 'strike', 'dstrike', 'outline',
           'shadow', 'emboss', 'imprint', 'noProof', 'snapToGrid', 'vanish', 'webHidden', 'color', 'spacing',
           'w', 'kern', 'position', 'sz', 'szCs', 'highlight', 'u', 'effect', 'bdr', 'shd', 'fitText',
           'vertAlign', 'rtl', 'cs', 'em', 'lang', 'eastAsianLayout', 'specVanish', 'oMath']

    def ensure(parent, tag, order):
        el = parent.find(qn('w:' + tag))
        if el is not None:
            return el
        el = OxmlElement('w:' + tag)
        idx = order.index(tag)
        for child in parent:
            local = child.tag.split('}')[-1]
            if local in order and order.index(local) > idx:
                child.addprevious(el)
                return el
        parent.append(el)
        return el

    def rtl_rpr(rpr, size_pt=None, bold=False):
        rf = ensure(rpr, 'rFonts', RPR)
        for a in ('w:asciiTheme', 'w:hAnsiTheme', 'w:cstheme', 'w:eastAsiaTheme'):
            if rf.get(qn(a)) is not None:
                del rf.attrib[qn(a)]
        for a in ('w:ascii', 'w:hAnsi', 'w:cs'):
            rf.set(qn(a), 'Arial')
        if bold:
            ensure(rpr, 'b', RPR)
            ensure(rpr, 'bCs', RPR)
        if size_pt:
            for tag in ('sz', 'szCs'):
                ensure(rpr, tag, RPR).set(qn('w:val'), str(int(size_pt * 2)))
        ensure(rpr, 'rtl', RPR)

    def rtl_ppr(ppr):
        ensure(ppr, 'bidi', PPR)
        rtl_rpr(ensure(ppr, 'rPr', PPR))  # סימן הפסקה – ממנו Word לוקח את כיוון הבולט

    doc = Document()
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Pt(60)

    sizes = {'Normal': 11.5, 'Heading 1': 18, 'Heading 2': 14, 'Heading 3': 12, 'List Bullet': 11.5,
             'List Bullet 2': 11.5}
    for name, size in sizes.items():
        st = doc.styles[name]
        rtl_rpr(st.element.get_or_add_rPr(), size, bold=name.startswith('Heading'))
        ensure(st.element.get_or_add_pPr(), 'bidi', PPR)
    # רמות הבולטים עצמן (numbering.xml) – גם הן מימין לשמאל
    try:
        for lvl in doc.part.numbering_part.element.iter(qn('w:lvl')):
            ppr = lvl.find(qn('w:pPr'))
            if ppr is None:
                ppr = OxmlElement('w:pPr')
                lvl.append(ppr)
            ensure(ppr, 'bidi', PPR)
            ind = ppr.find(qn('w:ind'))
            if ind is not None and ind.get(qn('w:left')) is not None:
                ind.set(qn('w:right'), ind.get(qn('w:left')))   # ברשימה RTL ההזחה היא מימין
                del ind.attrib[qn('w:left')]
    except Exception:
        log('numbering rtl: ' + traceback.format_exc())

    def add(text, style):
        p = doc.add_paragraph(style=style)
        rtl_ppr(p._p.get_or_add_pPr())
        for i, part in enumerate(re.split(r'\*\*(.+?)\*\*', text)):
            if not part:
                continue
            run = p.add_run(part.replace('`', ''))
            rtl_rpr(run._r.get_or_add_rPr(), bold=(i % 2 == 1))
        return p

    for raw in md.splitlines():
        line = raw.rstrip()
        s = line.strip()
        if not s or re.fullmatch(r'[-*_]{3,}', s) or re.fullmatch(r'\|?[\s:|-]+\|?', s):
            continue
        if s.startswith('|'):
            s = ' – '.join(c.strip() for c in s.strip('|').split('|') if c.strip())
        m = re.match(r'(#{1,6})\s+(.*)', s)
        if m:
            add(m.group(2), f'Heading {min(len(m.group(1)), 3)}')
            continue
        m = re.match(r'([-*•]|\d+[.)])\s+(.*)', s)
        if m:
            indent = len(line) - len(line.lstrip())
            add(m.group(2), 'List Bullet 2' if indent >= 2 else 'List Bullet')
            continue
        add(s, 'Normal')
    doc.save(path)
