# RepoFix-Lite L2

单文件修复 + 测试 oracle 的最小闭环。主仓库问答能力不动，这里是独立靶场。

## 一句话

主仓库是 L1：检索 → 回答 → LLM judge（同模型自评）。
这里是 L2：检索/读文件 → 改代码 → 跑测试 → 失败恢复 → 测试判对错。

测试通过即修对，不依赖模型打分。

## 跑

双击 `run_repair.bat`，或：

```
cd repair_lab
..\.venv\Scripts\python.exe repair_agent.py
```

会调 DeepSeek（约几分钱），10 轮上限，全程记录到 `run_log.jsonl`。

## 结构

```
target/          被修复的代码副本（当前是注入 bug 的基线）
  retriever.py   两个 bug：tokenize 的 char / bigram 模式
  memory.py      一个 bug：from_dict 恢复
tests/
  test_target.py 三个 pytest，每个 bug 一个；修前红、修后绿
repair_agent.py  4 工具 + Plan→Edit→Test→Reflect 状态机
results/run_log_success.jsonl  一次成功运行的完整日志
setup_targets.py 从主仓库干净文件重新注入 bug（重建靶场/rollback 用，相对路径）
```

## 工具与边界

| 工具 | 作用 | 边界 |
|------|------|------|
| read_file | 按行读，不塞全文件 | 只能读白名单文件 |
| apply_patch | old→new 精确替换 | old 必须存在且唯一；拒绝改测试文件 |
| run_tests | pytest，返回失败摘要 | 只回填后 25 行，不塞全量日志 |
| rollback | 从干净源重新注入 bug 恢复基线 | 连续两次同类错误时建议调用；不依赖 git |

白名单：只有 `retriever.py` 和 `memory.py` 可改；`tests/` 只读。

## 已验证（2026-12-21）

- 3 个测试在 bug 基线全红，修复后 3 passed。
- 一次成功运行：8 轮、3 次 apply_patch、3 次 run_tests、21808 tokens、约 5 秒，测试先红后绿。
- 修复只改白名单文件、未碰测试文件。bigram 分支 agent 用过两种等价写法：逐字节还原原始，或改成等价 for-loop（语义相同、测试全绿）；非逐字节一致不算误改。首次 8 轮上限偏紧，agent 多读一次文件就会在最后一个 patch 后来不及跑测试，已把上限提到 10。
- rollback 验证：伪造改动后调用 `setup_targets.py` 从干净源重新注入 bug，恢复基线，测试回到全红；不依赖 git。

## 局限（如实）

- 3 个 bug 是注入的，不是真实 issue；证明的是闭环能跑通，不是通用修复能力。
- 单仓库、单文件、无跨文件依赖；无路径白名单之外的沙箱（靠工具层白名单约束）。
- 任务构造、pytest 都是自己写的，存在"出题人即判卷人"的嫌疑；下一步用第三方仓库 + 真实 commit 缓解。
- 成本统计只记了总 token，未拆分 input/output。
