"""各视图只用于匹配，不写回聊天或用变换后的偏移切分原文。"""

import re
import unicodedata

SPACE = re.compile(r"[\s\u200b-\u200f\u2060\ufeff]+")
HIDDEN = re.compile(r"[\u200b-\u200f\u2060\ufeff]+")
SIGNS = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "‐": "-", "‑": "-"})


def normalize(text: str) -> str:
    """兼容原有中文词表、字数以外的空白处理和用户排除词。"""
    return SPACE.sub("", unicodedata.normalize("NFKC", text))


def words(text: str) -> str:
    """保留单词边界。兼容字母 ㅋ/ㅎ 会折叠成 ᄏ/ᄒ，规则也使用后一形式。"""
    visible = HIDDEN.sub("", unicodedata.normalize("NFKC", text))
    return " ".join(visible.translate(SIGNS).casefold().split())


def literal(text: str) -> str:
    """整句比较保留标点、组合表情和内部空格。"""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def valid_phrase(text: str) -> bool:
    return 2 <= len(text.strip()) <= 32 and all(
        unicodedata.category(c) not in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in text
    )
