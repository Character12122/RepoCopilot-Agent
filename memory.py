"""
memory.py —— 会话记忆：让 agent 记得"刚才聊了什么"

【为什么需要它】
ask.py 之前每轮问答都新建 messages，问完就忘。于是：
  · 用户问"检索怎么做的？" → agent 答了
  · 用户追问"它用了什么分词？" → "它"指什么？agent 不知道，检索词全错
这就是没有会话记忆的 agent——每轮都是"失忆重来"。

【两级记忆：为什么不全量塞进 messages】
如果把所有历史问答原样塞进 messages，token 会随轮数线性增长，聊几十轮就爆上下文、
烧钱还变慢。所以分两级：
  · 短期：最近 WINDOW 轮保留完整问答（细节清晰，指代消解靠它）
  · 长期：更早的轮次压成一句摘要（留住"聊过什么结论"，丢掉冗余细节）
这样 token 恒定，聊 100 轮和聊 3 轮的上下文长度一样。

【和查询改写的关系】
本模块只负责"存和取历史"；把"它/这个"这种指代词改写成自包含查询，在 ask.py 里做
（rewrite_query）。两者配合：memory 提供原材料，rewrite 消费原材料。
"""

import json
from collections import deque
from pathlib import Path

# 短期保留几轮完整问答。2 轮足够覆盖绝大多数指代追问，再多就是浪费 token。
WINDOW = 2

# 会话记忆落盘文件：跨会话持久化用。默认存在项目根目录，可自定义路径。
# 注意：这是"会话外记忆"的落地——之前 to_dict/from_dict 只是留了接口，没真正存盘。
DEFAULT_SESSION_FILE = "session_memory.json"


class ConversationMemory:
    """两级会话记忆：短期滑动窗口 + 长期摘要。"""

    def __init__(self, window=WINDOW):
        self.window = window
        self.recent = deque(maxlen=window)  # 最近 N 轮 (question, answer)
        self.summary = ""                    # 更早轮次的压缩摘要
        self.turn_count = 0                  # 总共聊了几轮

    def add(self, question, answer, summarizer=None):
        """
        加一轮问答。窗口满了就把"最老的一轮"挤出并压进摘要。
        summarizer: 可选的函数(old_q, old_a, old_summary) -> new_summary。
                    用 LLM 压缩；不传就用简单拼接（保底、零依赖）。
        """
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
        """保底摘要：截断拼一句，零依赖、不调 LLM。"""
        a_one_line = " ".join(a.split())[:80]
        piece = f"问「{q[:40]}」答「{a_one_line}」"
        return (old + "；" + piece).strip("；")[-300:]

    def render(self):
        """
        渲染成可注入 system prompt 的文本。结构固定，token 可控。
        返回空串表示没有历史（首轮）。
        """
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
        """清空记忆（用户输 clear 时调用）。"""
        self.recent.clear()
        self.summary = ""
        self.turn_count = 0

    def to_dict(self):
        """导出为可序列化结构，供跨会话保存。"""
        return {
            "summary": self.summary,
            "recent": list(self.recent),
            "turn_count": self.turn_count,
        }

    @classmethod
    def from_dict(cls, data):
        m = cls()
        m.summary = data.get("summary", "")
        # 老版本可能把 recent 存成 list of list，统一转成 (q, a) 元组，避免解包出错。
        m.recent = deque(
            [tuple(x) for x in data.get("recent", [])], maxlen=m.window
        )
        m.turn_count = data.get("turn_count", 0)
        return m

    # ---------- 跨会话持久化：会话外记忆真正落地 ----------
    def save(self, path=DEFAULT_SESSION_FILE):
        """把记忆写到磁盘。存的是渲染后的等价数据，下次 load 能无缝恢复。"""
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path=DEFAULT_SESSION_FILE):
        """
        从磁盘恢复记忆。三点容错：
          · 文件不存在（首次运行）-> 返回空记忆
          · 文件损坏 / 格式不对 -> 返回空记忆，不让程序崩
          · 兼容缺字段的老文件（from_dict 里已用 get 兜底）
        """
        p = Path(path)
        if not p.exists():
            return cls()
        try:
            return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            return cls()
