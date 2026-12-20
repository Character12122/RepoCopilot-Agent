"""
共享检索模块 —— 把"建索引 + 分词 + BM25"封装成可复用组件。

为什么单独成模块：
  ask.py（真实问答）和 eval.py（评测）必须用完全相同的检索逻辑，
  否则"评测报告里的数字"和"线上真正跑的效果"不是一回事，增量就不可信。
  共用这一份实现，评测才有意义。

三种分词/检索模式（mode）：
  char   逐字符（原项目基线做法）——中文按单字匹配，词序信息丢失，
         中文字多的文档会"占便宜"，与语义无关。保留它只为公平对比。
  bigram 中文二元组 + 英文整词（本轮核心升级，零依赖，不需要 jieba）
         "交互问答" -> ["交互","互问","问答"]，保留相邻两字共现，
         既能区分词组，又不需要外部分词库。
  hybrid bigram BM25 + 文件名信号融合（两路信号）
         检索分 = 0.65×归一化的bigram BM25 + 0.35×查询词在文件名上的覆盖。
         直接针对基线暴露的"README 因字多被误召回"问题：问"README 里…"时
         文件名本身就成为强信号。

index_files 里刻意排除 retriever.py 自身：它是检索基础设施，不是"被检索的知识"，
放进索引会自我污染（例如问"分词怎么做"时命中自己的注释）。ask.py / eval.py 共用此规则。
"""

import re
from pathlib import Path
from rank_bm25 import BM25Okapi
from langchain_text_splitters import RecursiveCharacterTextSplitter

_CJK = re.compile(r"[\u4e00-\u9fff]")
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]+|[a-z_][a-z0-9_]*|\d+")
_ALLOWED = {".py", ".md", ".txt"}
_CHUNK_SIZE = 500
_CHUNK_OVERLAP = 50
# 基础设施文件（retriever.py / refusal.py）：它们是"实现检索的代码"，不是"被检索的知识"。
# 两难与解法：
#   - 问答检索需要它们：面试官会问"切块参数多少""拒答怎么实现"，排除后 agent 会答"代码库里没有"。
#   - 拒答判断不能要它们：它们含大量中文注释（"测试""向量库""评测"），会把拒答题分数抬高，
#     让"该拒答的问题"混进正常题里（实测拒答召回从 60% 崩到 0%）。
# 解法 = 同一份代码、两种语料：index_files(exclude_infra=False) 给问答用（全量）；
# index_files(exclude_infra=True) 给拒答/检索评测用（干净）。各自一致，互不污染。
_INFRA = {"retriever.py", "refusal.py", "memory.py"}


def tokenize(text: str, mode: str = "bigram") -> list[str]:
    """把一段文本切成 token 列表。"""
    if mode == "char":
        # 严格复现原基线：不小写、逐字符
        return list(text)
    if mode in ("bigram", "hybrid"):
        text = text.lower()
        out: list[str] = []
        for seg in _TOKEN_RE.findall(text):
            if _CJK.match(seg):
                if len(seg) == 1:
                    out.append(seg)
                else:
                    out.extend(seg[i : i + 2] for i in range(len(seg) - 1))
            else:
                out.append(seg)
        return out
    raise ValueError(f"unknown mode: {mode}")


def index_files(repo, allowed=None, chunk_size=None, overlap=None, exclude_infra=False):
    """
    逐文件切块，返回 (chunks, sources)。
    exclude_infra=False（默认）：全量语料，给问答检索用，能答"项目自身实现"的问题。
    exclude_infra=True：排除基础设施文件的注释，给拒答判断/检索评测用，避免污染分数。
    """
    repo = Path(repo)
    allowed = allowed or _ALLOWED
    chunk_size = chunk_size or _CHUNK_SIZE
    overlap = overlap if overlap is not None else _CHUNK_OVERLAP
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size, chunk_overlap=overlap
    )
    chunks, sources = [], []
    for p in sorted(repo.rglob("*")):
        if ".venv" in p.parts or any(part.startswith(".") for part in p.parts):
            continue
        if exclude_infra and p.name in _INFRA:
            continue
        if p.is_file() and p.suffix in allowed:
            try:
                content = p.read_text(encoding="utf-8")
            except Exception:
                continue
            for c in splitter.split_text(content):
                chunks.append(c)
                sources.append(str(p.relative_to(repo)).replace("\\", "/"))
    return chunks, sources


class Retriever:
    def __init__(self, chunks, mode: str = "bigram", sources=None):
        self.chunks = list(chunks)
        self.mode = mode
        self.sources = list(sources) if sources is not None else [""] * len(self.chunks)
        self.corpus = [tokenize(c, mode) for c in self.chunks]
        self.bm25 = BM25Okapi(self.corpus)
        self.file_tokens = [
            set(tokenize(Path(s).stem, "bigram")) for s in self.sources
        ]

    def scores(self, query):
        """返回每个 chunk 的 BM25 原始分数（用于分数分析）。"""
        return self.bm25.get_scores(tokenize(query, self.mode))

    def search(self, query, k):
        """
        返回 (按最终顺序的 chunk 下标, 原始 BM25 分数数组)。
        hybrid 模式在 BM25 分数上融合文件名信号后重排。
        """
        scores = self.scores(query)
        n = len(scores)
        if n == 0:
            return [], scores

        if self.mode == "hybrid":
            max_s = float(max(scores)) or 1.0
            q_tok = set(tokenize(query, "bigram"))

            def fused(i):
                f_cov = (
                    len(q_tok & self.file_tokens[i]) / len(q_tok) if q_tok else 0.0
                )
                return 0.65 * (float(scores[i]) / max_s) + 0.35 * f_cov

            order = sorted(range(n), key=fused, reverse=True)
            return order[:k], scores

        order = sorted(range(n), key=lambda i: scores[i], reverse=True)
        return order[:k], scores

    def top_n(self, query, n):
        """兼容 ask.py 原来的 get_top_n 用法：直接返回 chunk 文本。"""
        idx, _ = self.search(query, n)
        return [self.chunks[i] for i in idx]
