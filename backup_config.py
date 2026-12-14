"""Cross-platform configuration shared by the backup and cluster tools."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from pathlib import Path

APP_NAME = 'backup-organizer'
BACKUP_DATE_RE = re.compile(r'^d-\((\d{4}-\d{2}-\d{2})\)$')


def config_dir() -> Path:
    if os.name == 'nt':
        base = Path(os.environ.get('APPDATA') or Path.home() / 'AppData' / 'Roaming')
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / APP_NAME


def config_file() -> Path:
    return config_dir() / 'config.json'


def log_dir() -> Path:
    return config_dir() / 'logs'


def _find_downloads_under(root: Path, depth: int = 2) -> Path | None:
    try:
        if not root.is_dir():
            return None
        entries = list(root.iterdir())
    except OSError:
        return None
    for entry in sorted(entries):
        if entry.name.startswith('.'):
            continue
        try:
            if not entry.is_dir():
                continue
        except OSError:
            continue
        if entry.name == 'Downloads':
            return entry
        downloads = entry / 'Downloads'
        try:
            if downloads.is_dir():
                return downloads
        except OSError:
            pass
        if depth > 1:
            found = _find_downloads_under(entry, depth - 1)
            if found is not None:
                return found
    return None


def default_source() -> Path:
    if os.name != 'nt' and sys.platform != 'darwin':
        xdg_file = Path.home() / '.config' / 'user-dirs.dirs'
        try:
            if xdg_file.is_file():
                for line in xdg_file.read_text(encoding='utf-8').splitlines():
                    line = line.strip()
                    if line.startswith('XDG_DOWNLOAD_DIR='):
                        value = line.split('=', 1)[1].strip().strip('"')
                        value = value.replace('$HOME', str(Path.home()))
                        p = Path(value)
                        if p.is_dir():
                            return p
        except (OSError, UnicodeDecodeError):
            pass
    home = Path.home()
    for name in ('Downloads', 'downloads'):
        candidate = home / name
        try:
            if candidate.is_dir():
                return candidate
        except OSError:
            continue
    return home / 'Downloads'


def default_backup_root() -> Path:
    if os.name == 'nt':
        for letter in 'DEFGHIJKLMNOPQRSTUVWXYZ':
            drive = Path(f'{letter}:\\')
            try:
                if not drive.exists():
                    continue
            except OSError:
                continue
            found = _find_downloads_under(drive, depth=1)
            if found is not None:
                return found
        return Path.home() / 'BackupDrive' / 'Downloads'
    if sys.platform == 'darwin':
        found = _find_downloads_under(Path('/Volumes'), depth=3)
        if found is not None:
            return found
        return Path.home() / 'BackupDrive' / 'Downloads'
    for base in ('/mnt', '/media', '/run/media'):
        found = _find_downloads_under(Path(base), depth=3)
        if found is not None:
            return found
    return Path.home() / 'BackupDrive' / 'Downloads'


def load() -> dict:
    data: dict = {}
    path = config_file()
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            pass
    cfg = {'source_folder': None, 'backup_root': None, 'require_mount': None}
    cfg.update(data)
    if cfg['source_folder'] is None:
        cfg['source_folder'] = str(default_source())
    if cfg['backup_root'] is None:
        cfg['backup_root'] = str(default_backup_root())
    cfg['source_folder'] = os.path.expanduser(str(cfg['source_folder']))
    cfg['backup_root'] = os.path.expanduser(str(cfg['backup_root']))
    return cfg


def save(cfg: dict) -> None:
    path = config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding='utf-8')


def _clean_path(raw: str) -> str:
    text = (raw or '').strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        text = text[1:-1].strip()
    if not text:
        return ''
    text = os.path.expanduser(text)
    text = os.path.expandvars(text)
    if os.name == 'nt':
        text = text.replace('/', '\\')
        if len(text) >= 2 and text[1] == ':' and text[0].isalpha():
            text = text[0].upper() + text[1:]
    return text


def _absolute_hint(cleaned: str) -> str:
    if os.name == 'nt':
        return f'Path must start with a drive letter (e.g. C:\\Folder or D:/Folder). You typed: {cleaned}'
    return f'Path must start with / or ~. You typed: {cleaned}'


def _is_under_mount_point(path: Path) -> bool:
    if os.name == 'nt':
        return False
    text = str(path)
    for base in ('/mnt/', '/media/', '/run/media/', '/Volumes/'):
        if text == base.rstrip('/') or text.startswith(base):
            return True
    return False


def _ask_path(prompt: str, default: str, *, must_exist: bool, create: bool) -> str:
    while True:
        print(prompt)
        print(f'  Suggested: {default}')
        raw = input('  Path (Enter accepts the suggested value): ').strip()
        if not raw:
            raw = default
        cleaned = _clean_path(raw)
        if not cleaned:
            print('  ✖ Path is empty. Try again.')
            print()
            continue
        try:
            candidate = Path(cleaned)
            is_abs = candidate.is_absolute()
        except (TypeError, ValueError, OSError) as exc:
            print(f'  ✖ Invalid path: {exc}')
            print()
            continue
        if not is_abs:
            print(f'  ✖ {_absolute_hint(cleaned)}')
            print()
            continue
        try:
            exists = candidate.exists()
        except OSError as exc:
            print(f'  ✖ Cannot access path: {exc}')
            print()
            continue
        if exists:
            try:
                if not candidate.is_dir():
                    print(f'  ✖ Path is not a directory: {candidate}')
                    print()
                    continue
            except OSError as exc:
                print(f'  ✖ Cannot inspect path: {exc}')
                print()
                continue
            if not os.access(candidate, os.R_OK):
                print(f'  ✖ No read permission: {candidate}')
                print()
                continue
            return str(candidate)
        if not create:
            print(f'  ✖ Path does not exist: {candidate}')
            print()
            continue
        if _is_under_mount_point(candidate):
            print(f'  ! {candidate} is under a mount point.')
            print('    Creating it while the drive is not mounted writes to the local disk instead.')
            answer = input('    Create anyway? [y/N]: ').strip().lower()
            if answer not in ('y', 'yes'):
                print()
                continue
        try:
            candidate.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            print(f'  ✖ Cannot create directory: {exc}')
            print()
            continue
        return str(candidate)


def setup_interactive() -> dict:
    cfg = load()
    print()
    print('=== Backup Organizer: first-run setup ===')
    print()
    print('Paths can be typed in any common form. Examples:')
    if os.name == 'nt':
        print('  D:\\Downloads         D:/Downloads         "D:\\My Folder"')
    elif sys.platform == 'darwin':
        print('  /Users/you/Downloads     ~/Downloads     "/Volumes/Drive/Downloads"')
    else:
        print('  /home/you/Downloads     ~/Downloads     "/mnt/Drive/Downloads"')
    print()
    cfg['source_folder'] = _ask_path(
        'Where should backups be read from?',
        cfg['source_folder'],
        must_exist=True,
        create=False,
    )
    print()
    cfg['backup_root'] = _ask_path(
        'Where should dated backups be stored?',
        cfg['backup_root'],
        must_exist=False,
        create=True,
    )
    save(cfg)
    print()
    print('Summary:')
    print(f'  Source folder : {cfg["source_folder"]}')
    print(f'  Backup root   : {cfg["backup_root"]}')
    print()
    print(f'Config saved to: {config_file()}')
    print('To change these later, edit the config file or delete it and re-run.')
    print()
    return cfg


def ensure_ready() -> dict:
    if not config_file().exists():
        return setup_interactive()
    return load()


def source() -> Path:
    return Path(load()['source_folder'])


def backup_root() -> Path:
    return Path(load()['backup_root'])


def require_mount() -> bool:
    cfg = load()
    if cfg.get('require_mount') is not None:
        return bool(cfg['require_mount'])
    if os.name != 'posix':
        return False
    return str(cfg['backup_root']).startswith(('/mnt/', '/media/', '/Volumes/'))


def drive_ready(path: Path) -> bool:
    try:
        p = Path(path)
        if require_mount() and os.name == 'posix':
            node = p if p.exists() else p.parent
            while node != node.parent:
                if os.path.ismount(node):
                    return node != Path('/')
                node = node.parent
            return False
        if p.exists():
            next(p.iterdir(), None)
            return True
        ancestor = p.parent
        while ancestor != ancestor.parent:
            if ancestor.exists():
                next(ancestor.iterdir(), None)
                return True
            ancestor = ancestor.parent
        return False
    except (OSError, PermissionError):
        return False


def registry_dir_of(root: Path) -> Path:
    return Path(root) / '.cluster-registry'


def show_config() -> None:
    cfg = load()
    print(f'Config file  : {config_file()}')
    print(f'Source folder: {cfg["source_folder"]}')
    print(f'Backup root  : {cfg["backup_root"]}')


def reset_config() -> None:
    try:
        config_file().unlink()
        print('Configuration removed.')
        print('Setup will run on next backup or organize.')
    except FileNotFoundError:
        print('No configuration found; nothing to reset.')


def list_backups_summary() -> None:
    if not config_file().exists():
        print('No configuration yet. Take a backup first to set it up.')
        return
    root = backup_root()
    if not root.is_dir():
        print(f'Backup root not found: {root}')
        return
    found = sorted(
        (entry.name for entry in root.iterdir()
         if BACKUP_DATE_RE.fullmatch(entry.name) and entry.is_dir()),
        reverse=True,
    )
    if not found:
        print(f'No dated backups in: {root}')
        return
    statuses: dict[str, str] = {}
    db_file = registry_dir_of(root) / 'registry-v2.sqlite3'
    if db_file.is_file():
        try:
            with sqlite3.connect(db_file) as conn:
                statuses = dict(conn.execute('SELECT backup_name, status FROM backups'))
        except sqlite3.Error:
            pass
    print(f'Backups in {root}:')
    print()
    for name in found:
        status = statuses.get(name, 'not reviewed')
        marker = '✓' if status == 'completed' else ('…' if status == 'reviewed' else ' ')
        print(f'  {marker}  {name}    {status}')
