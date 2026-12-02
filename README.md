# prd-change-report

给 PRD 生成一页「变更说明」。PRD 里的文字、HTML 原型、图各用各的比法，最后汇总成一个 HTML 页面。

2026-11-25 试点，状态：能跑，只在房态 3.0（HT v0.17 → v0.18）上验证过。同日晚改版：交互式画面对比 + 液态玻璃界面。
2026-11-26：报告改为单文件（截图内嵌）；新增 `feishu_snapshot.py`，可直接从飞书文档历史导出各版本快照，一份配置逐对生成整个版本档案。`versions` 会避开「正文已改成下一版、版本表还没加行」的 revision，以及做档案时往版本表加的链接列（也可用 `--until` 手动截断）。

**交给低成本模型执行**时，从 [AGENTS.md](AGENTS.md) 开始。工具生成差异证据并自检报告，模型先读简报写业务总结，需要查证时再读完整明细。[完整手册](docs/workflows.md) 有飞书版本档案、排错和开发验证。

## 怎么用

```bash
# 1. 按改动的文件自动生成配置草稿和总结模板（要人改的地方都标了【待改名】/【待填写】）
python3 prd_change_report.py --init NAME --repo /PRD/仓库 --base 提交号 --head WORKTREE
# 2. 改业务名字和原型状态后，生成 brief.md 并检查配置与画面覆盖
python3 prd_change_report.py --config pilots/NAME.json --prepare
# 3. 读 brief.md 并填写 summary，再复用已计算的差异生成报告
python3 prd_change_report.py --config pilots/NAME.json --check
```

飞书文档、或要从 v0.1 逐版做档案（不需要 git）：

```bash
# 1. 每个版本对应哪个 revision
python3 feishu_snapshot.py versions --doc 文档token
# 2. 每个版本导出成一个文件夹（正文、嵌入原型、Mermaid 画板、图片）
python3 feishu_snapshot.py export --doc 文档token --revision 566 --out /tmp/snap/v0.18 --label "HT v0.18"
# 3. 一份配置管所有相邻版本对，再按上面的 --prepare、总结、--check 流程生成
python3 prd_change_report.py --init NAME --versions /tmp/snap/v0.2 /tmp/snap/v0.3 ... /tmp/snap/v0.18
```

产出在 `out/<配置名>/`（系列配置是 `out/<配置名>/<版本对>/`，已在 `.gitignore` 中忽略）：

- `report.html`：给人看的变更说明，单个文件，截图已内嵌，可以直接发人或上传飞书。
- `brief.md`：给写总结的人或 AI 先读，包含有限长度的主要差异证据、覆盖情况和待留意事项。
- `changes.md`：所有差异明细，可用简报中的行号、章节和状态定位。
- `img/`：每个原型状态、每张图的改前和改后截图。
- `.prd-comparison.json` / `.prd-report.lock`：本地比较缓存与并发文件锁，用于 `--prepare` 后改总结或展示名时复用截图；不需要提交或交付。

## 流程

1. 用 `--init` 建配置，核对要比的文件、业务名称和原型状态。
2. 用 `--prepare` 核对覆盖，读 `brief.md`；需要追查某条证据时读 `changes.md`。
3. 填写配置中 `summary` 指向的 Markdown 文件。
4. 用相同配置和输出目录跑 `--check`。仅改总结时会复用差异与截图。版本内容、比较配置或截图变动时会自动重新比较。退出码 0 且最后一行 `CHECK OK` 后交付 HTML。

## 画面怎么比

脚本截图时会同时记下页面上每一段文字在图上的位置，所以报告能「指出」变化在哪：

- **局部改动**：两张图逐行对齐，只圈出真正变了的区域（被上面新增内容挤下去的部分不算）。
- **整体改版**（比如弹窗改成整页）：像素比较没有意义，改为按文字定位。两版都有的文字算没变，只在一边出现或被改过的文字才标出来。
- **两张图尺寸不同**（比如改前是 Mermaid、改后是飞书画板导出）：先缩放到同一宽度，再按图上的文字定位。

报告里的对比查看器：

| 看法 | 用途 |
|---|---|
| 1 并排 | 两边同步缩放、平移；鼠标停在一边的文字上，另一边同时高亮它的位置 |
| 2 滑动 | 拖动中间把手，改前改后叠在一起左右擦 |
| 3 叠化 | 调透明度，看位置有没有挪 |
| 4 闪烁 | 两版来回切，变化会「跳」出来 |
| 5 聚光 | 只亮出改动处，其余压暗 |

点变化点、变化特写或下面任意一条文案变化，画面会自动放大到那一处，并把改前平移到同一位置对齐。快捷键：`←` `→` 切换变化点，`0` 回到全图，`F` 全屏，`M` 开关标记。

界面跟随系统深色 / 浅色，右上角可手动切换。

## 配置要点

- `title` / `base_label` / `head_label` / `summary`：报告标题、改前改后业务标签、总结 Markdown 路径（相对 `pilots/`）。
- `repo` / `base` / `head`：git 仓库路径、commit / 快照文件夹绝对路径，或 `WORKTREE`（工作区未提交文件）。
- `series` / `pairs`：系列配置专用；`pairs[]` 列出每对相邻版本的 `id`、`base`、`head`、`base_label`、`head_label`、`summary`，共用同一组 `texts` / `prototypes` / `diagrams`。
- `texts[]`：Markdown 文档，含 `label`、`path`，按章节逐行比较。
- `prototypes[]`：单文件 HTML 原型，含 `id`、`label`、`path`、可选 `viewport`（默认 `[1440, 900]`）、可选 `full_page`（默认 `true`）及 `states[]`（`id`、`label`、`js`，也可按状态覆盖 `viewport` / `full_page`）。
- `diagrams[]`：图，含 `id`、`label`、`image`（SVG 或 PNG）、可选 `source`（如 `.mmd`）及可选 `viewport`。有源码时同时对比源码；没有时 SVG 会自动比较图上的文字，PNG 只做像素对比。

## 常用命令行参数

`prd_change_report.py`：
- `--init NAME`：生成配置草稿与总结模板，配合 `--repo` / `--base` / `--head`，或 `--versions DIR...`（从旧到新）。
- `--config FILE`：指定配置文件；可选 `--out DIR`（默认 `out/<配置名>`）、`--prepare`（只算差异并出 `brief.md`）、`--check`（生成单文件 `report.html` 并自检）、`--pair ID`（只跑指定版本对，可重复）、`--jobs N`（并行数，默认最多 4）。

`feishu_snapshot.py`（全局可选 `--as user|bot`，默认 `user`）：
- `versions --doc TOKEN`：查找版本表各行对应 revision；可选 `--out FILE`、`--pattern REGEX`、`--until REV`。
- `export --doc TOKEN --out DIR`：导出单版快照；可选 `--revision REV`（默认最新）、`--label TEXT`、`--name KEYWORD=FILE`（可重复）、`--text-name FILE`（默认 `prd.md`）、`--force`（覆盖已有快照目录）。

## 已知限制

- 原型只比配置里列出的状态，没列出的交互不在报告里。
- 整体改版时按文字定位：文字没变、只改了颜色或样式的地方不会被标出来，要靠滑动 / 闪烁自己看。
- 飞书画板只支持 Mermaid 类型：按当时的源码用固定版本 Mermaid 重画，不是飞书当时的像素；其他类型的画板拿不到历史画面。
- 飞书历史里同一次修改中出现的两个版本（如 v0.1 和 v0.2）分不开，只能合并。
- 顶部总结是人或 AI 写的，脚本不负责判断改动的业务含义。

## 文件

- `prd_change_report.py`：取版本、比较、出报告。
- `feishu_snapshot.py`：飞书文档 → 版本快照文件夹（只读飞书）。
- `assets/vendor/mermaid.min.js`：钉死版本的 Mermaid 11.12.0（MIT），用于重画画板。
- `assets/probe.html`：注入到原型里的脚本，进入状态后记录页面尺寸和每段文字的位置。
- `assets/report.css`、`assets/report.js`：报告的样式和对比查看器，生成时内联进 `report.html`。
- `templates/summary.md`：总结模板，`--init` 时复制成 `pilots/NAME.summary.md`。
- `AGENTS.md`：给 agent 的日常操作流程，制作方法见 `docs/workflows.md`。

## 依赖

- Python **3.9+** 与 `Pillow`（安装：`pip install -r requirements.txt`）。
- 本机 headless Chromium（仅对比网页原型或 SVG 图时需要；macOS 自动查找 Playwright 缓存的 `chrome-headless-shell` 或 Google Chrome，Linux 自动查找 `~/.cache/ms-playwright` 及 `google-chrome` / `chromium` / `chromium-browser`；也可用环境变量 `PRD_DIFF_BROWSER` 指定二进制路径）。
- 飞书相关功能还需要已登录的 `lark-cli`。

测试：

```bash
python3 -m unittest test_prd_change_report
# 可选（需 Node.js >= 20）：单独运行前端查看器测试（也会由 unittest 自动调用）
node --test test_report_js.mjs
```
