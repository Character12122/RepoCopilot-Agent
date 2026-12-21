# 真实 commit 上的修复评测

bug 和测试都取自 pallets/itsdangerous 的历史提交，不是自己造的。父提交里真实存在过的代码当 bug，原作者为修复写的测试当 oracle，issue 来自原提交。sha 可核对：`https://github.com/pallets/itsdangerous/commit/<sha>`。

## 取任务

扫全部 677 个提交，筛同时改了源码和测试、改动小的。每个候选过一遍红绿：父提交源码 + 修复提交的测试 → 红；修复提交的源码 + 测试 → 绿。6 个单元通过，全收进任务集，没挑。源码树、测试、证据存成自包含快照，`tasks/<id>/bug/` 和 `fix/`，clone 后不依赖第三方 git 历史。

| 任务 | commit | 作者 | bug | 文件数 |
|---|---|---|---|---|
| R1 | c30678d1 | Zach Hugnou | 未来时间戳未被拒绝 | 1 |
| R2 | 526b1ea0 | David Lord | date_signed 是 int 不是 datetime | 1 |
| R3 | 177196d3 | David Lord | Windows 上 malformed 时间抛 OSError | 1 |
| R4 | 6c58e969 | Armin Ronacher | TimedSerializer 不走 fallback signer | 1 |
| R5 | f966a62e | Armin Ronacher | Serializer 不支持 fallback_signers | 2 |
| R6 | 910a7a94 | David Lord | 时间不是 timezone-aware | 3 |

issue 文本按原 commit 的 message 和 diff 写，没给 agent 泄露改法。证据在 `tasks/<id>/evidence.txt`。

## 跑法

4 工具：`read_file` / `apply_patch` / `run_tests` / `rollback`。状态机 Plan→Edit→Test→Reflect，失败只回填报错摘要，连续两次同类错误停。白名单是工具层硬约束——`apply_patch` 拒绝非白名单路径，越界改动在结构上不可能。oracle 是 pytest，不是 LLM 打分。

双击 `run_real_tasks.bat` 跑 6 个任务各一次，或 `python repair_agent.py R1 [full|no_retrieval|one_shot]`。每次把 bug 快照复制到 `work/<id>_<mode>/` 在干净副本上修。调 DeepSeek，约几分钱。

要复现评测表（3 次采样 + 两种消融，约 3 分钟），双击 `run_eval.bat`，或 `python eval_batch.py`。结果写 `results/eval_summary.json`。

## 评测

每任务 full 模式跑 3 次。Pass@1 取单次平均通过率，Pass@3 看 3 次里有没有一次过。

| 任务 | Pass@1 | Pass@3 | 结果 |
|---|---|---|---|
| R1 | 1.00 | ✓ | 3/3 |
| R2 | 1.00 | ✓ | 3/3 |
| R3 | 1.00 | ✓ | 3/3 |
| R4 | 0.67 | ✓ | 2/3，一次 UNRESOLVED |
| R5 | 0.67 | ✓ | 2/3，一次 UNRESOLVED |
| R6 | 1.00 | ✓ | 3/3 |

full 合计 16/18，88.9%。平均 5.3 轮、22718 tokens。两次 UNRESOLVED 都撞在 12 轮上限——R4/R5 的跨文件改动 agent 反复读文件定位，没剩轮数跑完验证。不是逻辑错，是预算耗尽。

消融，每任务 1 次：

| 配置 | 通过率 | 平均轮 | 平均 token |
|---|---|---|---|
| full | 88.9% (16/18) | 5.3 | 22718 |
| 无检索（源文件全文塞进 prompt，去掉 read_file） | 66.7% (4/6) | 2.5 | 10144 |
| 一次性 patch（只能改一次，无失败恢复） | 50.0% (3/6) | 4.5 | 15428 |

检索和失败恢复各有贡献。去掉检索掉 22 个点，去掉重试掉 39 个点——失败恢复比检索更值钱。无检索那组轮数反而少，因为它把全文一次性给了，省掉定位，但两次 STALLED（连续同类错误）说明看不到结构时容易改错地方。

逐字节还原作者写法的比例 full 只有 16.7%——agent 大多用语义等价的写法，测试全绿、没碰测试文件。这个数字不代表修复质量，只说明写法不同。越界改动 0，工具层保证。

## 边界

- 6 个任务、单库、改动都不大。R5/R6 是跨文件，但只有 2-3 个文件，不是真跨模块依赖。
- 任务从历史筛，偏向"测试能稳定复现"的那类 bug。筛法在 `scan_commits.py`，可复核。commit 是我选的，"出题人"这层没完全去掉。
- 每任务 3 次采样，样本小。Pass@1 的数字别当统计结论看。
- 只有 pytest 一个 oracle。测试能覆盖的行为才算修对，测试没覆盖的不算。
- 想彻底去掉筛任务这层，得用现成 benchmark（SWE-bench）或盲测。没做。

## 文件

```
tasks.json           6 个任务定义：commit / issue / 白名单 / 测试
tasks/<id>/bug/      父提交完整源码树（真实 bug）
tasks/<id>/fix/      修复提交源码树（作者原版，核对用）
tasks/<id>/evidence.txt  真实 commit message + 作者 + 日期 + diff
repair_agent.py      可 import 的 run_task(task, mode)，也支持 CLI
eval_batch.py        批量评测：3 次采样 + 两种消融
recompute_metrics.py 从 run 结果重算指标
verify_red_green.py  验证每个任务红绿有效
scan_commits.py      红绿单元筛选方法
extract_tasks.py     从第三方仓库历史提取自包含快照
  run_real_tasks.bat   双击跑 6 个任务各一次
  run_eval.bat         双击跑完整评测（3 次采样 + 消融）
  results/eval_summary.json  评测汇总
results/eval/        每次 run 的日志与结果
```
