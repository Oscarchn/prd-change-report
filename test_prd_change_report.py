import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

import prd_change_report as r


def page(blocks, width=200):
    """Stack labelled colour blocks on white, 10px apart, as a stand-in for a screenshot."""
    height = sum(h for _, h in blocks) + 10 * (len(blocks) + 1)
    im = Image.new('RGB', (width, height), 'white')
    d, y = ImageDraw.Draw(im), 10
    for color, h in blocks:
        d.rectangle((20, y, 120, y + h - 1), fill=color)
        d.line((20, y, 120, y + h - 1), fill='black')  # make every row of the block distinct
        y += h + 10
    return im


class TextDiff(unittest.TestCase):
    def test_changes_are_classified_and_placed_in_their_section(self):
        a = ['# 文档', '## 一、范围', '本期只做非直连房型。', '保留这一行。', '## 二、规则', '删掉这一行的内容。']
        b = ['# 文档', '## 一、范围', '本期只做非直连和直连房型。', '保留这一行。', '新增一行说明。', '## 二、规则']
        got = [(c['kind'], r.section_of(c['path'])) for c in r.diff_markdown(a, b)]
        self.assertEqual(got, [('mod', '一、范围'), ('add', '一、范围'), ('del', '二、规则')])

    def test_whitespace_only_edits_are_ignored(self):
        self.assertEqual(r.diff_lines(['a', '', 'b'], ['a', 'b', '']), [])

    def test_heading_inside_code_fence_is_not_a_section(self):
        paths = r.heading_paths(['## 真标题', '```', '# 注释', '```', '正文'])
        self.assertEqual(paths[-1], ('真标题',))

    def test_inline_diff_marks_only_the_changed_run(self):
        old, new = r.inline_diff('建议房量设为 1 间', '建议房量设为 2 间')
        self.assertEqual(old, '建议房量设为 <del>1</del> 间')
        self.assertEqual(new, '建议房量设为 <ins>2</ins> 间')

    def test_inline_diff_escapes_html(self):
        old, new = r.inline_diff('<b>旧</b>', '<b>新</b>')
        self.assertNotIn('<b>', old + new)


class ImageDiff(unittest.TestCase):
    def test_identical_images_have_no_bands(self):
        im = page([('red', 30), ('blue', 40)])
        self.assertEqual(r.image_bands(im, im.copy()), [])

    def test_inserted_block_is_one_band_and_shifted_content_is_not_reported(self):
        before = page([('red', 30), ('blue', 40)])
        after = page([('red', 30), ('green', 50), ('blue', 40)])
        bands = r.image_bands(before, after)
        self.assertEqual(len(bands), 1)
        a0, a1, b0, b1 = bands[0]
        self.assertEqual(a1 - a0, 0)
        # The green block sits at rows 50-99; which neighbouring 10px gap joins the band is arbitrary.
        self.assertLessEqual(b0, 50)
        self.assertGreaterEqual(b1, 100)
        self.assertLessEqual(b1 - b0, 60)

    def test_unchanged_panel_does_not_hide_a_shift_in_the_other_panel(self):
        left = [('red', 30), ('blue', 40), ('red', 30)]
        before = Image.new('RGB', (400, 300), 'white')
        after = before.copy()
        before.paste(page(left), (0, 0))
        after.paste(page(left), (0, 0))
        before.paste(page([('blue', 40)]), (200, 0))
        after.paste(page([('green', 50), ('blue', 40)]), (200, 0))
        res_dir = Path(tempfile.mkdtemp())
        res = r.compare_images(before, after, res_dir, 't')
        self.assertEqual([s['kind'] for s in res['spots']], ['add'])
        self.assertLess(res['ratio'], 0.2)

    def test_one_pixel_drift_is_noise_but_a_recolour_is_not(self):
        before = page([('red', 30), ('blue', 40)])
        drift = before.copy()
        drift.paste(before.crop((0, 61, 200, 100)), (0, 60))  # lower part of the blue block moves up 1px
        self.assertTrue(all(r.is_shift_noise(before, drift, b) for b in r.image_bands(before, drift)))
        recolour = before.copy()
        ImageDraw.Draw(recolour).rectangle((60, 55, 80, 65), fill='yellow')
        self.assertFalse(any(r.is_shift_noise(before, recolour, b) for b in r.image_bands(before, recolour)))

    def test_changed_block_reports_its_horizontal_extent(self):
        before = page([('red', 30), ('blue', 40)])
        after = before.copy()
        ImageDraw.Draw(after).rectangle((60, 55, 80, 65), fill='yellow')
        bands = r.image_bands(before, after)
        self.assertEqual(len(bands), 1)
        self.assertEqual(r.band_xrange(before, after, bands[0]), (60, 81))


class Summary(unittest.TestCase):
    def test_mini_markdown_escapes_and_formats(self):
        out = r.mini_markdown('## 结论\n- **重点** <script>\n1. 第一步')
        self.assertIn('<h3>结论</h3>', out)
        self.assertIn('<strong>重点</strong> &lt;script&gt;', out)
        self.assertIn('<ol>', out)


def item(t, x, y, w=60, h=16):
    return {'t': t, 'c': '', 'b': [x, y, x + w, y + h]}


class TextOnPicture(unittest.TestCase):
    def test_moved_text_is_paired_and_only_real_edits_are_reported(self):
        before = [item('标题', 10, 10), item('建议房量 1 间', 10, 40), item('旧提示', 10, 70), item('确定', 10, 100)]
        after = [item('确定', 300, 400), item('标题', 300, 10), item('建议房量 2 间', 300, 40), item('新按钮', 300, 70)]
        link, changes = r.match_items(before, after)
        self.assertEqual(link[0], 1)
        self.assertEqual(link[3], 0)
        got = sorted((c['kind'], c['b'], c['a']) for c in changes)
        self.assertEqual(got, [('add', None, 3), ('del', 2, None), ('mod', 1, 2)])

    def test_repeated_labels_pair_in_reading_order(self):
        before = [item('查看', 10, 10), item('查看', 10, 40)]
        after = [item('查看', 10, 10), item('新增行', 10, 40), item('查看', 10, 70)]
        link, changes = r.match_items(before, after)
        self.assertEqual(link, [0, 2])
        self.assertEqual([(c['kind'], c['a']) for c in changes], [('add', 1)])

    def test_nearby_changes_become_one_spot_and_far_ones_stay_apart(self):
        view = {'ib': [], 'ia': [[0, 0, 50, 16], [0, 20, 50, 36], [0, 500, 50, 516]],
                'ch': [{'kind': 'add', 'b': None, 'a': i, 'old': None, 'new': f'n{i}'} for i in range(3)]}
        spots = r.text_spots(view)
        self.assertEqual(len(spots), 2)
        self.assertEqual(spots[0]['a'], [0, 0, 50, 36])
        self.assertEqual(spots[0]['kind'], 'add')

    def test_redesigned_screen_is_located_by_text_not_pixels(self):
        before = Image.new('RGB', (300, 200), 'white')
        ImageDraw.Draw(before).rectangle((0, 0, 299, 199), fill='navy')
        after = Image.new('RGB', (300, 200), 'white')
        items = ([item('保留', 10, 10), item('删掉的', 10, 50)], [item('保留', 200, 150), item('新加的', 200, 20)])
        res = r.compare_images(before, after, Path(tempfile.mkdtemp()), 't', items)
        self.assertTrue(res['overall'])
        self.assertEqual(res['mode'], 'text')
        self.assertEqual(sorted(s['kind'] for s in res['spots']), ['add', 'del'])
        self.assertEqual(res['view']['link'], [0, -1])

    def test_text_boxes_follow_the_picture_when_widths_differ(self):
        before = Image.new('RGB', (400, 100), 'white')
        after = Image.new('RGB', (200, 100), 'white')
        items = ([item('甲', 100, 20, 40, 20)], [item('乙', 10, 10)])
        res = r.compare_images(before, after, Path(tempfile.mkdtemp()), 't', items)
        self.assertTrue(res['resized'])
        self.assertEqual(res['view']['ib'], [[50, 10, 70, 20]])


class DraftConfig(unittest.TestCase):
    def test_states_come_from_view_opening_onclicks_with_literal_args(self):
        page = ('<button onclick="openBatchModal(\'dual\')">a</button>'
                '<button onclick="openBatchModal(\'dual\')">dup</button>'
                '<button onclick="showHtToast(\'hi\')">toast</button>'
                '<button onclick="openRow(${row.id})">template</button>'
                '<button onclick="closeDrawer()">close</button>'
                '<button onclick="switchTab(\'done\', 2)">tab</button>')
        got = [s['js'] for s in r.suggest_states(page)]
        self.assertEqual(got, ['', "openBatchModal('dual')", "switchTab('done', 2)"])

    def test_state_suggestions_are_capped(self):
        page = ''.join(f'<a onclick="openX({i})"></a>' for i in range(20))
        self.assertEqual(len(r.suggest_states(page, limit=3)), 4)

    def test_new_actions_get_the_limited_state_slots_first(self):
        before = '<a onclick="openX(1)"></a><a onclick="switchY(2)"></a>'
        after = before + '<a onclick="openX(3)"></a>'
        self.assertEqual([s['js'] for s in r.suggest_states(after, limit=1, before_html=before)],
                         ['', 'openX(3)'])

class SnapshotFolders(unittest.TestCase):
    def test_folders_work_as_versions_without_git(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            for root, body in ((a, 'old'), (b, 'new')):
                (Path(root) / 'prd.md').write_text(body)
                (Path(root) / 'same.md').write_text('x')
                (Path(root) / 'snapshot.json').write_text('{"revision": 7}')
            (Path(b) / 'prototypes').mkdir()
            (Path(b) / 'prototypes' / 'p.html').write_text('<p>')
            self.assertTrue(r.is_snapshot(a))
            self.assertEqual(r.read_version(None, a, 'prd.md'), b'old')
            self.assertIsNone(r.read_version(None, a, 'prototypes/p.html'))
            self.assertEqual(r.changed_files(None, a, b), ['prd.md', 'prototypes/p.html'])
            self.assertEqual(r.describe_ref(None, a), '飞书 revision 7')

    def test_relative_names_and_commits_are_not_snapshots(self):
        self.assertFalse(r.is_snapshot('HEAD'))
        self.assertFalse(r.is_snapshot(r.WORKTREE))
        self.assertFalse(r.is_snapshot('pilots'))

    def test_pair_ids_drop_the_shared_prefix(self):
        used = set()
        self.assertEqual(r.pair_id('HT v0.17', 'HT v0.18', 1, used), 'HT-v0.17-v0.18')
        self.assertEqual(r.pair_id('旧版', '新版', 2, used), 'p02')


class SingleFileReport(unittest.TestCase):
    def test_render_check_counts_live_stages_without_the_script_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / 'report.html'
            template = '<script>const markup = `<div class="cmp-stage"></div>`;</script>'
            report.write_text('<div class="cmp" id="cmp1"></div>' + template, encoding='utf-8')
            with patch.object(r, 'Browser') as browser:
                browser.return_value._run.return_value = SimpleNamespace(stdout=report.read_bytes())
                self.assertEqual(r.report_renders(report), (1, 0))

    def test_viewer_images_are_inlined(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / 'img').mkdir()
            Image.new('RGB', (4, 4), 'red').save(out / 'img' / 'a.png')
            _, html_text = r.Viewers(out).widget({'src': ['img/a.png', 'img/a.png']})
            self.assertIn('data:image/png;base64,', html_text)
            self.assertFalse(r.LOOSE_IMAGE.search(html_text))

    def test_loose_image_reference_is_detected(self):
        self.assertTrue(r.LOOSE_IMAGE.search('"src":["img/p1-s0-before.png"'))
        self.assertFalse(r.LOOSE_IMAGE.search('assets/img/logo.png'))

    def test_against_a_placeholder_nothing_is_marked(self):
        img = {'mode': 'text', 'spots': [1], 'text': [1], 'ratio': 0.4, 'view': {'mode': 'text', 'spots': [1], 'ch': [1]}}
        r.unmark(img)
        self.assertEqual((img['mode'], img['spots'], img['text'], img['view']['ch']), ('whole', [], [], []))


class DraftAndValidate(unittest.TestCase):
    def test_series_init_lists_unchanged_pictures_too(self):
        name = 'zz-unittest-series'
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            for root, body in ((a, 'old'), (b, 'new')):
                (Path(root) / 'prd.md').write_text(body)
                (Path(root) / 'snapshot.json').write_text('{"revision": 1}')
                (Path(root) / 'diagrams').mkdir()
                (Path(root) / 'diagrams' / 'flow.svg').write_text('<svg/>')
                (Path(root) / 'diagrams' / 'flow.mmd').write_text('graph TD')
            try:
                _, cfg, _ = r.draft_config(name, None, None, versions=[a, b])
                self.assertEqual([d['image'] for d in cfg['diagrams']], ['diagrams/flow.svg'])
                self.assertEqual(cfg['diagrams'][0]['source'], 'diagrams/flow.mmd')
            finally:
                (r.ROOT / 'pilots' / f'{name}.json').unlink(missing_ok=True)
                shutil.rmtree(r.ROOT / 'pilots' / name, ignore_errors=True)

    def test_wrong_field_names_give_a_readable_error(self):
        cfg = {'base': 'a', 'head': 'b', 'diagrams': [{'id': 'd1', 'label': '泳道图', 'path': 'x.svg'}]}
        with self.assertRaises(SystemExit) as e:
            r.validate_config(cfg, 'x.json')
        self.assertIn('"image"', str(e.exception))

    def test_unchanged_files_are_said_out_loud(self):
        data = {'texts': [], 'prototypes': [{'label': 'P', 'missing': None, 'source_changed': False,
                                             'skipped': [], 'states': []}],
                'diagrams': [{'label': 'D', 'missing': None, 'identical': True, 'image': None, 'source': None}]}
        md = r.render_changes_md({'title': 't'}, data)
        self.assertIn('两版文件完全一样：画面没变', md)
        self.assertIn('两版文件完全一样：图没变', md)


class SummaryPreparation(unittest.TestCase):
    @unittest.skipUnless(shutil.which('git'), 'git is required for WORKTREE versions')
    def test_worktree_ref_includes_untracked_changes(self):
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(['git', '-C', repo, 'init', '-q'], check=True)
            (Path(repo) / 'new-prd.md').write_text('新需求', encoding='utf-8')
            self.assertTrue(r.describe_ref(repo, r.WORKTREE).endswith('（含未提交改动）'))

    def test_brief_limits_large_text_and_preserves_visual_evidence(self):
        changes = [dict(kind='add', old=None, new='甲' * 1_000, old_no=None, new_no=i + 1, path=['正文', f'规则{i}'])
                   for i in range(100)]
        text = {'label': '正文', 'path': 'prd.md', 'changes': changes, 'missing': None}
        image = {'mode': 'pixel', 'spots': [{'note': '按钮位置改变'}], 'text': []}
        state = {'label': '可操作状态', 'image': image, 'copy': []}
        proto = {'label': '原型', 'states': [state], 'skipped': [], 'source_changed': True, 'missing': None}
        diagram = {'label': '泳道图', 'source': [], 'image': None, 'missing': None, 'identical': True}
        data = {'texts': [text], 'prototypes': [proto], 'diagrams': [diagram]}

        brief = r.render_brief({'title': '报告'}, data, ([], [], ['画板导出未完成']))
        self.assertLess(len(brief), 3200)
        for fact in ('后 L1', '后 L2', '另有', '100 行', '按钮位置改变', '图没变', '画板导出未完成'):
            self.assertIn(fact, brief)

    def test_prepare_reuses_comparison_for_summary_and_rebuilds_stale_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before, after = root / 'before', root / 'after'
            for path, label, color in ((before, '旧规则', 'white'), (after, '新规则', 'blue')):
                path.mkdir()
                (path / 'prd.md').write_text(f'# 正文\n{label}\n', encoding='utf-8')
                Image.new('RGB', (40, 40), color).save(path / 'flow.png')
            cfg = {'title': '交付报告', 'base': str(before), 'head': str(after),
                   'texts': [{'label': '正文', 'path': 'prd.md'}],
                   'diagrams': [{'id': 'flow', 'label': '任务流', 'image': 'flow.png'}]}
            summary, out = root / 'summary.md', root / 'out'
            with patch.object(r, 'find_browser', return_value=('browser', [])), \
                 patch.object(r, 'report_renders', return_value=(1, 1)), \
                 patch.object(r, 'collect_comparison', wraps=r.collect_comparison) as compare:
                _, prep = r.build_one(cfg, summary, out, prepare=True)
                self.assertEqual(prep, ([], [], []))
                self.assertTrue((out / 'brief.md').exists())
                self.assertFalse((out / 'report.html').exists())
                summary.write_text('## 一句话\n业务口径更新', encoding='utf-8')
                _, checked = r.build_one(cfg, summary, out, with_check=True)
                self.assertEqual(checked, ([], [], []))
                self.assertEqual(compare.call_count, 1)
                self.assertIn('业务口径更新', (out / 'report.html').read_text(encoding='utf-8'))

                (after / 'prd.md').write_text('# 正文\n不同内容\n', encoding='utf-8')
                r.build_one(cfg, summary, out, prepare=True)
                self.assertEqual(compare.call_count, 2)
                self.assertIn('不同内容', (out / 'brief.md').read_text(encoding='utf-8'))

                (out / 'img' / 'flow-after.png').write_bytes(b'broken')
                r.build_one(cfg, summary, out, with_check=True)
                self.assertEqual(compare.call_count, 3)
                self.assertEqual(r.load_rgb(out / 'img' / 'flow-after.png').getpixel((0, 0)), (0, 0, 255))


class FeishuSnapshot(unittest.TestCase):
    def setUp(self):
        import feishu_snapshot
        self.f = feishu_snapshot

    def test_html_tables_become_one_line_per_row(self):
        md = ('前文\n<table><thead><tr><th>版本</th><th>说明</th></tr></thead>'
              '<tbody><tr><td><b>v0.2</b></td><td>第一行<br/>第二行 | 竖线</td></tr></tbody></table>\n后文')
        self.assertEqual(self.f.clean_markdown(md).splitlines(),
                         ['前文', '| 版本 | 说明 |', '| --- | --- |', '| v0.2 | 第一行 / 第二行 \\| 竖线 |', '后文'])

    def test_embeds_become_short_markers_without_volatile_urls(self):
        md = ('<callout emoji="💡">\n<html5-block alt="原型 &amp; 说明" data-ref="html5_1"></html5-block>\n'
              '![现状图](https://x.feishu.cn/file/TOKEN123)\n</callout>')
        self.assertEqual(self.f.clean_markdown(md).splitlines(), ['> 〔嵌入原型〕原型 & 说明', '〔图片〕现状图'])

    def test_version_cells_come_from_first_table_column(self):
        md = '| 版本 | 说明 |\n| --- | --- |\n| **v0.18** | 写了 v0.17 |\n| [v0.2](http://x) | a |\n| 备注 | v0.9 |'
        self.assertEqual(self.f.version_cells(md), ['v0.18', 'v0.2'])

    def test_declared_version_and_version_table_header(self):
        md = ('| **版本** | v0.16（依据 11-24 专题会） |\n|-|-|\n\n'
              '| 版本 | 日期 | 链接 |\n|-|-|-|\n| v0.15 | 11-23 | [a](http://x) |')
        self.assertEqual(self.f.declared_version(md), 'v0.16')
        self.assertEqual(self.f.version_header(md), ('版本', '日期', '链接'))

    def test_snapshots_stop_before_the_body_moves_on_and_before_archive_columns(self):
        filler = '正文' * 120

        def doc(rev):
            body = 'v0.1' if rev <= 5 else 'v0.2'
            rows = ['v0.1'] + (['v0.2'] if rev >= 10 else [])
            cols = ['版本', '说明'] + (['链接'] if rev >= 18 else [])
            table = ['| ' + ' | '.join(cols) + ' |', '|' + ' --- |' * len(cols)]
            table += ['| ' + ' | '.join([v] + ['x'] * (len(cols) - 1)) + ' |' for v in rows]
            return f'| 版本 | {body} |\n| --- | --- |\n\n' + '\n'.join(table) + '\n\n' + filler

        def fake_fetch(_doc, rev, _fmt, _cwd, _identity='user'):
            rev = 20 if rev == -1 else rev
            return {'content': doc(rev), 'revision_id': rev}

        real, self.f.fetch = self.f.fetch, fake_fetch
        try:
            rows = {x['version']: x for x in self.f.find_versions('D', jobs=1)['versions']}
        finally:
            self.f.fetch = real
        self.assertEqual((rows['v0.1']['first_revision'], rows['v0.1']['snapshot_revision']), (1, 5))
        self.assertIn('rev 6 已标成 v0.2', rows['v0.1']['note'])
        self.assertEqual((rows['v0.2']['first_revision'], rows['v0.2']['snapshot_revision']), (10, 17))
        self.assertIn('rev 18 改了表头', rows['v0.2']['note'])
    def test_names_ignore_section_numbers_and_explanations(self):
        self.assertEqual(self.f.slug('1.3 端到端泳道图（交互版）：顶部 6 个角色'), '端到端泳道图')
        self.assertEqual(self.f.slug('HT 业务任务流高保真交互原型（v0.18）'), 'HT-业务任务流高保真交互原型')
        used = set()
        self.assertEqual(self.f.pick_name('泳道图 v2', [('泳道图', 'swim')], 'x', used), 'swim')
        self.assertEqual(self.f.pick_name('泳道图 v3', [('泳道图', 'swim')], 'x', used), 'swim-2')

    def test_escaped_pipes_and_embedded_tags_in_tables_survive_cleaning(self):
        md = ('<table><tr><th>版本</th><th>内容</th></tr>'
              '<tr><td>v0.3</td><td>A | B <img caption="流程图"/><html5-block alt="弹窗"/></td></tr></table>\n'
              '<html5-block data-ref="h1" alt="自闭合原型" />')
        cleaned = self.f.clean_markdown(md)
        self.assertIn('| v0.3 | A \\| B 〔图片〕流程图 〔嵌入原型〕弹窗 |', cleaned)
        self.assertIn('> 〔嵌入原型〕自闭合原型', cleaned)
        rows = list(self.f.table_rows(cleaned))
        self.assertEqual(rows[1], ['v0.3', 'A | B 〔图片〕流程图 〔嵌入原型〕弹窗'])
        self.assertEqual(self.f.version_header(cleaned), ('版本', '内容'))

    def test_find_versions_deduplicates_concurrent_fetches_and_handles_merged_versions(self):
        filler = '正文' * 120
        calls = []

        def doc(rev):
            # v0.1 and v0.2 appear together at rev 1; rev 3 already bumps body to v0.4 before v0.3 row
            if rev <= 2:
                rows, body = ['v0.1', 'v0.2'], 'v0.2'
            elif rev == 3:
                rows, body = ['v0.1', 'v0.2', 'v0.3'], 'v0.4'
            else:
                rows, body = ['v0.1', 'v0.2', 'v0.3', 'v0.4'], 'v0.4'
            table = '| 版本 | 说明 |\n| --- | --- |\n' + '\n'.join(f'| {v} | x |' for v in rows)
            return f'| 版本 | {body} |\n| --- | --- |\n\n{table}\n\n{filler}'

        def fake_fetch(_doc, rev, _fmt, _cwd, _identity='user'):
            actual = 6 if rev == -1 else rev
            calls.append(actual)
            return {'content': doc(actual), 'revision_id': actual}

        real, self.f.fetch = self.f.fetch, fake_fetch
        try:
            res = self.f.find_versions('D', jobs=4)
        finally:
            self.f.fetch = real
        rows = {x['version']: x for x in res['versions']}
        self.assertIn('分不开', rows['v0.1']['note'])
        self.assertIn('没有只属于 v0.3 的快照', rows['v0.3']['note'])
        self.assertEqual(calls.count(6), 1)
        self.assertEqual(len(calls), len(set(calls)))

    def test_export_writes_markdown_prototypes_diagrams_images_and_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'snap'

            def fake_fetch(_doc, rev, fmt, cwd, _identity='user'):
                if fmt == 'xml':
                    res_dir = Path(cwd) / 'doc-fetch-resources' / 'DOC'
                    res_dir.mkdir(parents=True, exist_ok=True)
                    (res_dir / 'html5_1.html').write_text('<h1>Proto</h1>', encoding='utf-8')
                    return {
                        'document_id': 'DOC',
                        'revision_id': 9,
                        'content': (
                            '<html5-block alt="高保真原型" data-ref="html5_1"></html5-block>'
                            '<html5-block alt="缺失原型" data-ref="html5_missing"></html5-block>'
                            '<whiteboard type="mermaid">graph TD\nA--&gt;B</whiteboard>'
                            '<whiteboard type="mindmap">ignored</whiteboard>'
                            '<img src="IMG_TOK" name="screen.png" caption="首页截图"/>'
                        ),
                    }
                return {'revision_id': 9, 'content': '# PRD\n' + '内容' * 120}

            def fake_lark(args, cwd, _identity='user', timeout=180):
                idx = args.index('--output')
                target = Path(args[idx + 1])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b'PNG')
                rel = target.relative_to(out) if target.is_absolute() else target
                # Return a relative path under cwd only when testing relative handling, or saved_path directly.
                return {'saved_path': str(target)}

            with patch.object(self.f, 'fetch', side_effect=fake_fetch), \
                 patch.object(self.f, 'lark', side_effect=fake_lark), \
                 patch.object(self.f, 'render_mermaid', return_value=('<svg><text>A</text></svg>', None)):
                _, meta = self.f.export('DOC', 9, out, label='v0.9', rules=[('高保真', 'proto'), ('graph', 'flow')])

            self.assertTrue((out / 'prd.md').exists())
            self.assertTrue((out / 'prototypes' / 'proto.html').exists())
            self.assertTrue((out / 'diagrams' / 'flow.svg').exists())
            self.assertTrue((out / 'images' / 'screen.png').exists())
            self.assertEqual(len(meta['warnings']), 2)
            self.assertIn('缺失原型', meta['warnings'][0])
            self.assertIn('不是 Mermaid 画板', meta['warnings'][1])


class ImprovementsAndEdgeCases(unittest.TestCase):
    def test_changed_strips_still_isolates_panels_when_heights_differ(self):
        left = [('red', 30), ('blue', 40), ('red', 30)]
        before = Image.new('RGB', (400, 150), 'white')
        after = Image.new('RGB', (400, 230), 'white')
        before.paste(page(left), (0, 0))
        after.paste(page(left), (0, 0))
        before.paste(page([('blue', 40)]), (200, 0))
        after.paste(page([('green', 80), ('blue', 40)]), (200, 0))
        strips = r.changed_strips(before, after)
        self.assertEqual(len(strips), 1)
        self.assertGreaterEqual(strips[0][0], 200)

    def test_band_xrange_ignores_single_corner_border(self):
        before = Image.new('RGB', (200, 80), 'white')
        after = Image.new('RGB', (200, 100), 'white')
        ImageDraw.Draw(after).point((0, 0), fill='black')
        ImageDraw.Draw(after).rectangle((60, 20, 120, 70), fill='yellow')
        x0, x1 = r.band_xrange(before, after, [0, 0, 10, 90])
        self.assertEqual((x0, x1), (60, 121))

    def test_tilde_code_fence_ignores_headings_and_pair_lines_has_cap(self):
        paths = r.heading_paths(['## 正标题', '~~~md', '# 假标题', '~~~', '正文'])
        self.assertEqual(paths[-1], ('正标题',))
        big_a = [f'old {i}' for i in range(300)]
        big_b = [f'new {i}' for i in range(300)]
        pairs = r.pair_lines(big_a, big_b)
        self.assertEqual(len(pairs), 600)

    def test_mini_markdown_preserves_code_with_asterisks_and_links(self):
        out = r.mini_markdown('- 用 `**保留星号**` 和 [文档](https://example.com/a?x=1) 以及 **重点**')
        self.assertIn('<code>**保留星号**</code>', out)
        self.assertIn('<a href="https://example.com/a?x=1"', out)
        self.assertIn('<strong>重点</strong>', out)

    def test_loose_image_check_ignores_prd_text_and_catches_viewer_src(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            summary = out / 'summary.md'
            summary.write_text('## 一句话\n提到路径 img/doc-example.png 的文字', encoding='utf-8')
            report = out / 'report.html'
            # Viewer uses data URI while PRD text mentions img/doc-example.png
            report.write_text(
                '<p>参考 img/doc-example.png</p>'
                '<script type="application/json" id="cmp1-data">{"src":["data:image/png;base64,AA==","data:image/png;base64,BB=="]}</script>'
                '<div class="cmp" id="cmp1" data-src="cmp1-data"></div>',
                encoding='utf-8',
            )
            with patch.object(r, 'report_renders', return_value=(1, 1)):
                errs, todos, _ = r.check_report(summary, out, ([], [], []))
            self.assertEqual((errs, todos), ([], []))

            report.write_text(
                '<script type="application/json" id="cmp1-data">{"src":["img/p1-s0-before.png","img/p1-s0-after.png"]}</script>'
                '<div class="cmp" id="cmp1" data-src="cmp1-data"></div>',
                encoding='utf-8',
            )
            with patch.object(r, 'report_renders', return_value=(1, 1)):
                errs, _, _ = r.check_report(summary, out, ([], [], []))
            self.assertEqual(len(errs), 1)
            self.assertIn('外部图片', errs[0])

    def test_text_and_png_only_config_works_without_browser_and_reuses_cache_on_label_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before, after = root / 'before', root / 'after'
            for path, label, color in ((before, '旧版', 'white'), (after, '新版', 'green')):
                path.mkdir()
                (path / 'prd.md').write_text(f'# 标题\n{label}\n', encoding='utf-8')
                Image.new('RGB', (40, 40), color).save(path / 'pic.png')
            cfg = {
                'title': '旧标题【待改名】', 'base': str(before), 'head': str(after),
                'texts': [{'label': '旧文档名【待改名】', 'path': 'prd.md'}],
                'diagrams': [{'id': 'd1', 'label': '旧图名【待改名】', 'image': 'pic.png'}],
            }
            summary, out = root / 'summary.md', root / 'out'
            summary.write_text('## 一句话\n完成', encoding='utf-8')
            with patch.object(r, 'find_browser', side_effect=AssertionError('should not look for browser')), \
                 patch.object(r, 'report_renders', return_value=(1, 1)), \
                 patch.object(r, 'collect_comparison', wraps=r.collect_comparison) as compare:
                r.build_one(cfg, summary, out, prepare=True)
                self.assertEqual(compare.call_count, 1)
                cfg['title'] = '正式标题'
                cfg['texts'][0]['label'] = '业务文档'
                cfg['diagrams'][0]['label'] = '业务流程图'
                _, checked = r.build_one(cfg, summary, out, with_check=True)
                self.assertEqual(checked, ([], [], []))
                self.assertEqual(compare.call_count, 1)
                html_out = (out / 'report.html').read_text(encoding='utf-8')
                self.assertIn('正式标题', html_out)
                self.assertIn('业务文档', html_out)
                self.assertIn('业务流程图', html_out)

    def test_missing_git_repo_exits_before_wiping_cached_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / 'img').mkdir()
            marker = out / 'img' / 'keep.png'
            marker.write_bytes(b'keep')
            cfg = {'title': 't', 'repo': str(out / 'missing-repo'), 'base': 'HEAD~1', 'head': 'HEAD'}
            with self.assertRaises(SystemExit):
                r.build_one(cfg, None, out, prepare=True)
            self.assertTrue(marker.exists())

    def test_validate_config_catches_duplicate_ids_and_invalid_pairs(self):
        with self.assertRaises(SystemExit) as e1:
            r.validate_config({
                'base': 'a', 'head': 'b',
                'prototypes': [{'id': 'p1', 'label': 'A', 'path': 'a.html', 'states': [
                    {'id': 's0', 'label': '默认'}, {'id': 's0', 'label': '重复'}]}],
            }, 'dup.json')
        self.assertIn('重复的 id：s0', str(e1.exception))

        with self.assertRaises(SystemExit) as e2:
            r.validate_config({'title': '系列', 'pairs': [{'id': 'p1', 'base': 'a'}]}, 'series.json')
        self.assertIn('head', str(e2.exception))

    def test_collect_prototype_and_series_errors_with_mocked_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_dir = Path(tmp)
            p_old = img_dir / 'old.png'
            p_new = img_dir / 'new.png'
            Image.new('RGB', (40, 40), 'white').save(p_old)
            Image.new('RGB', (40, 40), 'red').save(p_new)

            class FakeBrowser:
                def capture(self, page_html, js, viewport, full_page, png_path):
                    src = p_old if 'OLD' in page_html else p_new
                    shutil.copyfile(src, png_path)
                    err = 'ReferenceError: openNew is not defined' if js == 'openNew()' else None
                    return {'w': 40, 'h': 40, 'err': err, 'items': []}

            cfg = {'series': True}
            item = {'id': 'p1', 'label': '原型', 'path': 'p.html', 'states': [
                {'id': 's0', 'label': '默认页', 'js': ''},
                {'id': 's1', 'label': '新功能', 'js': 'openNew()'},
            ]}
            inputs = {'p.html': (b'<body>OLD</body>', b'<body>NEW</body>')}
            res = r.collect_prototype(cfg, item, inputs, FakeBrowser(), img_dir)
            self.assertEqual(len(res['states']), 1)
            self.assertEqual(res['skipped'], ['新功能'])
            self.assertEqual(len(r.series_errors([(img_dir, {'prototypes': [res]})])), 1)

    @unittest.skipUnless(shutil.which('node'), 'node is required for report.js tests')
    def test_report_js_behavior(self):
        res = subprocess.run(['node', '--test', 'test_report_js.mjs'],
                             cwd=r.ROOT, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == '__main__':
    unittest.main()
