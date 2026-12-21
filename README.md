# RepoCopilot-Lite

三件递进的事，都落在同一个仓库上：把检索做成工具的代码问答（模型自己决定查几次、够了再答）；能改代码、跑测试验证的修复闭环；在真实开源 commit 上做的修复评测——bug 和测试都来自别人的提交，不是自己注入。练手项目，把 agent 的核心零件接通并验证。

## 演示

跨两处信息的问题，agent 自主检索 4 次、换了 4 组关键词：

```
问：文本切块的大小和重叠分别是多少？检索用了什么分词方式？

[search] 文本切块 chunk size 重叠 overlap
[search] 分词 tokenizer 检索
[search] _CHUNK_SIZE _CHUNK_OVERLAP 常量定义
[search] _TOKEN_RE _CJK 正则表达式定义 二元组

答：
- 切块在 retriever.py：_CHUNK_SIZE=500，_CHUNK_OVERLAP=50，RecursiveCharacterTextSplitter 切分。
- tokenize(text, mode="bigram") 三种模式：char 逐字符；bigram 中文二元组 + 英文整词（默认）；hybrid = 0.65×BM25 + 0.35×文件名信号。
```

追问"它有几种模式"，靠记忆把"它"还原成"检索模块"：

```
问：这个项目的检索是怎么做的？        -> 检索 4 次作答
问：它有几种模式？
    [改写] -> 这个项目的检索有几种模式，分别是什么？
    -> char / bigram / hybrid
```

`--no-memory` 下同一句追问拿"模式"广撒网，检索 6 次、答案发散。差别有限——模型本身能补一点上下文，记忆让它更准、更省检索。

跨会话：退出存盘，重开恢复。两个独立进程验证（`cross_session_demo.json`）：进程 B 全新启动，恢复上轮记忆后只问"它有几种模式"，改写成"retriever.py 的 tokenize 有几种模式"，检索 1 次答对。

## 答案层评测

19 题，agent 与朴素 RAG 各生成真实答案，独立 judge 按要点盲评判对。逐题记录在 `answer_eval_result.json`。

| 题型 | Agent | 朴素 RAG | n |
|------|-------|----------|---|
| 总体 | 94.7% (18/19) | 68.4% (13/19) | 19 |
| 单文件 | 100% (13/13) | 69.2% (9/13) | 13 |
| 跨文件 | 66.7% (2/3) | 33.3% (1/3) | 3 |
| 应拒答 | 100% (3/3) | 100% (3/3) | 3 |

差距来自需要自己找信息的题：朴素 RAG 用原问题检索一次，命中不了就说不知道；agent 换词多查，平均 2.58 次。

局限：judge 与被测同为 DeepSeek，有自评风险；判的是"是否覆盖客观要点"而非打分，样本 19 题。abstain 判据修正过一次，用 `--rejudge` 对同一批答案重判，未重新生成、未挑题。唯一错题 A14 事实正确（多答了 `answer_eval.py` 也读 API_KEY，不在原题要点内），保留 FAIL。复现：`python answer_eval.py`。

## 代码修复闭环

问答层用 LLM judge 判对错，有自评风险。这一层换成可执行 oracle：测试通过即修对，不靠模型打分。

`repair_lab/` 是独立靶场，从本仓库复制两份源文件注入 3 个 bug，配 3 个 pytest。修复 agent 只用 4 个工具（read_file / apply_patch / run_tests / rollback），按 Plan→Edit→Test→Reflect 循环：测试失败只回填报错摘要，连续两次同类错误就停。可改文件白名单只有 `retriever.py` 和 `memory.py`，测试文件只读。

```
读文件 -> patch char 分支 -> 测试仍红（bigram 还坏着）
       -> patch bigram 分支 -> 测试仍红（memory 还坏着）
       -> 读 memory.py -> patch -> 测试 3 passed
```

完整逐步日志见 `repair_lab/results/run_log_success.jsonl`。

一次成功运行：8 轮、3 次 patch、3 次跑测试、21808 tokens、约 5 秒，测试先红后绿。修复只改白名单文件、未碰测试文件；bigram 分支 agent 用了与原始等价的 for-loop 写法（非逐字节一致，但语义相同、测试全绿），另一次运行则是逐字节还原。rollback 用注入脚本恢复基线，不依赖 git。双击 `repair_lab/run_repair.bat` 复现。

局限：3 个 bug 是注入的，证明闭环能跑通，不是通用修复能力；单文件、无跨文件依赖；bug 和 pytest 都是自己写的，有"出题人即判卷人"嫌疑。下一层用真实 commit 解决。

## 真实 commit 上的修复评测

bug 和测试都取自 pallets/itsdangerous 的历史提交。扫全部 677 个提交，筛"父提交源码 + 修复提交测试 → 红，修复提交源码 + 测试 → 绿"的可复现单元，6 个通过，全收，没挑。commit sha 可去 GitHub 核对。

| 任务 | commit | 作者 | bug | 文件数 | Pass@1 |
|------|--------|------|------|--------|--------|
| R1 | c30678d1 | Zach Hugnou | 未来时间戳未被拒绝 | 1 | 1.00 |
| R2 | 526b1ea0 | David Lord | date_signed 是 int | 1 | 1.00 |
| R3 | 177196d3 | David Lord | Windows 上 malformed 时间抛 OSError | 1 | 1.00 |
| R4 | 6c58e969 | Armin Ronacher | TimedSerializer 不走 fallback signer | 1 | 0.67 |
| R5 | f966a62e | Armin Ronacher | Serializer 不支持 fallback_signers | 2 | 0.67 |
| R6 | 910a7a94 | David Lord | 时间不是 timezone-aware | 3 | 1.00 |

每任务 full 模式跑 3 次：合计 16/18，88.9%；Pass@3 六个全过。平均 5.3 轮、22718 tokens。两次 UNRESOLVED 都撞 12 轮上限（R4/R5 跨文件，反复定位耗光预算），不是逻辑错。

消融（每任务 1 次）：去掉检索 66.7%（4/6），一次性 patch 无失败恢复 50.0%（3/6），full 88.9%。失败恢复比检索值钱——去掉重试掉 39 个点，去掉检索掉 22 个点。白名单是工具层硬约束，越界改动 0；逐字节还原作者写法只有 16.7%，agent 多用语义等价写法，测试全绿、未碰测试文件。

局限：6 个任务、单库、改动不大，R5/R6 才 2-3 个文件；从历史筛偏向"测试稳定复现"的那类 bug，commit 是我选的，出题人这层没完全去掉；每任务 3 次采样，样本小，Pass@1 别当统计结论。筛法在 `scan_commits.py`，证据在 `tasks/<id>/evidence.txt`，汇总在 `results/eval_summary.json`。双击 `real_fix_lab/run_real_tasks.bat` 复现。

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
| 代码修复闭环 | 4 工具 + Plan/Edit/Test/Reflect，测试 oracle 判对错，失败恢复 + 回滚 |
| 真实 commit 评测 | 6 个真实 bug-fix 单元，bug 与测试来自作者提交；多次采样 + 消融 |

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

repair_lab/           独立靶场：注入 bug + 测试 oracle + 修复 agent
  repair_agent.py     4 工具 + 状态机 + 失败恢复 + JSONL 日志
  setup_targets.py    从干净源重新注入 bug（相对路径，rollback 用）
  target/             被修复的代码副本（当前 bug 态）
  tests/test_target.py  三个 pytest，修前红修后绿
  run_repair.bat      双击复现
  results/run_log_success.jsonl  一次成功运行的完整日志

real_fix_lab/         真实 commit 修复评测（外部真值）
  tasks.json          6 个任务：commit sha / issue / 白名单 / 测试
  tasks/<id>/bug|fix/ 父提交（bug）与修复提交（作者原版）完整源码树
  tasks/<id>/evidence.txt  真实 commit message + 作者 + 日期 + diff
  repair_agent.py     run_task(task, mode)，full/无检索/一次性 patch
  eval_batch.py       批量评测：3 次采样 + 两种消融
  recompute_metrics.py 从 run 结果重算指标
  verify_red_green.py 验证每个任务红绿有效
  scan_commits.py     红绿单元筛选方法
  extract_tasks.py    从第三方仓库历史提取自包含快照
  run_real_tasks.bat  双击跑全部任务
  results/eval_summary.json  评测汇总
  results/eval/       每次 run 的日志与结果
```

</details>

## 几个判断

- 检索从逐字符升级到中文二元组 + 文件名信号。检索中间指标随代码变动不复现（早期单文件 top1 38.5%→53.8%，当前代码重跑 char 0.231 / hybrid 0.462），不拿来衡量效果；稳定可复现的是答案层正确率。评测集与代码必须同步演进，否则数字是假的。
- 拒答在 char 分数上无法可靠区分正常题与拒答题（分数重叠，召回一度 60%→0%），没有硬调参数凑数字，改为保守阈值 + agent 自判，保留该负结果。
- 语料分两份：问答用全量（要能答"项目自身实现"），拒答与检索评测排除基础设施文件（否则注释词污染分数）。
- 会话记忆不把全部历史塞进 messages，否则 token 随轮数线性增长；最近 2 轮完整 + 更早摘要，token 恒定。
- `deepseek-flash` 在本账号返回空字符串，改用 `deepseek-chat`。
- 修复层不用 LLM judge：问答层的 judge 有自评风险，修复有测试这个外部 oracle，判据更硬。但 bug 自己注入、测试自己写，只证明闭环通，不证明通用修复力。
- 靶场嵌套 git 已拆掉：原来 rollback 靠 `git checkout`，GitHub 上却只显示空指针；改成注入脚本重建基线后，既能进主仓库跟踪，又能无 git 回滚。
- 真实 commit 层解决的是判据自评，不是全部：bug 和测试来自作者，但任务是我从历史里筛的，筛选偏好写在 scan_commits.py。要彻底去掉"出题人"角色，得用别人的现成 benchmark（如 SWE-bench）或盲测，这一步还没做。
- 消融给的是部件贡献，不是因果：无检索组轮数反而少（全文一次性给），但 STALLED 多；一次性 patch 掉得最狠。样本小，方向可读，数字别当定论。
- 第三方仓库用 codeload 下载 + git 历史扫描拿到，只把自包含快照和证据进主仓库，完整第三方 git（1.7M）gitignore 掉，避免嵌套仓库。
