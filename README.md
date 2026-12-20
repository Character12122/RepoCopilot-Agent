# RepoCopilot-Lite

把检索做成工具的代码问答 agent。模型自己决定查几次、查什么，够了再答——不是固定检索一次拼进 prompt。练手项目，目的是把 agent 的几个核心零件接通并验证。

## 演示

跨两处信息的问题，agent 自主检索 4 次、换了 4 组关键词：

```
问：文本切块的大小和重叠分别是多少？检索用了什么分词方式？

[search_codebase] '文本切块 chunk size 重叠 overlap'
[search_codebase] '分词 tokenizer 检索'
[search_codebase] '_CHUNK_SIZE _CHUNK_OVERLAP 常量定义'
[search_codebase] '_TOKEN_RE _CJK 正则表达式定义 二元组'

答：
- 切块在 retriever.py：_CHUNK_SIZE=500，_CHUNK_OVERLAP=50，RecursiveCharacterTextSplitter 切分。
- tokenize(text, mode="bigram") 三种模式：char 逐字符；bigram 中文二元组 + 英文整词（默认）；hybrid = 0.65×BM25 + 0.35×文件名信号。
```

多轮：第二轮只说"它有几种模式"，靠记忆把"它"还原成"检索模块"：

```
你：这个项目的检索是怎么做的？      -> 检索 4 次作答
你：它有几种模式？
    [改写] 它有几种模式？ -> 这个项目的检索有几种模式，分别是什么？
    -> char / bigram / hybrid
```

无记忆时（`--no-memory`）同一句追问拿"模式"广撒网，检索 6 次且答案发散。差别存在但有限——模型本身能补一点上下文，记忆让它更准、更省检索。

跨会话：退出存盘，重开恢复。两个独立进程验证（`cross_session_demo.json`）：进程 B 全新启动，恢复上轮记忆后只问"它有几种模式"，改写成"retriever.py 的 tokenize 有几种模式"，检索 1 次答对。

## 答案层评测

19 题，agent 与朴素 RAG 各生成真实答案，独立 judge 按要点盲评判对。逐题记录在 `answer_eval_result.json`。

| 题型 | Agent | 朴素 RAG | n |
|------|-------|----------|---|
| 总体 | 94.7% (18/19) | 68.4% (13/19) | 19 |
| 单文件 | 100% (13/13) | 69.2% (9/13) | 13 |
| 跨文件 | 66.7% (2/3) | 33.3% (1/3) | 3 |
| 应拒答 | 100% (3/3) | 100% (3/3) | 3 |

agent 的优势在需要自己找信息的题：朴素 RAG 固定检索一次、检索词是用户原话，命中不了就说"不知道"；agent 换关键词多查几次，平均 2.58 次。

局限：judge 与被测同为 DeepSeek，有自评风险；判的是"是否覆盖客观要点"而非打分，样本 19 题。abstain 判据修正过一次，用 `--rejudge` 对同一批答案重判，未重新生成、未挑题。agent 唯一错题 A14 事实正确（多答了 `answer_eval.py` 也读 API_KEY，不在原题要点内），保留 FAIL。复现：`python answer_eval.py`。

## 能力

| 能力 | 实现 |
|------|------|
| 工具调用 | 检索包装成 `search_codebase`，function calling 由模型触发 |
| Agent loop | 循环内模型决定调用次数，无 tool_call 即输出 |
| 拒答 | 保守分数关卡 + agent 自判"代码库无相关信息" |
| 会话记忆 | 最近 2 轮完整 + 更早压成摘要，token 恒定 |
| 会话外记忆 | 退出存 `session_memory.json`，启动恢复 |
| 查询改写 | 指代追问先结合历史补成自包含查询 |
| 评测 | 检索/拒答指标 + 答案层盲评，改动先跑评测 |

## 怎么跑

```
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements.txt
# .env 填 DEEPSEEK_API_KEY
python ask.py               # agent 模式
python ask.py --fresh       # 忽略历史
python ask.py --naive       # 朴素 RAG 对照
python ask.py --no-memory   # 无记忆对照
```

## 文件

<details>
<summary>展开</summary>

```
ask.py            agent loop + 工具调用 + 查询改写 + 拒答
retriever.py      char/bigram/hybrid，线上与评测共用
refusal.py        拒答分数 + LOOCV 阈值
memory.py         两级记忆 + 存盘恢复
answer_eval.py    答案层盲评
read_repo.py      单次检索 demo
test.py           API 连通性测试
answer_eval_set.json / answer_eval_result.json
cross_session_demo.json / refusal_threshold.json
session_memory.json（运行时生成，已 gitignore）
```

</details>

## 几个判断

- 检索从逐字符升级到中文二元组 + 文件名信号。检索中间指标随代码变动不复现（早期单文件 top1 38.5%→53.8%，当前代码重跑 char 0.231 / hybrid 0.462），不拿来衡量效果；稳定可复现的是答案层正确率。评测集与代码必须同步演进，否则数字是假的。
- 拒答在 char 分数上无法可靠区分正常题与拒答题（分数重叠，召回一度 60%→0%），没有硬调参数凑数字，改为保守阈值 + agent 自判，保留该负结果。
- 语料分两份：问答用全量（要能答"项目自身实现"），拒答与检索评测排除基础设施文件（否则中文注释污染分数）。
- 会话记忆不把全部历史塞进 messages，否则 token 随轮数线性增长；最近 2 轮完整 + 更早摘要，token 恒定。
- `deepseek-flash` 在本账号返回空字符串，改用 `deepseek-chat`。
