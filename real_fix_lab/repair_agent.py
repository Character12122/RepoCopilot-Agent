"""Repair agent on real bug-fix tasks.

Each task: source at a real parent commit (contains a real bug), tests at the
real fix commit (written by the original author). The agent must make the
tests pass by editing only the whitelisted source file. Oracle = pytest, not
an LLM judge. Bug and tests come from a real commit, not injected by us.
"""
import os
import re
import sys
import json
import time
import shutil
import difflib
import subprocess
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

LAB = Path(__file__).resolve().parent
PY = LAB.parent / ".venv" / "Scripts" / "python.exe"
load_dotenv(LAB.parent / ".env")

MODEL = "deepseek-chat"
MAX_TURNS = 12
TASK_ID = sys.argv[1] if len(sys.argv) > 1 else "R1"
TASKS = json.loads((LAB / "tasks.json").read_text(encoding="utf-8"))
TASK = next(t for t in TASKS if t["id"] == TASK_ID)

TASK_DIR = LAB / "tasks" / TASK_ID
WORK = LAB / "work" / TASK_ID
LOG = LAB / "results" / f"{TASK_ID}_run.jsonl"
RESULT = LAB / "results" / f"{TASK_ID}_result.json"

ALLOWED = {Path(f).name for f in TASK["src_files"]}
TEST_NAMES = [Path(f).name for f in TASK["test_files"]]
TEST_REL = TASK["test_files"][0]

client = OpenAI(api_key=os.environ.get("DEEPSEEK_API_KEY"), base_url="https://api.deepseek.com")


def prepare_work():
    """Fresh copy of bug tree into work dir; reset each run."""
    if WORK.exists():
        shutil.rmtree(WORK)
    shutil.copytree(TASK_DIR / "bug", WORK)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("", encoding="utf-8")
    return WORK


def _resolve(rel):
    p = Path(rel)
    name = p.name
    if name in TEST_NAMES or p.suffix != ".py":
        raise ValueError(f"path not allowed: {rel}")
    if name not in ALLOWED:
        raise ValueError(f"path not allowed: {rel}")
    target = WORK / "src" / "itsdangerous" / name
    if not target.exists():
        raise ValueError(f"file not found: {rel}")
    return target


def read_file(path, start=None, end=None):
    p = _resolve(path)
    lines = p.read_text(encoding="utf-8").splitlines()
    if start is None:
        start, end = 1, len(lines)
    start = max(1, int(start))
    end = min(len(lines), int(end))
    body = "\n".join(f"{i+1}: {lines[i]}" for i in range(start - 1, end))
    return f"{path} (lines {start}-{end} of {len(lines)}):\n{body}"


def apply_patch(path, old, new):
    p = _resolve(path)
    text = p.read_text(encoding="utf-8")
    cnt = text.count(old)
    if cnt == 0:
        raise ValueError("old string not found; re-read the file")
    if cnt > 1:
        raise ValueError(f"old string not unique ({cnt} hits); include more context")
    result = text.replace(old, new, 1)
    diff = "".join(difflib.unified_diff(
        text.splitlines(True), result.splitlines(True),
        fromfile=f"a/{path}", tofile=f"b/{path}",
    ))
    p.write_text(result, encoding="utf-8")
    return "patched:\n" + diff


def run_tests():
    env = os.environ.copy()
    env["PYTHONPATH"] = str(WORK / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    cp = subprocess.run(
        [str(PY), "-m", "pytest", TEST_REL, "-q", "--tb=short", "-p", "no:cacheprovider"],
        cwd=str(WORK), capture_output=True, text=True, errors="replace", env=env, timeout=180,
    )
    out = (cp.stdout or "") + (cp.stderr or "")
    passed = cp.returncode == 0
    tail = "\n".join(out.strip().splitlines()[-25:])
    return {"passed": passed, "summary": tail, "returncode": cp.returncode}


def rollback():
    src = TASK_DIR / "bug" / "src" / "itsdangerous"
    dst = WORK / "src" / "itsdangerous"
    for f in ALLOWED:
        shutil.copy2(src / f, dst / f)
    return f"rolled back {sorted(ALLOWED)} to real buggy baseline"


TOOLS = [
    {"type": "function", "function": {"name": n, "description": d, "parameters": s}}
    for n, d, s in [
        ("read_file", "按行读取允许的源文件，定位要改的确切文本。", {
            "type": "object", "properties": {
                "path": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"},
            }, "required": ["path"]}),
        ("apply_patch", "把文件中唯一的 old 片段替换成 new。先 read_file 确认 old 精确存在且唯一。", {
            "type": "object", "properties": {
                "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"},
            }, "required": ["path", "old", "new"]}),
        ("run_tests", "运行 pytest 测试 oracle，返回通过与否和失败摘要。修改后必须调用它验证。", {
            "type": "object", "properties": {}, "required": []}),
        ("rollback", "把允许的源文件恢复到真实 bug 基线，丢弃本轮修改。", {
            "type": "object", "properties": {}, "required": []}),
    ]
]

SYSTEM = f"""你是一个代码修复 agent。你在真实开源项目 {TASK['repo']} 的一个历史版本上工作。
这个版本有一个真实存在过的 bug，作者后来写了测试并在提交 {TASK['fix_commit'][:8]} 中修复。
你的任务：让测试通过。禁止改测试文件。

【issue 描述】
{TASK['issue']}

【唯一允许修改的文件，path 参数就写文件名本身】
{chr(10).join('- ' + f for f in sorted(ALLOWED))}
不要读其他文件，不要猜文件名。

按状态机工作，每轮只做一件事：
1. Plan：read_file 读取允许的源文件，定位 bug 的确切代码。
2. Edit：用 apply_patch 做最小修改。old 必须是文件里精确且唯一的一段文本。
3. Test：改完立刻 run_tests，看测试是否通过。
4. Reflect：若失败，只读报错摘要，分析原因，再进下一轮 Plan。

规则：
- apply_patch 的 old 必须来自你 read_file 看到的内容，不要凭空写。
- 若连续两次 run_tests 报同一个错误，说明方法不对，改用 rollback 重来。
- 所有测试通过后，停止调用工具，输出一段简短总结说明改了什么。
"""


def signature(text):
    m = re.findall(r"FAILED \S+::(\w+)", text)
    return tuple(sorted(set(m))) if m else ()


def call_tool(tc):
    name = tc.function.name
    args = json.loads(tc.function.arguments or "{}")
    try:
        if name == "read_file":
            return read_file(args["path"], args.get("start"), args.get("end"))
        if name == "apply_patch":
            return apply_patch(args["path"], args["old"], args["new"])
        if name == "run_tests":
            r = run_tests()
            return ("TESTS PASSED" if r["passed"] else "TESTS FAILED\n") + r["summary"]
        if name == "rollback":
            return rollback()
        raise ValueError(f"unknown tool {name}")
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"


def log(entry):
    LOG.write_text(LOG.read_text(encoding="utf-8") + json.dumps(entry, ensure_ascii=False) + "\n", encoding="utf-8")


def main():
    prepare_work()
    before = run_tests()
    print(f"[baseline] passed={before['passed']} (expected False)")
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": "开始修复。先读文件定位 bug。"}]
    last_sig = None
    repeat = 0
    result = "UNRESOLVED"
    total_tokens = 0
    t_start = time.time()
    turns = 0
    for turn in range(1, MAX_TURNS + 1):
        turns = turn
        t0 = time.time()
        resp = client.chat.completions.create(
            model=MODEL, messages=messages, tools=TOOLS, tool_choice="auto",
        )
        msg = resp.choices[0].message
        usage = resp.usage.total_tokens if resp.usage else 0
        total_tokens += usage
        cost_ms = int((time.time() - t0) * 1000)
        if not msg.tool_calls:
            final = run_tests()
            result = "PASSED" if final["passed"] else "UNRESOLVED"
            messages.append({"role": "assistant", "content": msg.content or ""})
            log({"turn": turn, "phase": "final", "text": (msg.content or "")[:400],
                 "tokens": usage, "ms": cost_ms, "result": result})
            break
        messages.append({"role": "assistant", "content": msg.content or "",
                         "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
        for tc in msg.tool_calls:
            name = tc.function.name
            args = json.loads(tc.function.arguments or "{}")
            out = call_tool(tc)
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": out})
            log({"turn": turn, "phase": name, "args": args,
                 "output": out[:600], "tokens": usage, "ms": cost_ms})
            print(f"[turn {turn}] {name}: {out[:100].replace(chr(10), ' ')}")
            if name == "run_tests":
                sig = signature(out)
                if sig and sig == last_sig:
                    repeat += 1
                else:
                    repeat = 0
                last_sig = sig
                if "TESTS PASSED" in out:
                    result = "PASSED"
        if result == "PASSED":
            break
        if repeat >= 2:
            print("[guard] 连续两次同类错误，停止")
            result = "STALLED"
            break

    elapsed = int((time.time() - t_start) * 1000)
    # Verify against the REAL fix: diff agent's source vs author's fix source
    changed = []
    for f in ALLOWED:
        agent_src = (WORK / "src" / "itsdangerous" / f).read_text(encoding="utf-8")
        fix_src = (TASK_DIR / "fix" / "src" / "itsdangerous" / f).read_text(encoding="utf-8")
        changed.append({"file": f, "matches_author_fix": agent_src == fix_src})

    summary = {
        "task_id": TASK_ID,
        "repo": TASK["repo"],
        "fix_commit": TASK["fix_commit"],
        "result": result,
        "baseline_red": not before["passed"],
        "turns": turns,
        "total_tokens": total_tokens,
        "elapsed_ms": elapsed,
        "changed_files": changed,
        "oracle": "pytest (author's test, real commit)",
    }
    RESULT.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nRESULT: {result} | turns={turns} | tokens={total_tokens} | {elapsed}ms")
    print(f"result json -> {RESULT}")


if __name__ == "__main__":
    main()
