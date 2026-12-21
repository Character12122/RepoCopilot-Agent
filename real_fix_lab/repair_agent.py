"""Repair agent on real bug-fix tasks.

Each task: source at a real parent commit (contains a real bug), tests at the
real fix commit (written by the original author). The agent must make the
tests pass by editing only the whitelisted source file. Oracle = pytest, not
an LLM judge. Bug and tests come from a real commit, not injected by us.

Can be imported (run_task) for batch eval and ablation, or run as CLI:
    python repair_agent.py R1            full mode, once
    python repair_agent.py R1 full s1    explicit mode and run tag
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
TASKS = json.loads((LAB / "tasks.json").read_text(encoding="utf-8"))
_client = None

VALID_MODES = ("full", "no_retrieval", "one_shot")


def get_client():
    global _client
    if _client is None:
        _client = OpenAI(api_key=os.environ.get("DEEPSEEK_API_KEY"),
                         base_url="https://api.deepseek.com")
    return _client


def get_task(task_id):
    return next(t for t in TASKS if t["id"] == task_id)


def make_paths(task_id, mode, run_tag):
    suffix = f"{task_id}_{mode}" + (f"_{run_tag}" if run_tag else "")
    work = LAB / "work" / suffix
    log = LAB / "results" / "eval" / f"{suffix}.jsonl"
    result = LAB / "results" / "eval" / f"{suffix}.json"
    return work, log, result


def make_tools(mode):
    specs = [
        ("read_file", "按行读取允许的源文件，定位要改的确切文本。", {
            "type": "object", "properties": {
                "path": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"},
            }, "required": ["path"]}),
        ("apply_patch", "把文件中唯一的 old 片段替换成 new。先确认 old 精确存在且唯一。", {
            "type": "object", "properties": {
                "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"},
            }, "required": ["path", "old", "new"]}),
        ("run_tests", "运行 pytest oracle，返回通过与否和失败摘要。修改后必须调用它验证。", {
            "type": "object", "properties": {}, "required": []}),
        ("rollback", "把允许的源文件恢复到真实 bug 基线，丢弃本轮修改。", {
            "type": "object", "properties": {}, "required": []}),
    ]
    if mode == "no_retrieval":
        specs = [s for s in specs if s[0] != "read_file"]
    if mode == "one_shot":
        specs = [s for s in specs if s[0] != "rollback"]
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": s}}
            for n, d, s in specs]


def make_system(task, allowed, mode, full_text):
    head = (f"你是一个代码修复 agent。在真实开源项目 {task['repo']} 的历史版本上工作。\n"
            f"版本里有一个真实存在过的 bug，作者写了测试并在提交 {task['fix_commit'][:8]} 修复。\n"
            f"让测试通过。禁止改测试文件。\n\n"
            f"【issue】\n{task['issue']}\n\n"
            f"【允许修改的文件，path 参数写文件名本身】\n"
            + "\n".join("- " + f for f in sorted(allowed)) + "\n")
    if mode == "no_retrieval":
        head += "\n【相关文件全文，已提供，无需检索】\n" + full_text + "\n"
        tail = ("直接基于上面的全文用 apply_patch 修改，再 run_tests 验证。\n"
                "若失败，读报错摘要分析，再改。\n")
    elif mode == "one_shot":
        tail = ("你只有一次修改机会：读文件 -> apply_patch -> run_tests。\n"
                "patch 只能做一次，测试失败也无法再改，直接结束并说明原因。\n")
    else:
        tail = ("按状态机工作，每轮只做一件事：\n"
                "1. Plan：read_file 读取允许的源文件，定位 bug 的确切代码。\n"
                "2. Edit：用 apply_patch 做最小修改。old 必须是文件里精确且唯一的一段文本。\n"
                "3. Test：改完立刻 run_tests，看测试是否通过。\n"
                "4. Reflect：若失败，只读报错摘要，分析原因，再进下一轮 Plan。\n\n"
                "规则：\n"
                "- apply_patch 的 old 必须来自你 read_file 看到的内容，不要凭空写。\n"
                "- 若连续两次 run_tests 报同一个错误，说明方法不对，改用 rollback 重来。\n"
                "- 所有测试通过后，停止调用工具，输出一段简短总结说明改了什么。\n")
    return head + "\n" + tail


def signature(text):
    m = re.findall(r"FAILED \S+::(\w+)", text)
    return tuple(sorted(set(m))) if m else ()


def chat_with_retry(messages, tools, retries=3):
    client = get_client()
    last = None
    for i in range(retries):
        try:
            return client.chat.completions.create(
                model=MODEL, messages=messages, tools=tools, tool_choice="auto")
        except Exception as e:
            last = e
            time.sleep(2 * (i + 1))
    raise last


def run_task(task, mode="full", run_tag="", verbose=True):
    if mode not in VALID_MODES:
        raise ValueError(f"mode must be one of {VALID_MODES}")
    tid = task["id"]
    task_dir = LAB / "tasks" / tid
    work, log_path, result_path = make_paths(tid, mode, run_tag)

    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(task_dir / "bug", work)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("", encoding="utf-8")

    allowed = {Path(f).name for f in task["src_files"]}
    test_names = [Path(f).name for f in task["test_files"]]
    test_rel = task["test_files"][0]
    tools = make_tools(mode)

    full_text = ""
    if mode == "no_retrieval":
        for f in sorted(allowed):
            full_text += f"\n### {f}\n" + (task_dir / "bug" / "src" / "itsdangerous" / f).read_text(encoding="utf-8")

    def resolve(rel):
        p = Path(rel)
        name = p.name
        if name in test_names or p.suffix != ".py":
            raise ValueError(f"path not allowed: {rel}")
        if name not in allowed:
            raise ValueError(f"path not allowed: {rel}")
        target = work / "src" / "itsdangerous" / name
        if not target.exists():
            raise ValueError(f"file not found: {rel}")
        return target

    def read_file(path, start=None, end=None):
        p = resolve(path)
        lines = p.read_text(encoding="utf-8").splitlines()
        if start is None:
            start, end = 1, len(lines)
        start = max(1, int(start))
        end = min(len(lines), int(end))
        body = "\n".join(f"{i+1}: {lines[i]}" for i in range(start - 1, end))
        return f"{path} (lines {start}-{end} of {len(lines)}):\n{body}"

    def apply_patch(path, old, new):
        p = resolve(path)
        text = p.read_text(encoding="utf-8")
        cnt = text.count(old)
        if cnt == 0:
            raise ValueError("old string not found; re-read the file")
        if cnt > 1:
            raise ValueError(f"old string not unique ({cnt} hits); include more context")
        result = text.replace(old, new, 1)
        diff = "".join(difflib.unified_diff(
            text.splitlines(True), result.splitlines(True),
            fromfile=f"a/{path}", tofile=f"b/{path}"))
        p.write_text(result, encoding="utf-8")
        return "patched:\n" + diff

    def run_tests():
        env = os.environ.copy()
        env["PYTHONPATH"] = str(work / "src")
        env["PYTHONIOENCODING"] = "utf-8"
        cp = subprocess.run(
            [str(PY), "-m", "pytest", test_rel, "-q", "--tb=short", "-p", "no:cacheprovider"],
            cwd=str(work), capture_output=True, text=True, errors="replace", env=env, timeout=180)
        out = (cp.stdout or "") + (cp.stderr or "")
        passed = cp.returncode == 0
        tail = "\n".join(out.strip().splitlines()[-25:])
        return {"passed": passed, "summary": tail}

    def rollback():
        src = task_dir / "bug" / "src" / "itsdangerous"
        dst = work / "src" / "itsdangerous"
        for f in allowed:
            shutil.copy2(src / f, dst / f)
        return f"rolled back {sorted(allowed)} to real buggy baseline"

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
        log_path.write_text(log_path.read_text(encoding="utf-8")
                            + json.dumps(entry, ensure_ascii=False) + "\n", encoding="utf-8")

    before = run_tests()
    baseline_red = not before["passed"]
    system = make_system(task, allowed, mode, full_text)
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": "开始修复。先定位 bug。"}]
    last_sig = None
    repeat = 0
    result = "UNRESOLVED"
    total_tokens = 0
    patch_count = 0
    t_start = time.time()
    turns = 0
    for turn in range(1, MAX_TURNS + 1):
        turns = turn
        t0 = time.time()
        resp = chat_with_retry(messages, tools)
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
        turn_stop = False
        for tc in msg.tool_calls:
            name = tc.function.name
            args = json.loads(tc.function.arguments or "{}")
            if mode == "one_shot" and name == "apply_patch" and patch_count >= 1:
                out = "ERROR: one-shot mode allows only one patch"
            else:
                out = call_tool(tc)
                if name == "apply_patch":
                    patch_count += 1
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": out})
            log({"turn": turn, "phase": name, "args": args,
                 "output": out[:600], "tokens": usage, "ms": cost_ms})
            if verbose:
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
                elif mode == "one_shot":
                    result = "ONESHOT_FAIL"
                    turn_stop = True
        if result == "PASSED" or turn_stop:
            break
        if repeat >= 2:
            if verbose:
                print("[guard] 连续两次同类错误，停止")
            result = "STALLED"
            break

    elapsed = int((time.time() - t_start) * 1000)
    changed = []
    for f in ALLOWED_FILES(task):
        agent_src = (work / "src" / "itsdangerous" / f).read_text(encoding="utf-8")
        fix_src = (task_dir / "fix" / "src" / "itsdangerous" / f).read_text(encoding="utf-8")
        changed.append({"file": f, "matches_author_fix": agent_src == fix_src})

    summary = {
        "task_id": tid,
        "mode": mode,
        "run_tag": run_tag,
        "repo": task["repo"],
        "fix_commit": task["fix_commit"],
        "result": result,
        "baseline_red": baseline_red,
        "turns": turns,
        "total_tokens": total_tokens,
        "elapsed_ms": elapsed,
        "changed_files": changed,
        "oracle": "pytest (author's test, real commit)",
    }
    result_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if verbose:
        print(f"RESULT: {result} | turns={turns} | tokens={total_tokens} | {elapsed}ms")
    return summary


def ALLOWED_FILES(task):
    return {Path(f).name for f in task["src_files"]}


def main():
    tid = sys.argv[1] if len(sys.argv) > 1 else "R1"
    mode = sys.argv[2] if len(sys.argv) > 2 else "full"
    tag = sys.argv[3] if len(sys.argv) > 3 else ""
    run_task(get_task(tid), mode=mode, run_tag=tag, verbose=True)


if __name__ == "__main__":
    main()
