import os
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI
from langchain_text_splitters import RecursiveCharacterTextSplitter
from rank_bm25 import BM25Okapi

load_dotenv()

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

client = OpenAI(
    api_key=os.environ.get("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com"
)

messages = [
    {
        "role": "system",
        "content": "Answer based only on the provided code context. Explain briefly."
    }
]

while True:
    question = input("\nAsk (type exit to quit): ")
    if question == "exit":
        break

    tokenized_query = list(question)
    top_chunks = bm25.get_top_n(tokenized_query, chunks, n=8)
    context = "\n\n".join(top_chunks)

    messages.append(
        {
            "role": "user",
            "content": "Context:\n" + context + "\n\nQuestion: " + question
        }
    )

    response = client.chat.completions.create(
        model="deepseek-flash",
        messages=messages,
        stream=False
    )

    answer = response.choices[0].message.content
    print(answer)
    messages.append({"role": "assistant", "content": answer})