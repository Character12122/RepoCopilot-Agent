"""Build the buggy target copies from the clean repo files."""
from pathlib import Path

LAB = Path(__file__).resolve().parent
MAIN = LAB.parent
TGT = LAB / "target"
TGT.mkdir(parents=True, exist_ok=True)

src = (MAIN / "retriever.py").read_text(encoding="utf-8")
a_old = '    if mode == "char":\n        return list(text)'
b_old = "                    out.extend(seg[i : i + 2] for i in range(len(seg) - 1))"
assert a_old in src and b_old in src, "source drifted, check markers"
bug = src.replace(a_old, '    if mode == "char":\n        return [text]', 1)
bug = bug.replace(b_old, "                    out.append(seg)", 1)
(TGT / "retriever.py").write_text(bug, encoding="utf-8")

src = (MAIN / "memory.py").read_text(encoding="utf-8")
c_old = '            [tuple(x) for x in data.get("recent", [])], maxlen=m.window'
assert c_old in src, "source drifted, check marker"
bug = src.replace(c_old, '            [list(x) for x in data.get("recent", [])], maxlen=m.window', 1)
(TGT / "memory.py").write_text(bug, encoding="utf-8")

print("targets written with 3 injected bugs")
