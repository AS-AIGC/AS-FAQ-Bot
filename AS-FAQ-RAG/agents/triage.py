"""
① Triage Agent（分診）

把現有的 detect_language() LLM 呼叫升級為一次呼叫同時輸出：
語言偵測 + 意圖分類 + 單位（category）路由 + 對話脈絡改寫成獨立問題，
淨增加延遲 ≈ 0。
"""

import logging
from typing import Dict, List

from agents.prompts import TRIAGE_PROMPT, format_chat_history
from agents.schemas import TriageResult
from utils.lang import detect_language_by_rule
from utils.llm_json import generate_json, parse_bool_field

logger = logging.getLogger(__name__)

_VALID_INTENTS = {"faq", "meta", "chitchat", "out_of_scope"}


def fallback_triage(query: str) -> TriageResult:
    """任何 agent 失效都必須退化成現行 vanilla 行為，不能讓請求失敗"""
    return TriageResult(
        language=detect_language_by_rule(query),
        intent="faq",
        standalone_query=query,
        categories=[],
        search_queries=[query],
        is_complex=False,
        fallback_used=True,
    )


class TriageAgent:
    """分診 agent：使用 fast LLM 做一次 JSON 輸出呼叫"""

    def __init__(self, llm_service):
        self.llm_service = llm_service

    async def run(self, query: str, chat_history: List[Dict], category_list: List[str]) -> TriageResult:
        prompt = TRIAGE_PROMPT.format(
            previous_chat=format_chat_history(chat_history) or "（無）",
            query=query,
            category_list="、".join(category_list) if category_list else "（無）",
        )
        parsed = await generate_json(
            self.llm_service,
            prompt,
            required_keys=["language", "intent", "standalone_query"],
            fallback=None,
        )
        if parsed is None:
            logger.warning("Triage JSON parse failed; falling back to vanilla behavior")
            return fallback_triage(query)
        return self._sanitize(parsed, query, category_list)

    def _sanitize(self, parsed: dict, query: str, category_list: List[str]) -> TriageResult:
        """逐欄位驗證 LLM 輸出，不合法的值以安全預設取代"""
        language_raw = str(parsed.get("language", "")).strip().lower()
        if language_raw.startswith("zh") or "中文" in language_raw:
            language = "zh-TW"
        elif language_raw.startswith("en"):
            language = "en"
        else:
            language = detect_language_by_rule(query)

        intent = str(parsed.get("intent", "")).strip().lower()
        if intent not in _VALID_INTENTS:
            intent = "faq"

        standalone_query = str(parsed.get("standalone_query") or "").strip() or query

        raw_categories = parsed.get("categories") or []
        valid_categories = set(category_list)
        categories = [
            c for c in raw_categories
            if isinstance(c, str) and c in valid_categories
        ][:3]

        raw_queries = parsed.get("search_queries") or []
        search_queries = []
        for q in raw_queries:
            q = str(q).strip()
            if q and q not in search_queries:
                search_queries.append(q)
        if not search_queries:
            search_queries = [standalone_query]

        return TriageResult(
            language=language,
            intent=intent,
            standalone_query=standalone_query,
            categories=categories,
            search_queries=search_queries,
            is_complex=parse_bool_field(parsed.get("is_complex"), default=False),
        )
