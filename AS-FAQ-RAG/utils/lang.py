"""
規則式語言偵測（無 LLM 呼叫）

triage fallback 與未初始化訊息等不耗 LLM 的場景共用，
避免各處重複實作且回傳值不一致。
"""

import re

_CJK_RE = re.compile(r"[一-鿿]")


def detect_language_by_rule(text: str) -> str:
    """含 CJK 字元 → "zh-TW"，否則 "en" """
    return "zh-TW" if _CJK_RE.search(text) else "en"
