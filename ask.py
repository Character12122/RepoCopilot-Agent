"""
ask.py —— Agent 版代码库问答（工具调用 + agent loop + 会话记忆）

【和普通 RAG 的本质区别】
  普通 RAG：不管什么问题，固定检索 top-8 一次，拼进 context 就问。查询词就是用户原话。
  Agent：把"检索代码库"做成一个工具（function calling），让 LLM 自己决定——
    · 要不要检索
    · 查什么关键词（能把口语问题转成更好的检索词）
    · 查几次（跨文件问题可以分多次、从不同角度找全信息）
    · 什么时候信息够了，给最终答案
  决策权从"写死的代码"交给了"模型"，这就是 agent 的定义。

【会话记忆 + 查询改写（STEP4）】
  没有记忆的 agent 每轮"失忆重来"，听不懂"它""这个""那分词呢"这类追问。
  解法两步：
    1. 记忆：把聊过的问答存起来（最近 2 轮完整 + 更早压成摘要，token 恒定）。
    2. 查询改写：追问含指代词时，先让 LLM 结合历史把问题补成自包含查询，
       再送进 agent loop 检索——否则检索词会错（"它"字检索不到任何东西）。

【怎么用】
  python ask.py                -> Agent 模式（带会话记忆，且跨会话持久化）
  python ask.py --fresh        -> 忽略上次保存的记忆，从头开始一个新会话
  python ask.py --no-memory    -> 关掉记忆和改写，用来现场对照"失忆版"
  python ask.py --naive        -> 朴素 RAG 对照模式（固定检索一次）
  输入 exit 退出，输入 clear 清空记忆（同时删除磁盘上的会话文件）。
  退出时自动把记忆存到 session_memory.json，下次启动自动恢复——这就是"会话外记忆"。
"""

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

# 实测：deepseek-flash 在本账号下返回空字符串（不报错、但回答永远为空），是坑。
# deepseek-chat 正常返回内容，改用后者。
MODEL = "deepseek-chat"
MAX_TURNS = 6  # agent 最多检索几轮，防止死循环

# ---------- 基础设施：两套语料，各司其职 ----------
# 问答检索：全量语料（含 retriever.py/refusal.py/memory.py），才能回答"项目自身怎么实现"的问题。
chunks, sources = index_files(Path("."), exclude_infra=False)
retriever = Retriever(chunks, mode="hybrid", sources=sources)
# 拒答判断：干净语料（排除基础设施注释），否则"测试/向量库/评测"等注释词
# 会抬高拒答题分数，让该拒的问题混进正常题。和 refusal_eval.py 用同一套。
refusal_cfg = json.loads(Path("refusal_threshold.json").read_text(encoding="utf-8"))
refusal_chunks, refusal_sources = index_files(Path("."), exclude_infra=True)
refusal_judge = RefusalJudge(
    Retriever(refusal_chunks, mode="char", sources=refusal_sources)
)

client = OpenAI(
    api_key=os.environ.get("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com",
)

# ---------- 工具定义：把"检索代码库"包装成 function calling ----------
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

# 指代词表：命中才触发查询改写，避免每轮都多花一次 API 调用。
# 覆盖中文里常见的"承接上文"表达。首轮无历史，不会命中。
_REFERRAL = re.compile(
    r"它|他|她|这个|那个|这|那|上述|上面|刚才|前面|前者|后者|该|其|"
    r"换句话说|也就是说|继续|还有呢|那.*呢|为什么"
)


def do_search(query, top_k=5):
    """真正执行检索工具：返回带来源文件名的片段。"""
    idx, _ = retriever.search(query, top_k)
    parts = [f"[文件: {sources[i]}]\n{chunks[i]}" for i in idx]
    result = "\n\n---\n\n".join(parts) if parts else "(没有检索到相关片段)"
    print(f"    [工具调用] search_codebase(query={query!r}, top_k={top_k}) -> {len(idx)} 个片段")
    return result


def llm_summarizer(old_q, old_a, old_summary):
    """把挤出窗口的一轮问答压成一句摘要（LLM 压缩，token 小）。"""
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
    """
    查询改写（指代消解）：有历史且问题含指代词时，让 LLM 结合历史把问题
    补成自包含查询。返回 (改写后问题, 是否改写)。
    无历史 / 无指代词 -> 原样返回，不额外花 API 调用。
    """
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
    """
    Agent loop：让 LLM 自主决定检索几次、查什么，最后给答案。
    memory 提供历史上下文，让 agent 理解追问中的指代。
    返回 (最终答案, 检索轨迹 trace)。
    """
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    # 注入历史：作为额外的 system 消息，让 agent 理解上下文。token 由 memory 控制恒定。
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
        # 没有工具调用 = LLM 认为信息够了，给出最终答案
        if not msg.tool_calls:
            return (msg.content or ""), trace
        # 把 assistant 的 tool_calls 消息完整加回（OpenAI 格式要求）
        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [tc.model_dump() for tc in msg.tool_calls],
            }
        )
        # 执行每个工具调用，把结果作为 tool message 加回去
        for tc in msg.tool_calls:
            args = json.loads(tc.function.arguments)
            q = args.get("query", "")
            k = args.get("top_k", 5)
            result = do_search(q, k)
            trace.append({"query": q, "top_k": k})
            messages.append(
                {"role": "tool", "tool_call_id": tc.id, "content": result}
            )
    # 超过最大轮次：强制基于已有信息收尾
    messages.append(
        {"role": "user", "content": "检索次数已达上限，请基于已有信息给出最终答案。"}
    )
    final = client.chat.completions.create(model=MODEL, messages=messages)
    return (final.choices[0].message.content or ""), trace


def naive_answer(question):
    """朴素 RAG 对照：固定检索一次 top-8，拼进 context 问。"""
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

    # 跨会话记忆：启动时从磁盘恢复（--naive/--no-memory 对照模式不加载，保证对照干净）。
    # --fresh 用来主动丢弃历史、开始新会话。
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

        # 查询改写：带记忆时，指代追问先补成自包含查询
        effective_q = question
        if not no_memory and not naive:
            effective_q, rewritten = rewrite_query(question, memory)
            if rewritten:
                print(f"    [查询改写] {question}  ->  {effective_q}")

        # 拒答关卡：在改写后的查询上做（两种模式都过，保证对比只来自检索方式差异）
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

        # 存记忆：把原始追问和答案存起来（保留用户真实措辞，供下次指代消解）
        if not no_memory and not naive:
            memory.add(question, ans, summarizer=llm_summarizer)

    # 会话外记忆落地：退出时把整段记忆写盘，下次启动 load 恢复。
    # 只有带记忆模式才存；对照模式不写盘，避免污染真实会话文件。
    if not no_memory and not naive and memory.turn_count > 0:
        memory.save()
        print(f"\n[已保存 {memory.turn_count} 轮记忆到 {DEFAULT_SESSION_FILE}，下次启动自动恢复]")


if __name__ == "__main__":
    main()
