from pathlib import Path
from retriever import Retriever, index_files

# 检索升级：与 ask.py / eval.py 共用同一份检索实现
chunks, sources = index_files(Path("."))
retriever = Retriever(chunks, mode="bigram", sources=sources)

query = "what does this script do"
top_chunks = retriever.top_n(query, n=2)

print("chunks count:", len(chunks))
print("top result:")
print(top_chunks[0])
