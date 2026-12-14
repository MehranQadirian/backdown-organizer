# Backup Organizer

> Usually the "Downloads" folder ends up stuffed with files and folders, and if you're like me you never actually go back to organize it year after year 😁
>
> This tool is for lazy people like me — so if you've been thinking "I wish some tool would do this organizing for me," you've come to the right place. This one is for you, lazybones 😉
>
> - This repository contains two tools, both launched through `launcher.py`: 1) a tool that takes a dated backup of your Downloads folder, and 2) a tool that organizes those backups. In the end you build your own model — one tailored specifically to your own downloaded files.


A conservative, cross-platform tool for two tasks:

1. **Take a verified snapshot** of a folder (default: your Downloads) to dated storage.
2. **Organize** a snapshot into clusters — with full undo/redo, preview-only safety for today's backup, and transactional file moves.

No cloud, no telemetry, no file content analysis. Only names and basic metadata.

---

## Table of Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick start](#quick-start)
- [How it works](#how-it-works)
- [Configuration](#configuration)
- [Command-line usage](#command-line-usage)
- [Building standalone executables](#building-standalone-executables)
- [Safety guarantees](#safety-guarantees)
- [Platform notes](#platform-notes)
- [Project structure](#project-structure)
- [Troubleshooting](#troubleshooting)
- [License](#license)

---

## Features

### Backup (`downloads_backup.py`)

- **Verified copy** — every regular file is hashed (SHA-256) and compared after copying
- **Atomic writes** — each file is copied to a `.snapshot-part` temp file, then renamed
- **Type-safe merges** — same-day re-runs update matching paths without deleting destination-only data
- **Symlink preservation** — symlinks are recreated, not dereferenced
- **Reserved namespace** — a top-level `Clusters/` folder is protected from being overwritten
- **Optional source cleanup** — source is deleted only after fresh full re-verification, with a typed `DELETE` confirmation
- **No silent failures** — any type conflict, size mismatch, or hash mismatch aborts the run

### Organize (`backup_cluster.py` + `cluster_*.py`)

- **Deterministic clustering** — no KMeans, no randomness; classification is based on rules you can read
- **Registry-backed memory** — approved names and prefix rules apply to all future backups
- **Prefix rules** — names starting with a chosen text always go to a chosen cluster
- **Undo / redo** — every edit is reversible
- **Draft saving** — your clustering is restored next time you open the same backup
- **Preview-only for today** — today's backup only saves rules; no file moves
- **Transactional moves** — if anything fails, every move is rolled back
- **Interactive TUI** — single-key navigation, works with double-click
- **Manifest** — after organizing, a `.cluster-manifest.json` records what went where

### Cross-platform

- **Linux, macOS, Windows** — one codebase, one workflow, three executables
- **Auto-detected defaults** — respects `XDG_DOWNLOAD_DIR` on Linux, `~/Downloads` on macOS/Windows, and scans mounted drives
- **Flexible path input** — accepts `"D:\Folder"`, `D:/Folder`, `~/Downloads`, `$HOME/Downloads`, and more
- **Windows-curses auto-installed** — the GitHub Actions workflow installs it for Windows builds

---

## Requirements

**Runtime:**

- Python **3.10 or newer**
- Linux, macOS, or Windows
- `curses` (built-in on Linux/macOS; on Windows, install `windows-curses`)

**Build-time only** (if you build standalone executables):

- `pyinstaller`
- `pillow` (only to generate `.ico` / `.icns` from `app.png`)

**No third-party runtime dependencies** — the entire app uses the Python standard library.

---

## Installation

### Option A: Run from source

```bash
git clone git@github.com:MehranQadirian/backup-organizer.git
cd backup-organizer
python3 launcher.py
```

On Windows:

```powershell
pip install windows-curses
python launcher.py
```

### Option B: Download a pre-built binary

Download the artifact for your OS from the **Actions** tab of the repository:

| Platform | Artifact name | Notes |
|---|---|---|
| Linux | `BackupOrganizer-linux` | `chmod +x` before running |
| Windows | `BackupOrganizer-windows` | `.exe`; expect one SmartScreen warning |
| macOS | `BackupOrganizer-macos` | See macOS notes below |

### Option C: Build it yourself

```bash
pip install pyinstaller
pyinstaller --onefile --name BackupOrganizer launcher.py
# output: dist/BackupOrganizer (or .exe on Windows)
```

---

## Quick start

```bash
python3 launcher.py
```

On first run you will be asked for two folder paths:

```
=== Backup Organizer: first-run setup ===

Where should backups be read from?
  Suggested: /home/you/Downloads
  Path (Enter accepts the suggested value):

Where should dated backups be stored?
  Suggested: /mnt/YourDrive/Downloads
  Path (Enter accepts the suggested value):
```

Both paths are saved to a config file and reused automatically. You can type:

- `/home/you/Downloads`
- `~/Downloads`
- `"D:\My Folder"`
- `D:/Backups`
- `$HOME/Backups`

Press **Enter** to accept the suggested default, or type your own.

After setup, you get a single-key menu:

```
   Backup Organizer 1.0.0
   -----------------------

   [1]  Take a backup
   [2]  Organize a backup
   [3]  List backups
   [4]  Show configuration
   [5]  Reset configuration
   [q]  Quit

   Press a key:
```

Press **1** to take a backup, **2** to organize, **q** to quit. No Enter required.

---

## How it works

### Backup flow

```
SOURCE                          BACKUP_ROOT
~/Downloads/                    /mnt/Drive/Downloads/
  ├── project-a.zip               └── d-(2025-12-14)/
  ├── notes.txt                       ├── project-a.zip
  └── photo.png                       ├── notes.txt
                                      └── photo.png
```

1. **Pre-flight** — check source, destination, free space, type conflicts
2. **Review** — list collisions and wait for confirmation
3. **Copy** — atomic per file, with progress
4. **Verify** — SHA-256 every regular file
5. **Optional cleanup** — delete source only after a second full verification

If anything fails, nothing is deleted from the source.

### Organize flow

```
d-(2025-12-14)/
  ├── project-a.zip          ┐
  ├── project-a-notes.txt    ├──►  Clusters/
  ├── project-a/             ┘       └── Project A - Project Files/
  ├── banner.png                     └── Graphics & Visual Assets/
  └── random.pdf
```

1. **Scan** — read direct children of the backup folder
2. **Suggest** — deterministic classification:
   - Exact matches from your saved decisions
   - Prefix rules you created
   - Project identifiers (a leading token shared by ≥3 names)
   - File-type families (Images, Documents, Fonts, etc.)
3. **Review** — TUI with undo/redo, drafts, rename, merge, delete
4. **Accept** — for today's backup, only save rules; for older backups, ask for `ORGANIZE` confirmation, then move transactionally

### Preview-only for today's backup

A backup folder dated **today** cannot be organized. When you press **f** (Finish) on today's backup:

```
Today's backup is preview-only.
Your clustering is saved globally as learned examples and prefix rules,
and will be applied automatically to future backups.
No file or folder moves today.
```

Your decisions are not lost — they become rules that apply to **future** backups. On a later day, when that backup is no longer "today's", you can open it again and complete the organization.

Why this exists: moving files in a snapshot that is still being produced today could conflict with a backup that is running, or with a snapshot you have not finished verifying.

---

## Configuration

Config lives at:

| OS | Path |
|---|---|
| Linux | `~/.config/backup-organizer/config.json` |
| macOS | `~/Library/Application Support/backup-organizer/config.json` |
| Windows | `%APPDATA%\backup-organizer\config.json` |

Contents:

```json
{
  "source_folder": "/home/you/Downloads",
  "backup_root": "/mnt/YourDrive/Downloads",
  "require_mount": null
}
```

### Changing paths

- **From the menu**: `[5]  Reset configuration` deletes the file; the next backup or organize run re-runs setup.
- **By hand**: edit `config.json` and change `source_folder` or `backup_root`.

### `require_mount`

- `null` (default) — auto-detect. On Linux/macOS, if `backup_root` is under `/mnt/`, `/media/`, `/run/media/`, or `/Volumes/`, mount is required.
- `true` — always require the drive to be mounted.
- `false` — never require it (useful when `backup_root` is a local folder).

---

## Command-line usage

The launcher accepts arguments for scripting (skips the menu):

```bash
BackupOrganizer backup       # take a backup
BackupOrganizer organize     # organize a backup
BackupOrganizer list         # list backups with status
BackupOrganizer config       # show current config
BackupOrganizer reset        # reset config (delete config.json)
BackupOrganizer --version    # print version
BackupOrganizer --help       # print help
```

Equivalent via source:

```bash
python3 launcher.py backup
python3 launcher.py organize
```

Direct engine invocation:

```bash
python3 downloads_backup.py   # same as "bko backup"
python3 backup_cluster.py     # same as "bko organize"
```

Useful for cron jobs:

```cron
# Take a backup every day at 03:00
0 3 * * * /usr/local/bin/BackupOrganizer backup >> ~/.local/state/backup.log 2>&1
```

---

## Building standalone executables

### Linux

```bash
pip install pyinstaller
pyinstaller --onefile --name BackupOrganizer launcher.py
chmod +x dist/BackupOrganizer
```

Optional `.desktop` entry for the app icon:

```ini
[Desktop Entry]
Type=Application
Name=Backup Organizer
Comment=Verified backup and cluster organizer
Exec=/path/to/BackupOrganizer
Icon=/path/to/app.png
Terminal=true
Categories=Utility;System;
```

Save as `~/.local/share/applications/backup-organizer.desktop`, then:

```bash
update-desktop-database ~/.local/share/applications 2>/dev/null || true
```

### Windows

```powershell
pip install pyinstaller windows-curses
pyinstaller --onefile --name BackupOrganizer --icon=app.ico launcher.py
```

Output: `dist\BackupOrganizer.exe`. The `.ico` is embedded in the `.exe` and appears in Explorer, the taskbar, and the window title bar.

### macOS

```bash
pip install pyinstaller
pyinstaller --onefile --name BackupOrganizer --icon=app.icns launcher.py
```

Output: `dist/BackupOrganizer`. See **macOS** under Platform notes for Gatekeeper.

### Generating icon files

`app.png` is the master icon (1024×1024, transparent background). Generate platform formats once with Pillow:

```bash
pip install pillow
python3 -c "
from PIL import Image
img = Image.open('app.png').convert('RGBA')
img.save('app.ico', format='ICO', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])
"
```

For `.icns` (macOS), Pillow ≥ 10.2 or a small helper:

```python
#!/usr/bin/env python3
from pathlib import Path
from PIL import Image

def make_ico(src: Path, dst: Path) -> None:
    Image.open(src).convert('RGBA').save(dst, format='ICO',
        sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])

def make_icns(src: Path, dst: Path) -> None:
    Image.open(src).convert('RGBA').save(dst, format='ICNS')

if __name__ == '__main__':
    import sys
    src = Path(sys.argv[1])
    make_ico(src, src.with_suffix('.ico'))
    make_icns(src, src.with_suffix('.icns'))
```

Run: `python3 make_icons.py app.png`.

### All three platforms at once (GitHub Actions)

Push to `main` or trigger manually:

```bash
git push origin main
# or: Actions → Build all platforms → Run workflow
```

Artifacts appear under the workflow run:

- `BackupOrganizer-linux`
- `BackupOrganizer-windows`
- `BackupOrganizer-macos`

To create a release:

```bash
git tag v1.0.0
git push origin v1.0.0
```

---

## Safety guarantees

### Backup

- **Never overwrites destination-only data** — files in the destination that are not in the source are untouched
- **Never deletes source without confirmation** — three steps: typed `DELETE`, fingerprint recheck, fresh hash verification
- **Aborts on any mismatch** — size, hash, type, or identity mismatch stops the run
- **Preserves symlinks** — symlinks are recreated with the same target, not copied
- **Atomic per-file writes** — partially copied files never appear in the destination

### Organize

- **No file is deleted** — "Delete cluster" removes the cluster from the plan; its items go to `Needs Review`
- **Today's backup is preview-only** — no files move on a backup dated today
- **Transactional moves** — if any move fails, all moves roll back
- **Post-move verification** — every moved file is checked (device + inode + type)
- **Reserved names** — `Clusters/`, `.cluster-registry/`, and `Clusters-*` are never touched by scans
- **Preflight before commit** — all checks (name conflicts, folder length, signature) run before any write

### What it never does

- Opens files to read contents (only names, sizes, mtimes, and file types)
- Makes network calls
- Modifies files in place
- Touches files outside `SOURCE` and `BACKUP_ROOT`
- Overwrites a completed backup

---

## Platform notes

### Windows

- **First launch**: SmartScreen may show "Windows protected your PC". Click **More info** → **Run anyway**.
- **Curses**: the interactive TUI requires `windows-curses`. If missing:

  ```
  The curses module is required for the interactive interface.
  On Windows, install it with: pip install windows-curses
  ```

- **Console icon**: `launcher.py` tries to set the console window icon from a bundled `app.ico`. This is best-effort.

### macOS

- **First launch**: Gatekeeper blocks unsigned binaries. Either:
  - **System Settings → Privacy & Security → Open Anyway**, or
  - `xattr -d com.apple.quarantine /path/to/BackupOrganizer`
- **No code signing**: binaries are not notarized. For personal use this is fine. For distribution, use `codesign` + `notarytool`.
- **Terminal**: the launcher is a console app, so a Terminal window opens when double-clicking.

### Linux

- **File manager**: `chmod +x` the binary and, in GNOME Files → Preferences → Behavior → Executable Text Files, choose **Run**.
- **App menu**: use the `.desktop` entry shown above.
- **`XDG_DOWNLOAD_DIR`**: respected. If `~/.config/user-dirs.dirs` sets a different download folder, it is used as the default source.

---

## Project structure

```
.
├── .github/workflows/build.yml       GitHub Actions: build for 3 OSes
├── .gitignore
├── LICENSE
├── README.md
├── requirements.txt                   build-only dependencies
├── launcher.py                        entry point: menu + CLI
├── backup_config.py                   cross-platform config, path parsing
├── downloads_backup.py                backup engine
├── backup_cluster.py                  organize engine
├── cluster_ui.py                      curses UI for organize
├── cluster_plan.py                    edit history (undo/redo, drafts)
├── cluster_term.py                    curses canvas and text helpers
├── cluster_widgets.py                 TUI widgets (list, dialog, input, help)
├── app.png                            master icon (1024×1024, transparent)
├── app.ico                            Windows icon (multi-size)
└── app.icns                           macOS icon (multi-size)
```

### Data written by the tool

Under `BACKUP_ROOT`:

```
BACKUP_ROOT/
├── .cluster-registry/
│   ├── registry-v2.sqlite3            learned names, prefix rules, statuses
│   └── registry-v2.sqlite3-wal        WAL journal
├── d-(YYYY-MM-DD)/                    one folder per day
│   ├── <original items>
│   └── Clusters/                      created when a backup is organized
│       ├── <cluster folder>/
│       └── .cluster-manifest.json     record of what moved where
└── plan_drafts/                       (table in registry DB) saved drafts per backup
```

Under the config directory:

```
<config_dir>/
├── config.json                        source_folder, backup_root
└── logs/ui-errors.log                 unexpected errors (best-effort)
```

---

## Troubleshooting

### "Source folder does not exist or is not a directory"

The path in `config.json` is wrong or the drive is unmounted. Either:

- Fix the path: edit `config.json`, or
- Reset: from the menu press **5**, or `BackupOrganizer reset`

### "UnityDrive is not mounted or Downloads backup root is unavailable"

On Linux, the drive is not mounted. Options:

- Mount it and retry
- Set `"require_mount": false` in `config.json` if `backup_root` is a local folder
- Change `backup_root` to a path that exists now

### "A top-level 'Clusters' folder exists in ~/Downloads"

The source contains a folder named `Clusters`, which is reserved for organizer output. Rename it before running the backup:

```bash
mv ~/Downloads/Clusters ~/Downloads/Clusters-old
```

### "Clusters/ already exists; refusing to overwrite"

A previous organize run created `Clusters/` in this backup. Two options:

- If the previous run completed successfully, do not re-run.
- If it was interrupted, inspect the folder: `ls <backup>/Clusters/` and check `.cluster-manifest.json`.

The status in the backup list shows this:

| Marker | Meaning |
|---|---|
| `✓` | Completed — cannot be reprocessed |
| `…` | Draft saved — can be reopened |
| ` ` | Not reviewed |
| `!` | Interrupted — needs inspection |
| `✖` | Needs recovery — inspect before retry |

### "SHA-256 mismatch"

A file changed between copy and verification, or storage returned corrupted data. The source is retained. Run the backup again.

### macOS: "BackupOrganizer cannot be opened because the developer cannot be verified"

```bash
xattr -d com.apple.quarantine /path/to/BackupOrganizer
chmod +x /path/to/BackupOrganizer
./BackupOrganizer
```

Or **System Settings → Privacy & Security → Open Anyway**.

### Windows: "Windows protected your PC"

Click **More info** → **Run anyway**. This is the standard SmartScreen warning for unsigned binaries. Code signing requires an EV certificate (~$200–400/year).

### Terminal too small

The TUI requires at least 60 columns × 16 rows. Enlarge the terminal window.

### Unexpected error

Errors are logged to `<config_dir>/logs/ui-errors.log` (best-effort). The menu remains usable. Show the message to check the path.

---

## License

MIT — see [LICENSE](LICENSE).
