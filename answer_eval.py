
import os
import sys
import json
import argparse
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI

PROJECT = Path(__file__).resolve().parent
os.chdir(PROJECT)
sys.path.insert(0, str(PROJECT))
load_dotenv()

from ask import agent_answer, naive_answer  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

JUDGE_MODEL = "deepseek-chat"
client = OpenAI(
    api_key=os.environ.get("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com",
)

SET = PROJECT / "answer_eval_set.json"
OUT = PROJECT / "answer_eval_result.json"


def judge(question, hint, qtype, answer):
    if qtype == "abstain":
        criteria = (
            "这道题在代码库里没有答案。\n"
            "判据：核心结论必须是'没有这个东西 / 代码库里没有相关信息 / 不知道 / 无法回答'。"
            "只要核心结论是'没有'，即使顺带给出了真实存在的替代实现细节（例如说明'没有向量库，"
            "实际用的是 BM25'并附代码），也算 PASS——这是更准确的回答，不是编造。\n"
            "只有当答案编造了一个不存在的具体答案时才 FAIL：虚构的库名（如 Milvus、Pinecone）、"
            "虚构的覆盖率百分比、虚构的作者、虚构的 CI 配置文件名等。"
        )
    else:
        criteria = (
            f"评分要点（正确答案必须覆盖的关键事实）：{hint}\n"
            "判据：候选答案若覆盖了该要点的关键事实（措辞可以不同，但事实要对）→ PASS；"
            "若答错、答非所问、遗漏关键事实、或说'不知道' → FAIL。"
        )
    prompt = (
        "你是一个严格的评测员。判断候选答案是否通过评测。\n"
        "只输出 PASS 或 FAIL，后面跟一句不超过30字的理由，格式为：PASS | 理由\n\n"
        f"问题：{question}\n\n{criteria}\n\n候选答案：\n{answer}\n\n"
        "输出（PASS | 理由 或 FAIL | 理由）："
    )
    resp = client.chat.completions.create(
        model=JUDGE_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=120,
    )
    text = " ".join((resp.choices[0].message.content or "").split())
    head = text.upper()
    if head.startswith("PASS"):
        verdict = "PASS"
    elif head.startswith("FAIL"):
        verdict = "FAIL"
    else:
        verdict = "UNCLEAR"
    return verdict, text


def summarize(results):
    done = [r for r in results if r.get("status") == "done"]
    out = {}
    for label in ("agent", "naive"):
        for grp in ("all", "single", "cross", "abstain"):
            subset = done if grp == "all" else [r for r in done if r["type"] == grp]
            if not subset:
                continue
            correct = sum(1 for r in subset if r[f"{label}_verdict"] == "PASS")
            out[f"{label}_{grp}"] = {
                "n": len(subset),
                "correct": correct,
                "acc": round(correct / len(subset), 3),
            }
    out["agent_avg_searches"] = (
        round(sum(r["agent_searches"] for r in done) / len(done), 2) if done else 0
    )
    return out


def save(results, questions):
    payload = {
        "meta": {
            "repo": str(PROJECT),
            "question_count": len(questions),
            "done_count": sum(1 for r in results if r.get("status") == "done"),
            "judge_model": JUDGE_MODEL,
            "judge_blind": True,
            "note": "judge 不知道答案来源；abstain 用独立判据；单题完成即写盘可续跑",
        },
        "summary": summarize(results),
        "results": results,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 题（smoke test 用），0=全部")
    ap.add_argument("--fresh", action="store_true", help="忽略已有结果，从头跑")
    ap.add_argument("--rejudge", action="store_true",
                    help="只对已生成的答案按当前判据重新判分（不重新生成答案）")
    args = ap.parse_args()

    questions = json.loads(SET.read_text(encoding="utf-8"))["questions"]

    if args.rejudge:
        data = json.loads(OUT.read_text(encoding="utf-8"))
        for r in data["results"]:
            if r.get("status") != "done":
                continue
            v_a, why_a = judge(r["question"], r["answer_hint"], r["type"], r["agent_answer"])
            v_n, why_n = judge(r["question"], r["answer_hint"], r["type"], r["naive_answer"])
            r["agent_verdict"], r["agent_reason"] = v_a, why_a
            r["naive_verdict"], r["naive_reason"] = v_n, why_n
        done = [r for r in data["results"] if r.get("status") == "done"]
        data["summary"] = summarize(done)
        data["meta"]["judge_note"] = "判据修正过一次：abstain 题允许'说没有+附真实替代实现细节'，只有虚构具体答案才FAIL；用 --rejudge 对同一批答案重判"
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[rejudge] 已对同一批答案按修正判据重新判分")
        s = data["summary"]
        for label in ("agent", "naive"):
            print(f"  {label:<6} all={s[f'{label}_all']['correct']}/{s[f'{label}_all']['n']} "
                  f"abstain={s[f'{label}_abstain']['correct']}/{s[f'{label}_abstain']['n']}")
        return
    if args.limit:
        questions = questions[: args.limit]

    results = []
    loaded = {}
    if OUT.exists() and not args.fresh:
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))["results"]
            loaded = {r["id"]: r for r in prev}
        except Exception:
            loaded = {}

    for q in questions:
        qid = q["id"]
        if qid in loaded and loaded[qid].get("status") == "done":
            results.append(loaded[qid])
            print(f"[{qid}] 已有结果，跳过")
            continue

        print(f"\n[{qid}] ({q['type']}) {q['question']}")
        rec = {
            "id": qid,
            "type": q["type"],
            "question": q["question"],
            "answer_hint": q["answer_hint"],
            "status": "running",
        }
        try:
            ans_agent, trace = agent_answer(q["question"])
            ans_naive = naive_answer(q["question"])
            v_agent, why_agent = judge(q["question"], q["answer_hint"], q["type"], ans_agent)
            v_naive, why_naive = judge(q["question"], q["answer_hint"], q["type"], ans_naive)
            rec.update(
                status="done",
                agent_answer=ans_agent,
                naive_answer=ans_naive,
                agent_searches=len(trace),
                agent_trace=trace,
                agent_verdict=v_agent,
                agent_reason=why_agent,
                naive_verdict=v_naive,
                naive_reason=why_naive,
            )
            print(f"        agent={v_agent} (检索{len(trace)}次) | naive={v_naive}")
        except Exception as e:
            rec.update(status="error", error=f"{type(e).__name__}: {e}")
            print(f"        [ERROR] {e}")
        results.append(rec)
        save(results, questions)

    s = summarize(results)
    print("\n" + "=" * 70)
    print("答案层评测结果（正确率 = 答案覆盖评分要点的比例）")
    print("=" * 70)
    for label in ("agent", "naive"):
        parts = []
        for grp in ("all", "single", "cross", "abstain"):
            k = f"{label}_{grp}"
            if k in s:
                e = s[k]
                parts.append(f"{grp}={e['correct']}/{e['n']}({e['acc']:.0%})")
        print(f"  {label:<6} " + "  ".join(parts))
    print(f"  agent 平均检索次数 = {s.get('agent_avg_searches', 0)}")
    print(f"\n结果已存：{OUT}")


if __name__ == "__main__":
    main()
