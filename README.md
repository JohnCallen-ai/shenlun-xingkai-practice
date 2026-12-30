# 申论行楷练习台

一个零依赖、纯本地的「申论练字练习纸生成器」：选好金句、规范词和评论段落，一键排版成 A4 打印稿（行楷字体 + 申论方格 / 田字格 / 米字格 / 横线格），打印出来直接描红、临写、默写。

> 仓库自带的是演示数据（原创示例句子与段落，非报刊原文），双击 `index.html` 即可看到完整排版效果（每日一页 + 限时抄写段落）。

## 功能

- **每日一页**：按每日目标 600 / 800 / 1000 字自动抽题，默认 800 档 = 3 句金句 + 6 个规范词 + 1 段评论段落（描红、临写、默写三遍）；规范词抽词池 = 词频前 200 + 最近入库 20 条，新词会自动进入练习范围，卡片带「新」标。
- **三遍练习**：金句用申论方格（每行 25 字）按“描红 → 临写 → 默写”出格；规范词用田字格（12.5mm），两个词并排一行，同样三遍。
- **限时抄写段落**：原文按每行 25 字、与下方方格逐列对齐，贴着对应方格行上方逐行对照，大字行楷方便照着抄；按 4 行一小块切分，可跨页续排；顶部计时器默认 8 分钟。
- **练习单自由排版**：从金句库 / 规范词库 / 段落库 / 生词本任意添加，调顺序、选模式、导出 PDF。
- **词库可自定义**：支持术语表、口语到规范词的映射、听写三条线（`data/terms.json`）。
- **纯离线**：单文件 HTML + 本地 data.js，无后端、无账号、不联网。
- **规则挖掘脚本（可选，不接大模型 API）**：
  - `miner/scan.py`：从报纸 PDF 里用纯规则切句打分，产出金句 / 段落候选；
  - `miner/scan_terms.py`：对正文做 4–8 字 n-gram 统计（词频、跨日跨版、凝固度 PMI、左右邻字信息熵）+ 术语后缀 / 黑名单过滤，产出规范词候选（带原句上下文与出处）；
  - `miner/merge.py`：金句 / 段落 / 规范词逐字回链校验、去重、并库，重建 `data.js`、写 `runs` 日志。

## 快速开始

1. 下载本仓库到任意目录；
2. Windows：双击 `练习台.cmd`（用 Edge 应用窗口打开）；没有 Edge 就直接双击 `index.html`；
3. 点顶部「每日一页」或右侧「打印 / 存 PDF」；打印时缩放保持 100%。

想用自己的字体：在「练习单·排版」里载入 `.ttf/.otf` 行楷字体即可（默认使用系统已装的方正行楷、华文行楷、楷体等，按顺序回退）。

## 目录结构

```
index.html            练习台页面（样式、交互、排版全在这一页）
data.js               数据包（由 merge.py 生成，也可手改）
data/
  golden.json         金句库
  paragraphs.json     限时抄写段落库
  terms.json          规范词库（术语 / 口语映射 / 听写；报纸挖掘新词 origin=报纸挖掘）
  cursor.json         已合并金句/段落的报纸日期
  terms_cursor.json   已扫过规范词候选的报纸日期
  term_stats.json     规范词统计快照
miner/
  scan.py             报纸 PDF → 金句/段落候选（纯规则打分）
  scan_terms.py       报纸 PDF → 规范词候选（纯统计 + 规则）
  merge.py            校验 + 并库 + 重建 data.js + 写 runs 日志
  cache/              每日正文缓存（自动生成，已忽略）
规则.md               金句 / 段落 / 规范词的入选标准与 picks 格式
练习台.cmd            启动器（Windows）
```

## 用规则脚本维护自己的题库（可选）

需要 Python 3 与 `pymupdf`（`pip install pymupdf`），不需要任何大模型 API。

```powershell
# 1) 扫描本地报纸 PDF（默认目录：%USERPROFILE%\Desktop\报纸\<报纸名>\<YYYY-MM-DD>\*.pdf，可用 --paper-root 指定）
python miner\scan.py --auto
python miner\scan.py --date 2026-12-17 --paper-root "D:\报纸"
python miner\scan_terms.py --auto --top 80
# 2) 参考 规则.md 挑选定稿，写成 data\picks-YYYY-MM-DD.json 与 data\picks-terms-YYYY-MM-DD.json
# 3) 回链校验并入库（rebuild data.js）
python miner\merge.py --picks "data\picks-2026-12-17.json" --terms-picks "data\picks-terms-2026-12-17.json"
```

脚本只做候选生成、逐字校验与合库，挑选（评审）、写释义可以手工完成，也可以交给自己的 Agent 按 `规则.md` 执行。

## 数据与版权说明

- 仓库自带的 `data.js` 是**演示数据**（原创示例句子与段落，仅用于展示排版效果），可以随意替换。
- `miner/` 脚本只处理你自己合法获取的报纸 PDF，提取结果仅建议在本地个人学习使用，**不要把报刊原文大批量二次分发**；规范词为通用术语，释义为原创概括。
- `data/terms.json` 初始为空模板，请填自己的规范词表（术语字段：`term/definition/scene`；口语映射：`cat/oral/formal`；听写：`bank/word/def`）。

## 许可

本项目以 **GNU Affero General Public License v3.0（AGPL-3.0）** 发布，全文见 [LICENSE](LICENSE)。

简单说：你可以自由使用、修改、分发；如果修改后经由网络向他人提供服务，也必须开放修改后的源代码。

## 致谢

- 字体回退顺序：方正行楷 / 华文行楷 / 楷体等，版权归各字体厂商，本项目不附带字体文件。
