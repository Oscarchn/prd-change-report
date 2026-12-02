# prd-change-report 完整操作手册

日常生成报告先用根目录 AGENTS.md 的两步流程。这里保留飞书历史、上传、排错及工具实现的细节。

给接手的 agent 看（包括便宜模型）。目标：PRD 改了一版后，**20 分钟内**交出一页可交互的「变更说明」`report.html`（单文件，图片已内嵌，可直接发人或传飞书）。

程序负责：取版本、截图、对比、圈出变化、生成页面、自检。
agent 只负责 3 件程序做不了的事：**挑原型状态、起业务名字、写总结**。

先判断走哪条路：

| 情况 | 走哪节 |
|---|---|
| PRD 在 git 仓库里，比两个提交（或提交 vs 未提交改动） | 第 1 节 |
| PRD 是飞书文档；或要从 v0.1 起逐版做「版本档案」；或 git 里没有老版本 | 第 2 节 |
| 用户要求上传飞书、往 PRD 里加链接 | 先做完上面一节，再看第 6 节 |

---

## 0. 硬规则（违反任何一条都算失败）

1. **只读 PRD 仓库**。不改、不提交、不 stash PRD 仓库里的任何文件。
2. **不改 `prd_change_report.py`、`feishu_snapshot.py`、`assets/`、`templates/`**，除非用户明确要求改工具本身（那时看第 9 节）。工具不够用时**不要自己写一套替代脚本**，把缺什么报告给用户或主 agent。
3. **不写飞书、不发群**，除非用户这次明确要求；要求了也只做第 6 节写的那几步。
4. 没看到 `CHECK OK` 就不能说「完成」。
5. 总结只写 `changes.md` 里有证据的事；猜测要标「待确认」。不写代码、文件名、函数名，写给业务读者看。
6. 用 `/opt/homebrew/bin/python3`，所有路径用绝对路径。
7. **原型、图、图片必须和文字一起比**。只比文字的报告不算完成（用户要看的就是画面）。

---

## 1. git 仓库里的一次改动（照抄命令）

设：`TOOL=/Users/thatsririmacmini/Projects/prd-change-report`，`NAME` 用 ASCII，例如 `availability-v018-v019`。

### 第 1 步：问清楚 3 个输入（缺一个就问用户）

- PRD 仓库路径（`REPO`）
- 改前版本：git 提交号（`BASE`）。不知道就看 `git -C "$REPO" log --oneline -15`，找提交信息里写的上一版版本号。
- 改后版本：提交号，或 `WORKTREE`（= 工作区里还没提交的改动，默认）

### 第 2 步：自动生成配置草稿

```bash
cd $TOOL && /opt/homebrew/bin/python3 prd_change_report.py --init NAME --repo "REPO" --base BASE --head WORKTREE
```

产出 `pilots/NAME.json`（配置）和 `pilots/NAME.summary.md`（总结模板）。所有需要人改的地方都带 `【待改名】` / `【待填写】`。

### 第 3 步：改配置（只改 `pilots/NAME.json`）

按第 3 节的规则：删掉不该比的文件、删掉无用的原型状态、把所有 `【待改名】` 换成业务名字。

### 第 4 步：准备证据 + 核对状态

```bash
cd $TOOL && /opt/homebrew/bin/python3 prd_change_report.py --config pilots/NAME.json --prepare
```

- 输出里 `ERROR` 和 `TODO` 每一条都要处理，照第 8 节排错表改配置后重跑。`NOTE` 不用改配置，但要写进总结。
- 配置和状态通过时返回 `PREPARE OK`，可开始填写总结。
- 第一次运行约 10–30 秒，状态越多越慢。

### 第 5 步：写总结

先读 `out/NAME/brief.md`，用 `changes.md` 追查需核对的条目。按第 4 节规则写 `pilots/NAME.summary.md`，把所有 `【待填写】` 填完。

### 第 6 步：再跑一次，直到 `CHECK OK`

将第 4 步命令的 `--prepare` 换成 `--check`。退出码 0、最后一行 `CHECK OK` 后按第 5 节回复用户。

---

## 2. 飞书文档 / 多版本档案（没有 git 也能做）

思路：先把每个版本从飞书历史里**导出成一个文件夹**（快照），再让程序把相邻两个快照逐对比较。全程只读飞书。

需要：`lark-cli` 已登录（`lark-cli auth status` 能看到 user 身份；不行就用 lark-shared skill 处理登录，不要换别的接口）。

### 第 1 步：找每个版本对应的 revision

```bash
cd $TOOL && /opt/homebrew/bin/python3 feishu_snapshot.py versions --doc DOC_TOKEN --out /tmp/NAME-versions.json
```

输出每个版本一行：`version  first  snapshot  body  note`。**导出时一律用 `snapshot` 列**，不要自己改。程序已经处理了下面这些情况，`note` 会写明它做了什么：

| `note` 里写 | 意思 | 你要做的 |
|---|---|---|
| `正文在 rev N 已标成 vY（版本表还没加那一行），已取之前的 rev M` | 作者先把文档头部的「版本」改成下一版、开始改正文，过一阵才在版本表加行。从 N 起的内容属于下一版 | 不用做什么，照用 `snapshot` |
| `版本表在 rev N 改了表头（… → … / 变更档案），已取改之前的 rev M` | 有人（多半是之前做档案的 agent）往版本表加了链接列，这不是 PRD 内容 | 不用做什么。若表头真是 PRD 本身改的，重跑时加 `--until 最新revision` |
| `没有只属于 vX 的快照：和下一版合并说明` 或 `和下一版在同一次修改里出现，分不开` | 飞书历史里找不到这一版单独的样子 | **跳过这个版本**，导出、对比都不做；回复里写明「vX 没有独立快照，和 vY 合并」 |
| `跳过 N 个空白/不完整的 revision` | 整篇重贴时留下的空白步骤 | 不用做什么 |
| `最新版` | `snapshot` 是最后一个可用的 revision | 如果你知道这次任务开始后有人为了做档案改过文档、但表头没变，用 `--until 改之前的revision` 重跑 |

- `first` 只是版本号第一次出现的地方，那时内容往往还没改完，**不要拿它导出**。`body` 是快照里文档头部写的版本号，正常应该和 `version` 一样。
- 大约 30–60 秒。版本号的格式不是 `v0.18` 这种时，加 `--pattern` 写正则。

### 第 2 步：逐个版本导出快照

```bash
cd $TOOL && /opt/homebrew/bin/python3 feishu_snapshot.py export --doc DOC_TOKEN --revision REV \
  --out /tmp/NAME-snapshots/v0.18 --label "HT v0.18" \
  --name "泳道图=端到端泳道图" --name "高保真=HT-高保真原型"
```

每个版本一个文件夹，`--label` 写「端 + 版本号」。每次约 3 秒，可以对多个版本循环执行。导出内容：

| 文件 | 来自 |
|---|---|
| `prd.md` | 正文。表格已转成一行一行，嵌入块和图片换成短标记，链接地址变化不会刷屏 |
| `prototypes/*.html` | 文档里嵌入的 HTML 原型（高保真原型、交互泳道图） |
| `diagrams/画板-N.mmd` + `.svg` | Mermaid 画板的源码，以及用固定版本 Mermaid 重画出的图 |
| `images/*` | 正文里的图片原图 |
| `snapshot.json` | 来源 revision、每个文件对应的嵌入块说明、`warnings` |

**先探一次名字，再正式导出**（`--name` 必须所有版本一样，所以要先知道有哪些嵌入块）：

1. 把要做的版本里**最新那个**（用它的 `snapshot` revision，不是线上当前版）导出到探测文件夹，不带 `--name`：
   `... export --doc DOC_TOKEN --revision REV --out /tmp/NAME-snapshots/.probe --label "探测"`
2. 看输出里每行 `prototype: …  ← 说明`、`diagram: …  ← 源码第一行`：每个原型 / 画板挑一个**所有版本都会有**的短关键词（如「高保真」「泳道图」），定一个文件名。
3. 所有版本（包括最新那个）都用同一组 `--name` 导出到 `/tmp/NAME-snapshots/vX.Y`。探测文件夹不用管，不会被用到。

- **`--name 关键词=文件名`**：嵌入块的说明里含关键词就用固定文件名，否则同一个原型在不同版本叫不同名字，会被当成「删了一个、加了一个」。
- 输出里的 `WARN` 行原样写进总结的「需要你留意」。
- 报错 `revision N is (nearly) empty`：这个 revision 是整篇重贴的中间步骤，换成 `versions` 列出的 `snapshot`。
- 要重导同一个文件夹，加 `--force`。

### 第 3 步：一次生成整个系列的配置

```bash
cd $TOOL && /opt/homebrew/bin/python3 prd_change_report.py --init NAME --versions \
  /tmp/NAME-snapshots/v0.2 /tmp/NAME-snapshots/v0.3 ... /tmp/NAME-snapshots/v0.18
```

版本从旧到新排，跳过第 1 步说「没有独立快照」的版本。得到**一份**配置 `pilots/NAME.json`（里面 `pairs` 是每一对相邻版本）和每对一份总结模板 `pilots/NAME/<对>.summary.md`。

系列配置会列出快照里的**所有**正文、原型、图和图片（没变的也列，报告里会写「没变」）。核对一下：输出的 `texts= prototypes= diagrams=` 应该等于各快照 `snapshot.json` 里出现过的文件数（`diagrams` 包括画板和正文图片）。少了就是出错了，报告给主 agent，不要自己往配置里补。

### 第 4 步：先跑一次，拿到 `brief.md`

挑状态要看「改了什么」。先改名字并保留草稿状态，跑第 5 步的命令一次。检查原型状态的 `TODO` 和 `ERROR`，用简报和相关明细决定要补哪些画面。

### 第 5 步：改配置，准备证据（所有版本对一起跑）

按第 3 节改名字、挑状态，只是**一份配置管所有版本对**：

- 状态按各对 `changes.md` 里改动最多的页面挑，函数从最新版原型里找；老版本没有这个函数时，那一对会自动跳过这个状态，不算错。
- 某个文件只在部分版本里有：那一对报 `NOTE … 改前没有（新增）` / `改后没有（已删除）`，画面一边是占位图，正常。
- 某对 `changes.md` 里原型写着「两版文件完全一样」：这一对的原型没变，不会截图，总结里写「原型没变」。

```bash
cd $TOOL && /opt/homebrew/bin/python3 prd_change_report.py --config pilots/NAME.json --prepare
```

- 默认 4 个并行，30 对约 1–3 分钟。每行前面的 `[HT-v0.17-v0.18]` 是哪一对。
- 只重跑某几对：加 `--pair HT-v0.17-v0.18 --pair HT-v0.16-v0.17`（最后一次必须不带 `--pair` 全跑一遍）。
- 产出：每对的 `out/NAME/<对>/brief.md` 和 `changes.md`。

### 第 6 步：每对写总结，再跑到 `CHECK OK`

每对先读 `brief.md`，规则同第 4 节，可以写短：一句话 + 文字 2–4 条 + 原型/图各一条。版本表里这一版的说明可以作为「为什么」的依据，正文证据以这一对的差异为准。把第 5 步命令的 `--prepare` 换成 `--check`，得到 `CHECK OK` 后交付每对的 `report.html`。

### 版本档案的诚实规则

- v0.1 等没有独立快照的版本：不做假的对比，回复和索引里写明原因。
- 画板是用 Mermaid 源码重画的，不是飞书当时的像素截图；不是 Mermaid 的画板导不出历史画面（`WARN` 会说）。这两点写进「需要你留意」。
- 某对的原型 / 图「画面完全一样」就照实写「没变」，不要为了好看删掉。

---

## 3. 怎么改配置

配置字段：

| 字段 | 含义 | 怎么填 |
|---|---|---|
| `title` | 页面大标题 | `<项目> · <端> vX → vY 变更说明`；系列配置写 `<项目> · <端> PRD 版本档案`，每对会自动加上「vX → vY」 |
| `base` / `head` | 改前 / 改后版本 | git 提交号、`WORKTREE`，或快照文件夹的绝对路径 |
| `base_label` / `head_label` | 两个版本的业务叫法 | 如 `HT v0.17 / EBK v0.15（11-24 基线）`、`HT v0.18（当前工作区）` |
| `pairs` | 只在系列配置里有：每对的 `id`、`base`、`head`、标签、总结文件 | `--init --versions` 自动生成，一般不用动 |
| `texts[]` | Markdown 文档：`label`、`path` | `label` 写文档的业务名，如「HT 业务任务流 PRD」 |
| `prototypes[]` | 单文件 HTML 原型：`id`、`label`、`path`、`viewport`、`states` | 见下 |
| `diagrams[]` | 图：`id`、`label`、**`image`**（SVG/PNG 的路径，字段名不是 `path`）、可选 `source`（Mermaid 等源码路径） | `label` 写图的业务名，如「端到端泳道图」；正文里的图片也放这里，不需要 `source` |

一般不需要手写条目，`--init` 都生成好了。真要手写，照这个样子：

```json
{"id": "d2", "label": "EBK 房态组件现状", "image": "images/房态3.0-EBK房态组件现状.png"}
```

**删文件的规则**（从 `texts` / `prototypes` / `diagrams` 里整项删掉）：

- 内容和另一个文件重复的副本，例如 `outputs/*_embed.html` 是 `docs/` 里原型的嵌入版，删副本、留原件。
- 不是 PRD 的一部分：变更对比页、评审工具页、看板、`本次修改对比-*.html` 一类的辅助页面。
- 拿不准就保留，在回复里说一句。

**原型状态（`states`）的规则**：

- `--init` 从原型里的按钮 `onclick` 猜出最多 6 个状态，第一个永远是默认页（`js` 为空）。
- **目标：3–6 个状态，覆盖这次改动涉及的页面**。用草稿状态运行 `--prepare`，看 `brief.md` 和相关差异涉及哪些弹窗、页面、tab，留对应的状态。
- 草稿状态是从按钮里机械猜的，常见的废状态：重新打开默认就开着的浮层、在浮层后面切 tab（被挡住看不见）。这类直接删。
- 一个状态 = 打开页面后执行一段 `js`。只能调用原型里已有的函数，例如 `openBatchModal('dual')`。多个步骤用分号：`openDrawer(); switchGuidanceTab('done')`。
- 想找更多函数：`grep -oE "function (open|show|switch|set|go|close)[A-Za-z]*\([^)]*\)" "原型.html" | sort -u`
- **不要用 `try{…}catch(e){}` 包 js**：会把写错的函数名藏起来，自检就发现不了。
- `label` 写评审人能看懂的话，如「业商双发 · 批量处理回复弹窗」，不要写函数名。
- `id` 只用小写字母、数字、短横线，同一原型内不重复。
- **固定在屏幕上的弹窗 / 抽屉**：截整页会把它截歪。给这个状态加 `"viewport": [1440, 1800], "full_page": false`。
- 原型默认就打开着抽屉 / 弹窗时，想看下面的列表要先关掉：`closeDrawer(false); switchGuidanceTab('done')`。
- 某个状态改前版本里还没有对应函数：`--check` 会打一条 `NOTE`（不算失败），说明这是新功能。保留它，**并在总结里写「改前没有这个页面」**。

---

## 4. 怎么写总结

`changes.md` 结构：

- `## 文字 · <文档>`：逐行改动，`[改]` `[新增]` `[删除]`，带章节路径。
- `## 原型 · <原型>` → `### 状态：…（画面 <mode>，N 处…）`：
  - `pixel` = 局部改动，变化点就是真实改动的区域。
  - `text` = 整体改版，按页面文字定位，只列只在一边出现或被改的文字。
  - `whole` = 整体都不一样（或一边是「改前没有」的占位图），没有逐处标记。
  - `same` = 画面完全一样。
  - `- 变化点 n [类型] …` 是每一处的摘要；`- 文字 [类型] 改前 | 改后` 是逐条文字。
  - `- 改前没有（新增）` / `- 改后没有（已删除）`：整个原型或图是这一版加的 / 删的。
  - `- 两版文件完全一样…`：这个原型 / 图这一版没动，原型不会截图。总结里写「没变」，不要编造变化。
- `## 图 · <图>`：图上文字变化 + 源码逐行变化。

写法（模板在 `templates/summary.md`，标题不要改）：

1. **一句话**：这一版定了哪几件事。不超过 60 字。
2. **文字**：每条 `- **短标题**：改了什么、为什么、影响谁`。合并同一件事在两份 PRD 里的改动。最多 8 条，挑影响业务决策的，措辞修饰不写。
3. **原型**：每个原型一条，说几处变化、分别是什么。`text` / `whole` 模式要直说「整体改版」或「这一版新增」。
4. **图**：一两条，说图的内容改了什么，和文字改动对得上就说「和上面一致」。
5. **需要你留意**：还没提交 git 的改动（版本号旁边有「含未提交改动」）、`changes.md` 里出现的「待确认 / 待 xx 调研」、导出时的 `WARN`。没有就写「无」。

不要做的：复制 `changes.md` 原文、写像素百分比、写文件路径或函数名、写没有证据的影响判断。

---

## 5. 交付时回复用户（模板）

```
变更说明做好了：/Users/thatsririmacmini/Projects/prd-change-report/out/NAME/report.html
（单个文件，图片已内嵌，可以直接发给别人或上传飞书）

这一版：<总结里的一句话>

- 文字：<N> 行变化，涉及 <M> 份文档
- 原型：<a>/<b> 个状态有变化，<哪些是整体改版>
- 图：<一句话>

需要你留意：<总结最后一节>
自检：CHECK OK（<k> 个原型状态，<j> 张图）
```

系列档案：第一行换成「<端> v0.2 → v0.18 共 <n> 份档案：out/NAME/」，再列每对一行（版本对 · 一句话），最后写没有快照、被合并的版本。

---

## 6. 上传飞书、往 PRD 加链接（只在用户明确要求时）

先读 lark-drive / lark-doc skill。用 `lark-cli --as user`。

**上传**

1. 上传前确认 `--check` 是 `CHECK OK`：它会拦住还引用外部 `img/` 的报告（那种报告传上去只剩框框，用户见过一次了）。
2. 每个文件起一个读者看得懂的名字，用 `--name` 传，不用改本地文件名：
   `lark-cli drive +upload --as user --file "/abs/out/NAME/<对>/report.html" --folder-token FOLDER --name "房态3.0-HT-PRD-v0.17-v0.18-变更说明.html"`
   路径被拒绝时，把文件复制到 `/tmp/<任务名>/` 再传。
3. 把每个返回的 `file_token` / `url` 记进 `/tmp/<任务名>/uploads.json`。**要更新已上传的文件，用 `--file-token 原token` 覆盖**，链接不变，不会多出重名文件。
4. 抽查：用 `lark-cli drive +download` 下载一个回来，`shasum -a 256` 和本地一致；在浏览器里打开下载的那份，确认截图能看到。手机飞书 App 没法亲自验证，回复里直说。

**往版本表加链接列**

1. 先备份：`docs +fetch --doc DOC --scope full --detail with-ids --doc-format xml` 存到 `/tmp/<任务名>/backup-<doc>.json`。
2. 取整张表用 `--scope range --start-block-id 表格块ID --end-block-id 表格块ID`；`--scope keyword` 只返回表的一部分，不能拿来整表替换。
3. 改动先 `--dry-run`，再执行；替换后块 ID 会变，再改要重新取。
4. 改完重新 fetch，逐行核对每个版本的链接对得上。
5. 提醒用户：加链接本身也是文档的一次修改。`versions` 能自动认出「版本表多了一列」并取加列之前的 revision；如果链接是加在已有列里（表头没变），以后做档案要用 `--until 加链接之前的revision`（见第 2 节第 1 步）。

---

## 7. 委派模板（强模型 → 便宜 agent）

主 agent 只需要把下面这段填好发给子 agent，子 agent 交回结果后由主 agent 打开 `report.html` 抽查、写日记：

```
在 /Users/thatsririmacmini/Projects/prd-change-report 按根目录 AGENTS.md 做一份 Git 版本变更说明。
REPO=<PRD 仓库绝对路径>  BASE=<提交号>  HEAD=WORKTREE  NAME=<ascii 名字>
这次改动的重点（帮你挑原型状态）：<一两句，如「批量处理回复从弹窗改成整页；EBK 浮层改了标题」>
要求：最后一次运行必须是 CHECK OK；按 docs/workflows.md 第 5 节模板回复，
附上最后一次 --check 的 ERROR/TODO/NOTE/CHECK 行原文。不要写共享日记，把摘要交回给我。
```

飞书版本档案把第一行换成：`按 docs/workflows.md 第 2 节给飞书文档 <DOC_TOKEN> 做 v0.2 → 最新版的版本档案，NAME=<ascii>，--name 规则：<关键词=文件名…>`。

---

## 8. 排错表

| 看到 | 原因 | 怎么改 |
|---|---|---|
| `NOTE … 改前版本还没有这个功能` | 改前版本没有这个函数，是新功能 | 不用改；总结里写「改前没有」 |
| `NOTE … 改前没有（新增）` / `改后没有（已删除）` | 整个原型 / 图 / 文档是这一版加的或删的 | 不用改；总结里写明 |
| `ERROR … 改后版本执行 js 出错` | 函数名或参数写错 | 去原型里 `grep` 正确的函数和参数 |
| `ERROR … 改前版本执行 js 出错`（不是 not defined） | 改前版本的函数参数不同 | 换一个两版都能用的调用，或删掉这个状态 |
| `ERROR … 在所有版本对里都执行不了` | 系列配置里这个状态的函数哪个版本都没有 | 函数名写错了，改 js |
| `TODO … 和第一个状态画面一模一样` | js 没让画面变化（比如切的 tab 被弹窗挡住） | 删掉这个状态，或换一个函数 / 先关弹窗再切 |
| `TODO … 文件改了，但配置的状态里画面都没变` | 改动在没配置的页面里 | 根据 PRD 改动补一个能看到改动的状态 |
| `TODO 配置里还有【待改名】` | 名字没改完 | 全文搜 `【待改名】` 逐个改 |
| `TODO 总结 … 里还有【待填写】` | 总结没写完 | 第 4 节 |
| `ERROR … 两个版本里都找不到 <路径>` | 路径写错，或 `BASE` 选错 | 核对路径和版本 |
| `ERROR report.html 还引用了 N 张外部图片` | 报告不是这版工具生成的，或被手改过 | 用 `--check` 重新生成，不要手工拼 |
| `ERROR report.html 打开后只建出 x/y 个画面对比` | 页面脚本坏了 | 不要自己修，原样报告给用户或主 agent |
| `NOTE report.html 有 N MB` | 状态太多，手机打开慢 | 减到 3–6 个状态 |
| `--init` 报 `already exists` | 同名配置已存在 | 换个 `NAME`；不要删别人的配置 |
| `配置 … 写错了：ERROR diagrams[0] … 缺少 "image"` | 手写条目用错了字段名 | 看第 3 节字段表，图用 `image`，正文 / 原型用 `path` |
| `revision N is (nearly) empty` | 整篇重贴的中间步骤 | 用 `versions` 的 `snapshot` 列 |
| `versions` 的 `body` 和 `version` 对不上，note 却没说明 | 文档头部没写「版本」行，或格式特殊 | 在回复里标「快照归属待确认」，不要自己挑 revision |
| `--init --versions` 的 `diagrams=` 比快照里的画板 + 图片少 | 工具出错 | 报告给主 agent，不要手工补 |
| `WARN … 不是 Mermaid 画板` | 这种画板拿不到历史画面 | 写进「需要你留意」 |
| `lark-cli … failed` | 没登录、没权限、token 写错 | `lark-cli auth status`；用 lark-shared skill，不要改走别的接口 |
| `No headless Chromium found` | 本机没浏览器 | 设 `PRD_DIFF_BROWSER=/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` |
| 运行超过 3 分钟（单对） | 状态太多或页面太长 | 减少状态到 6 个以内 |

---

## 9. 制作方法（只给要改工具本身的 agent）

### 数据流

```
版本来源：git 提交 / WORKTREE / 快照文件夹（feishu_snapshot.py export 产出，带 snapshot.json）
配置 → 每个文件取改前/改后两版（git show、工作区或文件夹）；一边没有 → 用占位页/空白图，不标记
  ├ Markdown → 去空行按行对齐（difflib）→ 同块内相似行配对成「改」→ 按标题归章节 → 行内字级 <del>/<ins>
  ├ HTML 原型 → 注入 assets/probe.html → headless Chromium：
│     一次读取探针和截图；全页尺寸有变化时，按最终窗口尺寸再次读取并截图
  │   → compare_images()
  └ 图 → SVG 同样走浏览器（拿到文字位置）；PNG 只有像素 → compare_images()

compare_images(改前图, 改后图, 文字位置)：
  宽度不同先缩到同宽（文字框同比例缩放）
  → 像素：按列切条 → 每条按「行」做序列对齐（只是被挤下去的内容不算变化）→ 过滤 1–3px 漂移噪声
  → 文字：按阅读顺序对齐 → 同文字配对（处理挪位置）→ 相似度 > 0.5 配成「改」→ 剩下的是新增/删除
  → 选模式：same / pixel（局部，变化点 = 像素区域，用落在区域里的文字写说明）
            / text（整体改版 > 60% 或 > 12 处或尺寸不同，变化点 = 文字框聚类，最多 40 个）/ whole
  → 存两张「干净」截图 + view JSON（文字框、配对关系、变化点）
render_report() → 内联 assets/report.css + report.js；每个对比画面一个 JSON 数据块，截图转成 data URI 内嵌
--prepare → 用比较结果写 brief.md、changes.md，检查状态和配置
--check → 复用匹配的比较数据和截图，写入总结，生成并自检单文件 HTML
系列配置（pairs）→ 每对合并成一份单对配置，进程池并行 build_one()；两版都没有的文件直接不出现
--check → 状态出错 / 和默认页一样 / 待改名 / 待填写 / 外部图片引用 / 报告打开后画面对比数不对

feishu_snapshot.py：
  versions → 最新版 markdown 里取版本表第一列 → 每个版本二分查找首次出现的 revision（空白 revision 跳到最近的非空）
            → snapshot = 下一版首次出现前、最后一个含本版本行的 revision
            → 再往前收：文档头部「| 版本 | vY… |」已经是更晚的版本时，二分找它变之前的最后一个 revision
            → 最新版：版本表表头变过（加了「变更档案」列）就取表头变之前的 revision；--until 手动截断
  export   → docs +fetch XML（拿 html5-block / whiteboard / img 和 doc-fetch-resources 里的原型 HTML）
            + markdown（正文；HTML 表格转逐行、嵌入块和图片换短标记）
            + Mermaid 画板用 assets/vendor/mermaid.min.js 在 headless Chromium 里画成 SVG（htmlLabels 关掉，文字是 <text>）
            + docs +media-download 取图片
```

### 关键设计决定（改之前先读）

- **报告必须是单文件**：截图在 `Viewers.widget()` 里转成 data URI。`img/` 目录仍会生成（`--check` 要比字节），但报告不依赖它。
- **标注画在浏览器里，不烧进 PNG**：截图保持干净，标记随缩放保持清晰，可开关。不要改回 PIL 画框。
- **文字位置是整体改版的唯一抓手**：像素在弹窗改整页时完全失效；探针按 text node 的 `Range.getClientRects()` 取框，并按带 overflow 的祖先裁切，避免把滚动区外的文字标到错误位置。
- **探针必须在最终窗口尺寸下读**：窗口变高后弹窗会重新居中、`100vh` 会拉长，按初始尺寸读的坐标会偏。
- **变化点数量要压住**：文字框按距离聚类，超过 40 个就把距离翻倍再聚；否则整体改版会冒出几百个点。
- **和占位图比较时不标任何东西**（`unmark`）：否则新增原型上每个字都是一个绿框，画面被框盖满。
- **「和默认页一样」用 PNG 字节比较**：同一编码器下像素相同字节就相同，免费又准。
- **Mermaid 版本钉死在 `assets/vendor/`**：所有历史版本用同一个渲染器，画面差异只来自源码；不要改成 CDN。
- **快照文件名靠 `--name` 稳定**：嵌入块说明里的章节号、括号说明会变，`slug()` 会去掉，但改名只能靠关键词规则。

### 踩过的坑

- **大面积 `filter: blur()` + 动画背景会让无头浏览器截图超时**（30 秒卡死）。背景光斑用 `radial-gradient` 自带的柔边，不要再加 `filter: blur`。
- 查看器根元素带 `data-mode` 属性，事件委托用 `closest('[data-mode]')` 会吞掉所有点击；按钮选择器要写成 `.seg button[data-mode]`。
- `IntersectionObserver` 在整页截图、打印、嵌入时可能不触发，`.reveal` 内容会一直隐藏；已加 1.4 秒兜底，别删。
- `backdrop-filter: url(#svg-filter)`（液态玻璃折射）只有 Chromium 支持，必须先写一条普通 `backdrop-filter` 做退路。
- 用 `agent-browser eval` 测试时，`#id` 选择器要放在双引号字符串里，单引号包整段会被 shell / JS 私有字段语法搞坏；长脚本写进文件再 `eval "$(cat file)"`。
- `agent-browser screenshot` 有时连空白页都卡住（浏览器不出帧，查看器的 `ResizeObserver` 也不触发，看起来像「只有网格没有图」）。这不是报告的问题：换用 headless Chromium `--screenshot --virtual-time-budget=15000 --force-prefers-reduced-motion` 截图核对（不加最后一个参数，渐显动画可能停在半透明，看起来像内容没了）。
- 飞书：markdown 导出会丢掉嵌入原型、画板和图片，还把表格输出成一整行 HTML；XML 里的画板 token 是打码的，拿不到缩略图；文档整篇重贴时会留下只有标题的空白 revision。这些都已在 `feishu_snapshot.py` 里处理，不要绕开它直接拼 `lark-cli` 命令。
- 只上传 `report.html` 而截图还在旁边 `img/` 里，飞书里就只剩黑网格和框框（2026-11-26 发生过）。现在报告默认内嵌截图，`--check` 会拦外部引用。
- 飞书 markdown 表格分隔行是 `|-|-|`（一个横杠），解析表格时不要假设 `---`。
- 作者习惯先改文档头部的版本号、改正文，最后才加版本表行；只看版本表行会把下一版的正文算进上一版（EBK v0.15 实测过）。飞书历史也可能回滚（HT rev 69 已有 v0.8 行，rev 149 又没了），二分查找假设单调，碰到这种只能报「没有独立快照」。
- 系列配置必须列出没变的原型和图：只列「有变化的文件」时，整个系列都没动过的泳道图和图片会从档案里消失（便宜模型实测时漏过）。

### 改完工具后必须做

1. `python3 -m unittest test_prd_change_report` 全过（有 Node.js 时会自动包含 `test_report_js.mjs`）。
2. 若本机有示例配置文件 `pilots/availability-v017-v018.json` 中指向的本地 PRD 仓库，再跑 `--config pilots/availability-v017-v018.json --check` 得到 `CHECK OK`（其他环境请使用自己的本地或快照测试配置验证）。
3. 改了快照或系列相关代码：导出两个飞书版本，`--init --versions` 后 `--check` 得到 `CHECK OK`。
4. 把 `report.html` 单独复制到别的文件夹打开，至少点一个变化点（应放大并对齐）、切一次滑动和聚光、切一次深浅色，确认截图都在、没有页面报错。
