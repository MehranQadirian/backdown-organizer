"""Terminal layer for the curses interface.

Everything that touches curses lives here, so every screen can be tested against a fake canvas.
Contents: display-width aware text helpers (Persian, ZWNJ, CJK), glyph sets with an ASCII fallback,
the colour theme (honours NO_COLOR), and CursesCanvas, which turns raw curses input into plain key names.
"""
from __future__ import annotations
import curses, locale, os, sys, time, unicodedata
from datetime import datetime

ZERO_KEEP = '\u200c\u200d'            # ZWNJ / ZWJ shape Persian words: keep them, they take no cell

# ── text measurement ──────────────────────────────────────────────────────────
def char_width(ch):
    if ch in ZERO_KEEP: return 0
    cat = unicodedata.category(ch)
    if cat in ('Mn', 'Me', 'Cf'): return 0
    return 2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1

def cells(s): return sum(char_width(c) for c in s)

def clean(s):
    """Make a file name safe to draw: no control or bidi characters that could corrupt the screen."""
    out = []
    for c in s:
        cat = unicodedata.category(c)
        if c in ZERO_KEEP: out.append(c)
        elif cat == 'Cf': continue
        elif cat in ('Cc', 'Cs', 'Co', 'Cn') or c in '\u2028\u2029': out.append('?')
        else: out.append(c)
    return ''.join(out)

def take(s, n):
    """Longest prefix that fits n cells (zero-width marks stay attached to their base)."""
    out, used = [], 0
    for ch in s:
        w = char_width(ch)
        if used + w > n and w > 0: break
        out.append(ch); used += w
    return ''.join(out)

def take_tail(s, n):
    out, used = [], 0
    for ch in reversed(s):
        w = char_width(ch)
        if used + w > n and w > 0: break
        out.append(ch); used += w
    tail = ''.join(reversed(out))
    while tail and char_width(tail[0]) == 0: tail = tail[1:]      # never start with an orphan mark
    return tail

def fit(s, width, where='end'):
    """Shorten to `width` cells with an ellipsis. where='middle' keeps the extension visible."""
    s = clean(s)
    if width <= 0: return ''
    if cells(s) <= width: return s
    if width == 1: return '…'
    if where == 'end': return take(s, width - 1) + '…'
    tail = take_tail(s, min(10, (width - 1) // 2))
    return take(s, width - 1 - cells(tail)) + '…' + tail

def pad(s, width, where='end'):
    s = fit(s, width, where); return s + ' ' * (width - cells(s))

def wrap(s, width):
    """Word-wrap by display cells; over-long words are split."""
    s = clean(s); width = max(1, width); lines, cur = [], ''
    for word in s.split(' '):
        while cells(word) > width:
            if cur: lines.append(cur); cur = ''
            head = take(word, width) or word[:1]; lines.append(head); word = word[len(head):]
        trial = f'{cur} {word}' if cur else word
        if cells(trial) <= width: cur = trial
        else: lines.append(cur); cur = word
    lines.append(cur)
    return lines

def human_size(n):
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB': return f'{n:.0f} {unit}' if unit == 'B' else f'{n:.1f} {unit}'
        n /= 1024

def human_time(ns):
    try: return datetime.fromtimestamp(ns / 1e9).strftime('%Y-%m-%d %H:%M')
    except (OverflowError, OSError, ValueError): return 'unknown'

# ── glyphs ────────────────────────────────────────────────────────────────────
UNICODE = dict(cursor='›', on='☑', off='☐', full='█', empty='░', folder='▸', ok='✔', warn='⚠', err='✖', info='ℹ',
               v='│', h='─', tl='┌', tr='┐', bl='└', br='┘', ellipsis='…', dot='•', arrow='→', crumb='›',
               up='↑', down='↓', thumb='┃', track='│', plus='+', edit='✎', flag='⚑')
ASCII = dict(cursor='>', on='[x]', off='[ ]', full='#', empty='.', folder='/', ok='+', warn='!', err='x', info='i',
             v='|', h='-', tl='+', tr='+', bl='+', br='+', ellipsis='...', dot='*', arrow='->', crumb='>',
             up='Up', down='Down', thumb='#', track='|', plus='+', edit='~', flag='!')

def glyphs():
    enc = (getattr(sys.stdout, 'encoding', '') or locale.getpreferredencoding(False) or '').lower().replace('-', '')
    return dict(UNICODE if enc.startswith('utf8') and not os.environ.get('BACKUP_ORGANIZER_ASCII') else ASCII)

# ── keys ──────────────────────────────────────────────────────────────────────
SPECIAL = {curses.KEY_UP: 'up', curses.KEY_DOWN: 'down', curses.KEY_LEFT: 'left', curses.KEY_RIGHT: 'right',
           curses.KEY_PPAGE: 'pgup', curses.KEY_NPAGE: 'pgdn', curses.KEY_HOME: 'home', curses.KEY_END: 'end',
           curses.KEY_ENTER: 'enter', curses.KEY_BACKSPACE: 'backspace', curses.KEY_DC: 'delete',
           curses.KEY_BTAB: 'btab', curses.KEY_RESIZE: 'resize'}

def normalize(k):
    """curses key -> plain token: 'up', 'enter', 'esc', 'ctrl-u', or the character itself."""
    if isinstance(k, int): return SPECIAL.get(k, 'other')
    if k in ('\n', '\r'): return 'enter'
    if k == '\x1b': return 'esc'
    if k in ('\x7f', '\b'): return 'backspace'
    if k == '\t': return 'tab'
    if len(k) == 1 and ord(k) < 32: return 'ctrl-' + chr(ord(k) + 96)
    return k

# ── the real canvas ───────────────────────────────────────────────────────────
class CursesCanvas:
    """The only class that draws with curses. A fake with the same methods is used in tests."""
    def __init__(self, scr):
        self.scr, self.g, self._last_click = scr, glyphs(), (0, 0, 0.0)
        scr.keypad(True)
        if hasattr(curses, 'set_escdelay'): curses.set_escdelay(25)
        self.styles = self._styles(); self.cursor(None)
        self.mouse = False
        if not os.environ.get('BACKUP_ORGANIZER_NO_MOUSE'):
            try: curses.mouseinterval(0); self.mouse = bool(curses.mousemask(curses.ALL_MOUSE_EVENTS))
            except curses.error: pass

    @staticmethod
    def _styles():
        use = curses.has_colors() and 'NO_COLOR' not in os.environ
        def pair(n, fg):
            if not use: return 0
            curses.init_pair(n, fg, -1); return curses.color_pair(n)
        if use:
            try: curses.use_default_colors()
            except curses.error: use = False
        cyan, green, yellow, red = (pair(1, curses.COLOR_CYAN), pair(2, curses.COLOR_GREEN),
                                    pair(3, curses.COLOR_YELLOW), pair(4, curses.COLOR_RED))
        B, R, D, U = curses.A_BOLD, curses.A_REVERSE, curses.A_DIM, curses.A_UNDERLINE
        # Meaning never relies on colour alone: icons and words always accompany it.
        return {'normal': 0, 'dim': D, 'bold': B, 'accent': cyan | B, 'ok': green, 'warn': yellow, 'err': red | B,
                'info': cyan, 'bar': R | B, 'sel': R | B, 'check': green, 'key': cyan | B, 'match': U | B | yellow,
                'border': D, 'badge_warn': R | yellow | B, 'badge_ok': R | green | B, 'badge_err': R | red | B}

    def size(self): return self.scr.getmaxyx()
    def clear(self): self.scr.erase()
    def refresh(self): self.scr.refresh()

    def text(self, y, x, s, style='normal', width=None):
        h, w = self.size()
        if y < 0 or y >= h or x < 0 or x >= w: return 0
        avail = w - x if width is None else min(width, w - x)
        s = fit(s, avail)
        if not s: return 0
        try: self.scr.addstr(y, x, s, self.styles.get(style, 0))
        except curses.error: pass                      # writing the bottom-right cell raises but still draws
        return cells(s)

    def fill(self, y, x, w, style='normal'): self.text(y, x, ' ' * max(0, w), style)

    def cursor(self, y=None, x=None):
        try: curses.curs_set(0 if y is None else 1)
        except curses.error: pass
        if y is not None:
            try: self.scr.move(y, x)
            except curses.error: pass

    def key(self):
        """Blocking read. Returns a token string, or ('mouse', y, x, action)."""
        try: k = self.scr.get_wch()
        except KeyboardInterrupt: return 'ctrl-c'
        except curses.error: return 'resize'
        if k == curses.KEY_MOUSE: return self._mouse()
        return normalize(k)

    def _mouse(self):
        try: _, x, y, _, b = curses.getmouse()
        except curses.error: return 'other'
        up = getattr(curses, 'BUTTON4_PRESSED', 0); down = getattr(curses, 'BUTTON5_PRESSED', 0)
        if up and b & up: return ('mouse', y, x, 'wheelup')
        if down and b & down: return ('mouse', y, x, 'wheeldown')
        if b & curses.BUTTON1_PRESSED:
            ly, lx, t = self._last_click; now = time.monotonic()
            self._last_click = (y, x, now)
            return ('mouse', y, x, 'double' if (ly, lx) == (y, x) and now - t < 0.4 else 'click')
        return 'other'
