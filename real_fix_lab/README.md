# 真实 commit 上的修复 agent

上一层 repair_lab 的 bug 是自己注入的、测试是自己写的，只能证明闭环能跑，证明不了通用修复力。这一层把判据换成外部真值：任务来自真实开源项目 pallets/itsdangerous 的历史 commit，bug 是父提交里真实存在过的代码，测试是原作者写的，issue 来自原提交。commit sha 可去 GitHub 核对。

## 任务怎么构造

扫描 itsdangerous 全部 677 个提交，筛出同时改了源码和测试、且改动小的修复提交。对每个候选做红绿验证：

- 父提交的源码（含真实 bug）+ 修复提交的测试（作者写的）→ 测试失败（红）
- 修复提交的源码 + 修复提交的测试 → 测试通过（绿）

筛出 8 个可复现单元，取前 2 个做第一批。每个任务的源码树、测试、证据都存成自包含快照，面试官 clone 后不依赖第三方 git 历史也能跑。

| 任务 | 真实 commit | 作者 | issue | 改动 |
|---|---|---|---|---|
| R1 | c30678d1 | Zach Hugnou | 未来时间戳应被拒绝（issue #126） | timed.py +7 行 |
| R2 | 526b1ea0 | David Lord | date_signed 应是 datetime 不是 int | timed.py +3 行 |

证据见 `tasks/<id>/evidence.txt`（含完整 commit message、作者、日期、diff）。核对：`https://github.com/pallets/itsdangerous/commit/<sha>`。

## 结果

agent 复用 4 工具（read_file / apply_patch / run_tests / rollback）和 Plan→Edit→Test→Reflect 状态机，白名单只有真实 bug 所在的源码文件，测试文件只读。oracle 是 pytest，不靠 LLM 打分。

| 任务 | 结果 | 轮数 | tokens | 耗时 | 基线红 |
|---|---|---|---|---|---|
| R1 | PASSED | 3 | 6346 | 约 3.0s | 是 |
| R2 | PASSED | 3 | 6736 | 约 3.5s | 是 |

R1 里 agent 自己定位到 `age < 0` 缺失，补上 `SignatureExpired` 抛出，测试从 1 failed 变 97 passed。R1/R2 的 patch 与作者原始修复语义一致（写法细节不同）。逐步日志见 `results/<id>_run.jsonl`，汇总见 `results/<id>_result.json`。

## 复现

先装测试依赖：`pip install pytest freezegun`（进程用 python 在 E:\ai-test\.venv）。

双击 `run_real_tasks.bat` 跑全部任务，或命令行 `python repair_agent.py R1` / `R2`。每次运行会把 bug 快照复制到 `work/<id>/` 并在干净副本上修，不污染快照。会调 DeepSeek（约几分钱），全程记录到 `results/`。

## 局限

- 2 个任务，样本小；都是单文件、小改动，没有跨文件依赖。
- 任务从历史 commit 里筛，天然偏向"测试能稳定复现"的那类 bug，有选择偏差。
- agent 与作者修复语义一致但不逐字节相同，`matches_author_fix` 为 false 不等于错——测试全绿、未碰测试文件。
- 测试 oracle 解决的是判据自评，没解决"任务选择"这一层：commit 是我筛的，筛法写在 scan_commits.py 里，可复核。
- 还没做 Pass@1 的多次采样、误改率、失败分类统计。下一步扩到 8 个任务、给每个任务补 issue 文本来源、加消融。
