
from rank_bm25 import BM25Okapi


class RefusalJudge:
    def __init__(self, char_retriever):
        self.char = char_retriever

    def score(self, query):
        idx, scores = self.char.search(query, 1)
        return float(scores[idx[0]]) if idx else 0.0

    def should_refuse(self, query, threshold):
        return self.score(query) < threshold


def _best_threshold(scores, labels, max_fpr=0.10):
    cand = sorted(set(scores))
    if len(cand) == 1:
        return cand[0] - 1e-6
    mids = [(cand[i] + cand[i + 1]) / 2 for i in range(len(cand) - 1)]
    mids = [cand[0] - 1e-6] + mids + [cand[-1] + 1e-6]
    n_ab = sum(1 for l in labels if l == 1) or 1
    best_recall, best_t = -1.0, cand[0] - 1e-6
    for t in mids:
        fp = sum(1 for s, l in zip(scores, labels) if l == 0 and s < t)
        tn = sum(1 for s, l in zip(scores, labels) if l == 0 and s >= t)
        fpr = fp / (fp + tn) if fp + tn else 0.0
        if fpr > max_fpr:
            continue
        tp = sum(1 for s, l in zip(scores, labels) if l == 1 and s < t)
        recall = tp / n_ab
        if recall > best_recall:
            best_recall, best_t = recall, t
    return best_t


def calibrate_threshold(judge, questions):
    scores = [judge.score(q["question"]) for q in questions]
    labels = [1 if q["type"] == "abstain" else 0 for q in questions]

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
