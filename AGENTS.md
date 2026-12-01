# PRD 变更报告

交付一个图片内嵌的 `report.html`。工具比较文字、原型状态、图和图片。你负责核对原型状态、改业务名称、写业务总结。

- PRD 仓库和飞书文档只读。只有用户明确要求才上传、加飞书链接或发群，见 [完整手册第 6 节](docs/workflows.md#6-上传飞书往-prd-里加链接只在用户明确要求时)。
- 使用绝对路径。正常出报告时只改自己的配置和总结，工具能力不足时报告缺口。修改工具本身见 [完整手册第 9 节](docs/workflows.md#9-制作方法只给要改工具本身的-agent)。

## 1. 获取两版

在工具仓库根目录运行。将 `NAME` 换成短 ASCII 名称。Git 用用户指定的 PRD 仓库和基准提交，目标可用提交或 `WORKTREE`。

```bash
python3 prd_change_report.py --init NAME --repo /PRD仓库 --base BASE --head HEAD
```

飞书先用 `python3 feishu_snapshot.py versions --doc DOC` 找 revision，按 **snapshot** 列用 `export --doc DOC --revision REV --out /绝对路径/版本 --label "vX.Y"` 导出。用相同的 `--name 关键词=文件名` 配对跨版本的原型和图。没有独立快照的版本跳过，交付时说明原因。快照由旧到新，可传两版或更多。

```bash
python3 prd_change_report.py --init NAME --versions /快照/旧版 /快照/新版
```

## 2. 准备、总结、交付

1. 改 `pilots/NAME.json`。把 `【待改名】` 换成业务名。去掉重复嵌入副本、评审页等非 PRD 内容。原型保留默认页和实际覆盖改动的状态，通常共 3–6 个。状态 JS 调用已有函数，让错误正常抛出。
2. 运行 `python3 prd_change_report.py --config pilots/NAME.json --prepare`。处理 `ERROR` / `TODO` 后重试。`NOTE` 要在总结中说明。系列可用 `--pair ID` 重试单对。
3. **先读 `out/NAME/brief.md`**（系列为 `out/NAME/ID/brief.md`）。证据不足时按简报中的章节、状态或行号查 `changes.md`、必要画面。写入配置的 `summary`，把 `【待填写】` 全部填完。一句话讲清变化，再写文字、原型、图、需留意事项。只写有证据的变化，待确认事项如实标记。
4. 运行 `python3 prd_change_report.py --config pilots/NAME.json --check`，用同一输出目录复用准备结果。系列最后全跑，退出码 0 且最后一行 **CHECK OK** 才交付。附上单文件 HTML，简述本版变化、视觉覆盖及需要留意的事项。

排错、飞书命名与历史快照、状态选取、总结样例及开发验证见 [完整手册](docs/workflows.md)。
