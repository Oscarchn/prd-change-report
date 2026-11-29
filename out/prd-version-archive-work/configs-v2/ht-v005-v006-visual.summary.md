## 一句话
v0.6 的核心变化：补齐同母基下业商可见记录差异与枚举表：明确同一母基下除「直连 vs 非直连」差异外，同属非直连的售卖房型亦按「不可订原因」区分业务端与商户端可见性

## 文字
- **版本表说明**：补齐同母基下业商可见记录差异与枚举表：明确同一母基下除「直连 vs 非直连」差异外，同属非直连的售卖房型亦按「不可订原因」区分业务端与商户端可见性
- **对比范围**：v0.5 → v0.6 的 PRD 正文逐行差异；链接仅保留文字，不把链接格式变化当作业务变化。

## 原型
- 已按可还原资源纳入：嵌入 HTML 原型与泳道图/画板渲染。若某侧显示「该版本未嵌入此视觉资产」，表示该版本在飞书快照中没有对应嵌入块，不用它反推业务不存在。
- 本区间视觉资产情况：高保真原型：v0.5=missing；v0.6=missing；泳道图/画板：v0.5=mermaid whiteboard rendered through archived interactive template; source sha256 9df72eb1cbd3；v0.6=mermaid whiteboard rendered through archived interactive template; source sha256 9df72eb1cbd3

## 图
- 图片变化按飞书图片 token 还原文本中嵌入的 PNG/JPEG，并与相邻版本做画面 diff；画板 Mermaid 源码在早期版本中通过归档的交互渲染器重放。

## 需要你留意
- 这是最佳可用视觉归档。正文 checkpoint 沿用第一版归档口径；视觉资产优先取同一飞书 revision 的嵌入资源。少数版本的正文使用本地快照补齐，但视觉资产只能取最接近的在线嵌入资源。
- 改前快照：revision 44；改后快照：revision 52。v0.1 仍无独立快照。
