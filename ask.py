
import os
import re
import json
import sys
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI
from retriever import Retriever, index_files
from refusal import RefusalJudge
from memory import ConversationMemory, DEFAULT_SESSION_FILE

load_dotenv()

MODEL = "deepseek-chat"
MAX_TURNS = 6

chunks, sources = index_files(Path("."), exclude_infra=False)
retriever = Retriever(chunks, mode="hybrid", sources=sources)
refusal_cfg = json.loads(Path("refusal_threshold.json").read_text(encoding="utf-8"))
refusal_chunks, refusal_sources = index_files(Path("."), exclude_infra=True)
refusal_judge = RefusalJudge(
    Retriever(refusal_chunks, mode="char", sources=refusal_sources)
)

client = OpenAI(
    api_key=os.environ.get("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com",
)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_codebase",
            "description": (
                "在代码库中检索与问题相关的代码片段。当你需要了解这个项目的代码"
                "来回答用户问题时调用它。可以多次调用、每次换不同的查询词，从不同"
                "角度把信息找全。当你认为信息足够回答时，不要再调用工具，直接给答案。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "检索关键词，可以是中文描述或代码标识符（如 BM25、chunk_size）",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "返回几个最相关的片段，默认 5",
                    },
                },
                "required": ["query"],
            },
        },
    }
]

SYSTEM_PROMPT = """你是一个代码库助手。你可以调用 search_codebase 工具检索这个项目的代码。

工作规则：
1. 回答必须基于工具检索到的真实代码，不要编造。
2. 如果问题需要多方面信息，分多次检索，每次用不同的查询词，把信息找全。
3. 信息够了就直接回答，简洁、准确，尽量指出关键的文件名或函数名。
4. 如果检索后确认代码库里确实没有相关信息，明确说"代码库中没有找到相关内容"。
5. 如果对话历史里已经回答过某个问题，用户追问时结合历史理解指代（如"它"指前面提到的东西）。
"""

_REFERRAL = re.compile(
    r"它|他|她|这个|那个|这|那|上述|上面|刚才|前面|前者|后者|该|其|"
    r"换句话说|也就是说|继续|还有呢|那.*呢|为什么"
)


def do_search(query, top_k=5):
    idx, _ = retriever.search(query, top_k)
    parts = [f"[文件: {sources[i]}]\n{chunks[i]}" for i in idx]
    result = "\n\n---\n\n".join(parts) if parts else "(没有检索到相关片段)"
    print(f"    [工具调用] search_codebase(query={query!r}, top_k={top_k}) -> {len(idx)} 个片段")
    return result


def llm_summarizer(old_q, old_a, old_summary):
    prompt = (
        "把下面这段问答压缩成一句简短中文结论（保留关键术语和答案，不超过40字）。"
        "只输出结论本身，不要解释。\n"
        f"问：{old_q}\n答：{old_a}\n"
    )
    resp = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=80,
        temperature=0,
    )
    line = " ".join((resp.choices[0].message.content or "").split())[:80]
    return (old_summary + "；" + line).strip("；")[-300:]


def rewrite_query(question, memory):
    history = memory.render()
    if not history or not _REFERRAL.search(question):
        return question, False
    prompt = (
        "下面是一段用户和代码库助手的对话历史：\n"
        f"{history}\n\n"
        f"用户现在追问：{question}\n\n"
        "把这个追问改写成不依赖上下文、可以独立检索的问题：把'它/这个/那'等指代"
        "替换成历史里提到的具体对象。只输出改写后的问题，不要解释。"
    )
    resp = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=120,
        temperature=0,
    )
    rewritten = (resp.choices[0].message.content or "").strip()
    return (rewritten or question), bool(rewritten and rewritten != question)


def agent_answer(question, memory=None):
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if memory:
        history = memory.render()
        if history:
            messages.append(
                {
                    "role": "system",
                    "content": "以下是之前和用户的对话（帮你理解追问里的指代）：\n" + history,
                }
            )
    messages.append({"role": "user", "content": question})

    trace = []
    for _ in range(MAX_TURNS):
        resp = client.chat.completions.create(
            model=MODEL, messages=messages, tools=TOOLS, tool_choice="auto"
        )
        msg = resp.choices[0].message
        if not msg.tool_calls:
            return (msg.content or ""), trace
        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [tc.model_dump() for tc in msg.tool_calls],
            }
        )
        for tc in msg.tool_calls:
            args = json.loads(tc.function.arguments)
            q = args.get("query", "")
            k = args.get("top_k", 5)
            result = do_search(q, k)
            trace.append({"query": q, "top_k": k})
            messages.append(
                {"role": "tool", "tool_call_id": tc.id, "content": result}
            )
    messages.append(
        {"role": "user", "content": "检索次数已达上限，请基于已有信息给出最终答案。"}
    )
    final = client.chat.completions.create(model=MODEL, messages=messages)
    return (final.choices[0].message.content or ""), trace


def naive_answer(question):
    context = "\n\n".join(retriever.top_n(question, 8))
    messages = [
        {
            "role": "system",
            "content": "只根据提供的 context 回答，简洁。如果没有依据就说不知道。",
        },
        {"role": "user", "content": f"Context:\n{context}\n\nQuestion: {question}"},
    ]
    resp = client.chat.completions.create(model=MODEL, messages=messages)
    return resp.choices[0].message.content or ""


def main():
    naive = "--naive" in sys.argv
    no_memory = "--no-memory" in sys.argv
    fresh = "--fresh" in sys.argv
    mode = "朴素RAG对照" if naive else ("Agent(无记忆对照)" if no_memory else "Agent(带记忆)")
    print("=" * 60)
    print(f"RepoCopilot-Lite  [{mode}模式]")
    print("输入问题回车提问，exit 退出，clear 清空记忆")
    print("=" * 60)

    if not naive and not no_memory:
        memory = ConversationMemory() if fresh else ConversationMemory.load()
        if not fresh and memory.turn_count > 0:
            print(f"[已恢复上次会话：{memory.turn_count} 轮历史，最近 {len(memory.recent)} 轮完整]")
    else:
        memory = ConversationMemory()
    while True:
        try:
            question = input("\n你: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question or question.lower() == "exit":
            break
        if question.lower() == "clear":
            memory.clear()
            Path(DEFAULT_SESSION_FILE).unlink(missing_ok=True)
            print("[已清空会话记忆，并删除磁盘上的会话文件]")
            continue

        effective_q = question
        if not no_memory and not naive:
            effective_q, rewritten = rewrite_query(question, memory)
            if rewritten:
                print(f"    [查询改写] {question}  ->  {effective_q}")

        if refusal_judge.should_refuse(effective_q, refusal_cfg["refusal_threshold"]):
            print("[拒答] 根据当前代码库找不到可靠依据，这个问题我无法回答。")
            continue

        if naive:
            print("\nAgent: " + naive_answer(effective_q))
        else:
            print("\nAgent 正在思考……（下面是它自主决定的检索过程）")
            ans, trace = agent_answer(effective_q, None if no_memory else memory)
            print(f"\nAgent: {ans}")
            if trace:
                print(f"\n[本次共自主检索 {len(trace)} 次]")

        if not no_memory and not naive:
            memory.add(question, ans, summarizer=llm_summarizer)

    if not no_memory and not naive and memory.turn_count > 0:
        memory.save()
        print(f"\n[已保存 {memory.turn_count} 轮记忆到 {DEFAULT_SESSION_FILE}，下次启动自动恢复]")


if __name__ == "__main__":
    main()
