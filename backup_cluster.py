#!/usr/bin/env python3
"""Conservative, registry-backed top-level backup organizer.

Scans only direct children of a user-configured backup folder. Never opens files
or descends into folders. Uses deterministic filename/type rules and confirmed
user decisions. Today's backup is preview-only; older backups can be organized
transactionally with full rollback on failure.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import sqlite3
import stat
import sys
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import backup_config as config

BACKUP_RE = re.compile(r'^d-\((\d{4}-\d{2}-\d{2})\)$')
PLAN_VERSION = 3
MIN_PROJECT_ITEMS = 3
MIN_PREFIX_LEN = 3
MIN_IDENT_LEN = 3
PROTECTED_STATUSES = {'completed', 'in_progress', 'recovery_required'}
DECIDED_SOURCES = {'decided', 'manual', 'strong-rule'}


def backup_root() -> Path:
    return config.backup_root()


def registry_dir() -> Path:
    return backup_root() / '.cluster-registry'


def db_path() -> Path:
    return registry_dir() / 'registry-v2.sqlite3'


@dataclass(frozen=True)
class Item:
    name: str
    kind: str
    path: Path
    identity: tuple[int, int, int]
    size: int
    mtime_ns: int


def normalized(s):
    return ' '.join(s.casefold().split())


def safe_name(s):
    s = re.sub(r'[\\/:\0]', '-', s).strip().strip('.')
    s = re.sub(r'\s+', ' ', s)
    if not s or s in {'.', '..'} or s.casefold() == '.cluster-registry':
        raise ValueError('Invalid or reserved cluster name.')
    return s[:80]


def backup_date(path):
    m = BACKUP_RE.fullmatch(path.name)
    if not m:
        raise ValueError('Backup folder must use d-(YYYY-MM-DD).')
    return date.fromisoformat(m.group(1))


def kind_of(path):
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return 'SYMLINK'
    if stat.S_ISDIR(mode):
        return 'FOLDER'
    if stat.S_ISREG(mode):
        return 'FILE'
    return 'OTHER'


def identity(path):
    s = path.lstat()
    return (s.st_dev, s.st_ino, stat.S_IFMT(s.st_mode))


def scan_top_level(backup):
    found = []
    with os.scandir(backup) as entries:
        for e in entries:
            if e.name in {'Clusters', '.cluster-registry'} or e.name.startswith('Clusters-'):
                continue
            p = Path(e.path)
            s = p.lstat()
            k = kind_of(p)
            if k == 'OTHER':
                raise RuntimeError(f'Unsupported entry: {e.name!r}')
            found.append(Item(e.name, k, p, (s.st_dev, s.st_ino, stat.S_IFMT(s.st_mode)), s.st_size, s.st_mtime_ns))
    return sorted(found, key=lambda x: (x.name.casefold(), x.name))


def signature(items):
    raw = '\n'.join(f'{x.name}\0{x.kind}\0{x.identity}\0{x.size}\0{x.mtime_ns}' for x in items)
    return hashlib.sha256(raw.encode('utf-8', 'surrogatepass')).hexdigest()


def list_backups():
    root = backup_root()
    if config.require_mount() and not config.drive_ready(root):
        raise FileNotFoundError(f'Backup drive not mounted or unavailable: {root}')
    if not root.is_dir():
        return []
    out = []
    with os.scandir(root) as entries:
        for e in entries:
            if BACKUP_RE.fullmatch(e.name) and e.is_dir(follow_symlinks=False):
                out.append(Path(e.path))
    return sorted(out, key=lambda p: p.name, reverse=True)


def prefix_matches(key, prefix):
    if not key.startswith(prefix):
        return False
    if len(key) == len(prefix) or not prefix[-1].isalnum():
        return True
    return not key[len(prefix)].isalnum()


class Registry:
    def __init__(self):
        registry_dir().mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(db_path())
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS clusters(id TEXT PRIMARY KEY,name TEXT NOT NULL,normalized_name TEXT NOT NULL,is_others INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS examples(name_norm TEXT NOT NULL,kind TEXT NOT NULL,cluster_id TEXT NOT NULL REFERENCES clusters(id),source_backup TEXT NOT NULL,approved_at TEXT NOT NULL,PRIMARY KEY(name_norm,kind));
        CREATE TABLE IF NOT EXISTS prefix_rules(id INTEGER PRIMARY KEY AUTOINCREMENT,prefix_norm TEXT NOT NULL,cluster_id TEXT NOT NULL REFERENCES clusters(id),enabled INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL,UNIQUE(prefix_norm,cluster_id));
        CREATE TABLE IF NOT EXISTS backups(backup_name TEXT PRIMARY KEY,backup_path TEXT NOT NULL,backup_date TEXT NOT NULL,signature TEXT NOT NULL,status TEXT NOT NULL,mode TEXT NOT NULL,container TEXT,updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS assignments(backup_name TEXT NOT NULL REFERENCES backups(backup_name) ON DELETE CASCADE,item_name TEXT NOT NULL,item_kind TEXT NOT NULL,item_identity TEXT NOT NULL,cluster_id TEXT NOT NULL REFERENCES clusters(id),source TEXT NOT NULL,PRIMARY KEY(backup_name,item_name));
        ''')
        self._migrate()
        self.db.commit()
        self.review_id = self.ensure('Needs Review')
        self.standalone_id = self.ensure('Standalone Items')

    def _migrate(self):
        cols = {r['name'] for r in self.db.execute('PRAGMA table_info(backups)')}
        if 'plan_version' not in cols:
            self.db.execute('ALTER TABLE backups ADD COLUMN plan_version INTEGER NOT NULL DEFAULT 0')

    def close(self):
        self.db.close()

    def ensure(self, name):
        norm = normalized(name)
        row = self.db.execute('SELECT id FROM clusters WHERE normalized_name=?', (norm,)).fetchone()
        if row:
            return row['id']
        cid = str(uuid.uuid4())
        now = datetime.now().isoformat(timespec='seconds')
        self.db.execute('INSERT INTO clusters VALUES(?,?,?,?,?,?)', (cid, name, norm, 0, now, now))
        self.db.commit()
        return cid

    def examples(self):
        return self.db.execute('SELECT e.name_norm,e.kind,e.cluster_id,c.name FROM examples e JOIN clusters c ON c.id=e.cluster_id').fetchall()

    def rules(self):
        return self.db.execute('SELECT prefix_norm,cluster_id FROM prefix_rules WHERE enabled=1 ORDER BY length(prefix_norm) DESC,prefix_norm').fetchall()

    def get_name(self, cid):
        r = self.db.execute('SELECT name FROM clusters WHERE id=?', (cid,)).fetchone()
        return r['name'] if r else 'Unknown'

    def add_prefix_rule(self, prefix_norm, cid):
        if len(prefix_norm) < MIN_PREFIX_LEN:
            raise ValueError(f'Prefix must have at least {MIN_PREFIX_LEN} characters.')
        if cid in {self.review_id, self.standalone_id}:
            raise ValueError('Rules cannot target Needs Review or Standalone Items.')
        row = self.db.execute('SELECT cluster_id FROM prefix_rules WHERE prefix_norm=?', (prefix_norm,)).fetchone()
        if row and row['cluster_id'] != cid:
            raise ValueError(f'Prefix is already mapped to "{self.get_name(row["cluster_id"])}".')
        if row:
            return
        with self.db:
            self.db.execute('INSERT INTO prefix_rules(prefix_norm,cluster_id,enabled,created_at) VALUES(?,?,1,?)',
                            (prefix_norm, cid, datetime.now().isoformat(timespec='seconds')))

    def save(self, backup, items, groups, decided, mode):
        now = datetime.now().isoformat(timespec='seconds')
        sig = signature(items)
        row = self.db.execute('SELECT status FROM backups WHERE backup_name=?', (backup.name,)).fetchone()
        if row and row['status'] in PROTECTED_STATUSES:
            raise RuntimeError(f'Backup is {row["status"]}; refusing to overwrite its record.')
        with self.db:
            self.db.execute(
                '''INSERT INTO backups(backup_name,backup_path,backup_date,signature,status,mode,container,updated_at,plan_version)
                   VALUES(?,?,?,?,?,?,NULL,?,?)
                   ON CONFLICT(backup_name) DO UPDATE SET
                       signature=excluded.signature,status=excluded.status,mode=excluded.mode,
                       updated_at=excluded.updated_at,plan_version=excluded.plan_version''',
                (backup.name, str(backup), backup_date(backup).isoformat(), sig, 'reviewed', mode, now, PLAN_VERSION))
            self.db.execute('DELETE FROM assignments WHERE backup_name=?', (backup.name,))
            for cid, idxs, src in groups:
                for i in idxs:
                    x = items[i]
                    is_decided = i in decided
                    self.db.execute('INSERT INTO assignments VALUES(?,?,?,?,?,?)',
                                    (backup.name, x.name, x.kind, json.dumps(x.identity), cid, 'decided' if is_decided else src))
                    if is_decided and cid not in {self.review_id, self.standalone_id}:
                        self.db.execute(
                            '''INSERT INTO examples VALUES(?,?,?,?,?)
                               ON CONFLICT(name_norm,kind) DO UPDATE SET
                                   cluster_id=excluded.cluster_id,source_backup=excluded.source_backup,
                                   approved_at=excluded.approved_at''',
                            (normalized(x.name), x.kind, cid, backup.name, now))

    def load(self, backup, items):
        row = self.db.execute('SELECT * FROM backups WHERE backup_name=?', (backup.name,)).fetchone()
        if not row or row['signature'] != signature(items) or row['status'] in PROTECTED_STATUSES:
            return None
        if row['plan_version'] != PLAN_VERSION:
            return None
        rows = self.db.execute('SELECT * FROM assignments WHERE backup_name=?', (backup.name,)).fetchall()
        if len(rows) != len(items):
            return None
        idx = {x.name: i for i, x in enumerate(items)}
        groups = defaultdict(list)
        decided = set()
        try:
            for r in rows:
                i = idx[r['item_name']]
                groups[r['cluster_id']].append(i)
                if r['source'] in DECIDED_SOURCES:
                    decided.add(i)
        except KeyError:
            return None
        return [(cid, sorted(ids), 'restored') for cid, ids in groups.items()], decided

    def rename_clusters(self, renames):
        if not renames:
            return
        if {self.review_id, self.standalone_id} & set(renames):
            raise ValueError('System clusters cannot be renamed.')
        final = {r['id']: r['normalized_name'] for r in self.db.execute('SELECT id,normalized_name FROM clusters')}
        final.update({c: normalized(n) for c, n in renames.items()})
        counts = Counter(final.values())
        if any(counts[final[c]] > 1 for c in renames):
            raise ValueError('A cluster with that name already exists.')
        now = datetime.now().isoformat(timespec='seconds')
        with self.db:
            for c, n in renames.items():
                self.db.execute('UPDATE clusters SET name=?,normalized_name=?,updated_at=? WHERE id=?',
                                (n, normalized(n), now, c))

    def status(self, backup, status, container=None):
        self.db.execute('UPDATE backups SET status=?,container=?,updated_at=? WHERE backup_name=?',
                        (status, str(container) if container else None, datetime.now().isoformat(timespec='seconds'), backup.name))
        self.db.commit()


EXT_GROUPS = {
    'image': 'Images & Graphics', 'video': 'Video & Media', 'audio': 'Audio & Media', 'archive': 'Archives',
    'document': 'Documents', 'code': 'Development Files', 'font': 'Fonts', 'package': 'Application Packages',
    'design': 'Design Resources', 'data': 'Data Files', 'script': 'Scripts', 'patch': 'Patches', 'disk': 'Disk Images',
}
EXTENSIONS = {
    'image': {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.ico', '.bmp', '.tif', '.tiff'},
    'video': {'.mp4', '.mkv', '.mov', '.avi', '.webm'},
    'audio': {'.mp3', '.wav', '.flac', '.ogg', '.m4a'},
    'archive': {'.zip', '.7z', '.rar', '.tar', '.gz', '.bz2', '.xz'},
    'document': {'.pdf', '.md', '.txt', '.doc', '.docx', '.odt', '.rtf', '.ppt', '.pptx', '.xls', '.xlsx'},
    'script': {'.sh', '.bash', '.zsh', '.py'},
    'patch': {'.patch', '.diff'},
    'disk': {'.iso', '.img'},
    'code': {'.js', '.jsx', '.ts', '.tsx', '.cpp', '.c', '.h', '.hpp', '.rs', '.go', '.html', '.css', '.json', '.toml', '.yaml', '.yml'},
    'font': {'.ttf', '.otf', '.woff', '.woff2'},
    'package': {'.appimage', '.rpm', '.deb', '.flatpakref', '.exe', '.msi'},
    'design': {'.fig', '.sketch', '.xcf', '.psd', '.ai'},
    'themes': {'.attheme'},
    'data': {'.csv', '.db', '.sqlite', '.sqlite3'},
}
GENERIC = {
    'studio', 'project', 'projects', 'app', 'apps', 'application', 'applications', 'archive', 'archives',
    'file', 'files', 'folder', 'folders', 'source', 'sources', 'src', 'code', 'package', 'packages',
    'bundle', 'release', 'build', 'builds', 'template', 'templates', 'sample', 'demo', 'test', 'tests',
    'doc', 'docs', 'documentation', 'frontend', 'backend', 'export', 'image', 'images', 'img', 'photo',
    'preview', 'assets', 'asset', 'logo', 'icon', 'wallpaper', 'version', 'zip', 'patch', 'patches',
    'diff', 'tab', 'tabs', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten',
    'the', 'and', 'for', 'with', 'from', 'copy', 'final', 'new', 'old', 'updated', 'update', 'fixed',
    'fix', 'fixes', 'followup', 'latest', 'complete', 'completed', 'backup', 'download', 'downloads',
    'temp', 'tmp', 'v', 'blue', 'wave', 'dark', 'light', 'futuristic', 'glossy', 'tech', 'palette',
}
VISUAL_WORDS = ('wallpaper', 'logo', 'icon', 'banner', 'mockup', 'background')
VISUAL_CATS = {'image', 'design', 'video', 'audio'}
EXT_RE = re.compile(r'\.[A-Za-z][A-Za-z0-9]{0,7}$')
TOKEN_RE = re.compile(r'[^\W_]{2,}')
TRAILING_NUM_RE = re.compile(r'([^\W\d_]{4,})\d+')
NOISE_RE = re.compile(r'(?:(?:v|r|rc)?\d+[a-z]{0,2}|(?=.*\d)[0-9a-f]{12,})')


def split_ext(name, kind):
    if kind == 'FOLDER':
        return name, ''
    m = EXT_RE.search(name)
    if not m or m.start() == 0:
        return name, ''
    return name[:m.start()], m.group(0).casefold()


def ext_category(item):
    if item.kind == 'FOLDER':
        return 'folder'
    if item.kind == 'SYMLINK':
        return 'symlink'
    ext = split_ext(item.name, item.kind)[1]
    for group, exts in EXTENSIONS.items():
        if ext in exts:
            return group
    return 'unknown'


def tokens(name, kind='FILE'):
    stem = split_ext(name, kind)[0].casefold()
    out = []
    for t in TOKEN_RE.findall(stem):
        if NOISE_RE.fullmatch(t):
            continue
        m = TRAILING_NUM_RE.fullmatch(t)
        if m:
            t = m.group(1)
        if t not in GENERIC:
            out.append(t)
    return out


def ident_tokens(item):
    return [t for t in tokens(item.name, item.kind) if len(t) >= MIN_IDENT_LEN]


def is_descriptive_title(item, cat):
    return cat in VISUAL_CATS and len(split_ext(item.name, item.kind)[0].split()) >= 3


COPY_RE = re.compile(r'\s*\(\d+\)$')


def base_key(item):
    return normalized(COPY_RE.sub('', split_ext(item.name, item.kind)[0]))


CONTENT_LABELS = (
    ({'image', 'design'}, 'Design Assets'),
    ({'document'}, 'Documents'),
    ({'script', 'code'}, 'Scripts'),
    ({'patch'}, 'Patches'),
    ({'archive'}, 'Archives'),
    ({'themes'}, 'Themes'),
    ({'package'}, 'Applications'),
    ({'video', 'audio'}, 'Media'),
)


def content_label(cats):
    for allowed, label in CONTENT_LABELS:
        if cats and cats <= allowed:
            return label
    return 'Project Files'


def project_label(token, cats):
    return f'{token.capitalize()} - {content_label(cats)}'


def family_label(item, cat):
    if cat == 'image' and any(w in item.name.casefold() for w in VISUAL_WORDS):
        return 'Graphics & Visual Assets'
    if cat == 'themes':
        return 'Themes & Appearance'
    if cat in EXT_GROUPS and cat != 'code':
        return EXT_GROUPS[cat]
    return None


def classify(items, reg):
    examples = {(r['name_norm'], r['kind']): r['cluster_id'] for r in reg.examples()}
    rules = reg.rules()
    result = defaultdict(list)
    src = {}
    decided = set()
    pending = []

    for i, x in enumerate(items):
        key = normalized(x.name)
        cid = examples.get((key, x.kind))
        if cid is None:
            cid = next((r['cluster_id'] for r in rules if prefix_matches(key, r['prefix_norm'])), None)
        if cid:
            result[cid].append(i)
            src[cid] = 'decided'
            decided.add(i)
        else:
            pending.append(i)

    cats = {i: ext_category(items[i]) for i in pending}
    idents = {i: ident_tokens(items[i]) for i in pending}
    desc = {i: is_descriptive_title(items[i], cats[i]) for i in pending}
    leads = Counter(idents[i][0] for i in pending if idents[i] and not desc[i])
    project_tokens = {t for t, n in leads.items() if n >= MIN_PROJECT_ITEMS}

    bases = defaultdict(list)
    for i in pending:
        if not desc[i] and cats[i] != 'patch':
            bases[base_key(items[i])].append(i)
    strong_tokens = set(project_tokens)
    project_tokens |= {idents[ids[0]][0] for ids in bases.values() if len(ids) >= 2 and idents[ids[0]]}

    projects = defaultdict(list)
    families = defaultdict(list)
    uncertain = []

    for i in pending:
        hits = set(idents[i]) & project_tokens
        if len(hits) > 1 and len(hits & strong_tokens) == 1:
            hits &= strong_tokens
        if len(hits) > 1:
            uncertain.append(i)
            continue
        if hits:
            projects[hits.pop()].append(i)
            continue
        label = family_label(items[i], cats[i])
        if label:
            families[label].append(i)
        else:
            uncertain.append(i)

    def place(label, idxs):
        cid = reg.ensure(label)
        result[cid].extend(idxs)
        src.setdefault(cid, 'suggested')

    for token, idxs in projects.items():
        if len(idxs) < 2:
            uncertain.extend(idxs)
        else:
            place(project_label(token, {cats[i] for i in idxs}), idxs)
    for label, idxs in families.items():
        if len(idxs) < 2:
            uncertain.extend(idxs)
        else:
            place(label, idxs)

    for i in uncertain:
        x = items[i]
        if len(tokens(x.name, x.kind)) <= 1 and cats[i] == 'unknown':
            result[reg.standalone_id].append(i)
        else:
            result[reg.review_id].append(i)

    groups = [(cid, sorted(idxs), src.get(cid, 'review')) for cid, idxs in result.items() if idxs]
    return ordered(groups, reg), decided


def validate(items, groups):
    flat = [i for _, xs, _ in groups for i in xs]
    if sorted(flat) != list(range(len(items))) or len(flat) != len(set(flat)):
        raise RuntimeError('Invalid plan: every item must appear exactly once.')


def ordered(groups, reg):
    return sorted(groups, key=lambda g: (reg.get_name(g[0]) in {'Needs Review', 'Standalone Items'}, reg.get_name(g[0]).casefold()))


def transactional_move(backup, items, groups, reg):
    if (backup / 'Clusters').exists() or (backup / 'Clusters').is_symlink():
        raise FileExistsError('Clusters/ already exists; refusing to overwrite.')
    if signature(scan_top_level(backup)) != signature(items):
        raise RuntimeError('Backup changed during review.')
    folders = {}
    used = set()
    for cid, idxs, _ in groups:
        name = safe_name(reg.get_name(cid))
        key = name.casefold()
        if key in used:
            raise ValueError('Duplicate cluster folder names.')
        used.add(key)
        folders[cid] = name
    root = backup / 'Clusters'
    created = []
    moved = []
    try:
        root.mkdir()
        created.append(root)
        for name in folders.values():
            p = root / name
            p.mkdir()
            created.append(p)
        for cid, idxs, _ in groups:
            for i in idxs:
                x = items[i]
                src = backup / x.name
                dst = root / folders[cid] / x.name
                if identity(src) != x.identity:
                    raise RuntimeError(f'Source changed: {x.name}')
                if dst.exists() or dst.is_symlink():
                    raise FileExistsError(str(dst))
                os.rename(src, dst)
                moved.append((src, dst, x.identity))
                if identity(dst) != x.identity:
                    raise RuntimeError(f'Identity check failed: {x.name}')
        for src, dst, ident in moved:
            if src.exists() or src.is_symlink() or identity(dst) != ident:
                raise RuntimeError(f'Post-move verification failed: {dst.name}')
        manifest = {
            'backup': backup.name,
            'organized_at': datetime.now().isoformat(timespec='seconds'),
            'verification': 'device+inode+type',
            'groups': {folders[cid]: [items[i].name for i in ids] for cid, ids, _ in groups},
        }
        tmp = root / '.cluster-manifest.tmp'
        tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, root / '.cluster-manifest.json')
        return root, len(moved)
    except BaseException as exc:
        failures = []
        for src, dst, ident in reversed(moved):
            try:
                if dst.exists() or dst.is_symlink():
                    if src.exists() or src.is_symlink():
                        raise FileExistsError(str(src))
                    os.rename(dst, src)
                    if identity(src) != ident:
                        raise RuntimeError('rollback identity mismatch')
            except Exception as e:
                failures.append(f'{dst.name}: {e}')
        for p in reversed(created):
            try:
                p.rmdir()
            except OSError:
                pass
        if failures:
            raise RuntimeError(f'{exc}; rollback incomplete: {failures}') from exc
        raise


def preflight(backup, items, names):
    if backup_date(backup) >= date.today():
        raise RuntimeError('Only backups older than today can be organized.')
    if os.path.lexists(backup / 'Clusters'):
        raise FileExistsError('Clusters/ already exists; refusing to overwrite.')
    if signature(scan_top_level(backup)) != signature(items):
        raise RuntimeError('Backup changed during review.')
    seen = {}
    for name in names:
        folder = safe_name(name)
        key = folder.casefold()
        if key in seen:
            raise ValueError(f'"{seen[key]}" and "{name}" would use the same folder name.')
        if len(folder.encode('utf-8')) > 255:
            raise ValueError(f'Cluster name is too long for a folder: {name}')
        seen[key] = name


def untouched(backup, items):
    try:
        return not os.path.lexists(backup / 'Clusters') and all(identity(backup / x.name) == x.identity for x in items)
    except OSError:
        return False


def commit(backup, items, groups, decided, reg):
    validate(items, groups)
    preflight(backup, items, [reg.get_name(c) for c, _, _ in groups])
    reg.save(backup, items, groups, decided, 'commit')
    reg.status(backup, 'in_progress')
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        root, count = transactional_move(backup, items, groups, reg)
    except BaseException:
        reg.status(backup, 'reviewed' if untouched(backup, items) else 'recovery_required')
        raise
    finally:
        signal.signal(signal.SIGINT, previous)
    reg.status(backup, 'completed', root)
    return root, count


def main():
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print('Please run in an interactive terminal.')
        return 1
    try:
        config.ensure_ready()
    except KeyboardInterrupt:
        print('\nSetup cancelled.')
        return 1
    try:
        list_backups()
    except OSError as e:
        print(e)
        return 1
    import cluster_ui
    try:
        reg = Registry()
    except Exception as e:
        print(f'Registry error: {e}')
        return 1
    try:
        cluster_ui.run(sys.modules[__name__], reg)
        return 0
    except KeyboardInterrupt:
        print('Cancelled.')
        return 130
    except Exception as e:
        print(f'Error: {type(e).__name__}: {e}')
        return 1
    finally:
        reg.close()


if __name__ == '__main__':
    raise SystemExit(main())
