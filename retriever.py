
import re
from pathlib import Path
from rank_bm25 import BM25Okapi
from langchain_text_splitters import RecursiveCharacterTextSplitter

_CJK = re.compile(r"[\u4e00-\u9fff]")
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]+|[a-z_][a-z0-9_]*|\d+")
_ALLOWED = {".py", ".md", ".txt"}
_CHUNK_SIZE = 500
_CHUNK_OVERLAP = 50
_INFRA = {"retriever.py", "refusal.py", "memory.py"}


def tokenize(text: str, mode: str = "bigram") -> list[str]:
    if mode == "char":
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
        return self.bm25.get_scores(tokenize(query, self.mode))

    def search(self, query, k):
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
        idx, _ = self.search(query, n)
        return [self.chunks[i] for i in idx]
