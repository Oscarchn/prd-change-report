#!/usr/bin/env python3
"""Build a one-page change report for a PRD that mixes text, HTML prototypes and diagrams.

Each kind of content is compared the way a reviewer looks at it: Markdown by
section, prototypes by screenshot and visible copy in named states, diagrams by
picture and by source text. Screenshots carry the position of every visible
piece of text, so the report can point at what changed even when the layout
was redone.
"""
import argparse
import base64
import datetime
import difflib
import fcntl
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path

from PIL import Image, ImageChops

WORKTREE = 'WORKTREE'
SNAPSHOT_META = 'snapshot.json'
PROBE_ID = '__prd_change_probe'
MAX_SHOT = 16000
MAX_SPOTS = 40
PLACEHOLDER_PAGE = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"></head>'
                    '<body style="margin:0;height:100vh;display:grid;place-items:center;background:#f4f5f7;'
                    'font:600 28px -apple-system,PingFang SC,sans-serif;color:#8a8f98">{word}</body></html>')
ASSETS = Path(__file__).resolve().parent / 'assets'

# ---------------------------------------------------------------- versions


def is_snapshot(ref):
    """A version can be a plain folder of files instead of a git commit (e.g. exported from Feishu)."""
    return isinstance(ref, str) and os.path.isabs(ref) and Path(ref).is_dir()


def read_version(repo, ref, path):
    if is_snapshot(ref):
        p = Path(ref) / path
        return p.read_bytes() if p.is_file() else None
    if ref == WORKTREE:
        p = Path(repo) / path
        return p.read_bytes() if p.exists() else None
    r = subprocess.run(['git', '-C', str(repo), 'show', f'{ref}:{path}'], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def snapshot_meta(ref):
    p = Path(ref) / SNAPSHOT_META
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def describe_ref(repo, ref):
    def git(*a):
        return subprocess.run(['git', '-C', str(repo), *a], capture_output=True, text=True).stdout.strip()
    if is_snapshot(ref):
        meta = snapshot_meta(ref)
        return f'飞书 revision {meta["revision"]}' if meta.get('revision') else Path(ref).name
    if ref == WORKTREE:
        dirty = bool(git('status', '--porcelain', '--untracked-files=normal'))
        return git('rev-parse', '--short', 'HEAD') + ('（含未提交改动）' if dirty else '')
    return git('rev-parse', '--short', ref)


def to_lines(data):
    return [ln.rstrip() for ln in data.decode('utf-8', errors='replace').splitlines()]

# ---------------------------------------------------------------- text diff


HEADING = re.compile(r'^(#{1,6})\s+(.*?)\s*#*\s*$')
FENCE = re.compile(r'^\s*(`{3,}|~{3,})')


def heading_paths(lines):
    stack, out, fence_char, fence_len = [], [], None, 0
    for ln in lines:
        fm = FENCE.match(ln)
        if fm:
            marker = fm.group(1)
            if fence_char is None:
                fence_char, fence_len = marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and not ln[fm.end():].strip():
                fence_char, fence_len = None, 0
        m = None if fence_char else HEADING.match(ln)
        if m:
            lvl = len(m.group(1))
            stack = [(l, t) for l, t in stack if l < lvl] + [(lvl, m.group(2))]
        out.append(tuple(t for _, t in stack))
    return out


def similarity(a, b):
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return sm.ratio() if sm.quick_ratio() > 0.5 else 0.0


def pair_lines(olds, news, threshold=0.5):
    """Order-preserving pairing of the lines inside one replaced block."""
    if len(olds) * len(news) > 60000:
        return [(oi, None) for oi in range(len(olds))] + [(None, nj) for nj in range(len(news))]
    pairs, start = [], 0
    for nj, n in enumerate(news):
        best, best_r = None, threshold
        if n.strip():
            for oi in range(start, len(olds)):
                if olds[oi].strip():
                    r = similarity(olds[oi], n)
                    if r > best_r:
                        best, best_r = oi, r
        if best is None:
            pairs.append((None, nj))
        else:
            pairs.extend((oi, None) for oi in range(start, best))
            pairs.append((best, nj))
            start = best + 1
    pairs.extend((oi, None) for oi in range(start, len(olds)))
    return pairs


def diff_lines(a, b):
    """Return changes as dicts: kind mod/add/del, old/new text and 1-based line numbers."""
    changes = []
    # Blank lines carry no meaning here; leaving them in makes moved spacing look like edits.
    ia = [i for i, ln in enumerate(a) if ln.strip()]
    ib = [j for j, ln in enumerate(b) if ln.strip()]
    fa, fb = [a[i] for i in ia], [b[j] for j in ib]
    sm = difflib.SequenceMatcher(None, fa, fb, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        for oi, nj in pair_lines(fa[i1:i2], fb[j1:j2]):
            old = fa[i1 + oi] if oi is not None else None
            new = fb[j1 + nj] if nj is not None else None
            kind = 'mod' if old is not None and new is not None else ('add' if old is None else 'del')
            changes.append({'kind': kind, 'old': old, 'new': new,
                            'old_no': ia[i1 + oi] + 1 if oi is not None else None,
                            'new_no': ib[j1 + nj] + 1 if nj is not None else None})
    return changes


def diff_markdown(a, b):
    pa, pb = heading_paths(a), heading_paths(b)
    changes = diff_lines(a, b)
    for c in changes:
        c['path'] = list(pb[c['new_no'] - 1] if c['new_no'] else pa[c['old_no'] - 1])
    return changes


def inline_diff(old, new):
    """Return (old_html, new_html) with <del>/<ins> around the changed runs."""
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    segs = [['equal' if t == 'equal' else 'change', old[i1:i2], new[j1:j2]]
            for t, i1, i2, j1, j2 in sm.get_opcodes()]
    out = []
    for k, s in enumerate(segs):
        # A one- or two-character match between two edits reads as confetti; fold it into the edit.
        short_eq = s[0] == 'equal' and len(s[1]) <= 2 and 0 < k < len(segs) - 1
        if out and out[-1][0] == 'change' and (s[0] == 'change' or short_eq):
            out[-1][1] += s[1]
            out[-1][2] += s[2]
        else:
            out.append(list(s))
    esc = html.escape
    old_html = ''.join(esc(o) if t == 'equal' else (f'<del>{esc(o)}</del>' if o else '') for t, o, _ in out)
    new_html = ''.join(esc(n) if t == 'equal' else (f'<ins>{esc(n)}</ins>' if n else '') for t, _, n in out)
    return old_html, new_html


def count_kinds(changes):
    return {k: sum(1 for c in changes if c['kind'] == k) for k in ('mod', 'add', 'del')}

# ---------------------------------------------------------------- image diff


def row_tokens(im):
    """Collapse runs of identical pixel rows so pure spacing changes do not count."""
    w, h = im.size
    data, stride = im.tobytes(), w * 3
    toks, spans, prev = [], [], None
    for y in range(h):
        row = data[y * stride:(y + 1) * stride]
        if row == prev:
            spans[-1][1] = y + 1
        else:
            toks.append(hash(row))
            spans.append([y, y + 1])
            prev = row
    return toks, spans


def image_bands(before, after, merge_gap=24):
    """Align the two images row by row; return [a0, a1, b0, b1] bands that differ.

    Row alignment keeps content that only moved down (because something was
    inserted above it) from being reported as changed.
    """
    ta, sa = row_tokens(before)
    tb, sb = row_tokens(after)
    raw = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        a0 = sa[i1][0] if i1 < len(sa) else before.height
        a1 = sa[i2 - 1][1] if i2 > i1 else a0
        b0 = sb[j1][0] if j1 < len(sb) else after.height
        b1 = sb[j2 - 1][1] if j2 > j1 else b0
        raw.append([a0, a1, b0, b1])
    merged = []
    for r in raw:
        if merged and r[0] - merged[-1][1] <= merge_gap and r[2] - merged[-1][3] <= merge_gap:
            merged[-1][1], merged[-1][3] = r[1], r[3]
        else:
            merged.append(r)
    return merged


def changed_strips(before, after, gap=24):
    """Column ranges that differ at all. Different widths fall back to full width.

    Aligning rows inside each strip keeps an unchanged panel (say, the page behind
    a drawer) from hiding that the other panel only shifted, even when one image
    grew or shrank vertically.
    """
    w = after.width
    if before.width != after.width:
        return [(0, w)]
    h = max(before.height, after.height)
    if h == 0:
        return []

    def pad_to_height(im):
        if im.height == h:
            return im
        out = Image.new('RGB', (w, h), 'white')
        out.paste(im, (0, 0))
        if im.height > 0:
            tail = im.crop((0, im.height - 1, w, im.height)).resize((w, h - im.height), Image.NEAREST)
            out.paste(tail, (0, im.height))
        return out

    pb, pa = pad_to_height(before), pad_to_height(after)
    r, g, b = ImageChops.difference(pb, pa).split()
    cols = ImageChops.lighter(ImageChops.lighter(r, g), b).transpose(Image.TRANSPOSE).tobytes()
    strips = []
    for x in range(w):
        if cols.count(0, x * h, (x + 1) * h) == h:
            continue
        if strips and x - strips[-1][1] <= gap:
            strips[-1][1] = x + 1
        else:
            strips.append([x, x + 1])
    return [tuple(s) for s in strips]


def is_shift_noise(before, after, band, tol=3, thresh=48, limit=4):
    """True when a band differs only by a few rows of vertical drift.

    Content inserted above with a fractional height makes the browser snap later
    rows a pixel differently. Each pixel is accepted if the other image has a
    similar pixel within tol rows.
    """
    a0, a1, b0, b1 = band
    ha, hb = a1 - a0, b1 - b0
    if max(ha, hb) <= tol:
        return True
    if not ha or not hb or abs(ha - hb) > tol:
        return False
    w, h = before.width, max(ha, hb)

    def window(im, y0):
        out = Image.new('RGB', (w, h), 'white')
        top, bot = max(0, y0), min(im.height, y0 + h)
        if bot > top:
            out.paste(im.crop((0, top, w, bot)), (0, top - y0))
        return out

    for src, s0, oth, o0 in ((after, b0, before, a0), (before, a0, after, b0)):
        base, best = window(src, s0), None
        for dy in range(-tol, tol + 1):
            r, g, b = ImageChops.difference(base, window(oth, o0 + dy)).split()
            d = ImageChops.lighter(ImageChops.lighter(r, g), b)
            best = d if best is None else ImageChops.darker(best, d)
        if sum(best.histogram()[thresh + 1:]) > limit:
            return False
    return True


def _crop_bg(c):
    cw, ch = c.size
    corners = [c.getpixel((0, 0)), c.getpixel((cw - 1, 0)), c.getpixel((0, ch - 1)), c.getpixel((cw - 1, ch - 1))]
    return max(corners, key=corners.count)


def band_xrange(before, after, band):
    a0, a1, b0, b1 = band
    w = after.width
    if a1 - a0 == b1 - b0 and a1 > a0:
        bbox = ImageChops.difference(before.crop((0, a0, w, a1)), after.crop((0, b0, w, b1))).getbbox()
        if bbox:
            return bbox[0], bbox[2]
    xs = []
    for im, y0, y1 in ((before, a0, a1), (after, b0, b1)):
        if y1 > y0:
            c = im.crop((0, y0, w, y1))
            bb = ImageChops.difference(c, Image.new('RGB', c.size, _crop_bg(c))).getbbox()
            if bb:
                xs.append((bb[0], bb[2]))
    return (min(x[0] for x in xs), max(x[1] for x in xs)) if xs else (0, w)

# ---------------------------------------------------------------- text on the picture


def match_items(before, after):
    """Pair the visible text items of two renders.

    Items are dicts with text 't' and box 'b'. Returns (link, changes): link[i]
    is the index of the after item showing the same text as before item i (or
    -1); changes are dicts with kind and the before/after item index.
    Reading order is matched first, so repeated labels pair with their
    neighbours; text that only moved is still paired afterwards.
    """
    def order(items):
        return sorted(range(len(items)), key=lambda i: (items[i]['b'][1] // 4, items[i]['b'][0]))

    ob, oa = order(before), order(after)
    link, used_a = [-1] * len(before), set()
    sm = difflib.SequenceMatcher(None, [before[i]['t'] for i in ob], [after[j]['t'] for j in oa], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            for k in range(i2 - i1):
                link[ob[i1 + k]] = oa[j1 + k]
                used_a.add(oa[j1 + k])
    pool = {}
    for i in ob:
        if link[i] < 0:
            pool.setdefault(before[i]['t'], []).append(i)
    for j in oa:
        if j not in used_a and pool.get(after[j]['t']):
            i = pool[after[j]['t']].pop(0)
            link[i] = j
            used_a.add(j)
    rest_b = [i for i in ob if link[i] < 0]
    rest_a = [j for j in oa if j not in used_a]
    cands = []
    if len(rest_b) * len(rest_a) <= 60000:
        for j in rest_a:
            for i in rest_b:
                r = similarity(before[i]['t'], after[j]['t'])
                if r > 0.5:
                    cands.append((r, i, j))
    cands.sort(key=lambda c: -c[0])
    mods, taken_b, taken_a = [], set(), set()
    for _, i, j in cands:
        if i not in taken_b and j not in taken_a:
            taken_b.add(i)
            taken_a.add(j)
            mods.append({'kind': 'mod', 'b': i, 'a': j})
    changes = mods
    changes += [{'kind': 'del', 'b': i, 'a': None} for i in rest_b if i not in taken_b]
    changes += [{'kind': 'add', 'b': None, 'a': j} for j in rest_a if j not in taken_a]

    def ypos(c):
        box = after[c['a']]['b'] if c['a'] is not None else before[c['b']]['b']
        return box[1], box[0]
    changes.sort(key=ypos)
    return link, changes


def cluster_boxes(boxes, gap):
    """Group boxes that touch once grown by gap; return lists of indices."""
    parent = list(range(len(boxes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(boxes):
        for j in range(i + 1, len(boxes)):
            b = boxes[j]
            if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(len(boxes)):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: min((boxes[i][1], boxes[i][0]) for i in g))


def union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def short(s, n=18):
    s = ' '.join(str(s).split())
    return s if len(s) <= n else s[:n - 1] + '…'


def change_note(c, limit=18):
    if c['kind'] == 'mod':
        old, new = ' '.join(c['old'].split()), ' '.join(c['new'].split())
        p = len(os.path.commonprefix([old, new]))
        # Long labels often share a prefix; show where they start to differ.
        start = max(0, p - 4) if p > 8 else 0
        lead = '…' if start else ''
        return f'「{lead}{short(old[start:], limit)}」→「{lead}{short(new[start:], limit)}」'
    return f'{"新增" if c["kind"] == "add" else "删除"}「{short(c["new"] if c["kind"] == "add" else c["old"], limit)}」'


def spot_note(changes, fallback):
    if not changes:
        return fallback
    notes = [change_note(c) for c in changes[:2]]
    return '、'.join(notes) + (f' 等 {len(changes)} 处文字' if len(changes) > 2 else '')


def text_spots(view):
    """Change spots built from text positions: works even when the whole layout moved."""
    ch, ib, ia = view['ch'], view['ib'], view['ia']
    spots = []
    for side, kinds in (('a', ('add', 'mod')), ('b', ('del',))):
        idx = [n for n, c in enumerate(ch) if c['kind'] in kinds]
        boxes = [(ia if side == 'a' else ib)[ch[n][side]] for n in idx]
        gap = 28
        groups = cluster_boxes(boxes, gap)
        while len(groups) > MAX_SPOTS and gap < 400:
            gap *= 2
            groups = cluster_boxes(boxes, gap)
        for g in groups:
            members = [ch[idx[k]] for k in g]
            spot = {'kind': 'del' if side == 'b' else ('add' if all(c['kind'] == 'add' for c in members) else 'mod'),
                    'b': None, 'a': None, 'note': spot_note(members, '')}
            spot[side] = union([boxes[k] for k in g])
            if side == 'a':
                olds = [ib[c['b']] for c in members if c['b'] is not None]
                spot['b'] = union(olds) if olds else None
            spots.append(spot)
    spots.sort(key=lambda s: ((s['a'] or s['b'])[1], (s['a'] or s['b'])[0]))
    return spots


def inside(box, region, pad=4):
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return region[0] - pad <= cx <= region[2] + pad and region[1] - pad <= cy <= region[3] + pad


def scale_items(items, f, w, h):
    out = []
    for it in items or []:
        b = [round(v * f) for v in it['b']]
        b = [max(0, b[0]), max(0, b[1]), min(w, b[2]), min(h, b[3])]
        if b[2] - b[0] >= 2 and b[3] - b[1] >= 2:
            out.append({'t': it['t'], 'c': it.get('c', ''), 'b': b})
    return out


def compare_images(before, after, out_dir, stem, items=None, max_spots=12):
    """Save both pictures at a common width and describe where they differ.

    items is an optional (before_items, after_items) pair of text positions from
    the browser. The result carries everything the report's viewer needs.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    res = {'before_size': before.size, 'after_size': after.size, 'resized': False}
    fb = fa = 1.0
    if before.size[0] != after.size[0]:
        w = min(before.width, after.width)
        fb, fa = w / before.width, w / after.width
        before = before.resize((w, round(before.height * fb)), Image.LANCZOS)
        after = after.resize((w, round(after.height * fa)), Image.LANCZOS)
        res['resized'] = True
    w = after.width
    found = []
    for sx0, sx1 in changed_strips(before, after):
        sb = before.crop((sx0, 0, sx1, before.height))
        sa = after.crop((sx0, 0, sx1, after.height))
        for band in image_bands(sb, sa):
            if is_shift_noise(sb, sa, band):
                continue
            x0, x1 = band_xrange(sb, sa, band)
            found.append((band, (max(0, sx0 + x0 - 6), min(w, sx0 + x1 + 6))))
    found.sort(key=lambda f: (f[0][2], f[1][0]))
    area = sum((x1 - x0) * max(a1 - a0, b1 - b0) for (a0, a1, b0, b1), (x0, x1) in found)
    res['ratio'] = min(1.0, area / (w * max(before.height, after.height, 1)))
    res['pixel_bands'] = len(found)
    res['overall'] = res['resized'] or res['ratio'] > 0.6 or len(found) > max_spots

    tb = scale_items(items[0] if items else None, fb, w, before.height)
    ta = scale_items(items[1] if items else None, fa, w, after.height)
    link, changes = match_items(tb, ta)
    for c in changes:
        c['old'] = tb[c['b']]['t'] if c['b'] is not None else None
        c['new'] = ta[c['a']]['t'] if c['a'] is not None else None
        c['ctx'] = (ta[c['a']] if c['a'] is not None else tb[c['b']])['c']
    res['text'] = changes
    view = {'w': w, 'hb': before.height, 'ha': after.height,
            'ib': [t['b'] for t in tb], 'ia': [t['b'] for t in ta], 'link': link,
            'ch': [{'kind': c['kind'], 'b': c['b'], 'a': c['a'], 'old': c['old'], 'new': c['new']} for c in changes]}

    if not found:
        spots, res['mode'] = [], 'same'
    elif not res['overall']:
        res['mode'], spots = 'pixel', []
        for (a0, a1, b0, b1), (x0, x1) in found:
            kind = 'add' if a1 == a0 else ('del' if b1 == b0 else 'mod')
            sb, sa = [x0, a0, x1, a1], [x0, b0, x1, b1]
            near = [c for c in changes if (c['a'] is not None and inside(ta[c['a']]['b'], sa))
                    or (c['a'] is None and inside(tb[c['b']]['b'], sb))]
            fallback = {'add': '新增内容', 'del': '删除内容', 'mod': '画面改动'}[kind]
            spots.append({'kind': kind, 'b': sb, 'a': sa, 'note': spot_note(near, fallback)})
    elif changes:
        res['mode'], spots = 'text', text_spots(view)
    else:
        res['mode'], spots = 'whole', []
    res['spots'] = spots
    res['before'], res['after'] = f'{stem}-before.png', f'{stem}-after.png'
    before.save(out_dir / res['before'], optimize=True)
    after.save(out_dir / res['after'], optimize=True)
    view.update(src=[f'img/{res["before"]}', f'img/{res["after"]}'], spots=spots, mode=res['mode'],
                overall=res['overall'], resized=res['resized'])
    res['view'] = view
    return res

# ---------------------------------------------------------------- browser capture


def needs_browser(cfg):
    return bool(cfg.get('prototypes')) or any(
        d.get('image', '').lower().endswith('.svg') for d in cfg.get('diagrams', []))


def find_browser():
    sandbox = ['--no-sandbox'] if hasattr(os, 'geteuid') and os.geteuid() == 0 else []
    env = os.environ.get('PRD_DIFF_BROWSER')
    if env:
        resolved = shutil.which(env) or (env if Path(env).is_file() else None)
        if not resolved:
            raise SystemExit(f'PRD_DIFF_BROWSER does not exist or is not executable: {env}')
        flags = ['--headless=new' if 'chrome' in Path(resolved).name.lower() and 'headless' not in Path(resolved).name.lower() else '--headless']
        return resolved, flags + sandbox
    for cache_root in (Path.home() / 'Library/Caches/ms-playwright', Path.home() / '.cache/ms-playwright'):
        shells = sorted(cache_root.glob('chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell'))
        if shells:
            return str(shells[-1]), ['--headless'] + sandbox
    chrome_mac = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
    if Path(chrome_mac).exists():
        return chrome_mac, ['--headless=new'] + sandbox
    for name in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser'):
        found = shutil.which(name)
        if found:
            return found, ['--headless=new'] + sandbox
    raise SystemExit('No headless Chromium found; set PRD_DIFF_BROWSER to a Chrome binary.')


class Browser:
    def __init__(self, work):
        self.bin, self.flags = find_browser()
        self.work = Path(work)
        self.n = 0
        self.inject = (ASSETS / 'probe.html').read_text(encoding='utf-8')

    def _run(self, size, extra, url):
        cmd = [self.bin, *self.flags, '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1',
               f'--window-size={size[0]},{size[1]}', '--virtual-time-budget=5000',
               f'--user-data-dir={self.work / "profile"}', *extra, url]
        return subprocess.run(cmd, capture_output=True, timeout=120)

    def _probe(self, url, size, png_path):
        screenshot = f'--screenshot={png_path}'
        res = self._run(size, ['--dump-dom', screenshot], url)
        dom = res.stdout.decode('utf-8', errors='replace')
        m = re.search(r'<script type="application/json" id="%s">(.*?)</script>' % PROBE_ID, dom, re.S)
        if not m:
            # Some Chromium builds only honor one headless command per invocation.
            png_path.unlink(missing_ok=True)
            res = self._run(size, ['--dump-dom'], url)
            dom = res.stdout.decode('utf-8', errors='replace')
            m = re.search(r'<script type="application/json" id="%s">(.*?)</script>' % PROBE_ID, dom, re.S)
            if not m:
                err = (res.stderr or b'').decode('utf-8', errors='replace').strip()[-300:]
                detail = f' (exit {res.returncode}: {err})' if res.returncode or err else ''
                raise RuntimeError(f'page probe missing for {png_path.name}{detail}')
        if not png_path.exists():
            res = self._run(size, [screenshot], url)
            if not png_path.exists():
                err = (res.stderr or b'').decode('utf-8', errors='replace').strip()[-300:]
                detail = f' (exit {res.returncode}: {err})' if res.returncode or err else ''
                raise RuntimeError(f'screenshot failed for {png_path.name}{detail}')
        return json.loads(m.group(1))

    def capture(self, page_html, js, viewport, full_page, png_path):
        """Render page_html after running js; save a screenshot and return the page probe.

        Text positions are read at the final window size, because a taller
        window re-centres modals and stretches 100vh layouts.
        """
        self.n += 1
        inj = self.inject.replace('__JS__', json.dumps(js or '').replace('</', '<\\/')).replace('__ID__', PROBE_ID)
        i = page_html.lower().rfind('</body>')
        wrapped = page_html[:i] + inj + page_html[i:] if i >= 0 else page_html + inj
        page = self.work / f'page{self.n}.html'
        page.write_text(wrapped, encoding='utf-8')
        url = page.as_uri()
        size = list(viewport)
        probe = self._probe(url, size, png_path)
        if full_page:
            target = [min(max(size[0], probe['w']), MAX_SHOT), min(max(size[1], probe['h']), MAX_SHOT)]
            if target != size:
                png_path.unlink()
                probe = self._probe(url, target, png_path)
        return probe

# ---------------------------------------------------------------- collect


def unmark(img):
    """Against a placeholder every word is "new"; marking them all only buries the picture."""
    img.update(mode='whole', spots=[], text=[], ratio=1.0)
    img['view'].update(mode='whole', spots=[], ch=[])


def collect_text(item, inputs):
    a, b = inputs[item['path']]
    res = {'label': item['label'], 'path': item['path'], 'missing': None, 'changes': []}
    if a is None or b is None:
        res['missing'] = 'both' if a is None and b is None else ('before' if a is None else 'after')
        return res
    if a != b:
        res['changes'] = diff_markdown(to_lines(a), to_lines(b))
    return res


def load_rgb(path):
    with Image.open(path) as im:
        return im.convert('RGB')


def collect_prototype(cfg, item, inputs, browser, img_dir):
    res = {'label': item['label'], 'path': item['path'], 'states': [], 'missing': None, 'skipped': []}
    pages = {}
    for side, data in zip(('before', 'after'), inputs[item['path']]):
        pages[side] = None if data is None else data.decode('utf-8', errors='replace')
    if pages['before'] is None and pages['after'] is None:
        res['missing'] = 'both'
        return res
    for side in ('before', 'after'):
        if pages[side] is None:
            # Added or removed prototype: compare against a placeholder so the existing side is still shown.
            res['missing'] = side
            pages[side] = PLACEHOLDER_PAGE.format(word='改前没有这个原型' if side == 'before' else '改后删除了这个原型')
    res['source_changed'] = pages['before'] != pages['after']
    if not res['source_changed']:
        return res
    seen = set()
    for st in item['states']:
        viewport = st.get('viewport') or item.get('viewport') or [1440, 900]
        full = st.get('full_page', item.get('full_page', True))
        stem = f"{item['id']}-{st['id']}"
        probes, shots = {}, {}
        for side in ('before', 'after'):
            raw = img_dir / f'{stem}-{side}-raw.png'
            js = '' if res['missing'] == side else st.get('js', '')
            probes[side] = browser.capture(pages[side], js, viewport, full, raw)
            shots[side] = load_rgb(raw)
            raw.unlink()
        if cfg.get('series') and st.get('js') and all(
                'is not defined' in (probes[s]['err'] or '') or res['missing'] == s for s in ('before', 'after')):
            # In a version series a state can belong to versions outside this pair: neither side has it.
            res['skipped'].append(st['label'])
            continue
        img = compare_images(shots['before'], shots['after'], img_dir, stem,
                             (probes['before']['items'], probes['after']['items']))
        if res['missing']:
            unmark(img)
        for n, c in enumerate(img['text']):
            c['ci'] = n
        fresh = [c for c in img['text'] if (c['old'], c['new']) not in seen]
        seen.update((c['old'], c['new']) for c in img['text'])
        res['states'].append({'id': st['id'], 'label': st['label'], 'js': st.get('js', ''), 'image': img,
                              'copy': fresh, 'copy_repeated': len(img['text']) - len(fresh),
                              'errors': {s: probes[s]['err'] for s in ('before', 'after')}})
    return res


def svg_labels(svg):
    out = []
    for m in re.finditer(r'<text\b[^>]*>(.*?)</text>', svg, re.S):
        t = html.unescape(re.sub(r'<[^>]+>', '', m.group(1))).strip()
        if t:
            out.append(t)
    return out


def collect_diagram(item, inputs, browser, img_dir):
    res = {'label': item['label'], 'path': item['image'], 'missing': None, 'image': None,
           'source': None, 'source_path': item.get('source')}
    imgs, items = {}, {}
    raws = dict(zip(('before', 'after'), inputs[item['image']]))
    if raws['before'] is None and raws['after'] is None:
        res['missing'] = 'both'
        return res
    for side in ('before', 'after'):
        data = raws[side]
        if data is None:
            res['missing'] = side
            imgs[side], items[side] = None, []
            continue
        if side == 'after' and data == raws['before']:
            imgs[side], items[side] = imgs['before'], items['before']
            continue
        raw = img_dir / f"{item['id']}-{side}-raw.png"
        if item['image'].lower().endswith('.svg'):
            page = ('<!doctype html><meta charset="utf-8"><body style="margin:0;background:#fff">'
                    + data.decode('utf-8', errors='replace') + '</body>')
            items[side] = browser.capture(page, '', item.get('viewport') or [1200, 800], True, raw)['items']
        else:
            raw.write_bytes(data)
            items[side] = []
        imgs[side] = load_rgb(raw)
        raw.unlink()
    for side, other in (('before', 'after'), ('after', 'before')):
        if imgs[side] is None:
            # Added or removed picture: a blank stand-in keeps the viewer and its spots working.
            imgs[side] = Image.new('RGB', imgs[other].size, (244, 245, 247))
    res['identical'] = raws['before'] == raws['after']
    res['image'] = compare_images(imgs['before'], imgs['after'], img_dir, item['id'],
                                  (items['before'], items['after']))
    if res['missing']:
        unmark(res['image'])
    for n, c in enumerate(res['image']['text']):
        c['ci'] = n
    if item.get('source'):
        a, b = inputs[item['source']]
        if a is not None or b is not None:
            res['source'] = diff_lines(to_lines(a or b''), to_lines(b or b''))
    elif item['image'].lower().endswith('.svg'):
        res['source_path'] = '图上的文字'
        res['source'] = diff_lines(svg_labels((raws['before'] or b'').decode('utf-8', errors='replace')),
                                   svg_labels((raws['after'] or b'').decode('utf-8', errors='replace')))
    return res

# ---------------------------------------------------------------- render


KIND_NAME = {'mod': '改', 'add': '新增', 'del': '删除'}
SIDE_WORD = {'before': '改前没有（新增）', 'after': '改后没有（已删除）', 'both': '两个版本里都没有'}


def esc(s):
    return html.escape(str(s))


def mini_markdown(text):
    out, mode = [], None

    def close():
        nonlocal mode
        if mode:
            out.append(f'</{mode}>')
            mode = None

    def inline(s):
        s = esc(s)
        codes = []

        def save_code(m):
            codes.append(f'<code>{m.group(1)}</code>')
            return f'\x00CODE{len(codes) - 1}\x00'

        s = re.sub(r'`([^`]+)`', save_code, s)
        s = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', s)
        s = re.sub(r'\[([^\]]+)\]\((https?://[^)\s]+)\)',
                   r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
        return re.sub(r'\x00CODE(\d+)\x00', lambda m: codes[int(m.group(1))], s)

    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            close()
        elif s.startswith('#'):
            close()
            out.append(f'<h3>{inline(s.lstrip("#").strip())}</h3>')
        elif re.match(r'^[-*]\s+', s):
            if mode != 'ul':
                close()
                out.append('<ul>')
                mode = 'ul'
            item_text = re.sub(r'^[-*]\s+', '', s)
            out.append(f'<li>{inline(item_text)}</li>')
        elif re.match(r'^\d+[.、]\s*', s):
            if mode != 'ol':
                close()
                out.append('<ol>')
                mode = 'ol'
            item_text = re.sub(r'^\d+[.、]\s*', '', s)
            out.append(f'<li>{inline(item_text)}</li>')
        else:
            close()
            out.append(f'<p>{inline(s)}</p>')
    close()
    return '\n'.join(out)


def render_change(c, where=None, ci=None):
    attr = f' data-ci="{ci}" tabindex="0" title="点一下，在上面的画面里定位"' if ci is not None else ''
    parts = [f'<div class="chg{" locate" if ci is not None else ""}"{attr}>']
    if where:
        parts.append(f'<div class="where">{esc(where)}</div>')
    if c['kind'] == 'mod':
        o, n = inline_diff(c['old'], c['new'])
        parts.append(f'<div class="row old"><span class="lab">改前</span><div class="txt">{o}</div></div>')
        parts.append(f'<div class="row"><span class="lab">改后</span><div class="txt">{n}</div></div>')
    elif c['kind'] == 'add':
        parts.append(f'<div class="row"><span class="lab k-add">新增</span>'
                     f'<div class="txt"><ins>{esc(c["new"])}</ins></div></div>')
    else:
        parts.append(f'<div class="row old"><span class="lab k-del">删除</span>'
                     f'<div class="txt"><del>{esc(c["old"])}</del></div></div>')
    if c.get('ctx'):
        parts.append(f'<div class="ctx">所在位置：{esc(short(c["ctx"], 60))}</div>')
    parts.append('</div>')
    return ''.join(parts)


def kinds_text(changes):
    k = count_kinds(changes)
    bits = [f'{KIND_NAME[x]} {k[x]} 行' for x in ('mod', 'add', 'del') if k[x]]
    return '、'.join(bits) if bits else '没有变化'


def kind_chips(changes, unit='行'):
    k = count_kinds(changes)
    if not changes:
        return '<span class="chip-s same">没有变化</span>'
    return ''.join(f'<span class="chip-s k-{x}">{KIND_NAME[x]} {k[x]} {unit}</span>' for x in ('mod', 'add', 'del') if k[x])


def kind_bar(changes):
    k, total = count_kinds(changes), max(1, len(changes))
    return ('<div class="kbar">' + ''.join(f'<i class="k-{x}" style="flex:{k[x] / total:.4f}"></i>'
                                           for x in ('mod', 'add', 'del') if k[x]) + '</div>')


def section_of(path):
    if not path:
        return '（文首）'
    return path[1] if len(path) > 1 else path[0]


def render_text(t):
    if t['missing']:
        word = {'before': '这份文档是新增的', 'after': '这份文档被删除了', 'both': '两个版本里都找不到这份文档'}[t['missing']]
        return (f'<article class="glass doc reveal"><header><h3>{esc(t["label"])}</h3></header>'
                f'<div class="warn">{word}：<code>{esc(t["path"])}</code></div></article>')
    out = [f'<article class="glass doc reveal"><header><div><h3>{esc(t["label"])}</h3>'
           f'<div class="path">{esc(t["path"])}</div></div><div class="chips">{kind_chips(t["changes"])}</div></header>']
    if not t['changes']:
        return out[0] + '<p class="same">文字没有变化。</p></article>'
    out.append(kind_bar(t['changes']))
    groups = {}
    for c in t['changes']:
        groups.setdefault(section_of(c['path']), []).append(c)
    for name, items in groups.items():
        out.append(f'<details class="sec"><summary><span class="sname">{esc(name)}</span>'
                   f'<span class="chips">{kind_chips(items)}</span><i class="chev"></i></summary><div class="body">')
        for c in items:
            deeper = ' › '.join(c['path'][2:])
            out.append(render_change(c, deeper or None))
        out.append('</div></details>')
    out.append('</article>')
    return ''.join(out)


def inline_image(path):
    mime = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'}
    data = base64.b64encode(Path(path).read_bytes()).decode('ascii')
    return f'data:{mime.get(Path(path).suffix.lower(), "image/png")};base64,{data}'


class Viewers:
    """Hands out ids for the interactive compare widgets and their embedded data."""

    def __init__(self, out_dir=None):
        self.n = 0
        self.out_dir = out_dir

    def widget(self, view):
        self.n += 1
        vid = f'cmp{self.n}'
        if self.out_dir:
            # The report must work as a single file (Feishu preview, chat attachments): no img/ beside it.
            view = {**view, 'src': [inline_image(self.out_dir / s) for s in view['src']]}
        payload = json.dumps(view, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
        return vid, (f'<script type="application/json" id="{vid}-data">{payload}</script>'
                     f'<div class="cmp" id="{vid}" data-src="{vid}-data" tabindex="0"></div>')


def picture_line(img):
    if img['mode'] == 'same':
        return '<span class="chip-s same">画面完全一样</span>'
    bits = []
    if img['mode'] == 'pixel':
        bits.append(f'<span class="chip-s k-mod">画面 {len(img["spots"])} 处变化</span>')
    elif img['mode'] == 'text':
        bits.append(f'<span class="chip-s k-mod">整体改版 · 按文字定位 {len(img["spots"])} 处</span>')
    else:
        bits.append('<span class="chip-s k-mod">整体改版</span>')
    bits.append(f'<span class="chip-s">约 {round(img["ratio"] * 100)}% 画面变了</span>')
    return ''.join(bits)


def render_image_notes(img):
    out = []
    if img['resized']:
        out.append(f'<div class="warn">两张图尺寸不同（{img["before_size"][0]}×{img["before_size"][1]} → '
                   f'{img["after_size"][0]}×{img["after_size"][1]}），已缩放到同一宽度。'
                   + ('像素没法逐处对齐，下面按图上的文字定位变化。' if img['mode'] == 'text' else '只能整体对比。') + '</div>')
    elif img['mode'] == 'text':
        out.append('<div class="note-s">画面大部分都变了（比如弹窗改成整页），逐像素圈点没有意义。'
                   '下面改为按页面上的文字定位：两版都有的文字算「没变」，只在一边出现的才标出来。'
                   '把鼠标移到任一版的文字上，另一版会同时高亮它的新位置。</div>')
    return ''.join(out)


def render_copy(cid, s_copy, repeated, title='页面上的文案变化'):
    if not s_copy:
        return (f'<p class="stat">{title}：没有变化'
                + (f'（{repeated} 处与前面状态重复，已省略）' if repeated else '') + '</p>')
    out = [f'<details class="inner" data-for="{cid}"{" open" if len(s_copy) <= 12 else ""}>'
           f'<summary>{title}<span class="chips">{kind_chips(s_copy, "处")}</span>'
           + (f'<span class="muted">另有 {repeated} 处与前面状态重复，未列出</span>' if repeated else '')
           + '<i class="chev"></i></summary><div class="body"><p class="hint-s">点任一条，上面的画面会自动放大到它的位置。</p>']
    out.extend(render_change(c, ci=c['ci']) for c in s_copy)
    out.append('</div></details>')
    return ''.join(out)


MISSING_WORD = {'before': '改前版本里没有这个{what}（新增），左边是占位画面。',
                'after': '改后版本里没有这个{what}（已删除），右边是占位画面。'}


def render_prototype(p, viewers):
    head = f'<h3 class="group">{esc(p["label"])}<span class="path">{esc(p["path"])}</span></h3>'
    if p['missing'] == 'both':
        return head + '<div class="glass state"><div class="warn">两个版本里都没有这个原型文件。</div></div>'
    if not p['source_changed']:
        return head + '<div class="glass state"><p class="same">原型文件没有改动。</p></div>'
    out = [head]
    if p['missing']:
        out.append(f'<div class="glass state"><div class="warn">{MISSING_WORD[p["missing"]].format(what="原型")}</div></div>')
    for s in p['states']:
        img = s['image']
        cid, widget = viewers.widget(img['view'])
        out.append(f'<article class="glass state reveal"><header><div><h4>{esc(s["label"])}</h4>'
                   + (f'<code class="js">{esc(s["js"])}</code>' if s['js'] else '')
                   + f'</div><div class="chips">{picture_line(img)}</div></header>')
        for side, name in (('before', '改前'), ('after', '改后')):
            if s['errors'][side]:
                out.append(f'<div class="warn">{name}版本进不了这个状态：<code>{esc(s["errors"][side])}</code>。'
                           f'下面的{name}画面是默认页。</div>')
        out.append(render_image_notes(img))
        out.append(widget)
        out.append(render_copy(cid, s['copy'], s['copy_repeated']))
        out.append('</article>')
    if p['skipped']:
        out.append('<div class="glass state"><p class="same">这两个版本都还没有这些状态，已跳过：'
                   + '、'.join(esc(x) for x in p['skipped']) + '</p></div>')
    return ''.join(out)


def render_diagram(d, viewers):
    head = f'<h3 class="group">{esc(d["label"])}<span class="path">{esc(d["path"])}</span></h3>'
    if d['missing'] == 'both':
        return head + '<div class="glass state"><div class="warn">两个版本里都没有这张图。</div></div>'
    img = d['image']
    cid, widget = viewers.widget(img['view'])
    gone = f'<div class="warn">{MISSING_WORD[d["missing"]].format(what="图")}</div>' if d['missing'] else ''
    out = [head, f'<article class="glass state reveal"><header><div><h4>图片对比</h4></div>'
                 f'<div class="chips">{picture_line(img)}</div></header>', gone, render_image_notes(img), widget,
           render_copy(cid, img['text'], 0, '图上的文字变化')]
    if d['source'] is not None:
        out.append(f'<details class="inner"{" open" if d["source"] and len(d["source"]) <= 12 else ""}>'
                   f'<summary>图的源文字（{esc(d["source_path"])}）<span class="chips">{kind_chips(d["source"])}</span>'
                   '<i class="chev"></i></summary><div class="body">')
        out.extend(render_change(c) for c in d['source'])
        out.append('</div></details>')
    out.append('</article>')
    return ''.join(out)


ICONS = {
    'text': '<svg viewBox="0 0 24 24"><path d="M5 6h14M5 12h10M5 18h12"/></svg>',
    'proto': '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18"/></svg>',
    'diag': '<svg viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="6" rx="2"/><rect x="14" y="15" width="7" height="6" rx="2"/><path d="M6.5 9v4a2 2 0 0 0 2 2H14"/></svg>',
}


def render_report(cfg, data, summary_html, out_dir=None):
    now = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    all_text = [c for t in data['texts'] for c in t['changes']]
    states = [s for p in data['prototypes'] for s in p['states']]
    n_states = sum(1 for s in states if s['image']['mode'] != 'same' or s['image']['text'])
    n_diag = sum(1 for d in data['diagrams'] if d['image'] and d['image']['mode'] != 'same')
    n_spots = sum(len(s['image']['spots']) for s in states) + sum(
        len(d['image']['spots']) for d in data['diagrams'] if d['image'])
    viewers = Viewers(out_dir)
    css = (ASSETS / 'report.css').read_text(encoding='utf-8')
    js = (ASSETS / 'report.js').read_text(encoding='utf-8')
    dots = ''.join(f'<i class="{"on" if (s["image"]["mode"] != "same" or s["image"]["text"]) else ""}"></i>' for s in states)
    out = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<meta name="color-scheme" content="light dark">',
           f'<title>{esc(cfg["title"])}</title><style>{css}</style></head><body>',
           '<svg class="defs" aria-hidden="true"><filter id="lg-refract" x="0" y="0" width="100%" height="100%">'
           '<feTurbulence type="fractalNoise" baseFrequency="0.012 0.018" numOctaves="2" seed="7" result="n"/>'
           '<feGaussianBlur in="n" stdDeviation="2" result="nb"/>'
           '<feDisplacementMap in="SourceGraphic" in2="nb" scale="28" xChannelSelector="R" yChannelSelector="G"/>'
           '</filter></svg>',
           '<div class="aurora" aria-hidden="true"><i></i><i></i><i></i><i></i></div><div class="grain" aria-hidden="true"></div>',
           '<nav class="dock glass lens"><span class="brand"><b></b>变更说明</span>'
           '<span class="links"><a href="#sum">总结</a><a href="#text">文字</a><a href="#proto">原型</a>'
           '<a href="#diag">图</a><i class="ind"></i></span>'
           '<button class="theme" id="theme" title="切换深色 / 浅色"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="5"/>'
           '<path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg></button></nav>',
           '<main>',
           '<header class="hero reveal"><div class="eyebrow">PRD 变更说明</div>',
           f'<h1>{esc(cfg["title"])}</h1>',
           '<div class="versions">'
           f'<div class="glass ver b"><span>改前</span><b>{esc(cfg.get("base_label", cfg["base"]))}</b><code>{esc(data["base_id"])}</code></div>'
           '<div class="arrow"><svg viewBox="0 0 40 16"><path d="M0 8h36M30 2l6 6-6 6"/></svg></div>'
           f'<div class="glass ver a"><span>改后</span><b>{esc(cfg.get("head_label", cfg["head"]))}</b><code>{esc(data["head_id"])}</code></div>'
           f'</div><div class="meta">生成于 {now}</div></header>',
           '<section id="sum" class="reveal">',
           '<div class="metrics">'
           f'<div class="glass metric"><div class="ic">{ICONS["text"]}</div><b>{len(all_text)}</b><span>行文字有变化 · {sum(1 for t in data["texts"] if t["changes"])} 份文档</span>{kind_bar(all_text)}</div>'
           f'<div class="glass metric"><div class="ic">{ICONS["proto"]}</div><b>{n_states}<small> / {len(states)}</small></b><span>个原型状态有变化</span><div class="dots">{dots}</div></div>'
           f'<div class="glass metric"><div class="ic">{ICONS["diag"]}</div><b>{n_diag}<small> / {len(data["diagrams"])}</small></b><span>张图有变化</span></div>'
           f'<div class="glass metric"><div class="ic"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5M11 8v6M8 11h6"/></svg></div><b>{n_spots}</b><span>处画面变化可一键放大</span></div>'
           '</div>',
           f'<div class="glass summary">{summary_html}</div>',
           '</section>',
           '<section id="text"><h2 class="sec-h reveal"><span class="no">01</span>文字改了什么'
           '<span class="tools"><button class="pill" data-open="1">全部展开</button><button class="pill" data-open="0">全部收起</button></span></h2>']
    out.extend(render_text(t) for t in data['texts'])
    out.append('</section><section id="proto"><h2 class="sec-h reveal"><span class="no">02</span>原型改了什么</h2>')
    out.extend(render_prototype(p, viewers) for p in data['prototypes'])
    out.append('</section><section id="diag"><h2 class="sec-h reveal"><span class="no">03</span>图改了什么</h2>')
    out.extend(render_diagram(d, viewers) for d in data['diagrams'])
    out.append('</section>'
               '<section class="howto reveal"><h2 class="sec-h"><span class="no">?</span>怎么读这页</h2><div class="glass card"><ul>'
               '<li><b>文字</b>：按章节分组，红色删除线是删掉的字，绿色是新加的字。</li>'
               '<li><b>画面对比</b>有五种看法：<kbd>1</kbd> 并排（两边同步缩放）、<kbd>2</kbd> 滑动（拖中间的把手）、'
               '<kbd>3</kbd> 叠化（调透明度）、<kbd>4</kbd> 闪烁（两版来回切，变化会“跳”出来）、<kbd>5</kbd> 聚光（只亮出改动处）。</li>'
               '<li><b>放大</b>：点下面的变化点或「变化特写」，画面会自动放大并把两版对齐到同一处；<kbd>←</kbd> <kbd>→</kbd> 切换变化点，'
               '<kbd>0</kbd> 回到全图，<kbd>F</kbd> 全屏。触控板捏合或按住 <kbd>⌘</kbd>/<kbd>Ctrl</kbd> 滚轮缩放，拖动平移，双击放大。</li>'
               '<li><b>整体改版</b>的画面按页面文字定位：只在一边出现的文字才标出来；鼠标停在文字上，另一版会同时高亮它的位置。</li>'
               '<li>原型只覆盖配置里列出的状态，没列出的交互状态不在这页里。</li>'
               '<li>“总结”是人或 AI 读完明细后写的，不是脚本自动得出的结论。</li>'
               '</ul></div></section></main>'
               f'<script>{js}</script></body></html>')
    return ''.join(out)


def render_changes_md(cfg, data):
    """Plain-text dump of every change, for whoever writes the summary."""
    out = [f'# {cfg["title"]} · 变更明细', '']
    for t in data['texts']:
        out.append(f'## 文字 · {t["label"]}（{kinds_text(t["changes"])}）')
        for c in t['changes']:
            out.append(f'- [{KIND_NAME[c["kind"]]}] {" › ".join(c["path"][1:]) or "文首"}')
            if c['old'] is not None:
                out.append(f'  - 改前 L{c["old_no"]}: {c["old"]}')
            if c['new'] is not None:
                out.append(f'  - 改后 L{c["new_no"]}: {c["new"]}')
        out.append('')

    def picture(img, label):
        out.append(f'### {label}（画面 {img["mode"]}，{len(img["spots"])} 处，约 {round(img["ratio"] * 100)}% 有变化）')
        for n, sp in enumerate(img['spots'], 1):
            out.append(f'- 变化点 {n} [{KIND_NAME[sp["kind"]]}] {sp["note"]}')

    def copy(changes, repeated=0):
        for c in changes:
            ctx = f'（所在：{short(c["ctx"], 60)}）' if c.get('ctx') else ''
            out.append(f'- 文字 [{KIND_NAME[c["kind"]]}] 改前: {c["old"]} ｜ 改后: {c["new"]}{ctx}')
        if repeated:
            out.append(f'- 另有 {repeated} 处文字与前面状态重复')

    gone = {'before': '- 改前没有（新增）', 'after': '- 改后没有（已删除）', 'both': '- 两个版本里都没有'}
    for p in data['prototypes']:
        out.append(f'## 原型 · {p["label"]}')
        if p['missing']:
            out.append(gone[p['missing']])
        elif not p['source_changed']:
            out.append('- 两版文件完全一样：画面没变，所以没有截图对比')
        if p['skipped']:
            out.append(f'- 两版都还没有、已跳过的状态：{"、".join(p["skipped"])}')
        for s in p['states']:
            picture(s['image'], f'状态：{s["label"]}')
            for side in ('before', 'after'):
                if s['errors'][side]:
                    out.append(f'- {side} 进入状态失败：{s["errors"][side]}')
            copy(s['copy'], s['copy_repeated'])
        out.append('')
    for d in data['diagrams']:
        out.append(f'## 图 · {d["label"]}')
        if d['missing']:
            out.append(gone[d['missing']])
        elif d.get('identical'):
            out.append('- 两版文件完全一样：图没变')
        if d['image']:
            picture(d['image'], '图片')
            copy(d['image']['text'])
        for c in d['source'] or []:
            out.append(f'- 源文字 [{KIND_NAME[c["kind"]]}] 改前: {c["old"]} ｜ 改后: {c["new"]}')
        out.append('')
    return '\n'.join(out)

# ---------------------------------------------------------------- summary evidence


def brief_section(title, rows, limit):
    """Keep a whole-row budget, with room for an accurate truncation notice."""
    lines = [f'## {title}']
    length = 0
    for row in rows:
        length += len(row) + 3
        if length > limit:
            lines.append(f'- 另有 {len(rows) - len(lines) + 1} 条，见 changes.md 或命令输出。')
            break
        lines.append(f'- {row}')
    if not rows:
        lines.append('- 无')
    return '\n'.join(lines)


def render_brief(cfg, data, findings):
    """A bounded selection for writing a summary. The detailed evidence stays in changes.md."""
    errors, todos, notes = findings
    issues = [f'{level} {short(msg, 130)}' for level, rows in
              (('ERROR', errors), ('TODO', todos), ('NOTE', notes)) for msg in rows]
    texts, by_section, pending = [], {}, []
    version_row = re.compile(r'^\|\s*\**(?:版本\s*\**\s*\||v\d+(?:\.\d+)+\b)')
    version_section = re.compile(r'版本记录|版本历史|版本说明|修订记录|更新记录')
    for t in data['texts']:
        label = short(t['label'], 36)
        texts.append(f'{label}｜{SIDE_WORD.get(t["missing"], kinds_text(t["changes"]))}')
        for c in t['changes']:
            path = ' › '.join(c['path'][1:] or c['path']) or '文首'
            section = short(path, 54)
            loc = '/'.join(f'{side} L{c[key]}' for side, key in (('前', 'old_no'), ('后', 'new_no')) if c[key])
            line = f'{label} › {section}｜{loc} {change_note(c, 55)}'
            metadata = bool(version_row.match((c['new'] or c['old']).strip()) or version_section.search(path))
            by_section.setdefault((metadata, t['path'], section_of(c['path'])), []).append(line)
            if not metadata and c['new'] and re.search(r'待确认|待.{0,12}调研', c['new']):
                pending.append(line)
    # Sample across top-level business sections before returning to a section.
    groups = deque(iter(by_section[k]) for k in sorted(by_section, key=lambda k: k[0]))
    text_evidence = []
    while groups:
        group = groups.popleft()
        if line := next(group, None):
            text_evidence.append(line)
            groups.append(group)

    def visual(img, copy):
        details = [change_note(c, 42) for c in copy[:2]]
        if not details:
            details = [short(s['note'], 48) for s in img['spots'][:2]]
        mode = {'same': '画面没变', 'pixel': '局部变化', 'text': '整体改版', 'whole': '整体变化'}[img['mode']]
        return f'{mode} · {len(img["spots"])} 处' + (('｜' + '；'.join(details)) if details else '')

    prototypes, states, diagrams = [], [], []
    for p in data['prototypes']:
        label = short(p['label'], 42)
        changed = [s for s in p['states'] if s['image']['mode'] != 'same' or s['image']['text']]
        status = SIDE_WORD.get(p['missing'])
        if status is None:
            status = (f'{len(changed)}/{len(p["states"])} 个状态有变化' if p.get('source_changed')
                      else '两版文件一样，画面没变')
        if p['skipped']:
            status += f'；跳过 {len(p["skipped"])} 个状态'
        prototypes.append(f'{label}｜{status}')
        states += [f'{label} › {short(s["label"], 32)}｜{visual(s["image"], s["copy"])}' for s in changed]
    for d in data['diagrams']:
        label = short(d['label'], 42)
        status = SIDE_WORD.get(d['missing'])
        if status is None:
            status = '两版文件一样，图没变' if d.get('identical') else visual(d['image'], d['image']['text'])
        if d['source']:
            status += '｜源文字：' + change_note(d['source'][0], 36)
        diagrams.append(f'{label}｜{status}')
    return '\n\n'.join([
        f'# {short(cfg["title"], 90)} · 总结证据\n\n本页只列代表性证据。完整差异及行号见 changes.md。',
        brief_section('需要你留意', issues + pending, 540),
        brief_section('文字', [*texts, *text_evidence], 1180),
        brief_section('原型', [*prototypes, *states], 740),
        brief_section('图', diagrams, 460),
    ]) + '\n'

# ---------------------------------------------------------------- draft config


TODO = '【待改名】'
TODO_SUMMARY = '【待填写】'
ROOT = Path(__file__).resolve().parent
TEXT_EXT = {'.md', '.markdown'}
PROTO_EXT = {'.html', '.htm'}
IMAGE_EXT = {'.svg', '.png', '.jpg', '.jpeg', '.webp'}
SOURCE_EXT = ('.mmd', '.mermaid', '.puml', '.plantuml')
# onclick handlers worth trying as prototype states: they open or switch a view and take literal arguments.
STATE_CALL = re.compile(r'''onclick=["']\s*((?:open|show|switch|set|go)[A-Za-z0-9_]*)\(([^()"]*)\)''')
LITERAL_ARGS = re.compile(r'''^\s*(?:(?:'[^'$`\\]*'|\d+|true|false)\s*(?:,\s*(?:'[^'$`\\]*'|\d+|true|false)\s*)*)?$''')


def snapshot_files(root):
    root = Path(root)
    return {p.relative_to(root).as_posix() for p in root.rglob('*')
            if p.is_file() and p.name != SNAPSHOT_META
            and not any(part.startswith('.') for part in p.relative_to(root).parts)}


def changed_files(repo, base, head):
    if is_snapshot(base) and is_snapshot(head):
        a, b = snapshot_files(base), snapshot_files(head)
        return sorted(f for f in a | b if f not in a or f not in b
                      or (Path(base) / f).read_bytes() != (Path(head) / f).read_bytes())
    if not repo:
        raise SystemExit('--base/--head are not snapshot folders, so --repo (a PRD git repository) is needed.')

    def git(*a):
        r = subprocess.run(['git', '-C', str(repo), *a], capture_output=True)
        if r.returncode:
            raise SystemExit(f'git {" ".join(a)} failed: {r.stderr.decode(errors="replace").strip()}')
        return [p for p in r.stdout.decode('utf-8').split('\0') if p]
    files = git('diff', '--name-only', '-z', base) if head == WORKTREE else git('diff', '--name-only', '-z', base, head)
    if head == WORKTREE:
        files += git('ls-files', '--others', '--exclude-standard', '-z')
    return sorted(set(files))


def suggest_states(page_html, limit=6, before_html=None):
    """Default page plus view-opening calls, with newly introduced calls first."""
    def calls(page):
        return dict.fromkeys(f'{name}({args.strip()})' for name, args in STATE_CALL.findall(page)
                             if 'toast' not in name.lower() and LITERAL_ARGS.match(args))

    candidates = list(calls(page_html))
    if before_html is not None:
        previous = calls(before_html)
        candidates.sort(key=previous.__contains__)
    return [{'id': 's0', 'label': f'默认页{TODO}', 'js': ''}] + [
        {'id': f's{n}', 'label': f'执行 {call} 后的画面{TODO}', 'js': call}
        for n, call in enumerate(candidates[:limit], 1)]


def as_ref(x):
    """A folder on disk is a snapshot version; anything else is a git ref (or WORKTREE)."""
    p = Path(x).expanduser()
    return str(p.resolve()) if x != WORKTREE and p.is_dir() else x


def version_label(ref):
    return (snapshot_meta(ref).get('label') or Path(ref).name) if is_snapshot(ref) else str(ref)


def pair_id(a, b, n, used):
    wa, wb = a.split(), b.split()
    if len(wb) > 1 and wa[:-1] == wb[:-1]:
        b = wb[-1]  # "HT v0.17" → "HT v0.18" becomes HT-v0.17-v0.18
    pid = re.sub(r'[^A-Za-z0-9._-]+', '-', f'{a}-{b}').strip('-')
    if not pid or pid in used:
        pid = f'p{n:02d}'
    used.add(pid)
    return pid


def draft_config(name, repo, base, head=WORKTREE, versions=None):
    """Write pilots/<name>.json (and summary templates) from the files that changed.

    versions: snapshot folders in version order; drafts one config that builds every adjacent pair.
    """
    if not name or '/' in name or '\\' in name or name in ('.', '..'):
        raise SystemExit(f'invalid config name: {name!r}')
    repo = str(Path(repo).expanduser().resolve()) if repo else None
    cfg_path = ROOT / 'pilots' / f'{name}.json'
    if cfg_path.exists():
        raise SystemExit(f'{cfg_path} already exists; pick another name or delete it first.')
    if versions:
        versions = [as_ref(v) for v in versions]
        bad = [v for v in versions if not is_snapshot(v)]
        if bad or len(versions) < 2:
            raise SystemExit(f'--versions needs two or more snapshot folders; not folders: {bad}')
        pairs = list(zip(versions, versions[1:]))
    else:
        base, head = as_ref(base), as_ref(head)
        pairs = [(base, head)]
    if versions:
        # An archive shows every prototype and picture, unchanged ones included ("没变" is an answer too).
        files = sorted(set().union(*(snapshot_files(v) for v in versions)))
    else:
        files = sorted(set().union(*(changed_files(repo, a, b) for a, b in pairs)))
    newest_first = [ref for pair in reversed(pairs) for ref in reversed(pair)]

    def newest(path):
        return next((d for d in (read_version(repo, ref, path) for ref in newest_first) if d is not None), None)

    if versions:
        cfg = {'title': f'{name} 版本档案{TODO}', 'series': True, 'pairs': []}
        used = set()
        for n, (a, b) in enumerate(pairs, 1):
            la, lb = version_label(a), version_label(b)
            pid = pair_id(la, lb, n, used)
            cfg['pairs'].append({'id': pid, 'base': a, 'head': b, 'base_label': la, 'head_label': lb,
                                 'summary': f'{name}/{pid}.summary.md'})
        cfg.update(texts=[], prototypes=[], diagrams=[])
    else:
        cfg = {'title': f'{name} 变更说明{TODO}', 'repo': repo, 'base': base, 'head': head,
               'base_label': f'{version_label(base)}{TODO}', 'head_label': f'{version_label(head)}{TODO}',
               'summary': f'{name}.summary.md', 'texts': [], 'prototypes': [], 'diagrams': []}
    for f in sorted(f for f in files if Path(f).suffix.lower() in TEXT_EXT):
        cfg['texts'].append({'label': Path(f).stem + TODO, 'path': f})
    for n, f in enumerate(sorted(f for f in files if Path(f).suffix.lower() in PROTO_EXT), 1):
        page = newest(f) or b''
        before = None if versions else read_version(repo, base, f)
        before_html = before.decode('utf-8', errors='replace') if before is not None else None
        cfg['prototypes'].append({'id': f'p{n}', 'label': Path(f).stem + TODO, 'path': f, 'viewport': [1440, 900],
                                  'states': suggest_states(page.decode('utf-8', errors='replace'), before_html=before_html)})
    images = sorted(f for f in files if Path(f).suffix.lower() in IMAGE_EXT)
    stems = {str(Path(f).with_suffix('')) for f in images if f.lower().endswith('.svg')}
    for f in images:
        stem = str(Path(f).with_suffix(''))
        if not f.lower().endswith('.svg') and stem in stems:
            continue  # the SVG twin carries text positions; the bitmap adds nothing
        item = {'id': f'd{len(cfg["diagrams"]) + 1}', 'label': Path(f).stem + TODO, 'image': f}
        for ext in SOURCE_EXT:
            if newest(stem + ext) is not None:
                item['source'] = stem + ext
                break
        cfg['diagrams'].append(item)
    skipped = [f for f in files if Path(f).suffix.lower() not in TEXT_EXT | PROTO_EXT | IMAGE_EXT | set(SOURCE_EXT)]
    cfg_path.parent.mkdir(exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for s in [p['summary'] for p in cfg['pairs']] if versions else [cfg['summary']]:
        summary = cfg_path.parent / s
        summary.parent.mkdir(parents=True, exist_ok=True)
        if not summary.exists():
            shutil.copyfile(ROOT / 'templates' / 'summary.md', summary)
    return cfg_path, cfg, skipped

# ---------------------------------------------------------------- self check


def report_renders(report):
    """Load the report headless and confirm the script built every viewer."""
    html_text = report.read_text(encoding='utf-8')
    expected = html_text.count('class="cmp" id="cmp')
    if not expected:
        return 0, 0
    with tempfile.TemporaryDirectory(prefix='prd-check-') as work:
        dom = Browser(work)._run([1440, 900], ['--dump-dom'], report.as_uri()).stdout.decode('utf-8', errors='replace')
    # The inline viewer script contains the same class in its HTML template.
    markup = re.sub(r'<script\b[^>]*>.*?</script>', '', dom, flags=re.S)
    built = markup.count('<div class="cmp-stage">')
    return expected, built


LOOSE_IMAGE = re.compile(r'''(?<![\w/.-])img/[\w.-]+\.(?:png|jpe?g|webp)''')


def find_loose_images(html_text):
    loose = []
    for m in re.finditer(r'<script type="application/json" id="cmp\d+-data">(.*?)</script>', html_text, re.S):
        try:
            view = json.loads(m.group(1).replace('<\\/', '</'))
        except ValueError:
            continue
        for src in view.get('src') or ():
            if isinstance(src, str) and LOOSE_IMAGE.search(src):
                loose.append(src)
    markup = re.sub(r'<script\b[^>]*>.*?</script>', '', html_text, flags=re.S)
    for m in re.finditer(r'<img\b[^>]*\bsrc=["\']([^"\']+)["\']', markup, re.I):
        if LOOSE_IMAGE.search(m.group(1)):
            loose.append(m.group(1))
    return loose


def check_comparison(cfg, out_dir, data):
    """Return (errors, todos, notes): errors are broken output, todos are steps still owed, notes need a mention.

    In a version series one config serves every pair, so coverage gaps that only
    some pairs have are notes rather than todos.
    """
    errors, todos, notes = [], [], list(data.get('snapshot_warnings', []))
    if data.get('head_id', '').endswith('（含未提交改动）'):
        notes.append('改后含未提交改动：总结里写明')
    series = cfg.get('series')
    soft = notes if series else todos
    for t in data['texts']:
        if t['missing'] == 'both':
            errors.append(f'文字「{t["label"]}」：两个版本里都找不到 {t["path"]}')
        elif t['missing']:
            notes.append(f'文字「{t["label"]}」{SIDE_WORD[t["missing"]]}：总结里写明')
    for p in data['prototypes']:
        if p['missing'] == 'both':
            errors.append(f'原型「{p["label"]}」：两个版本里都找不到 {p["path"]}')
            continue
        if p['missing']:
            notes.append(f'原型「{p["label"]}」{SIDE_WORD[p["missing"]]}：总结里写明')
        if p['source_changed'] and not any(s['image']['mode'] != 'same' or s['image']['text'] for s in p['states']):
            soft.append(f'原型「{p["label"]}」文件改了，但配置的状态里画面都没变：补一个能看到改动的状态')
        item = next(i for i in cfg['prototypes'] if i['path'] == p['path'])
        first = None
        for st in p['states']:
            eb, ea = st['errors']['before'], st['errors']['after']
            if eb and not ea and 'is not defined' in eb:
                notes.append(f'原型「{p["label"]}」状态「{st["label"]}」改前版本还没有这个功能（{eb}），改前画面是默认页：总结里写明「改前没有」')
            elif eb:
                errors.append(f'原型「{p["label"]}」状态「{st["label"]}」：改前版本执行 js 出错 {eb}')
            if ea and series and 'is not defined' in ea:
                notes.append(f'原型「{p["label"]}」状态「{st["label"]}」改后版本没有这个功能了（{ea}）：总结里写明「改后删了」')
            elif ea:
                errors.append(f'原型「{p["label"]}」状态「{st["label"]}」：改后版本执行 js 出错 {ea}')
            shot = out_dir / 'img' / f'{item["id"]}-{st["id"]}-after.png'
            if first is None:
                first = shot
            elif st['js'] and shot.exists() and shot.read_bytes() == first.read_bytes():
                soft.append(f'原型「{p["label"]}」状态「{st["label"]}」和第一个状态画面一模一样：js 没生效或没必要，删掉或换一个')
    for d in data['diagrams']:
        if d['missing'] == 'both':
            errors.append(f'图「{d["label"]}」：两个版本里都找不到 {d["path"]}')
        elif d['missing']:
            notes.append(f'图「{d["label"]}」{SIDE_WORD[d["missing"]]}：总结里写明')
    if TODO in json.dumps(cfg, ensure_ascii=False):
        todos.append(f'配置里还有 {TODO}：把 title、base_label、head_label 和各 label 改成业务读者看得懂的名字')
    return errors, todos, notes


def check_report(summary, out_dir, findings):
    errors, todos, notes = (list(rows) for rows in findings)
    if not summary or not summary.exists():
        todos.append('还没有总结文件：按 templates/summary.md 写')
    elif TODO_SUMMARY in summary.read_text(encoding='utf-8'):
        todos.append(f'总结 {summary.name} 里还有 {TODO_SUMMARY}：读 brief.md 后填完')
    report = out_dir / 'report.html'
    loose = find_loose_images(report.read_text(encoding='utf-8'))
    if loose:
        errors.append(f'report.html 还引用了 {len(loose)} 张外部图片（如 {loose[0]}）：单独打开或上传后只剩框框')
    size_mb = report.stat().st_size / 1048576
    if size_mb > 20:
        notes.append(f'report.html 有 {size_mb:.0f} MB，手机预览会慢：可以减少原型状态')
    expected, built = report_renders(report)
    if built < expected:
        errors.append(f'report.html 打开后只建出 {built}/{expected} 个画面对比：页面脚本出错')
    return errors, todos, notes

# ---------------------------------------------------------------- main


def validate_config(cfg, name):
    """Catch hand-edit slips (wrong field names) with a message instead of a Python traceback."""
    probs = []
    for kind, key, hint in (('texts', 'path', ''), ('prototypes', 'path', ''),
                            ('diagrams', 'image', '：图的文件路径字段叫 image，Mermaid 等源码字段叫 source')):
        items = cfg.get(kind)
        if items is not None and not isinstance(items, list):
            probs.append(f'{kind} 必须是数组')
            continue
        seen_ids = set()
        for n, it in enumerate(items or []):
            if not isinstance(it, dict) or not it.get(key):
                label = it.get('label', '') if isinstance(it, dict) else ''
                probs.append(f'{kind}[{n}]「{label}」缺少 "{key}"{hint}')
            elif kind in ('prototypes', 'diagrams'):
                if not it.get('id'):
                    probs.append(f'{kind}[{n}]「{it.get("label", "")}」缺少 "id"')
                elif it['id'] in seen_ids:
                    probs.append(f'{kind} 里有重复的 id：{it["id"]}')
                else:
                    seen_ids.add(it['id'])
    if isinstance(cfg.get('prototypes'), list):
        for p in cfg['prototypes']:
            if not isinstance(p, dict):
                continue
            states = p.get('states')
            if states is not None and not isinstance(states, list):
                probs.append(f'原型「{p.get("label", "")}」states 必须是数组')
                continue
            seen_states = set()
            for n, st in enumerate(states or []):
                if not isinstance(st, dict):
                    probs.append(f'原型「{p.get("label", "")}」states[{n}] 必须是对象')
                    continue
                missing = [k for k in ('id', 'label') if not st.get(k)]
                if missing:
                    probs.append(f'原型「{p.get("label", "")}」states[{n}] 缺少 {"、".join(missing)}')
                elif st['id'] in seen_states:
                    probs.append(f'原型「{p.get("label", "")}」states 里有重复的 id：{st["id"]}')
                else:
                    seen_states.add(st['id'])
    pairs = cfg.get('pairs')
    if pairs is not None:
        if not isinstance(pairs, list) or not pairs:
            probs.append('pairs 必须是非空数组')
        else:
            if not cfg.get('title'):
                probs.append('系列配置缺少 title')
            seen_pairs = set()
            for n, pair in enumerate(pairs):
                if not isinstance(pair, dict):
                    probs.append(f'pairs[{n}] 必须是对象')
                    continue
                missing = [k for k in ('id', 'base', 'head', 'base_label', 'head_label') if not pair.get(k)]
                if missing:
                    probs.append(f'pairs[{n}] 缺少 {"、".join(missing)}')
                elif pair['id'] in seen_pairs:
                    probs.append(f'pairs 里有重复的 id：{pair["id"]}')
                else:
                    seen_pairs.add(pair['id'])
    elif not (cfg.get('base') and cfg.get('head')):
        probs.append('缺少 base / head')
    if probs:
        raise SystemExit(f'配置 {name} 写错了：\n' + '\n'.join(f'ERROR {p}' for p in probs))


def runs(cfg_path, out_dir=None, only=None):
    """One (config, summary path, output folder) per report: a single pair, or every pair of a series."""
    cfg_path = Path(cfg_path).resolve()
    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    validate_config(cfg, cfg_path.name)
    out_dir = Path(out_dir).resolve() if out_dir else cfg_path.parent.parent / 'out' / cfg_path.stem
    if not cfg.get('pairs'):
        return [(cfg, cfg_path.parent / cfg['summary'] if cfg.get('summary') else None, out_dir)]
    unknown = set(only or ()) - {p['id'] for p in cfg['pairs']}
    if unknown:
        raise SystemExit(f'no such pair in {cfg_path.name}: {", ".join(sorted(unknown))}')
    out = []
    for pair in cfg['pairs']:
        if only and pair['id'] not in only:
            continue
        pc = {k: v for k, v in cfg.items() if k != 'pairs'}
        pc.update(pair, series=True, title=f'{cfg["title"]} · {pair["base_label"]} → {pair["head_label"]}')
        out.append((pc, cfg_path.parent / pair['summary'] if pair.get('summary') else None, out_dir / pair['id']))
    return out


def comparison_inputs(cfg):
    paths = {it['path'] for kind in ('texts', 'prototypes') for it in cfg.get(kind, [])}
    for it in cfg.get('diagrams', []):
        paths.add(it['image'])
        if it.get('source'):
            paths.add(it['source'])
    refs = (cfg['base'], cfg['head'])
    repo = cfg.get('repo')
    if any(not is_snapshot(r) for r in refs):
        if not repo or not Path(repo).is_dir():
            raise SystemExit(f'PRD git repository not found: {repo}')
    return {path: tuple(read_version(repo, ref, path) for ref in refs) for path in sorted(paths)}


def _comparison_spec(cfg):
    return {
        'base': cfg.get('base'),
        'head': cfg.get('head'),
        'repo': cfg.get('repo'),
        'series': bool(cfg.get('series')),
        'texts': [{'path': t['path']} for t in cfg.get('texts', [])],
        'prototypes': [{
            'id': p['id'],
            'path': p['path'],
            'viewport': p.get('viewport'),
            'full_page': p.get('full_page'),
            'states': [{
                'id': s['id'],
                'js': s.get('js', ''),
                'viewport': s.get('viewport'),
                'full_page': s.get('full_page'),
            } for s in p.get('states', [])],
        } for p in cfg.get('prototypes', [])],
        'diagrams': [{
            'id': d['id'],
            'image': d['image'],
            'source': d.get('source'),
            'viewport': d.get('viewport'),
        } for d in cfg.get('diagrams', [])],
    }


def refresh_labels(cfg, data):
    text_labels = {t['path']: t['label'] for t in cfg.get('texts', [])}
    for t in data.get('texts', []):
        if t.get('path') in text_labels:
            t['label'] = text_labels[t['path']]
    proto_cfg = {p['path']: p for p in cfg.get('prototypes', [])}
    for p in data.get('prototypes', []):
        pc = proto_cfg.get(p.get('path'))
        if pc:
            p['label'] = pc['label']
            st_labels = {s['id']: s['label'] for s in pc.get('states', [])}
            for s in p.get('states', []):
                if s.get('id') in st_labels:
                    s['label'] = st_labels[s['id']]
    diag_labels = {d['image']: d['label'] for d in cfg.get('diagrams', [])}
    for d in data.get('diagrams', []):
        if d.get('path') in diag_labels:
            d['label'] = diag_labels[d['path']]
    return data


def comparison_key(cfg, inputs):
    # Include raw contents, not timestamps or display labels: WORKTREE, snapshot folders and git refs can all move.
    source_hashes = {path: [None if raw is None else hashlib.sha256(raw).hexdigest() for raw in pair]
                     for path, pair in inputs.items()}
    if needs_browser(cfg):
        browser, flags = find_browser()
        browser_path = Path(shutil.which(browser) or browser)
        stat = browser_path.stat() if browser_path.is_file() else None
        engine = [str(browser_path), flags, stat.st_mtime_ns if stat else None, Image.__version__]
        probe_hash = hashlib.sha256((ASSETS / 'probe.html').read_bytes()).hexdigest()
    else:
        engine = ['no-browser', Image.__version__]
        probe_hash = None
    code_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    return hashlib.sha256(json.dumps([_comparison_spec(cfg), source_hashes, engine, probe_hash, code_hash],
                                     sort_keys=True).encode()).hexdigest()


def comparison_images(img_dir):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in img_dir.glob('*.png')}


def collect_comparison(cfg, inputs, img_dir):
    data = {'texts': [collect_text(t, inputs) for t in cfg.get('texts', [])]}
    if needs_browser(cfg):
        with tempfile.TemporaryDirectory(prefix='prd-change-') as work:
            browser = Browser(work)
            data['prototypes'] = [collect_prototype(cfg, p, inputs, browser, img_dir) for p in cfg.get('prototypes', [])]
            data['diagrams'] = [collect_diagram(d, inputs, browser, img_dir) for d in cfg.get('diagrams', [])]
    else:
        data['prototypes'] = []
        data['diagrams'] = [collect_diagram(d, inputs, None, img_dir) for d in cfg.get('diagrams', [])]
    if cfg.get('series'):
        # One config lists every file any version had; a pair simply omits the ones neither side has.
        for kind in ('texts', 'prototypes', 'diagrams'):
            data[kind] = [x for x in data[kind] if x['missing'] != 'both']
    return data


def load_comparison(cfg, out_dir):
    inputs = comparison_inputs(cfg)
    key = comparison_key(cfg, inputs)
    cache_path = out_dir / '.prd-comparison.json'
    img_dir = out_dir / 'img'
    try:
        cache = json.loads(cache_path.read_text(encoding='utf-8'))
        if cache['key'] == key and cache['images'] == comparison_images(img_dir):
            return refresh_labels(cfg, cache['data'])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    with tempfile.TemporaryDirectory(prefix='.prd-build-', dir=out_dir) as tmp:
        stage = Path(tmp)
        imgs = stage / 'img'
        imgs.mkdir()
        data = collect_comparison(cfg, inputs, imgs)
        saved = stage / cache_path.name
        saved.write_text(json.dumps({'key': key, 'data': data, 'images': comparison_images(imgs)},
                                   ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        cache_path.unlink(missing_ok=True)
        if img_dir.exists():
            shutil.rmtree(img_dir)
        imgs.replace(img_dir)
        saved.replace(cache_path)
    return data


def build_one(cfg, summary_path, out_dir, with_check=False, prepare=False):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / '.prd-report.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return build_locked(cfg, summary_path, out_dir, with_check, prepare)


def build_locked(cfg, summary_path, out_dir, with_check, prepare):
    data = load_comparison(cfg, out_dir)
    data['snapshot_warnings'] = []
    for side, ref in (('base', cfg['base']), ('head', cfg['head'])):
        data[f'{side}_id'] = describe_ref(cfg.get('repo'), ref)
        if is_snapshot(ref):
            word = '改前' if side == 'base' else '改后'
            data['snapshot_warnings'].extend(f'{word}快照：{w}' for w in snapshot_meta(ref).get('warnings', []))
    findings = check_comparison(cfg, out_dir, data)
    (out_dir / 'changes.md').write_text(render_changes_md(cfg, data), encoding='utf-8')
    (out_dir / 'brief.md').write_text(render_brief(cfg, data, findings), encoding='utf-8')
    if prepare:
        return data, findings

    if summary_path and summary_path.exists():
        summary_html = mini_markdown(summary_path.read_text(encoding='utf-8'))
    else:
        summary_html = '<p>还没有写总结。读完 <code>brief.md</code> 后把总结写进配置里的 summary 文件，再重新生成。</p>'
    with tempfile.TemporaryDirectory(prefix='.prd-build-', dir=out_dir) as tmp:
        report = Path(tmp) / 'report.html'
        report.write_text(render_report(cfg, data, summary_html, out_dir), encoding='utf-8')
        report.replace(out_dir / report.name)
    return data, (check_report(summary_path, out_dir, findings) if with_check else None)


def build(cfg_path, out_dir=None):
    """Build every report of a config; returns [(out_dir, data)]."""
    return [(o, build_one(c, s, o)[0]) for c, s, o in runs(cfg_path, out_dir)]


def print_run(out_dir, data, prefix='', prepare=False):
    if not prepare:
        print(f'{prefix}report: {out_dir / "report.html"}')
    print(f'{prefix}brief: {out_dir / "brief.md"}')
    print(f'{prefix}changes: {out_dir / "changes.md"}')
    if prepare:
        return
    for t in data['texts']:
        print(f'{prefix}text  {t["label"]}: {kinds_text(t["changes"])}')
    for p in data['prototypes']:
        for s in p['states']:
            img = s['image']
            print(f'{prefix}proto {p["label"]} / {s["label"]}: mode={img["mode"]} spots={len(img["spots"])} '
                  f'ratio={img["ratio"]:.2f} text={len(img["text"])} errors={s["errors"]}')
    for d in data['diagrams']:
        if d['image']:
            img = d['image']
            print(f'{prefix}diagram {d["label"]}: mode={img["mode"]} spots={len(img["spots"])} ratio={img["ratio"]:.2f} '
                  f'resized={img["resized"]} text={len(img["text"])} source={len(d["source"] or [])}')


def series_errors(results):
    """A state skipped in every pair that captured its prototype never ran anywhere: its js is wrong."""
    seen, skipped, labels = {}, {}, {}
    for _, data in results:
        for p in data['prototypes']:
            if p.get('source_changed'):
                key = p.get('path') or p['label']
                seen[key] = seen.get(key, 0) + 1
                labels[key] = p['label']
                for label in p.get('skipped', []):
                    skipped[(key, label)] = skipped.get((key, label), 0) + 1
    return [f'原型「{labels[k]}」状态「{s}」在所有版本对里都执行不了（函数不存在）：检查函数名'
            for (k, s), n in skipped.items() if n == seen.get(k)]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--config', help='pilots/<name>.json to build')
    ap.add_argument('--out', help='output directory (default out/<config name>)')
    stage = ap.add_mutually_exclusive_group()
    stage.add_argument('--check', action='store_true', help='after building, list problems and exit 1 if any')
    stage.add_argument('--prepare', action='store_true', help='compare versions, write brief.md and check coverage without assembling the report')
    ap.add_argument('--pair', action='append', help='with a series config: build only this pair id (repeatable)')
    ap.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1), help='reports built in parallel')
    ap.add_argument('--init', metavar='NAME', help='draft pilots/NAME.json from the files changed between --base and --head')
    ap.add_argument('--repo', help='with --init: PRD git repository (not needed when versions are snapshot folders)')
    ap.add_argument('--base', help='with --init: commit or snapshot folder before the change')
    ap.add_argument('--head', default=WORKTREE, help='with --init: commit or snapshot folder after the change (default WORKTREE)')
    ap.add_argument('--versions', nargs='+', metavar='DIR', help='with --init: snapshot folders oldest→newest; one report per adjacent pair')
    args = ap.parse_args()
    if args.init:
        if not args.versions and not args.base:
            ap.error('--init needs --base (and --repo for git), or --versions with snapshot folders')
        cfg_path, cfg, skipped = draft_config(args.init, args.repo, args.base, args.head, args.versions)
        print(f'config: {cfg_path}')
        for s in [p['summary'] for p in cfg['pairs']] if cfg.get('pairs') else [cfg['summary']]:
            print(f'summary: {cfg_path.parent / s}')
        print(f'pairs={len(cfg.get("pairs") or [1])} texts={len(cfg["texts"])} prototypes={len(cfg["prototypes"])} '
              f'states={sum(len(p["states"]) for p in cfg["prototypes"])} diagrams={len(cfg["diagrams"])}')
        for f in skipped:
            print(f'skipped (not text, prototype or image): {f}')
        return 0
    if not args.config:
        ap.error('give --config, or --init to draft one')
    todo = runs(args.config, args.out, args.pair)
    series = len(todo) > 1 or bool(todo and todo[0][0].get('series'))
    if len(todo) > 1 and args.jobs > 1:
        from concurrent.futures import ProcessPoolExecutor
        from functools import partial
        with ProcessPoolExecutor(args.jobs) as pool:
            done = list(pool.map(partial(build_one, with_check=args.check, prepare=args.prepare), *zip(*todo)))
    else:
        done = [build_one(c, s, o, args.check, args.prepare) for c, s, o in todo]
    total_e = total_t = 0
    for (c, _, o), (data, found) in zip(todo, done):
        prefix = f'[{c["id"]}] ' if series else ''
        print_run(o, data, prefix, args.prepare)
        if found:
            errors, todos, notes = found
            total_e, total_t = total_e + len(errors), total_t + len(todos)
            for e in errors:
                print(f'{prefix}ERROR {e}')
            for t in todos:
                print(f'{prefix}TODO  {t}')
            for n in notes:
                print(f'{prefix}NOTE  {n}')
    if args.check or args.prepare:
        if series and not args.pair:
            for e in series_errors([(o, d) for (_, _, o), (d, _) in zip(todo, done)]):
                total_e += 1
                print(f'ERROR {e}')
        stage = 'PREPARE' if args.prepare else 'CHECK'
        print(f'{stage} OK' if not total_e and not total_t else f'{stage} FAILED: {total_e} error, {total_t} todo')
        return 1 if total_e or total_t else 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
