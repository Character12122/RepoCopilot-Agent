"""
refusal.py —— 拒答判断模块（agent 的"知道自己不知道"能力）

【本轮核心增量：检索排序 ≠ 拒答判断，两个目标用两个信号】
  - 检索排序要"语义精度"：用 hybrid（bigram + 文件名），把正确文件顶到前面；
  - 拒答判断要"绝对区分度"：用 char 的 top1 分数。
  为什么不用 hybrid 分数做拒答？STEP1 评测发现 bigram 太"尖锐"，很多正常题
  top1 直接是 0，反而和"仓库里根本没答案"的拒答题混在一起（AUC 只有 0.732），
  而 char 分数 AUC 有 0.884。所以拒答单独用 char 信号，与检索解耦。

【阈值怎么定才严谨：留一交叉验证（LOOCV）】
  不拍脑袋定常数。每次留一道题，用其余题找最优阈值（最大化 Youden's J =
  拒答召回 - 误拒率），再判断留出的那道题。报出来的数字是"没见过的数据"上的
  表现，不是在背答案。校准好的阈值存进 threshold.json，线上 ask.py 直接读，
  保证评测和线上用同一个阈值。

【局限，如实写清】
  评测集只有 5 道拒答题，样本小；char 分数在部分正常题和拒答题上有重叠
  （例如 Q21 分数比一些正常题还高），会有漏拒或误拒。这是真实的权衡，
  不是 bug——下一步可以靠更好的拒答特征（如答案置信度）继续改进。
"""

from rank_bm25 import BM25Okapi


class RefusalJudge:
    def __init__(self, char_retriever):
        self.char = char_retriever

    def score(self, query):
        """拒答分数 = char 检索 top1 的 BM25 分。越低越该拒答。"""
        idx, scores = self.char.search(query, 1)
        return float(scores[idx[0]]) if idx else 0.0

    def should_refuse(self, query, threshold):
        return self.score(query) < threshold


def _best_threshold(scores, labels, max_fpr=0.10):
    """
    在"误拒率 ≤ max_fpr"约束下，找召回最高的阈值。score < t → 拒答。

    为什么不用 Youden's J：在 24 题小样本上 J 最大化会过拟合，选出的阈值把
    大量正常题误拒（实测误拒率 52%）。agent 拒答的正确目标是"宁可漏拒、不可
    误杀"——误拒会直接赶走用户，代价远高于漏拒。所以先卡死误拒率上限，
    再在这个安全区里尽量多拦拒答题。labels: 1=拒答题, 0=正常题。
    """
    cand = sorted(set(scores))
    if len(cand) == 1:
        return cand[0] - 1e-6
    mids = [(cand[i] + cand[i + 1]) / 2 for i in range(len(cand) - 1)]
    mids = [cand[0] - 1e-6] + mids + [cand[-1] + 1e-6]
    n_ab = sum(1 for l in labels if l == 1) or 1
    best_recall, best_t = -1.0, cand[0] - 1e-6  # 默认：不拒答（最安全）
    for t in mids:
        fp = sum(1 for s, l in zip(scores, labels) if l == 0 and s < t)
        tn = sum(1 for s, l in zip(scores, labels) if l == 0 and s >= t)
        fpr = fp / (fp + tn) if fp + tn else 0.0
        if fpr > max_fpr:  # 超过误拒红线，跳过
            continue
        tp = sum(1 for s, l in zip(scores, labels) if l == 1 and s < t)
        recall = tp / n_ab
        if recall > best_recall:
            best_recall, best_t = recall, t
    return best_t


def calibrate_threshold(judge, questions):
    """
    LOOCV 校准。questions: [{"question": str, "type": str}, ...]
    返回 (线上用的全量阈值, LOOCV 无偏指标 dict)。
    """
    scores = [judge.score(q["question"]) for q in questions]
    labels = [1 if q["type"] == "abstain" else 0 for q in questions]

    # LOOCV：逐题留出，用其余题定阈值，判断留出的题
    tp = fp = fn = tn = 0
    for i in range(len(questions)):
        tr_sc = scores[:i] + scores[i + 1:]
        tr_lb = labels[:i] + labels[i + 1:]
        t = _best_threshold(tr_sc, tr_lb)
        pred_refuse = scores[i] < t
        if labels[i] == 1:
            if pred_refuse:
                tp += 1
            else:
                fn += 1
        else:
            if pred_refuse:
                fp += 1
            else:
                tn += 1

    full_t = _best_threshold(scores, labels)
    metrics = {
        "tp": tp, "fn": fn, "fp": fp, "tn": tn,
        "abstain_recall": round(tp / (tp + fn), 3) if tp + fn else 0.0,
        "false_refuse_rate": round(fp / (fp + tn), 3) if fp + tn else 0.0,
        "precision": round(tp / (tp + fp), 3) if tp + fp else 0.0,
        "f1": round(2 * tp / (2 * tp + fp + fn), 3) if (2 * tp + fp + fn) else 0.0,
        "accuracy": round((tp + tn) / len(questions), 3),
        "method": "LOOCV, threshold caps false-refuse at 10% then maximizes recall",
    }
    return full_t, metrics
