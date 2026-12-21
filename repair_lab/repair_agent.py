"""Single-file repair agent: Plan -> Edit -> Test -> Reflect, with test oracle."""
import os
import re
import sys
import json
import time
import difflib
import subprocess
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

LAB = Path(__file__).resolve().parent
TARGET = LAB / "target"
TESTS = LAB / "tests"
PY = LAB.parent / ".venv" / "Scripts" / "python.exe"
LOG = LAB / "run_log.jsonl"

MODEL = "deepseek-chat"
MAX_TURNS = 10
ALLOWED = {"retriever.py", "memory.py"}
TEST_FILES = {"test_target.py"}

client = OpenAI(api_key=os.environ.get("DEEPSEEK_API_KEY"), base_url="https://api.deepseek.com")


def _resolve(rel):
    p = Path(rel)
    if p.name in TEST_FILES or p.suffix != ".py":
        raise ValueError(f"path not allowed: {rel}")
    if p.name not in ALLOWED:
        raise ValueError(f"path not allowed: {rel}")
    return TARGET / p.name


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
    cp = subprocess.run(
        [str(PY), "-m", "pytest", str(TESTS), "-q", "--tb=short"],
        cwd=str(LAB), capture_output=True, text=True, timeout=120,
    )
    out = cp.stdout + cp.stderr
    passed = cp.returncode == 0
    tail = "\n".join(out.strip().splitlines()[-25:])
    return {"passed": passed, "summary": tail, "returncode": cp.returncode}


def rollback():
    cp = subprocess.run(
        [str(PY), str(LAB / "setup_targets.py")],
        cwd=str(LAB), capture_output=True, text=True,
    )
    return f"rolled back to injected-bug baseline (rc={cp.returncode})"


TOOLS = [
    {"type": "function", "function": {"name": n, "description": d, "parameters": s}}
    for n, d, s in [
        ("read_file", "按行读取允许修改的源文件，用来定位要改的确切文本。", {
            "type": "object", "properties": {
                "path": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"},
            }, "required": ["path"]}),
        ("apply_patch", "把文件中唯一的 old 片段替换成 new。先 read_file 确认 old 精确存在且唯一。", {
            "type": "object", "properties": {
                "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"},
            }, "required": ["path", "old", "new"]}),
        ("run_tests", "运行 pytest 测试oracle，返回通过与否和失败摘要。修改后必须调用它验证。", {
            "type": "object", "properties": {}, "required": []}),
        ("rollback", "把 target/ 恢复到注入 bug 的基线，丢弃本轮全部修改。", {
            "type": "object", "properties": {}, "required": []}),
    ]
]

SYSTEM = """你是一个代码修复 agent。target/ 目录里有 3 个被注入的 bug，tests/test_target.py 里有对应的 pytest 测试。
你的任务：改 target/ 里的代码，让所有测试通过。禁止改测试文件。

【允许修改的文件，只有这两个，path 参数就写文件名本身】
- retriever.py  （含两个 bug：tokenize 的 char 模式、bigram 模式）
- memory.py    （含一个 bug：from_dict 恢复逻辑）

不要读其他文件，不要猜文件名。直接从上面两个文件里选一个开始 read_file。

按状态机工作，每轮只做一件事：
1. Plan：read_file 读取上面的某个文件，定位 bug 的确切代码。
2. Edit：用 apply_patch 做最小修改。old 必须是文件里精确且唯一的一段文本。
3. Test：改完立刻 run_tests，看测试是否通过。
4. Reflect：若失败，只读报错摘要，分析原因，再进下一轮 Plan。

规则：
- 每个 bug 单独改、单独验证，不要一次改多处。
- apply_patch 的 old 必须来自你 read_file 看到的内容，不要凭空写。
- 若连续两次 run_tests 报同一个错误，说明方法不对，改用 rollback 重来。
- 所有测试通过后，停止调用工具，输出一段简短总结说明改了什么。
"""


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


def signature(text):
    m = re.findall(r"FAILED tests/test_target.py::(\w+)", text)
    return tuple(sorted(set(m))) if m else ()


def main():
    LOG.write_text("", encoding="utf-8")
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": "开始修复。先读文件定位第一个 bug。"}]
    last_sig = None
    repeat = 0
    result = "UNRESOLVED"
    for turn in range(1, MAX_TURNS + 1):
        t0 = time.time()
        resp = client.chat.completions.create(
            model=MODEL, messages=messages, tools=TOOLS, tool_choice="auto",
        )
        msg = resp.choices[0].message
        usage = resp.usage.total_tokens if resp.usage else 0
        cost_ms = int((time.time() - t0) * 1000)
        if not msg.tool_calls:
            result = "PASSED" if run_tests()["passed"] else "UNRESOLVED"
            messages.append({"role": "assistant", "content": msg.content or ""})
            entry = {"turn": turn, "phase": "final", "text": (msg.content or "")[:400],
                     "tokens": usage, "ms": cost_ms, "result": result}
            LOG.write_text(LOG.read_text(encoding="utf-8") + json.dumps(entry, ensure_ascii=False) + "\n", encoding="utf-8")
            break
        messages.append({"role": "assistant", "content": msg.content or "",
                         "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
        for tc in msg.tool_calls:
            name = tc.function.name
            args = json.loads(tc.function.arguments or "{}")
            out = call_tool(tc)
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": out})
            entry = {"turn": turn, "phase": name, "args": args,
                     "output": out[:600], "tokens": usage, "ms": cost_ms}
            LOG.write_text(LOG.read_text(encoding="utf-8") + json.dumps(entry, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"[turn {turn}] {name}: {out[:120].replace(chr(10), ' ')}")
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
    print(f"\nRESULT: {result}")
    print(f"log -> {LOG}")


if __name__ == "__main__":
    main()
