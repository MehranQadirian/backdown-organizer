"""Curses interface for backup_cluster.py. Classification and file moves live in the engine.

This module only decides what to show and which engine/plan call to make.
Drawing and key handling live in cluster_widgets.py and cluster_term.py.
"""
from __future__ import annotations

import os
import sys
import traceback
from datetime import date, datetime
from pathlib import Path

try:
    import curses
except ImportError:
    sys.stderr.write('The curses module is required for the interactive interface.\n'
                     'On Windows, install it with: pip install windows-curses\n')
    raise SystemExit(1)

from cluster_plan import Plan
from cluster_term import CursesCanvas, human_size, human_time
from cluster_widgets import Ui, Row
import backup_config as config

KIND = {'FOLDER': 'Folder', 'FILE': 'File', 'SYMLINK': 'Symbolic link'}
SPECIAL_INFO = {
    'Needs Review': 'Items the app could not place with confidence. Sort them here, or leave them together.',
    'Standalone Items': 'Unique items that do not belong with any other.',
}

ACTIONS = [
    ('m', 'Open / move items', 'Open the highlighted cluster, tick items and move them to another cluster.', True),
    ('n', 'New cluster', 'Create a cluster with any name. It may stay empty, or you can fill it right away.', False),
    ('s', 'Search all items', 'Find items by name in every cluster and move all matches in one step.', False),
    ('e', 'Rename cluster', 'Change the highlighted cluster\'s name. It applies everywhere once you finish.', True),
    ('g', 'Merge clusters', 'Move everything from the highlighted cluster into another one.', True),
    ('d', 'Delete cluster', 'Remove the cluster from this plan. No file is deleted; its items go to Needs Review.', True),
    ('p', 'Prefix rule', 'Always send names that start with some text to the highlighted cluster, also in future backups.', True),
    ('u', 'Undo', 'Take back the last edit.', False),
    ('r', 'Redo', 'Re-apply an edit you undid.', False),
    ('x', 'Reset to suggestion', 'Throw away your edits and show the automatic suggestion again.', False),
    ('w', 'Save draft', 'Keep your edits so they are restored the next time you open this backup.', False),
    ('f', 'Finish: review and accept', 'See a summary, then save the preview (today) or organize the files (older backups).', False),
]

DASH_HELP = [
    '# What you are looking at',
    'Every item of this backup sits in exactly one cluster. The list shows the clusters; the panel on the right previews the highlighted one.',
    'Nothing on disk changes while you edit. Files move only after Finish and an explicit confirmation, and never for today\'s backup.',
    '# Today\'s backup (preview-only)',
    'A backup dated today is preview-only. Your clusters are saved as learned examples and prefix rules that apply automatically to future backups. No file or folder moves today.',
    '# Everyday tasks',
    ('Enter', 'Open the highlighted cluster, tick items with Space and move them to another cluster.'),
    ('n', 'Create a new cluster. It may stay empty; you decide whether to fill it.'),
    ('s', 'Search every item by name and move all matches at once.'),
    ('e / g / d', 'Rename, merge or delete the highlighted cluster.'),
    ('p', 'Prefix rule: names starting with some text always go to this cluster, now and in future backups.'),
    ('Tab', 'Show every action with an explanation.'),
    '# Safety net',
    ('u / r', 'Undo and redo every edit. Experiment freely.'),
    ('w', 'Save a draft. It is restored when you open this backup again.'),
    ('f', 'Finish: shows a summary first, and asks you to type ORGANIZE before any file moves.'),
    'Only file names and basic metadata are used. The app never opens files or folders.',
]

STATUS = {
    'not reviewed': ('Not reviewed yet', 'normal', ''),
    'reviewed': ('Draft saved', 'accent', 'info'),
    'in_progress': ('Interrupted: needs attention', 'warn', 'warn'),
    'recovery_required': ('Needs recovery', 'err', 'err'),
    'completed': ('Organized', 'dim', 'ok'),
}
STATUS_HELP = {
    'not reviewed': 'Nothing has been decided for this backup yet. Open it to review the suggested clusters.',
    'reviewed': 'You reviewed this backup before. Opening it restores your plan.',
    'in_progress': 'A previous organize run was interrupted. It is blocked until it has been inspected.',
    'recovery_required': 'A previous organize run failed and could not fully roll back. Inspect the folder before retrying.',
    'completed': 'This backup has already been organized. It cannot be processed again.',
}


def plural(n, word):
    return f'{n} {word}' + ('' if n == 1 else 's')


def log_exception():
    base = config.log_dir()
    try:
        base.mkdir(parents=True, exist_ok=True)
        path = base / 'ui-errors.log'
        with path.open('a', encoding='utf-8') as f:
            f.write(f'--- {datetime.now().isoformat(timespec="seconds")}\n{traceback.format_exc()}\n')
        return path
    except OSError:
        return None


class Review:
    def __init__(self, ui, plan):
        self.ui, self.p = ui, plan
        self.preview = plan.core.backup_date(plan.backup) == date.today()
        self.acts = {
            'm': self.open_cluster, 'n': self.new_cluster, 's': self.search,
            'e': self.rename, 'g': self.merge, 'd': self.delete, 'p': self.prefix_rule,
            'u': lambda c: self.history(False), 'r': lambda c: self.history(True),
            'x': self.reset, 'w': self.save, 'f': self.accept, 'tab': self.actions_menu,
        }
        if self.preview:
            ui.say('Preview mode: today\'s backup. Clusters are saved as learned rules but no file moves today.', 'warn')
        elif plan.restored:
            ui.say('Your saved draft was restored.', 'info')
        else:
            ui.say('Press ? any time for help. Nothing moves until you finish and confirm.', 'info')

    def item_row(self, i, owner=False):
        x, g = self.p.items[i], self.ui.g
        right = self.p.name(self.p.owner(i)) if owner else ('' if x.kind == 'FOLDER' else human_size(x.size) if x.kind == 'FILE' else 'link')
        return Row(x.name, right, None, 'normal', g['folder'] if x.kind == 'FOLDER' else '')

    def item_detail(self, i):
        p, x = self.p, self.p.items[i]
        size = human_size(x.size) if x.kind == 'FILE' else 'not measured (contents are never read)'
        return [
            (x.name, 'bold'), ('', ''),
            (f'Type: {KIND.get(x.kind, x.kind)}', 'normal'),
            (f'Size: {size}', 'normal'),
            (f'Modified: {human_time(x.mtime_ns)}', 'normal'),
            (f'Cluster: {p.name(p.owner(i))}', 'normal'),
        ]

    def cluster_rows(self, exclude=None):
        p, g = self.p, self.ui.g
        total = max(1, max((len(s) for c, s in p.clusters.items() if c != exclude), default=1))
        rows, ids = [], []
        for c in p.order():
            if c == exclude:
                continue
            n = len(p.clusters[c])
            style = 'warn' if c == p.reg.review_id and n else 'dim' if p.special(c) else 'normal'
            mark = g['flag'] if c == p.reg.review_id and n else g['edit'] if c in p.renames() else ''
            rows.append(Row(p.name(c), plural(n, 'item'), n / total, style, mark))
            ids.append(c)
        return rows, ids

    def cluster_detail(self, cid):
        p = self.p
        n = len(p.clusters[cid])
        lines = [(p.name(cid), 'bold')]
        if cid in p.renames():
            lines.append((f'Will be renamed from "{p.reg.get_name(cid)}" when you finish.', 'warn'))
        if p.special(cid):
            lines.append((SPECIAL_INFO.get(p.reg.get_name(cid), ''), 'dim'))
        lines += [(plural(n, 'item'), 'dim'), ('', '')]
        for i in sorted(p.clusters[cid])[:14]:
            lines.append((p.items[i].name + ('/' if p.items[i].kind == 'FOLDER' else ''), 'normal'))
        if n > 14:
            lines.append((f'… and {n - 14} more', 'dim'))
        if not n:
            lines.append(('Empty. Open another cluster and move items here, or delete this one.', 'dim'))
        return lines

    def guidance(self):
        n = len(self.p.clusters.get(self.p.reg.review_id, ()))
        if n:
            return f'{plural(n, "item")} {"needs" if n == 1 else "need"} a decision. Open "Needs Review" to sort {"it" if n == 1 else "them"}, or press f to finish anyway.'
        return 'Everything is placed. Press f to finish, or open a cluster to fine-tune it.'

    def badges(self):
        b = [('PREVIEW ONLY', 'badge_warn')] if self.preview else [('ORGANIZE', 'badge_ok')]
        return b + ([('UNSAVED', 'badge_warn')] if self.p.dirty() else [])

    def dash_hints(self):
        g = self.ui.g
        undo = f'Undo ({len(self.p.undo)})' if self.p.undo else 'Undo'
        return [
            (f'{g["up"]}{g["down"]}', 'Move'), ('Enter', 'Open'), ('f', 'Finish'),
            ('n', 'New'), ('s', 'Search'), ('u', undo), ('Tab', 'More'),
            ('e', 'Rename'), ('g', 'Merge'), ('d', 'Delete'), ('Esc', 'Leave'),
        ]

    def pick_cluster(self, title, hint='', exclude=None, new=False, focus=None):
        ui = self.ui
        while True:
            rows, ids = self.cluster_rows(exclude)
            if new:
                rows.insert(0, Row('+ Create new cluster…', style='accent'))
            start = ids.index(focus) + new if focus in ids else 0
            detail = lambda i: ([('Create a new cluster and come back to this list.', 'dim')] if new and i == 0
                                else self.cluster_detail(ids[i - new]))
            hints = [(f'{ui.g["up"]}{ui.g["down"]}', 'Move'), ('Enter', 'Choose')] + \
                    ([('n', 'New cluster')] if new else []) + \
                    [('/', 'Search'), ('Esc', 'Back')]
            k, n = ui.pick(title, rows, hint, start=start, keys=('n',) if new else (), hints=hints, detail=detail, noun='clusters')
            if k is None:
                return None
            if new and (k == 'n' or n == 0):
                focus = self.create() or focus
                continue
            return ids[n - new]

    def pick_items(self, title, hint, ids, owner=False, checked=None, search=False, label='Move'):
        rows = [self.item_row(i, owner) for i in ids]
        _, sel = self.ui.pick(title, rows, hint, multi=True, enter_focused=True, enter_label=label,
                              checked=checked, search=search,
                              detail=lambda n: self.item_detail(ids[n]),
                              empty='This cluster is empty. Esc goes back.')
        return sel

    def create(self):
        name = self.ui.ask('New cluster', 'Choose a name. The cluster may stay empty until you need it.',
                           validate=self.p.name_error, label='Name of the new cluster')
        if not name:
            return None
        cid = self.p.create(name)
        self.ui.say(f'Cluster "{self.p.name(cid)}" created. Undo: u in the main list.', 'ok')
        return cid

    def move(self, ids, dest):
        self.p.move(ids, dest)
        self.ui.say(f'{plural(len(ids), "item")} moved to "{self.p.name(dest)}". Undo: u in the main list.', 'ok')

    def open_cluster(self, cid=None):
        if cid is None:
            cid = self.pick_cluster('Open which cluster?', 'Choose the cluster whose items you want to look at or move.')
        sel = None
        while cid is not None and cid in self.p.clusters:
            ids = sorted(self.p.clusters[cid])
            sel = self.pick_items(self.p.name(cid), 'Tick items with Space, or just press Enter to move the highlighted one.',
                                  ids, checked=sel)
            if sel is None:
                return
            dest = self.pick_cluster(f'Move {plural(len(sel), "item")} to…',
                                     'Choose the destination, or create a new cluster.',
                                     exclude=cid, new=True)
            if dest is not None:
                self.move([ids[n] for n in sel], dest)
                return

    def new_cluster(self, cid=None):
        cid = self.create()
        if cid is None:
            return
        name = self.p.name(cid)
        if self.ui.dialog(f'"{name}" is ready',
                          ['The cluster is empty. Put items into it now?',
                           'You can also fill it later from any other cluster.'],
                          ['Leave it empty', 'Add items now']) != 1:
            return
        ids = [i for i in range(len(self.p.items)) if i not in self.p.clusters[cid]]
        sel = self.pick_items(f'Add to {name}',
                              'Tick the items for the new cluster. The cluster each item is in now is shown on the right.',
                              ids, owner=True, label='Add')
        if sel:
            self.move([ids[n] for n in sel], cid)

    def search(self, cid=None):
        ids = list(range(len(self.p.items)))
        sel = self.pick_items('Search all items',
                              'Type to filter by item or cluster name. Press Enter to keep the filter, a to tick every match.',
                              ids, owner=True, search=True)
        if not sel:
            return
        dest = self.pick_cluster(f'Move {plural(len(sel), "item")} to…',
                                 'Choose the destination, or create a new cluster.', new=True)
        if dest is not None:
            self.move([ids[n] for n in sel], dest)

    def rename(self, cid=None):
        p = self.p
        if cid is None:
            cid = self.pick_cluster('Rename which cluster?',
                                    'Renaming applies everywhere: saved memory and prefix rules follow the new name.')
        if cid is None:
            return
        if p.special(cid):
            self.ui.say('System clusters cannot be renamed.', 'warn')
            return
        old = p.name(cid)
        name = self.ui.ask('Rename cluster',
                           'The new name is saved globally when you finish. Saved memory and prefix rules follow it.',
                           default=old, validate=lambda t: p.name_error(t, skip=cid),
                           label=f'New name for "{old}"')
        if name and name != old:
            p.rename(cid, name)
            self.ui.say(f'Renamed "{old}" to "{name}". Saved when you finish. Undo: u.', 'ok')

    def merge(self, cid=None):
        p = self.p
        source = cid if cid is not None else self.pick_cluster('Merge: which cluster should disappear?')
        if source is None:
            return
        if p.special(source):
            self.ui.say('System clusters cannot be merged away.', 'warn')
            return
        a = p.name(source)
        dest = self.pick_cluster(f'Merge "{a}" into…', 'Everything in it moves to the cluster you choose.', exclude=source)
        if dest is not None:
            b = p.name(dest)
            p.merge(source, dest)
            self.ui.say(f'Merged "{a}" into "{b}". Undo: u.', 'ok')

    def delete(self, cid=None):
        p = self.p
        if cid is None:
            cid = self.pick_cluster('Delete which cluster?', 'No file is deleted. Its items go to Needs Review.')
        if cid is None:
            return
        if p.special(cid):
            self.ui.say('System clusters cannot be deleted.', 'warn')
            return
        n, name = len(p.clusters[cid]), p.name(cid)
        lines = [
            'The cluster is removed from this plan. No file is deleted.',
            f'Its {plural(n, "item")} will go to "Needs Review".' if n else 'It is empty, so nothing else changes.',
            'You can undo this with u.',
        ]
        if self.ui.dialog(f'Delete "{name}"?', lines, ['Keep it', 'Delete cluster'], default=0, danger=(1,)) == 1:
            p.delete(cid)
            self.ui.say(f'Cluster "{name}" removed. Undo: u.', 'ok')

    def prefix_rule(self, cid=None):
        p, core = self.p, self.p.core
        if cid is None:
            cid = self.pick_cluster('Prefix rule: for which cluster?', 'Future names starting with the prefix will go there.')
        if cid is None:
            return
        if p.special(cid):
            self.ui.say('Rules cannot target this cluster.', 'warn')
            return

        def hits_for(text):
            t = core.normalized(text)
            return [i for i, x in enumerate(p.items) if t and core.prefix_matches(core.normalized(x.name), t)]

        valid = lambda t: '' if not t.strip() or len(core.normalized(t)) >= core.MIN_PREFIX_LEN else f'Use at least {core.MIN_PREFIX_LEN} characters.'
        info = lambda t: f'{plural(len(hits_for(t)), "item")} in this backup start with this text.' if t.strip() else ''
        text = self.ui.ask('Prefix rule',
                           f'Future items whose name starts with this text always go to "{p.name(cid)}".',
                           validate=valid, info=info, label='Names starting with')
        if not text:
            return
        prefix = core.normalized(text)
        hits = hits_for(text)
        if not hits:
            self.ui.say('No item in this backup starts with that text.', 'warn')
            return
        lines = [f'{plural(len(hits), "item")} match, for example:'] + ['   ' + p.items[i].name for i in hits[:4]]
        lines += ['', 'The rule is saved immediately and also applies to future backups.']
        if self.ui.dialog('Save this rule?', lines, ['Cancel', 'Save rule and assign items']) != 1:
            return
        cid = p.materialize(cid)
        p.reg.add_prefix_rule(prefix, cid)
        self.move(hits, cid)

    def reset(self, cid=None):
        if self.ui.dialog('Show the suggestion again?',
                          ['Your edits in this session are discarded and the automatic suggestion returns.',
                           'You can undo this with u.'],
                          ['No, keep my edits', 'Yes, reset'], default=0, danger=(1,)) == 1:
            self.p._edit()
            self.p.reset()
            self.ui.say('Suggestion restored. Undo: u.', 'ok')

    def history(self, forward):
        ok = self.p.step_forward() if forward else self.p.step_back()
        word = 'redo' if forward else 'undo'
        self.ui.say(f'Done: {word}.' if ok else f'Nothing to {word}.', 'ok' if ok else 'warn')

    def save(self, cid=None):
        self.p.save_draft()
        self.ui.say('Draft saved. It is restored the next time you open this backup.', 'ok')

    def accept(self, cid=None):
        p, core, ui = self.p, self.p.core, self.ui
        review = len(p.clusters.get(p.reg.review_id, ()))
        empty = [c for c in p.clusters if not p.clusters[c]]
        lines = [f'{plural(len(p.items), "item")} in {plural(len(p.clusters), "cluster")}.']
        if review:
            lines.append(f'{review} still in "Needs Review". That is fine: they stay together in one folder.')
        if empty and not self.preview:
            lines.append(f'{plural(len(empty), "empty cluster")} will become empty folders.')
        lines += [f'Rename: "{p.reg.get_name(c)}" {ui.g["arrow"]} "{n}" (applies everywhere)'
                  for c, n in p.renames().items()]
        lines.append('')
        if self.preview:
            lines.append('Today\'s backup is preview-only.')
            lines.append('Your clustering is saved globally as learned examples and prefix rules,')
            lines.append('and will be applied automatically to future backups.')
            lines.append('No file or folder moves today.')
            buttons = ['Back to editing', 'Save preview']
        else:
            lines.append('Items are moved (never copied or deleted) into Clusters/ inside this backup')
            lines.append('and every move is verified. If anything fails, everything is rolled back.')
            buttons = ['Back to editing', 'Continue…']
        if ui.dialog('Finish and accept', lines, buttons) != 1:
            return False
        if self.preview:
            p.publish()
            core.validate(p.items, p.groups())
            p.reg.save(p.backup, p.items, p.groups(), p.decided, 'preview')
            p.save_draft()
            ui.say('Preview saved. No file or folder was moved.', 'ok')
            return True
        core.preflight(p.backup, p.items, [p.name(c) for c in p.clusters])
        word = ui.ask('Confirm', 'This is the last step before files move.',
                      require='ORGANIZE',
                      label='Type ORGANIZE to move the items into Clusters/',
                      info=lambda t: 'No copies are made. Press Enter when you typed it.')
        if word != 'ORGANIZE':
            ui.say('Cancelled. Nothing was saved or moved.', 'warn')
            return False
        ui.busy('Moving items and verifying every move…')
        p.publish()
        p.save_draft()
        root, count = core.commit(p.backup, p.items, p.groups(), p.decided, p.reg)
        ui.dialog('Done', [f'{plural(count, "item")} moved and verified in:', str(root)], ['Close'])
        ui.say(f'Organized and verified: {plural(count, "item")}.', 'ok')
        return True

    def leave(self):
        if not self.p.dirty():
            return True
        n = self.ui.dialog('You have unsaved edits', ['What should happen to your changes?'],
                           ['Keep editing', 'Save draft and leave', 'Leave without saving'],
                           default=0, danger=(2,))
        if n == 1:
            self.p.save_draft()
            self.ui.say('Draft saved.', 'ok')
        return n in (1, 2)

    def actions_menu(self, cid=None):
        rows = [Row(label, f'[{key}]') for key, label, _, _ in ACTIONS]
        detail = lambda i: [(ACTIONS[i][1], 'bold'), ('', ''), (ACTIONS[i][2], 'normal')] + \
                           ([('', ''), (f'Uses the highlighted cluster: {self.p.name(cid)}' if cid else '', 'dim')]
                            if ACTIONS[i][3] else [])
        _, n = self.ui.pick('All actions', rows,
                            'Choose what to do. Actions that need a cluster use the one highlighted in the main list.',
                            enter_label='Run', detail=detail)
        if n is not None:
            return self.acts[ACTIONS[n][0]](cid)

    def run(self):
        ui, p = self.ui, self.p
        focus, last = None, 0
        keys = tuple(self.acts)
        try:
            with ui.at(p.backup.name):
                while True:
                    ui.badges = self.badges()
                    rows, ids = self.cluster_rows()
                    start = ids.index(focus) if focus in ids else min(last, len(ids) - 1)
                    k, n = ui.pick(None, rows, self.guidance(), start=start, keys=keys,
                                   hints=self.dash_hints(), help=DASH_HELP,
                                   detail=lambda i: self.cluster_detail(ids[i]),
                                   enter_label='Open', empty='No clusters.', noun='clusters')
                    if k is None:
                        if self.leave():
                            return
                        continue
                    if n is not None and n < len(ids):
                        focus, last = ids[n], n
                    try:
                        done = self.open_cluster(focus) if k == 'enter' else self.acts[k](focus)
                        if done is True:
                            return
                    except (ValueError, OSError, RuntimeError) as e:
                        ui.say(f'Error: {e}', 'err')
                    except Exception as e:
                        path = log_exception()
                        ui.say(f'Unexpected error: {e}.' + (f' Details: {path}' if path else ''), 'err')
        finally:
            ui.badges = []


def session_loop(ui, core, reg):
    cur, g = 0, ui.g
    root = core.backup_root()
    while True:
        try:
            backups = core.list_backups()
        except OSError as e:
            if ui.dialog('Backup drive not available',
                         [str(e), 'Check that the drive is mounted, then try again.'],
                         ['Retry', 'Quit']) == 0:
                continue
            return
        status = {r['backup_name']: r['status'] for r in reg.db.execute('SELECT backup_name,status FROM backups')}
        today = date.today()
        rows = []
        for b in backups:
            text, style, icon = STATUS.get(status.get(b.name, 'not reviewed'), STATUS['not reviewed'])
            try:
                when = ' (today: preview only)' if core.backup_date(b) == today else ''
            except ValueError:
                when = ' (invalid date)'
            rows.append(Row(b.name, text + when, None, style, g[icon] if icon else ''))

        def detail(i):
            b, st = backups[i], status.get(backups[i].name, 'not reviewed')
            return [
                (b.name, 'bold'), (str(b), 'dim'), ('', ''),
                (STATUS.get(st, STATUS['not reviewed'])[0], 'normal'),
                (STATUS_HELP.get(st, ''), 'dim'),
            ]

        k, n = ui.pick(None, rows, f'Choose a backup to review. Folder: {root}',
                       start=min(cur, max(0, len(rows) - 1)), keys=('r',),
                       hints=[(f'{g["up"]}{g["down"]}', 'Move'), ('Enter', 'Open'),
                              ('r', 'Refresh'), ('/', 'Search'), ('Esc', 'Quit')],
                       detail=detail, enter_label='Open', noun='backups',
                       empty=f'No backup folders named d-(YYYY-MM-DD) were found in {root}.')
        if k is None:
            return
        if k == 'r':
            ui.say('List refreshed.', 'info')
            continue
        cur, backup = n, backups[n]
        try:
            if core.backup_date(backup) > date.today():
                ui.say('Future-dated backup rejected.', 'err')
            elif status.get(backup.name) in core.PROTECTED_STATUSES:
                ui.say(f'This backup is {STATUS[status[backup.name]][0].lower()}; reprocessing is blocked.', 'err')
            else:
                ui.busy('Reading the list of items…')
                items = core.scan_top_level(backup)
                if items:
                    Review(ui, Plan(core, reg, backup, items)).run()
                else:
                    ui.say('No unorganized top-level items found.', 'info')
        except (ValueError, OSError, RuntimeError) as e:
            ui.say(f'Error: {e}', 'err')
        except Exception as e:
            path = log_exception()
            ui.say(f'Unexpected error: {e}.' + (f' Details: {path}' if path else ''), 'err')


def session(scr, core, reg):
    session_loop(Ui(CursesCanvas(scr)), core, reg)


def run(core, reg):
    import locale
    locale.setlocale(locale.LC_ALL, '')
    curses.wrapper(session, core, reg)
