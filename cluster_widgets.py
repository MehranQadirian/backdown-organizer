"""Reusable, canvas-independent widgets: frame, list picker, text input, dialogs and help.

Design rules applied everywhere (Nielsen/Shneiderman):
  - one consistent frame: where am I (breadcrumb) / what can I do (key bar) / what happened (status line)
  - recognition over recall: every screen shows its own keys, '?' explains them
  - safe defaults: the first button of every dialog is the harmless one, Esc always backs out
  - feedback: each action leaves a message that says what changed and how to undo it
  - no colour-only meaning: icons and words accompany every colour
"""
from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass
from cluster_term import ZERO_KEEP, cells, fit, pad, wrap, clean

MIN_H, MIN_W = 16, 60

# Single-key shortcuts keep working when the keyboard layout is Persian (and with Arabic yeh/kaf).
FA_KEYS = dict(zip('ضصثقفغعهخحشسیبلاتنمظطزرذدئو', 'qwertyuiopasdfghjklzxcvbnm,'))
FA_KEYS.update({'ي': 'd', 'ك': ';', 'ک': ';'})
def latin(k): return FA_KEYS.get(k, k) if isinstance(k, str) and len(k) == 1 else k

ICON = {'ok': 'ok', 'warn': 'warn', 'err': 'err', 'info': 'info'}

@dataclass
class Row:
    label: str
    right: str = ''
    frac: float | None = None      # 0..1 draws a small bar
    style: str = 'normal'
    mark: str = ''
    data: object = None

def box(c, y, x, h, w, title='', style='border', fill=True):
    g = c.g
    if fill:
        for r in range(h): c.fill(y + r, x, w)
    c.text(y, x, g['tl'] + g['h'] * (w - 2) + g['tr'], style)
    c.text(y + h - 1, x, g['bl'] + g['h'] * (w - 2) + g['br'], style)
    for r in range(1, h - 1): c.text(y + r, x, g['v'], style); c.text(y + r, x + w - 1, g['v'], style)
    if title: c.text(y, x + 2, f' {fit(title, w - 6)} ', 'bold')

def highlight(c, y, x, text, query, base, width):
    """Draw text with the search match emphasised."""
    text = fit(text, width, 'middle'); low = text.casefold(); q = query.casefold()
    i = low.find(q) if q and len(low) == len(text) else -1
    if i < 0: c.text(y, x, text, base); return
    a, b, z = text[:i], text[i:i + len(q)], text[i + len(q):]
    c.text(y, x, a, base); x += cells(a); c.text(y, x, b, 'match'); x += cells(b); c.text(y, x, z, base)

class ListView:
    BAR = 8
    def __init__(self, rows, multi=False, start=0, typing=False, noun='items'):
        self.noun = noun
        self.rows, self.multi, self.cur, self.top = rows, multi, start, 0
        self.query, self.typing, self.checked, self.anchor, self.base, self.geom = '', typing, set(), None, set(), None

    def visible(self):
        q = self.query.casefold()
        return [i for i, r in enumerate(self.rows) if q in f'{r.label} {r.right}'.casefold()]
    def focused(self):
        v = self.visible(); return v[self.cur] if v and 0 <= self.cur < len(v) else None
    def _clamp(self):
        n = len(self.visible()); self.cur = max(0, min(self.cur, n - 1)) if n else 0
    def _range(self):
        if self.anchor is None: return
        v = self.visible(); a, b = sorted((self.anchor, self.cur))
        self.checked = self.base | {v[j] for j in range(a, b + 1) if j < len(v)}
    def move(self, d): self.cur += d; self._clamp(); self._range()

    def handle(self, k, page):
        """Returns 'enter', 'back' or None."""
        if isinstance(k, tuple): return self._mouse(k)
        n = len(self.visible())
        if k == 'up': self.move(-1)
        elif k == 'down': self.move(1)
        elif k == 'pgup': self.move(-page)
        elif k == 'pgdn': self.move(page)
        elif k == 'home': self.move(-n)
        elif k == 'end': self.move(n)
        elif self.typing:
            before = self.query
            if k == 'enter': self.typing = False
            elif k in ('esc', 'ctrl-c'): self.typing, self.query = False, ''
            elif k == 'backspace': self.query = self.query[:-1]
            elif k == 'ctrl-u': self.query = ''
            elif len(k) == 1 and (k.isprintable() or k in ZERO_KEEP): self.query += k
            if self.query != before: self.cur = self.top = 0
        else:
            k = latin(k)
            if k in ('esc', 'ctrl-c', 'left', 'q'):
                if self.anchor is not None: self.checked, self.anchor = set(self.base), None
                elif self.query: self.query = ''; self.cur = self.top = 0
                else: return 'back'
            elif k in ('enter',) or (k == 'right' and not self.multi): return 'enter'
            elif k == 'k': self.move(-1)
            elif k == 'j': self.move(1)
            elif k == '/': self.typing = True
            elif self.multi: self._multi_key(k)
        return None

    def _multi_key(self, k):
        v = self.visible(); sv = set(v)
        if k == ' ' and v:
            if self.anchor is not None: self.anchor = None
            else: self.checked ^= {v[self.cur]}; self.move(1)
        elif k == 'a': self.checked = self.checked - sv if sv <= self.checked else self.checked | sv
        elif k == 'i': self.checked ^= sv
        elif k == 'c': self.checked -= sv
        elif k == 'v' and v:
            if self.anchor is None: self.anchor, self.base = self.cur, set(self.checked); self._range()
            else: self.anchor = None

    def _mouse(self, ev):
        _, y, x, act = ev
        if act in ('wheelup', 'wheeldown'): self.move(-3 if act == 'wheelup' else 3); return None
        if not self.geom: return None
        y0, x0, h, w = self.geom
        if not (y0 <= y < y0 + h and x0 <= x < x0 + w): return None
        j, v = self.top + (y - y0), self.visible()
        if j >= len(v): return None
        self.cur = j; self._range()
        if act == 'double': return 'enter'
        if self.multi: self.checked ^= {v[j]}
        return None

    def draw(self, ui, top, left, height, width, detail=None, empty='Nothing here.'):
        c, g = ui.c, ui.g; vis = self.visible(); n = len(vis); self._clamp()
        dw = min(46, width // 3) if detail and width >= 100 else 0
        lw = width - (dw + 1 if dw else 0)
        status = f'{n} of {len(self.rows)} {self.noun}' if self.query else f'{len(self.rows)} {self.noun}'
        if self.multi: status += f'   {g["dot"]}   {len(self.checked)} selected'
        used = c.text(top, left, status, 'dim', lw)
        if self.query or self.typing:
            c.text(top, left + used + 3, f'search: {self.query}' + ('_' if self.typing else ''), 'warn', lw - used - 3)
        elif self.anchor is not None:
            c.text(top, left + used + 3, 'RANGE: move to extend, v to finish, Esc to undo', 'warn', lw - used - 3)
        ly, lh = top + 1, height - 1
        if lh < 1: return
        self.top = max(0, min(self.top, max(0, n - lh)))
        if self.cur < self.top: self.top = self.cur
        if self.cur >= self.top + lh: self.top = self.cur - lh + 1
        self.geom = (ly, left, lh, lw)
        if not n:
            c.text(ly, left + 2, f'No match for "{self.query}". Esc clears the search.' if self.query else empty, 'dim', lw - 2)
        scroll = n > lh; tw = lw - (1 if scroll else 0); markw = max((cells(r.mark) for r in self.rows), default=0)
        for r in range(min(lh, max(0, n - self.top))):
            j = self.top + r; idx = vis[j]; row = self.rows[idx]; y = ly + r
            on, chk = j == self.cur, idx in self.checked
            base = 'sel' if on else ('check' if chk else row.style)
            c.fill(y, left, tw, base); x = left
            c.text(y, x, g['cursor'] if on else ' ', base); x += 2
            if self.multi: box_ = g['on'] if chk else g['off']; c.text(y, x, box_, base); x += cells(box_) + 1
            if markw:
                if row.mark: c.text(y, x, row.mark, base)
                x += markw + 1                      # same label column for every row
            bar = ListView.BAR if row.frac is not None and tw >= 64 else 0
            xend = left + tw - 1; bx = xend - bar
            tx = bx - (1 if bar else 0) - cells(row.right)
            if row.right and tx > x + 8: c.text(y, tx, row.right, 'sel' if on else 'dim')
            else: tx = xend
            if bar:
                filled = min(bar, max(1 if row.frac > 0 else 0, round(row.frac * bar)))
                c.text(y, bx, g['full'] * filled + g['empty'] * (bar - filled), 'sel' if on else 'accent')
            highlight(c, y, x, row.label, self.query, base, max(1, tx - x - 1))
        if scroll:
            thumb = max(1, lh * lh // n); pos = self.top * (lh - thumb) // max(1, n - lh)
            for r in range(lh): c.text(ly + r, left + lw - 1, g['thumb'] if pos <= r < pos + thumb else g['track'], 'dim')
        if dw:
            for r in range(height): c.text(top + r, left + lw, g['v'], 'border')
            lines = detail(vis[self.cur]) if n else []
            y = top
            for text, style in lines:
                for part in (wrap(text, dw - 2) if text else ['']):
                    if y >= top + height: break
                    c.text(y, left + lw + 2, part, style, dw - 2); y += 1

class Ui:
    def __init__(self, canvas):
        self.c, self.g = canvas, canvas.g
        self.crumbs, self.badges, self.note = [], [], None

    # ── feedback ──
    def say(self, text, level='ok'): self.note = (text, level)
    def key(self, clear=True):
        """Read a key. Dialogs and help overlays pass clear=False so they never swallow the status message."""
        k = self.c.key()
        if clear and k != 'resize' and not (isinstance(k, tuple) and k[3] in ('wheelup', 'wheeldown')): self.note = None
        return k
    @contextmanager
    def at(self, label):
        self.crumbs.append(label)
        try: yield
        finally: self.crumbs.pop()

    # ── frame ──
    def render(self, hint, hints, body):
        """Draw header, hint, body, status line and key bar. Returns False when the terminal is too small."""
        c, g = self.c, self.g; h, w = c.size(); c.clear(); c.cursor(None)
        if h < MIN_H or w < MIN_W:
            msg = f'Terminal too small: {w}x{h}. Please enlarge it to at least {MIN_W}x{MIN_H}. (Esc goes back)'
            for i, line in enumerate(wrap(msg, max(10, w - 2))[:max(1, h)]): c.text(i, 1, line, 'warn')
            c.refresh(); return False
        c.fill(0, 0, w, 'bar')
        badges = [(f' {t} ', s) for t, s in self.badges]; bw = sum(cells(t) + 1 for t, _ in badges)
        trail = f' {g["crumb"]} '.join(['Backup Organizer'] + self.crumbs)
        c.text(0, 1, trail, 'bar', max(10, w - bw - 3))
        x = w - bw - 1
        for t, s in badges: c.text(0, x, t, s); x += cells(t) + 1
        c.text(1, 1, hint, 'normal', w - 2)
        body(2, 1, h - 5, w - 2)
        lines = wrap(f'{g[ICON[self.note[1]]]} {self.note[0]}', w - 4)[:2] if self.note else []
        if len(lines) < 2: c.text(h - 3, 0, g['h'] * w, 'border')
        for i, line in enumerate(lines): c.text(h - 1 - len(lines) + i, 1, line, self.note[1])
        self._footer(hints, h - 1, w)
        c.refresh(); return True

    def _footer(self, hints, y, w):
        items = list(hints)
        if not any(k == '?' for k, _ in items): items.append(('?', 'Help'))
        size = lambda it: cells(it[0]) + 1 + cells(it[1]) + 2
        must = items[-2:] if len(items) > 1 else items; keep = items[:-len(must)]
        while keep and sum(map(size, keep + must)) > w - 2: keep.pop()
        x = 1
        for k, label in keep + must:
            self.c.text(y, x, k, 'key'); x += cells(k) + 1
            self.c.text(y, x, label, 'normal'); x += cells(label) + 2

    # ── list picker ──
    def pick(self, title, rows, hint='', multi=False, start=0, keys=(), hints=None, detail=None, help=None,
             empty='Nothing here.', enter_label='Choose', enter_focused=False, search=False, checked=None, noun='items'):
        """Returns (None, None) for Back, ('enter', row index | set of indexes), or (action key, focused row index)."""
        lv = ListView(rows, multi, start, search, noun); lv.checked = set(checked or ())
        with self.at(title) if title else self.at_none():
            while True:
                def body(top, left, h, w): lv.draw(self, top, left, h, w, detail, empty)
                ok = self.render(hint, hints if hints is not None else self._list_hints(lv, enter_label, enter_focused), body)
                k = self.key()
                if k == 'resize': continue
                if not ok:
                    if k in ('esc', 'ctrl-c', 'q'): return None, None
                    continue
                if not lv.typing and k == '?': self.show_help(title or 'Help', (help or []) + LIST_HELP(multi)); continue
                if not lv.typing and isinstance(k, str) and latin(k) in keys: return latin(k), lv.focused()
                r = lv.handle(k, max(1, lv.geom[2] - 1) if lv.geom else 5)
                if r == 'back': return None, None
                if r == 'enter':
                    if not multi: 
                        if lv.focused() is not None: return 'enter', lv.focused()
                    elif lv.checked: return 'enter', set(lv.checked)
                    elif enter_focused and lv.focused() is not None: return 'enter', {lv.focused()}
                    else: self.say('Select at least one item first: move with the arrows and press Space.', 'warn')
    @contextmanager
    def at_none(self): yield

    def _list_hints(self, lv, enter_label, enter_focused):
        g = self.g; hs = [(f'{g["up"]}{g["down"]}', 'Move')]
        if lv.typing: return [('Type', 'to filter'), ('Enter', 'Keep'), ('Esc', 'Clear')]
        if lv.multi:
            hs += [('Space', 'Select'), ('a', 'All'), ('v', 'Range')]
            n = len(lv.checked)
            hs.append(('Enter', f'{enter_label} {n}' if n else (f'{enter_label} highlighted' if enter_focused else enter_label)))
        else: hs.append(('Enter', enter_label))
        return hs + [('/', 'Search'), ('Esc', 'Back')]

    # ── dialogs ──
    def dialog(self, title, lines, buttons, default=0, danger=()):
        """Modal question drawn over the current screen. Returns the button index, or None for Esc."""
        c = self.c; sel = default
        while True:
            h, w = c.size(); bw = min(max(52, sum(cells(b) + 6 for b in buttons) + 4), max(20, w - 4))
            wrapped = []
            for ln in lines: wrapped += wrap(ln, bw - 4) if ln else ['']
            wrapped = wrapped[:max(1, h - 9)]
            bh = len(wrapped) + 6; y, x = max(0, (h - bh) // 2), max(0, (w - bw) // 2)
            box(c, y, x, bh, bw, title, 'accent')
            for i, ln in enumerate(wrapped): c.text(y + 2 + i, x + 2, ln, 'normal', bw - 4)
            labels = [f' {b} ' for b in buttons]; total = sum(cells(t) + 2 for t in labels) + 2 * (len(labels) - 1)
            bx = x + max(2, (bw - total) // 2)
            for i, t in enumerate(labels):
                style = ('badge_err' if i in danger else 'sel') if i == sel else 'normal'
                c.text(y + bh - 2, bx, f'[{t}]', style); bx += cells(t) + 4
            c.refresh(); k = self.key(clear=False)
            if k == 'resize': c.clear(); continue
            if k in ('left', 'btab', 'h'): sel = (sel - 1) % len(buttons)
            elif k in ('right', 'tab', 'l'): sel = (sel + 1) % len(buttons)
            elif k == 'enter': return sel
            elif k in ('esc', 'ctrl-c'): return None
            elif isinstance(k, str) and k.isdigit() and 1 <= int(k) <= len(buttons): return int(k) - 1

    def busy(self, text):
        c = self.c; h, w = c.size(); bw = min(max(40, cells(text) + 6), w - 2)
        box(c, max(0, h // 2 - 2), max(0, (w - bw) // 2), 5, bw, 'Working', 'accent')
        c.text(h // 2, max(0, (w - bw) // 2) + 3, text, 'normal', bw - 6); c.refresh()

    def show_help(self, title, lines):
        """Scrollable help. Lines: '# Heading', plain paragraph, or (key, explanation)."""
        c = self.c; off = 0; KEYW = 13
        while True:
            h, w = c.size(); bw = min(86, w - 4); bh = h - 4; inner = bw - 4; out = []   # out: (kind, key, text)
            for ln in lines:
                if isinstance(ln, tuple):
                    parts = wrap(ln[1], inner - KEYW)
                    out += [('kv', ln[0], parts[0])] + [('kv', '', p) for p in parts[1:]]
                elif ln.startswith('#'): out += [('p', '', ''), ('h', '', ln[1:].strip())]
                else: out += [('p', '', p) for p in (wrap(ln, inner) if ln else [''])]
            room = bh - 4; off = max(0, min(off, max(0, len(out) - room)))
            y, x = max(0, (h - bh) // 2), max(0, (w - bw) // 2)
            box(c, y, x, bh, bw, f'Help: {title}', 'accent')
            for i, (kind, key, text) in enumerate(out[off:off + room]):
                row = y + 2 + i
                if kind == 'h': c.text(row, x + 2, text, 'accent')
                elif kind == 'p': c.text(row, x + 2, text, 'normal', inner)
                else:
                    if key: c.text(row, x + 2, key, 'key', KEYW - 1)
                    c.text(row, x + 2 + KEYW, text, 'normal', inner - KEYW)
            more = '   (Up/Down scrolls)' if len(out) > room else ''
            c.text(y + bh - 2, x + 2, f'Esc or Enter closes{more}', 'dim', inner); c.refresh()
            k = self.key(clear=False)
            if k == 'resize': c.clear(); continue
            if k in ('esc', 'enter', 'q', '?', 'ctrl-c'): return
            off += {'up': -1, 'down': 1, 'pgup': -room, 'pgdn': room, 'home': -10**6, 'end': 10**6}.get(k, 0)

    # ── text input ──
    def ask(self, title, hint, default='', validate=None, info=None, max_len=80, label='', require=None):
        """Single-line editor with live validation. Returns text, '' (empty Enter) or None (Esc)."""
        text, pos, off = default, len(default), 0
        with self.at(title):
            while True:
                err = validate(text) if validate else ''
                note = info(text) if info and not err else ''
                geom = {}
                def body(top, left, h, w):
                    bw = min(w - 2, 72); inner = bw - 4
                    nonlocal off
                    if pos < off: off = pos
                    while cells(text[off:pos]) > inner - 1: off += 1
                    if label: self.c.text(top + 1, left + 1, label, 'bold')
                    by = top + 2; box(self.c, by, left, 3, bw, '', 'accent' if not err else 'err')
                    self.c.text(by + 1, left + 2, text[off:], 'normal', inner)
                    self.c.text(by + 3, left + bw - 8, f'{len(text)}/{max_len}', 'dim')
                    if err: self.c.text(by + 3, left + 1, f'{self.g["err"]} {err}', 'err', bw - 10)
                    elif note: self.c.text(by + 3, left + 1, f'{self.g["info"]} {note}', 'info', bw - 10)
                    geom['cur'] = (by + 1, left + 2 + cells(text[off:pos]))
                self.render(hint, [('Enter', 'Accept'), ('Ctrl+U', 'Clear'), ('Esc', 'Cancel')], body)
                if 'cur' in geom: self.c.cursor(*geom['cur']); self.c.refresh()
                k = self.key()
                if k in ('resize', 'other') or isinstance(k, tuple): continue
                if k in ('esc', 'ctrl-c'): return None
                if k == 'enter':
                    if err: self.say(err, 'warn'); continue
                    if require and text.strip() != require: self.say(f'Type {require} to continue, or press Esc to cancel.', 'warn'); continue
                    return text.strip()
                if k == 'left': pos = max(0, pos - 1)
                elif k == 'right': pos = min(len(text), pos + 1)
                elif k in ('home', 'ctrl-a'): pos = 0
                elif k in ('end', 'ctrl-e'): pos = len(text)
                elif k == 'backspace' and pos: text = text[:pos - 1] + text[pos:]; pos -= 1
                elif k == 'delete': text = text[:pos] + text[pos + 1:]
                elif k == 'ctrl-u': text, pos = text[pos:], 0
                elif k == 'ctrl-k': text = text[:pos]
                elif k == 'ctrl-w':
                    j = len(text[:pos].rstrip()); j = text.rfind(' ', 0, j) + 1; text, pos = text[:j] + text[pos:], j
                elif len(k) == 1 and (k.isprintable() or k in ZERO_KEEP) and len(text) < max_len: text = text[:pos] + k + text[pos:]; pos += 1

def LIST_HELP(multi):
    h = ['# Moving around', ('Up/Down', 'Move one row. PageUp/PageDown, Home and End jump further.'),
         ('Mouse', 'Click a row; double-click opens it; the wheel scrolls.'),
         ('/', 'Search: type to filter the list instantly. Enter keeps the filter, Esc clears it.'),
         ('Esc', 'Go back one step. Nothing is ever lost by pressing Esc.')]
    if multi: h += ['# Selecting several items', ('Space', 'Tick or untick the highlighted row.'),
                    ('a / i / c', 'Tick all shown rows / invert ticks / clear ticks. They only touch rows that match the search.'),
                    ('v', 'Range mode: move to extend the selection, press v to finish, Esc to cancel.')]
    return h
