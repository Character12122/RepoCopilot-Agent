
import json
from collections import deque
from pathlib import Path

WINDOW = 2

DEFAULT_SESSION_FILE = "session_memory.json"


class ConversationMemory:

    def __init__(self, window=WINDOW):
        self.window = window
        self.recent = deque(maxlen=window)
        self.summary = ""
        self.turn_count = 0

    def add(self, question, answer, summarizer=None):
        self.turn_count += 1
        if len(self.recent) >= self.window:
            old_q, old_a = self.recent[0]
            if summarizer:
                try:
                    self.summary = summarizer(old_q, old_a, self.summary)
                except Exception:
                    self.summary = self._simple_summary(old_q, old_a)
            else:
                self.summary = self._simple_summary(old_q, old_a)
        self.recent.append((question, answer))

    @staticmethod
    def _simple_summary(q, a, old=""):
        a_one_line = " ".join(a.split())[:80]
        piece = f"问「{q[:40]}」答「{a_one_line}」"
        return (old + "；" + piece).strip("；")[-300:]

    def render(self):
        if not self.recent and not self.summary:
            return ""
        parts = []
        if self.summary:
            parts.append(f"更早的对话结论：{self.summary}")
        if self.recent:
            lines = []
            for i, (q, a) in enumerate(self.recent, 1):
                lines.append(f"  用户问：{q}\n  助手答：{a}")
            parts.append("最近的对话：\n" + "\n".join(lines))
        return "\n".join(parts)

    def clear(self):
        self.recent.clear()
        self.summary = ""
        self.turn_count = 0

    def to_dict(self):
        return {
            "summary": self.summary,
            "recent": list(self.recent),
            "turn_count": self.turn_count,
        }

    @classmethod
    def from_dict(cls, data):
        m = cls()
        m.summary = data.get("summary", "")
        m.recent = deque(
            [tuple(x) for x in data.get("recent", [])], maxlen=m.window
        )
        m.turn_count = data.get("turn_count", 0)
        return m

    def save(self, path=DEFAULT_SESSION_FILE):
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path=DEFAULT_SESSION_FILE):
        p = Path(path)
        if not p.exists():
            return cls()
        try:
            return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            return cls()
