from pathlib import Path
from langchain_text_splitters import RecursiveCharacterTextSplitter
from rank_bm25 import BM25Okapi

repo_path = Path(".")
allowed_suffix = {".py", ".md", ".txt"}

files = []
for p in repo_path.rglob("*"):
    if ".venv" in p.parts or p.name.startswith("."):
        continue
    if p.is_file() and p.suffix in allowed_suffix:
        files.append(p)

all_text = ""
for f in files:
    content = f.read_text(encoding="utf-8")
    all_text += "\n# file: " + str(f) + "\n" + content

splitter = RecursiveCharacterTextSplitter(
    chunk_size=500,
    chunk_overlap=50
)
chunks = splitter.split_text(all_text)

tokenized_corpus = [list(chunk) for chunk in chunks]
bm25 = BM25Okapi(tokenized_corpus)

query = "what does this script do"
tokenized_query = list(query)
top_chunks = bm25.get_top_n(tokenized_query, chunks, n=2)

print("chunks count:", len(chunks))
print("top result:")
print(top_chunks[0])