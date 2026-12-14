"""Editable, in-memory plan for one backup. Nothing is written until the user saves or accepts."""
from __future__ import annotations
import json, uuid
from datetime import datetime

class Plan:
    def __init__(self, core, reg, backup, items):
        self.core, self.reg, self.backup, self.items = core, reg, backup, items
        self.restored = False
        self.reset()
        row = self._draft_row()
        if row:
            self._apply(json.loads(row[0])); self.restored = True
        self.undo, self.redo = [], []
        self.saved = self.payload()

    def reset(self):
        """The engine's own suggestion (saved review if unchanged, otherwise classify)."""
        core = self.core
        groups, decided = self.reg.load(self.backup, self.items) or core.classify(self.items, self.reg)
        self.clusters = {cid: set(ids) for cid, ids, _ in groups}
        self.origin = {cid: src for cid, _, src in groups}
        self.decided = set(decided)
        self.names, self.pinned = {}, set()      # pending names; hand-made clusters kept when empty

    # ── queries ──
    def name(self, cid): return self.names.get(cid) or self.reg.get_name(cid)
    def special(self, cid): return cid in (self.reg.review_id, self.reg.standalone_id)
    def order(self): return sorted(self.clusters, key=lambda c: (self.special(c), self.name(c).casefold()))
    def owner(self, i): return next(c for c, ids in self.clusters.items() if i in ids)
    def groups(self): return [(c, sorted(self.clusters[c]), self.origin.get(c, 'suggested')) for c in self.order()]
    def renames(self):
        return {c: n for c, n in self.names.items()
                if c in self.clusters and not c.startswith('new:') and n != self.reg.get_name(c)}
    def _known(self):
        ids = [r['id'] for r in self.reg.db.execute('SELECT id FROM clusters')]
        return {c: self.name(c) for c in ids + list(self.clusters)}
    def _keys(self, name): return self.core.normalized(name), self.core.safe_name(name).casefold()
    def _clashes(self, name, skip=None):
        a, b = self._keys(name)
        return [c for c, n in self._known().items()
                if c != skip and (self.core.normalized(n) == a or self.core.safe_name(n).casefold() == b)]

    def name_error(self, name, skip=None):
        """Same checks as create() (skip=None) and rename() (skip=cluster id), without changing anything.
        Returns '' when the name is usable, otherwise the message those methods would raise."""
        if not name.strip(): return ''
        try: clean = self.core.safe_name(name)
        except ValueError as e: return str(e)
        clashes = self._clashes(clean, skip=skip)
        if skip is None: return 'That cluster already exists.' if any(c in self.clusters for c in clashes) else ''
        return 'Name already used. Use Merge, or choose another name.' if clashes else ''

    # ── history ──
    def _snap(self):
        return ({c: set(s) for c, s in self.clusters.items()}, set(self.decided), dict(self.names), set(self.pinned), dict(self.origin))
    def _edit(self): self.undo.append(self._snap()); self.redo.clear()
    def _step(self, source, target):
        if not source: return False
        target.append(self._snap())
        self.clusters, self.decided, self.names, self.pinned, self.origin = source.pop()
        return True
    def step_back(self): return self._step(self.undo, self.redo)
    def step_forward(self): return self._step(self.redo, self.undo)

    # ── edits ──
    def move(self, ids, dest):
        ids = set(ids); self._edit()
        filled = [c for c, s in self.clusters.items() if s]
        for s in self.clusters.values(): s -= ids
        self.clusters.setdefault(dest, set()).update(ids); self.decided |= ids
        for c in filled:
            if not self.clusters[c] and c not in self.pinned: del self.clusters[c]

    def create(self, name):
        clean = self.core.safe_name(name)
        clashes = self._clashes(clean)
        if any(c in self.clusters for c in clashes): raise ValueError('That cluster already exists.')
        cid = clashes[0] if clashes else 'new:' + uuid.uuid4().hex   # reuse a remembered cluster
        self._edit()
        if cid.startswith('new:'): self.names[cid] = clean
        self.clusters[cid] = set(); self.pinned.add(cid)
        return cid

    def rename(self, cid, name):
        if self.special(cid): raise ValueError('System clusters cannot be renamed.')
        clean = self.core.safe_name(name)
        if self._clashes(clean, skip=cid): raise ValueError('Name already used. Use Merge, or choose another name.')
        self._edit(); self.names[cid] = clean

    def merge(self, source, dest):
        if self.special(source) or source == dest: raise ValueError('This cluster cannot be merged away.')
        self._edit()
        ids = self.clusters.pop(source)
        self.clusters.setdefault(dest, set()).update(ids); self.decided |= ids
        self.pinned.discard(source)

    def delete(self, cid):
        """Removes the cluster from this plan only; its items go to Needs Review."""
        if self.special(cid): raise ValueError('System clusters cannot be deleted.')
        self.merge(cid, self.reg.review_id)
        if not self.clusters[self.reg.review_id]: del self.clusters[self.reg.review_id]

    # ── writing (each call follows an explicit confirmation) ──
    def _remap(self, old, new):
        for state in [(self.clusters, self.decided, self.names, self.pinned, self.origin)] + self.undo + self.redo:
            clusters, _, names, pinned, _ = state
            if old in clusters: clusters.setdefault(new, set()).update(clusters.pop(old))
            names.pop(old, None)
            if old in pinned: pinned.discard(old); pinned.add(new)

    def materialize(self, cid):
        """Give a new cluster its registry id (needed before a prefix rule)."""
        if not cid.startswith('new:'): return cid
        real = self.reg.ensure(self.name(cid))
        if real in self.renames(): raise ValueError('Save or accept the pending rename first.')
        self._remap(cid, real)
        return real

    def publish(self):
        """Apply pending global renames, then register new clusters."""
        renames = self.renames()
        self.reg.rename_clusters(renames)
        for c in renames: self.names.pop(c, None)
        for c in [c for c in self.clusters if c.startswith('new:')]:
            self._remap(c, self.reg.ensure(self.name(c)))
        self.undo.clear(); self.redo.clear()

    # ── drafts: one additive table in the same registry database ──
    def payload(self):
        return {'clusters': [{'id': c, 'items': sorted(self.items[i].name for i in s), 'name': self.names.get(c), 'pinned': c in self.pinned}
                             for c, s in sorted(self.clusters.items())],
                'decided': sorted(self.items[i].name for i in self.decided)}
    def _has_table(self):
        return self.reg.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plan_drafts'").fetchone()
    def _draft_row(self):
        if not self._has_table(): return None
        return self.reg.db.execute('SELECT payload FROM plan_drafts WHERE backup_name=?', (self.backup.name,)).fetchone()
    def _apply(self, data):
        index = {x.name: i for i, x in enumerate(self.items)}
        known = {r['id'] for r in self.reg.db.execute('SELECT id FROM clusters')}
        for entry in data['clusters']:
            cid = entry['id']
            if cid not in known and not (cid.startswith('new:') and entry['name']): continue
            ids = {index[n] for n in entry['items'] if n in index}
            for s in self.clusters.values(): s -= ids
            self.clusters.setdefault(cid, set()).update(ids)
            if entry['name']: self.names[cid] = entry['name']
            if entry['pinned']: self.pinned.add(cid)
        self.decided |= {index[n] for n in data['decided'] if n in index}
        self.clusters = {c: s for c, s in self.clusters.items() if s or c in self.pinned}
    def save_draft(self):
        db = self.reg.db
        db.execute('CREATE TABLE IF NOT EXISTS plan_drafts(backup_name TEXT PRIMARY KEY,payload TEXT NOT NULL,updated_at TEXT NOT NULL)')
        db.execute('INSERT OR REPLACE INTO plan_drafts VALUES(?,?,?)',
                   (self.backup.name, json.dumps(self.payload(), ensure_ascii=False), datetime.now().isoformat(timespec='seconds')))
        db.commit(); self.saved = self.payload()
    def dirty(self): return self.payload() != self.saved
