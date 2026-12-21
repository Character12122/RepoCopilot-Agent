import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "target"))

from retriever import tokenize
from memory import ConversationMemory


def test_char_tokenize_splits_each_character():
    assert tokenize("abc", "char") == ["a", "b", "c"]


def test_bigram_tokenize_splits_cjk():
    assert tokenize("检索系统", "bigram") == ["检索", "索系", "系统"]


def test_memory_restore_keeps_tuple():
    m = ConversationMemory()
    m.add("q", "a")
    restored = ConversationMemory.from_dict(m.to_dict())
    assert isinstance(restored.recent[0], tuple)
