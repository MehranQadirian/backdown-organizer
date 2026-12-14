#!/usr/bin/env python3
"""Single-key launcher for Backup Organizer.

Shows a menu and reacts to a single key press without waiting for Enter.
Works on Windows (msvcrt) and Linux/macOS (tty.setraw).

The app icon is set at build time via PyInstaller --icon. On Windows, the
console icon is also attempted at runtime using ctypes from the bundled .ico.
"""
from __future__ import annotations

import os
import sys

APP_NAME = 'Backup Organizer'
VERSION = '1.0.0'

PERSIAN_DIGITS = {
    '۰': '0', '۱': '1', '۲': '2', '۳': '3', '۴': '4',
    '۵': '5', '۶': '6', '۷': '7', '۸': '8', '۹': '9',
}

MENU = [
    ('1', 'Take a backup'),
    ('2', 'Organize a backup'),
    ('3', 'List backups'),
    ('4', 'Show configuration'),
    ('5', 'Reset configuration'),
    ('q', 'Quit'),
]

USAGE = f"""{APP_NAME} {VERSION}

Usage:
  BackupOrganizer                    Interactive menu (single-key)
  BackupOrganizer backup             Take a backup
  BackupOrganizer organize           Organize a backup
  BackupOrganizer list               List backups
  BackupOrganizer config             Show configuration
  BackupOrganizer reset              Reset configuration
  BackupOrganizer --version          Show version
  BackupOrganizer --help             Show this message
"""


def normalize(ch: str) -> str:
    return PERSIAN_DIGITS.get(ch, ch).lower()


def clear_screen() -> None:
    if os.name == 'nt':
        os.system('cls')
    else:
        sys.stdout.write('\033[2J\033[H')
        sys.stdout.flush()


def read_key() -> str:
    if os.name == 'nt':
        import msvcrt
        while True:
            ch = msvcrt.getwch()
            if ch in ('\x00', '\xe0'):
                msvcrt.getwch()
                continue
            return normalize(ch)
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        return normalize(sys.stdin.read(1))
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def set_windows_icon() -> None:
    """Best-effort: attach a bundled .ico to the console window title bar."""
    if os.name != 'nt':
        return
    try:
        import ctypes
        base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
        icon_path = os.path.join(base, 'app.ico')
        if not os.path.isfile(icon_path):
            return
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x10
        hicon = ctypes.windll.user32.LoadImageW(
            None, icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE
        )
        if hicon:
            ctypes.windll.kernel32.SetConsoleIcon(hicon)
    except Exception:
        pass


def show_menu() -> None:
    clear_screen()
    print()
    print(f'   {APP_NAME} {VERSION}')
    print('   ' + '-' * (len(APP_NAME) + len(VERSION) + 1))
    print()
    for key, label in MENU:
        print(f'   [{key}]  {label}')
    print()
    print('   Press a key: ', end='', flush=True)


def run_backup() -> None:
    import downloads_backup
    downloads_backup.main()


def run_organize() -> None:
    import backup_cluster
    backup_cluster.main()


def run_list() -> None:
    import backup_config
    backup_config.list_backups_summary()


def run_config() -> None:
    import backup_config
    backup_config.show_config()


def run_reset() -> None:
    import backup_config
    backup_config.reset_config()


ACTIONS = {
    '1': run_backup,
    '2': run_organize,
    '3': run_list,
    '4': run_config,
    '5': run_reset,
}

DIRECT = {
    'backup': run_backup,
    'organize': run_organize,
    'list': run_list,
    'config': run_config,
    'reset': run_reset,
}


def interactive() -> int:
    while True:
        show_menu()
        key = read_key()
        if key in ('q', '\x1b', '\x03'):
            clear_screen()
            return 0
        action = ACTIONS.get(key)
        if action is None:
            continue
        try:
            action()
        except KeyboardInterrupt:
            pass
        print()
        print()
        print('   Press any key to return to the menu: ', end='', flush=True)
        read_key()


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv
    args = argv[1:]
    if args:
        flag = args[0].lower()
        if flag in ('-h', '--help', 'help'):
            print(USAGE)
            return 0
        if flag in ('-v', '--version', 'version'):
            print(f'{APP_NAME} {VERSION}')
            return 0
        handler = DIRECT.get(flag)
        if handler is None:
            print(f'Unknown command: {flag}')
            print()
            print(USAGE)
            return 2
        handler()
        return 0
    set_windows_icon()
    return interactive()


if __name__ == '__main__':
    sys.exit(main())
