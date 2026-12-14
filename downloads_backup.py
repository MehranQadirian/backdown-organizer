#!/usr/bin/env python3
"""Verified daily snapshot of a user-chosen source folder to a user-chosen backup root.

Copies SOURCE into BACKUP_ROOT/d-(YYYY-MM-DD). Merges matching paths without
deleting destination-only data. Existing Clusters output is reserved. Source
deletion is optional and only allowed after a fresh full SHA-256 verification.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

import backup_config as config

CHUNK_SIZE = 4 * 1024 * 1024
HASH_WORKERS = min(8, max(2, os.cpu_count() or 2))
SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def human_size(value: int | float) -> str:
    n = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TiB"


class UI:
    RESET = "\033[0m"; BOLD = "\033[1m"; DIM = "\033[2m"
    RED = "\033[31m"; GREEN = "\033[32m"; YELLOW = "\033[33m"
    BLUE = "\033[34m"; CYAN = "\033[36m"; GRAY = "\033[90m"

    def __init__(self):
        self.color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
        self.last = 0.0
        self.width = 0
        self.spin = 0

    def c(self, s, color):
        return f"{color}{s}{self.RESET}" if self.color else str(s)

    def line(self):
        print(self.c("  " + "─" * 68, self.GRAY))

    def header(self):
        print("\n" + self.c("  DOWNLOADS SNAPSHOT", self.BOLD + self.CYAN))
        print(self.c("  COPY → SHA-256 VERIFY → optional source cleanup", self.DIM))
        self.line()

    def section(self, n, title, detail=""):
        print(f"\n{self.c('  ' + n + '  ' + title, self.BOLD + self.BLUE)}")
        if detail:
            print(self.c("     " + detail, self.DIM))

    def info(self, k, v):
        print(f"  {self.c(k.ljust(17), self.GRAY)} {v}")

    def ok(self, s):
        print(f"  {self.c('✔', self.GREEN)} {s}")

    def warn(self, s):
        print(f"  {self.c('!', self.YELLOW)} {s}")

    def error(self, s):
        print(f"  {self.c('✖', self.RED)} {s}")

    def progress(self, phase, done, total, start, detail="", byte_count=None):
        now = time.monotonic()
        if now - self.last < .08 and done < total:
            return
        self.last = now
        self.spin = (self.spin + 1) % len(SPINNER)
        ratio = done / total if total else 1.0
        width = 24
        fill = int(width * ratio)
        bar = self.c("━" * fill, self.GREEN) + self.c("─" * (width - fill), self.GRAY)
        elapsed = max(now - start, .001)
        rate = done / elapsed
        eta = max(total - done, 0) / rate if rate else 0
        extra = f"  {human_size(byte_count)}" if byte_count is not None else ""
        line = f"  {self.c(SPINNER[self.spin], self.CYAN)} {phase:<7} {bar} {ratio * 100:5.1f}% {done:,}/{total:,} ETA {eta:.0f}s{extra}"
        if detail:
            line += "  " + self.c(str(detail), self.DIM)
        term_w = shutil.get_terminal_size((100, 20)).columns
        if len(line) > term_w - 1:
            line = line[:term_w - 2]
        sys.stdout.write("\r" + line + " " * max(0, self.width - len(line)))
        sys.stdout.flush()
        self.width = len(line)

    def end(self):
        if self.width:
            print()
            self.width = 0

    def confirm(self, prompt, default=False):
        suffix = " [Y/n] " if default else " [y/N] "
        while True:
            a = input(f"\n  {self.c('?', self.CYAN)} {prompt}{suffix}").strip().lower()
            if not a:
                return default
            if a in ("y", "yes"):
                return True
            if a in ("n", "no"):
                return False
            self.warn("Enter y or n.")

    def menu(self, choices, default):
        for key, label in choices:
            print(f"    {self.c(key, self.BOLD)}  {label}")
        while True:
            a = input(f"  Select [{default}]: ").strip().lower() or default
            if a in {x[0] for x in choices}:
                return a
            self.warn("Invalid choice.")


def kind(path: Path) -> str:
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return "symlink"
    if stat.S_ISDIR(mode):
        return "dir"
    if stat.S_ISREG(mode):
        return "file"
    return "special"


def walk_entries(root: Path):
    stack = [root]
    while stack:
        current = stack.pop()
        with os.scandir(current) as it:
            children = sorted((Path(e.path) for e in it), key=lambda p: p.name)
        for child in children:
            yield child
            if kind(child) == "dir":
                stack.append(child)


def scan_source(root: Path):
    entries = list(walk_entries(root))
    total = 0
    for p in entries:
        k = kind(p)
        if k == "special":
            raise RuntimeError(f"Unsupported special filesystem entry: {p}")
        if k == "file":
            total += p.stat().st_size
    return entries, total


def sha256(path: Path) -> bytes:
    with path.open("rb", buffering=0) as f:
        return hashlib.file_digest(f, "sha256").digest()


def atomic_copy_file(src: Path, dst: Path, state, ui, start):
    dst.parent.mkdir(parents=True, exist_ok=True)
    temp = dst.with_name(f".{dst.name}.{uuid.uuid4().hex}.snapshot-part")
    try:
        with src.open("rb") as r, temp.open("xb") as w:
            while True:
                block = r.read(CHUNK_SIZE)
                if not block:
                    break
                w.write(block)
                state["bytes"] += len(block)
                ui.progress("COPY", state["done"], state["total"], start, src.name, state["bytes"])
            w.flush()
            os.fsync(w.fileno())
        shutil.copystat(src, temp, follow_symlinks=False)
        os.replace(temp, dst)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def copy_entry(src: Path, dst: Path, state, ui, start):
    sk = kind(src)
    dk = kind(dst) if (dst.exists() or dst.is_symlink()) else None
    if sk == "special":
        raise RuntimeError(f"Unsupported source entry: {src}")
    if sk == "dir":
        if dk not in (None, "dir"):
            raise FileExistsError(f"Type conflict; refusing to replace destination: {dst}")
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copystat(src, dst, follow_symlinks=False)
        state["done"] += 1
        ui.progress("COPY", state["done"], state["total"], start, src.name, state["bytes"])
        with os.scandir(src) as it:
            children = [Path(e.path) for e in it]
        for child in children:
            copy_entry(child, dst / child.name, state, ui, start)
    elif sk == "file":
        if dk not in (None, "file"):
            raise FileExistsError(f"Type conflict; refusing to replace destination: {dst}")
        atomic_copy_file(src, dst, state, ui, start)
        state["done"] += 1
    elif sk == "symlink":
        if dk not in (None, "symlink"):
            raise FileExistsError(f"Type conflict; refusing to replace destination: {dst}")
        temp = dst.with_name(f".{dst.name}.{uuid.uuid4().hex}.link-part")
        try:
            os.symlink(os.readlink(src), temp)
            os.replace(temp, dst)
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        state["done"] += 1
    ui.progress("COPY", state["done"], state["total"], start, src.name, state["bytes"])


def find_collisions(source: Path, destination: Path):
    collisions = []
    for src in walk_entries(source):
        rel = src.relative_to(source)
        dst = destination / rel
        if not (dst.exists() or dst.is_symlink()):
            continue
        sk = kind(src)
        dk = kind(dst)
        if sk != dk:
            raise RuntimeError(f"Type conflict at {rel}: source is {sk}, destination is {dk}. No overwrite is allowed.")
        if sk in {"file", "symlink"}:
            collisions.append((str(rel), sk))
    return collisions


def verify_subset(source: Path, target: Path, ui: UI, label="VERIFY"):
    jobs = []
    for src in walk_entries(source):
        rel = src.relative_to(source)
        dst = target / rel
        sk = kind(src)
        if not (dst.exists() or dst.is_symlink()):
            return False, f"Missing destination: {rel}"
        dk = kind(dst)
        if sk != dk:
            return False, f"Type mismatch: {rel}"
        if sk == "symlink":
            if os.readlink(src) != os.readlink(dst):
                return False, f"Symlink target mismatch: {rel}"
        elif sk == "file":
            ss = src.stat()
            ds = dst.stat()
            if ss.st_size != ds.st_size:
                return False, f"Size mismatch: {rel}"
            jobs.append((str(rel), src, dst))
    if not jobs:
        return True, None
    start = time.monotonic()
    done = 0
    with ThreadPoolExecutor(max_workers=HASH_WORKERS, thread_name_prefix="sha256") as pool:
        futures = {pool.submit(lambda a, b: sha256(a) == sha256(b), s, d): rel for rel, s, d in jobs}
        for future in as_completed(futures):
            rel = futures[future]
            try:
                matched = future.result()
            except OSError as exc:
                for f in futures:
                    f.cancel()
                ui.end()
                return False, f"Cannot hash {rel}: {exc}"
            done += 1
            ui.progress(label, done, len(jobs), start, rel)
            if not matched:
                for f in futures:
                    f.cancel()
                ui.end()
                return False, f"SHA-256 mismatch: {rel}"
    ui.end()
    return True, None


def source_fingerprint(root: Path):
    rows = []
    for p in walk_entries(root):
        st = p.lstat()
        rows.append((str(p.relative_to(root)), stat.S_IFMT(st.st_mode), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns))
    return tuple(sorted(rows))


def remove_verified_source(root: Path, expected_fingerprint, ui: UI):
    children = list(root.iterdir())
    if source_fingerprint(root) != expected_fingerprint:
        raise RuntimeError("Source changed after verification. Source cleanup cancelled.")
    for child in children:
        if not child.exists() and not child.is_symlink():
            continue
        shutil.rmtree(child) if kind(child) == "dir" else child.unlink()


def main() -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print('Please run in an interactive terminal.')
        return 1
    try:
        config.ensure_ready()
    except KeyboardInterrupt:
        print('\nSetup cancelled.')
        return 1

    ui = UI()
    ui.header()
    ui.section("01", "Pre-flight", "Check source and backup drive")

    source = config.source()
    dest_root = config.backup_root()

    if source.is_symlink():
        ui.error(f"Source must be a real directory, not a symlink: {source}")
        return 1
    if not source.is_dir():
        ui.error(f"Source folder does not exist or is not a directory: {source}")
        ui.warn("Edit the config file to change it, or delete it to re-run setup:")
        ui.warn(f"  {config.config_file()}")
        return 1
    if config.require_mount() and not config.drive_ready(dest_root):
        ui.error(f"Backup drive not mounted or unavailable: {dest_root}")
        return 1
    if dest_root.is_symlink():
        ui.error(f"Backup root must not be a symlink: {dest_root}")
        return 1

    destination = dest_root / f"d-({date.today().isoformat()})"
    if destination.is_symlink():
        ui.error(f"Today's backup path is a symlink: {destination}")
        return 1

    try:
        entries, total_bytes = scan_source(source)
        free = shutil.disk_usage(dest_root if dest_root.exists() else dest_root.parent).free
        fingerprint = source_fingerprint(source)
    except (OSError, RuntimeError) as exc:
        ui.error(f"Pre-flight failed: {exc}")
        return 1

    if not entries:
        ui.ok("Source folder is empty. Nothing to back up.")
        return 0

    if any(p.name == "Clusters" for p in source.iterdir()):
        ui.error("A top-level 'Clusters' folder exists in the source folder.")
        ui.warn("Rename it before backup; Clusters is reserved for organizer output.")
        return 2

    if destination.exists() and not destination.is_dir():
        ui.error("Today's backup path exists but is not a directory.")
        return 1

    if free < total_bytes:
        ui.error("Insufficient free space.")
        ui.info("Required", human_size(total_bytes))
        ui.info("Available", human_size(free))
        return 1

    ui.ok("Pre-flight checks passed.")
    ui.info("Source", source)
    ui.info("Destination", destination)
    ui.info("Top-level items", len(list(source.iterdir())))
    ui.info("Total data", human_size(total_bytes))
    ui.info("Available", human_size(free))

    if destination.exists():
        ui.warn("Today's snapshot already exists.")
        ui.info("Merge policy", "Update matching paths only after confirmation; preserve destination-only data, including Clusters/")
    else:
        ui.info("Destination policy", "Create today's dated snapshot")

    try:
        collisions = find_collisions(source, destination) if destination.exists() else []
    except (OSError, RuntimeError) as exc:
        ui.error(f"Pre-flight conflict check failed: {exc}")
        return 2

    ui.section("02", "Review", "No files have been copied or deleted yet")
    ui.info("Matching paths", f"{len(collisions):,} existing file/symlink path(s) may be replaced")
    if collisions:
        for rel, _ in collisions[:8]:
            ui.info("Will update", rel)
        if len(collisions) > 8:
            ui.info("Additional", f"{len(collisions) - 8} more path(s)")
        if not ui.confirm("Replace these matching destination paths? Destination-only items remain untouched.", False):
            ui.warn("Cancelled. Existing backup was not changed.")
            return 0

    ui.info("Verification", "Full SHA-256 for every regular file")
    ui.info("Conflicts", "Type conflicts stop safely; no destination tree is deleted")

    if not ui.confirm("Start backup?", False):
        ui.warn("Cancelled. No changes made.")
        return 0

    try:
        dest_root.mkdir(parents=True, exist_ok=True)
        destination.mkdir(parents=True, exist_ok=True)
        state = {"done": 0, "total": len(entries), "bytes": 0}
        start = time.monotonic()

        ui.section("03", "Copying", "Destination-only items are preserved")
        for item in list(source.iterdir()):
            copy_entry(item, destination / item.name, state, ui, start)
        ui.end()
        ui.ok(f"Copy phase completed: {state['done']:,} entries.")
        ui.info("Bytes copied", human_size(state["bytes"]))

        ui.section("04", "Integrity verification", "Every source file must match its snapshot")
        ok, reason = verify_subset(source, destination, ui)
        if not ok:
            ui.error("Verification failed; source retained.")
            ui.info("Reason", reason)
            return 2
        ui.ok("SHA-256 verification passed.")

        action = ui.menu([("k", "Keep source files"), ("d", "Delete source after final verification"), ("q", "Quit")], "k")
        if action != "d":
            ui.ok("Source retained.")
            ui.info("Snapshot", destination)
            return 0

        print()
        ui.warn(f"PERMANENT DELETE: contents of {source} will be removed; no Trash is used.")
        if input("  Type DELETE to confirm: ").strip() != "DELETE":
            ui.warn("Confirmation failed; source retained.")
            return 0

        ui.section("05", "Final verification", "Recheck backup drive, source snapshot and file hashes")
        if not config.drive_ready(dest_root):
            ui.error("Backup drive became unavailable; source retained.")
            return 3
        if source_fingerprint(source) != fingerprint:
            ui.error("Source changed during backup; source retained.")
            return 3
        ok, reason = verify_subset(source, destination, ui, "RECHECK")
        if not ok:
            ui.error("Final verification failed; source retained.")
            ui.info("Reason", reason)
            return 3
        remove_verified_source(source, fingerprint, ui)
        ui.ok("Source contents removed after final verification.")
        ui.ok("Backup completed.")
        ui.info("Snapshot", destination)
        return 0
    except KeyboardInterrupt:
        ui.end()
        ui.warn("Interrupted. Source cleanup was not initiated automatically.")
        return 130
    except (OSError, shutil.Error, RuntimeError) as exc:
        ui.end()
        ui.error(f"Operation failed: {type(exc).__name__}: {exc}")
        ui.warn("Inspect source and destination before retrying.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
