#!/usr/bin/env python3
"""Turn a Feishu (Lark) PRD document into snapshot folders that prd_change_report.py can compare.

    versions  find, for every row of the document's version table, the revision where that
              version was first written and the last revision before the next version started
    export    save one revision as a folder: prd.md (text), prototypes/*.html (embedded HTML
              blocks), diagrams/*.mmd + *.svg (Mermaid whiteboards, re-drawn), images/* (pictures)

Markdown export alone loses prototypes, whiteboards and images, and prints tables as
one-line HTML; this script fixes all four so the change report sees the whole PRD.
Read-only towards Feishu: it only calls `lark-cli docs +fetch / +media-download`.
"""
import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

import prd_change_report as tool

VENDOR = Path(__file__).resolve().parent / 'assets' / 'vendor' / 'mermaid.min.js'
VERSION_CELL = r'v\d+(?:\.\d+)+'
MIN_CHARS = 200  # below this a revision is an empty intermediate step, not a version
IMAGE_EXT = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp'}

# ---------------------------------------------------------------- lark-cli


def lark(args, cwd, identity='user', timeout=180):
    env = {**os.environ, 'LARKSUITE_CLI_NO_UPDATE_NOTIFIER': '1'}
    r = subprocess.run(['lark-cli', *args, '--as', identity, '--format', 'json'], cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=timeout)
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if r.returncode or not out or not out.get('ok', True):
        raise RuntimeError(f'lark-cli {" ".join(args[:2])} failed: {(r.stderr or r.stdout).strip()[-400:]}')
    return out['data']


def fetch(doc, revision, fmt, cwd, identity='user'):
    detail = 'full' if fmt == 'xml' else 'simple'
    data = lark(['docs', '+fetch', '--doc', doc, '--revision-id', str(revision), '--scope', 'full',
                 '--detail', detail, '--doc-format', fmt], cwd, identity)
    return data['document']

# ---------------------------------------------------------------- markdown clean-up


class _Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.cell, self.row = [], None, None

    def handle_starttag(self, tag, tag_attrs):
        if tag == 'tr':
            self.row = []
        elif tag in ('td', 'th'):
            self.cell = []
        elif tag in ('br', 'p', 'li') and self.cell is not None and self.cell:
            self.cell.append(' / ' if tag == 'br' else ' ')
        elif tag == 'img' and self.cell is not None:
            d = dict(tag_attrs)
            label = (d.get('alt') or d.get('caption') or d.get('name') or '').strip()
            sep = ' ' if self.cell else ''
            self.cell.append(f'{sep}〔图片〕{label}' if label else f'{sep}〔图片〕')
        elif tag == 'html5-block' and self.cell is not None:
            d = dict(tag_attrs)
            label = (d.get('alt') or '').strip()
            sep = ' ' if self.cell else ''
            self.cell.append(f'{sep}〔嵌入原型〕{label}' if label else f'{sep}〔嵌入原型〕')

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None and self.row is not None:
            text = re.sub(r'\s+', ' ', ''.join(self.cell)).strip(' /')
            text = IMAGE_LINE.sub(lambda m: f'〔图片〕{m.group(1)}', text)
            self.row.append(text.replace('|', '\\|'))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def html_table_to_pipes(block):
    p = _Table()
    p.feed(block)
    if not p.rows:
        return [block]
    width = max(len(r) for r in p.rows)
    rows = [r + [''] * (width - len(r)) for r in p.rows]
    out = ['| ' + ' | '.join(rows[0]) + ' |', '|' + ' --- |' * width]
    out += ['| ' + ' | '.join(r) + ' |' for r in rows[1:]]
    return out


HTML5_LINE = re.compile(r'<html5-block\b([^>]*)(?:/>|>\s*</html5-block>)')
IMAGE_LINE = re.compile(r'!\[([^\]]*)\]\((?:https?://[^)]*/file/)?[^)]*\)')


def _sub_embeds(line):
    line = HTML5_LINE.sub(lambda m: f'> 〔嵌入原型〕{attrs(m.group(1)).get("alt", "")}', line)
    return IMAGE_LINE.sub(lambda m: f'〔图片〕{m.group(1)}', line)


def clean_markdown(md):
    """One line per table row, short markers for embeds, no volatile file URLs: diffs stay line-sized."""
    out, block = [], None
    for line in md.splitlines():
        s = line.strip()
        if block is not None:
            block.append(line)
            if '</table>' in s:
                out += html_table_to_pipes('\n'.join(block))
                block = None
            continue
        if '<table' in s and (s.startswith('<table') or '</table>' in s):
            if '</table>' in s:
                pre, rest = line.split('<table', 1)
                tbl, post = rest.split('</table>', 1)
                if pre.strip():
                    out.append(_sub_embeds(pre).rstrip())
                out += html_table_to_pipes('<table' + tbl + '</table>')
                if post.strip():
                    out.append(_sub_embeds(post).rstrip())
            else:
                block = [line]
            continue
        if re.fullmatch(r'</?callout\b[^>]*>', s):
            continue
        out.append(_sub_embeds(line).rstrip())
    if block:
        out += block
    return '\n'.join(out) + '\n'


def _split_pipe_row(s):
    cells = re.split(r'(?<!\\)\|', s.strip('|'))
    return [re.sub(r'[*`]|\[([^\]]*)\]\([^)]*\)', r'\1', c.replace('\\|', '|')).strip() for c in cells]


def table_rows(md):
    for line in md.splitlines():
        s = line.strip()
        if s.startswith('|') and not re.fullmatch(r'\|(\s*:?-+:?\s*\|)+', s):
            yield _split_pipe_row(s)


def version_cells(md, pattern=VERSION_CELL):
    """Version ids found in the first cell of table rows, in document order."""
    found = []
    for row in table_rows(md):
        m = re.fullmatch(f'({pattern})\\b.*', row[0]) if row else None
        if m and m.group(1) not in found:
            found.append(m.group(1))
    return found

DECLARED_KEYS = {'版本', '当前版本', '版本号', '文档版本', 'Version', 'version'}


def vkey(v):
    return [int(x) for x in re.findall(r'\d+', v)]


def declared_version(md, pattern=VERSION_CELL):
    """The version the document header claims (a `| 版本 | v0.16（…） |` row), or None."""
    for row in table_rows(md):
        if len(row) >= 2 and row[0] in DECLARED_KEYS:
            m = re.match(f'\\s*({pattern})', row[1])
            if m:
                return m.group(1)
    return None


def version_header(md, pattern=VERSION_CELL):
    """Column titles of the table that holds the version rows."""
    prev = None
    for line in md.splitlines():
        s = line.strip()
        if not s.startswith('|'):
            prev = None
            continue
        if re.fullmatch(r'\|(\s*:?-+:?\s*\|)+', s):
            continue
        row = _split_pipe_row(s)
        if re.fullmatch(f'({pattern})\\b.*', row[0]) and prev:
            return tuple(prev)
        prev = row
    return None

# ---------------------------------------------------------------- names


def slug(name, limit=40):
    name = re.split(r'[：:（(]', html.unescape(name), maxsplit=1)[0]
    name = re.sub(r'^\s*\d+(?:\.\d+)*\s*', '', name)  # section numbers move between versions
    name = re.sub(r'[^\w\u4e00-\u9fff.-]+', '-', name).strip('-.')
    return name[:limit] or 'item'


def pick_name(text, rules, fallback, used):
    name = next((n for kw, n in rules if kw in text), None) or fallback
    base, n = name, 2
    while name in used:
        name, n = f'{base}-{n}', n + 1
    used.add(name)
    return name


def attrs(tag):
    return {k: html.unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', tag)}

# ---------------------------------------------------------------- mermaid


MERMAID_PAGE = '''<!doctype html><html><head><meta charset="utf-8"></head><body>
<div id="out"></div><i id="end"></i>
<script>{lib}</script>
<script>
mermaid.initialize({{startOnLoad:false, securityLevel:'strict', theme:'default',
  fontFamily:'-apple-system,"PingFang SC","Microsoft YaHei",sans-serif',
  flowchart:{{htmlLabels:false, useMaxWidth:false}}, sequence:{{useMaxWidth:false}}}});
mermaid.render('g', {src}).then(function (r) {{ document.getElementById('out').innerHTML = r.svg; }})
  .catch(function (e) {{ document.getElementById('out').setAttribute('data-err', String((e && e.message) || e)); }});
</script></body></html>'''


def render_mermaid(source, work):
    """Draw Mermaid source to SVG in headless Chromium; returns (svg, error)."""
    if not VENDOR.exists():
        return None, f'missing {VENDOR}'
    lib = VENDOR.read_text(encoding='utf-8').replace('</script', '<\\/script')
    page = Path(work) / 'mermaid.html'
    page.write_text(MERMAID_PAGE.format(lib=lib, src=json.dumps(source).replace('</', '<\\/')), encoding='utf-8')
    dom = tool.Browser(work)._run([1600, 1200], ['--dump-dom'], page.as_uri()).stdout.decode('utf-8', errors='replace')
    m = re.search(r'<div id="out"(?: data-err="([^"]*)")?>(.*?)</div><i id="end">', dom, re.S)
    if not m:
        return None, 'renderer did not finish'
    if m.group(1):
        return None, html.unescape(m.group(1))
    svg = m.group(2).strip()
    return (svg, None) if svg.startswith('<svg') else (None, 'renderer produced no svg')

# ---------------------------------------------------------------- export


def export(doc, revision, out, label=None, rules=(), identity='user', force=False, text_name='prd.md'):
    out = Path(out).expanduser().resolve()
    if out.exists() and any(out.iterdir()):
        if not (force and (out / tool.SNAPSHOT_META).exists()):
            raise SystemExit(f'{out} is not empty (use --force to replace a folder this script made)')
        shutil.rmtree(out)
    with tempfile.TemporaryDirectory(prefix='feishu-snap-') as work:
        xml_doc = fetch(doc, revision, 'xml', work, identity)
        rev = xml_doc.get('revision_id', revision)
        md_doc = fetch(doc, rev, 'markdown', work, identity)
        xml = xml_doc['content']
        if len(clean_markdown(md_doc['content'])) < MIN_CHARS:
            raise SystemExit(f'revision {rev} is (nearly) empty, probably a step of a whole-document re-paste; '
                             'use the snapshot revision that the versions command lists')
        out.mkdir(parents=True, exist_ok=True)
        (out / text_name).write_text(clean_markdown(md_doc['content']), encoding='utf-8')
        meta = {'doc': xml_doc.get('document_id', doc), 'revision': rev, 'label': label or f'revision {rev}',
                'text': text_name, 'prototypes': [], 'diagrams': [], 'images': [], 'warnings': []}
        used = set()
        resources = {p.stem: p for p in Path(work).glob('doc-fetch-resources/*/*.html')}
        for m in re.finditer(r'<html5-block\b([^>]*)>', xml):
            a = attrs(m.group(1))
            name = pick_name(a.get('alt', ''), rules, slug(a.get('alt', '') or a.get('data-ref', 'prototype')), used)
            src = resources.get(a.get('data-ref', ''))
            if not src:
                meta['warnings'].append(f'嵌入原型「{name}」没有拿到 HTML（data-ref={a.get("data-ref")}）')
                continue
            dst = out / 'prototypes' / f'{name}.html'
            dst.parent.mkdir(exist_ok=True)
            shutil.copyfile(src, dst)
            meta['prototypes'].append({'file': dst.relative_to(out).as_posix(), 'alt': a.get('alt', '')})
        boards = re.finditer(r'<whiteboard\b([^>]*?)(?:/>|>(.*?)</whiteboard>)', xml, re.S)
        for n, m in enumerate(boards, 1):
            a, body = attrs(m.group(1)), html.unescape(m.group(2) or '').strip()
            name = pick_name(body, rules, f'画板-{n}', used)
            if a.get('type') != 'mermaid' or not body:
                meta['warnings'].append(f'{name} 不是 Mermaid 画板，历史画面无法还原，未导出')
                continue
            d = out / 'diagrams'
            d.mkdir(exist_ok=True)
            (d / f'{name}.mmd').write_text(body + '\n', encoding='utf-8')
            svg, err = render_mermaid(body, work)
            if err:
                meta['warnings'].append(f'{name} 画不出来（{err}），只导出了源码')
            else:
                (d / f'{name}.svg').write_text(svg, encoding='utf-8')
            meta['diagrams'].append({'file': f'diagrams/{name}.svg' if svg else None, 'source': f'diagrams/{name}.mmd'})
        for m in re.finditer(r'<img\b([^>]*?)/?>', xml):
            a = attrs(m.group(1))
            token = a.get('src', '')
            if not token or token.startswith(('http', 'data:')):
                continue
            stem = Path(a.get('name', '')).stem or a.get('caption', '').strip() or token
            name = pick_name(a.get('name', '') + a.get('caption', ''), rules, slug(stem), used)
            (out / 'images').mkdir(exist_ok=True)
            ext = IMAGE_EXT.get(a.get('mime', ''), Path(a.get('name', '')).suffix.lower() or '.png')
            try:
                got = lark(['docs', '+media-download', '--token', token, '--output', str(out / 'images' / (name + ext)),
                            '--overwrite'], work, identity)
                saved = Path(got['saved_path'])
                if not saved.is_absolute():
                    saved = Path(work) / saved
                meta['images'].append({'file': saved.resolve().relative_to(out).as_posix(),
                                       'caption': a.get('caption', '').strip(), 'token': token})
            except RuntimeError as e:
                meta['warnings'].append(f'图片「{name}」下载失败：{e}')
    (out / tool.SNAPSHOT_META).write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return out, meta

# ---------------------------------------------------------------- versions


def find_versions(doc, identity='user', pattern=VERSION_CELL, jobs=4, until=None):
    with tempfile.TemporaryDirectory(prefix='feishu-versions-') as work:
        return _find_versions(doc, identity, pattern, jobs, work, until)


def _find_versions(doc, identity, pattern, jobs, work, until=None):
    cache, inflight, lock = {}, {}, threading.Lock()

    def parse_info(content):
        text = clean_markdown(content)
        return None if len(text) < MIN_CHARS else {
            'cells': set(version_cells(text, pattern)), 'declared': declared_version(text, pattern),
            'header': version_header(text, pattern)}

    def info(rev):
        """Table version ids, declared body version and version-table header at rev; None when (nearly) empty."""
        with lock:
            if rev in cache:
                return cache[rev]
            ev = inflight.get(rev)
            if ev is None:
                ev = threading.Event()
                inflight[rev] = ev
                owner = True
            else:
                owner = False
        if not owner:
            ev.wait()
            with lock:
                return cache.get(rev)
        try:
            val = parse_info(fetch(doc, rev, 'markdown', work, identity)['content'])
        except RuntimeError:
            val = None  # unreadable revisions behave like empty ones
        with lock:
            cache[rev] = val
            inflight.pop(rev, None)
            ev.set()
        return val

    def present(rev):
        i = info(rev)
        return None if i is None else i['cells']

    def nearest(mid, lo, hi):
        """Whole-document re-pastes leave empty revisions; search from the closest readable one."""
        for step in range(0, hi - lo + 1):
            for r in (mid - step, mid + step):
                if lo <= r <= hi and present(r) is not None:
                    return r
        return None

    latest_doc = fetch(doc, until or -1, 'markdown', work, identity)
    latest = latest_doc['revision_id']
    latest_text = clean_markdown(latest_doc['content'])
    versions = version_cells(latest_text, pattern)
    if not versions:
        raise SystemExit('no version table rows found (first cell like v0.18) in the latest revision')
    cache[latest] = parse_info(latest_doc['content'])

    def first(v):
        lo, hi = 1, latest  # invariant: v is present at hi; rows are added once and kept
        while lo < hi:
            r = nearest((lo + hi) // 2, lo, hi - 1)
            if r is None:
                break
            if v in present(r):
                hi = r
            else:
                lo = r + 1
        return hi

    with ThreadPoolExecutor(jobs) as pool:
        firsts = dict(zip(versions, pool.map(first, versions)))
    def last_before(lo, hi, moved):
        """Last revision in [lo, hi) before the change `moved` (False at lo, True at hi) happened."""
        while hi - lo > 1:
            r = nearest((lo + hi) // 2, lo + 1, hi - 1)
            if r is None:
                break
            if moved(r):
                hi = r
            else:
                lo = r
        return lo, hi

    order = sorted(versions, key=vkey)
    rows = []
    for i, v in enumerate(order):
        later = [firsts[w] for w in order[i + 1:]]
        nxt = min(later) if later else None
        notes = []
        if nxt is None:
            snap = latest
            notes.append('最新版' + ('（--until 指定）' if until else ''))
            old, new = (info(firsts[v]) or {}).get('header'), (info(latest) or {}).get('header')
            if firsts[v] < latest and old and new and old != new:
                # The archive job itself often adds a link column to this table; that edit is not PRD content.
                snap, hi = last_before(firsts[v], latest, lambda r: (info(r) or {}).get('header') == new)
                notes.append(f'版本表在 rev {hi} 改了表头（{" / ".join(old)} → {" / ".join(new)}），'
                             f'多半是做档案时加的列，已取改之前的 rev {snap}；如果那是 PRD 本身的修改，用 --until 指定')
        elif nxt > firsts[v]:
            snap = next((r for r in range(nxt - 1, firsts[v] - 1, -1) if v in (present(r) or ())), firsts[v])
            if snap != nxt - 1:
                notes.append(f'跳过 {nxt - 1 - snap} 个空白/不完整的 revision')
        else:
            snap = firsts[v]
            notes.append('和下一版在同一次修改里出现，分不开')
        declared = (info(snap) or {}).get('declared')
        if declared and vkey(declared) > vkey(v):
            if nxt is None:
                notes.append(f'正文已标成 {declared}（版本表尚未加该行）')
            else:
                # Authors often bump the header's version and rewrite the body before adding the table row.
                def ahead(r):
                    d = (info(r) or {}).get('declared')
                    return bool(d) and vkey(d) > vkey(v)
                if ahead(firsts[v]):
                    notes.append(f'{v} 第一次出现（rev {firsts[v]}）时正文已标成 '
                                 f'{info(firsts[v])["declared"]}，没有只属于 {v} 的快照：和下一版合并说明')
                else:
                    snap, hi = last_before(firsts[v], snap, ahead)
                    notes.append(f'正文在 rev {hi} 已标成 {declared}（版本表还没加那一行），已取之前的 rev {snap}')
        rows.append({'version': v, 'first_revision': firsts[v], 'snapshot_revision': snap,
                     'declared': (info(snap) or {}).get('declared'), 'note': '；'.join(notes)})
    return {'doc': doc, 'latest_revision': latest, 'versions': rows}

# ---------------------------------------------------------------- cli


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--as', dest='identity', default='user', help='lark-cli identity (default user)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    v = sub.add_parser('versions', help='map version-table rows to revisions')
    v.add_argument('--doc', required=True, help='document token or URL')
    v.add_argument('--out', help='also write the map as JSON here')
    v.add_argument('--pattern', default=VERSION_CELL, help=f'regex for a version cell (default {VERSION_CELL})')
    v.add_argument('--until', type=int, help='treat this revision as the latest (ignore later edits, e.g. archive links)')
    e = sub.add_parser('export', help='save one revision as a snapshot folder')
    e.add_argument('--doc', required=True, help='document token or URL')
    e.add_argument('--revision', type=int, default=-1, help='revision id (default -1 = latest)')
    e.add_argument('--out', required=True, help='folder to create')
    e.add_argument('--label', help='version name shown in reports, e.g. "HT v0.18"')
    e.add_argument('--name', action='append', default=[], metavar='KEYWORD=FILE',
                   help='fixed file name for embeds whose description (or Mermaid source) contains KEYWORD; '
                        'keeps names stable across versions (repeatable)')
    e.add_argument('--text-name', default='prd.md', help='file name for the document text (default prd.md)')
    e.add_argument('--force', action='store_true', help='replace a snapshot folder made earlier')
    args = ap.parse_args()
    if args.cmd == 'versions':
        res = find_versions(args.doc, args.identity, args.pattern, until=args.until)
        if args.out:
            Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'latest revision {res["latest_revision"]}')
        print('version  first  snapshot  body   note')
        for r in res['versions']:
            print(f'{r["version"]:<8} {r["first_revision"]:>5}  {r["snapshot_revision"]:>8}  {r["declared"] or "-":<6} {r["note"]}')
        return 0
    rules = []
    for item in args.name:
        kw, sep, name = item.partition('=')
        if not sep or not kw or not name:
            ap.error(f'--name wants KEYWORD=FILE, got {item!r}')
        rules.append((kw, name))
    out, meta = export(args.doc, args.revision, args.out, args.label, rules, args.identity, args.force, args.text_name)
    print(f'snapshot: {out}  (revision {meta["revision"]})')
    print(f'text: {meta["text"]}')
    for kind in ('prototypes', 'diagrams', 'images'):
        for it in meta[kind]:
            hint = it.get('alt') or it.get('caption') or ''
            if kind == 'diagrams':
                src = out / it['source']
                hint = next((ln.strip() for ln in src.read_text(encoding='utf-8').splitlines()[1:] if ln.strip()), '')
            print(f'{kind[:-1]}: {it.get("file") or it.get("source")}' + (f'  ← {hint[:70]}' if hint else ''))
    for w in meta['warnings']:
        print(f'WARN {w}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
