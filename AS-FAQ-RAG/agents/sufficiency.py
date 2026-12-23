"""
④ Sufficient Context Agent（充分性判斷）——本次改善的核心

品管角色：檢視已檢索的 chunk 是否足以回答原始問題；
若不足，指出具體缺口並建議下一輪該搜什麼。
JSON 解析失敗 → 視為 sufficient=True（退化成 vanilla 行為）。
"""

import logging
from typing import List

from agents.prompts import SUFFICIENCY_PROMPT, format_numbered_chunks
from agents.schemas import RetrievedChunk, SufficiencyVerdict
from utils.llm_json import generate_json, parse_bool_field

logger = logging.getLogger(__name__)


class SufficiencyAgent:
    """充分性判斷 agent：使用 fast LLM 做一次 JSON 輸出呼叫"""

    def __init__(self, llm_service):
        self.llm_service = llm_service

    async def run(
        self,
        standalone_query: str,
        sub_questions: List[str],
        chunks: List[RetrievedChunk],
        used_queries: List[str],
    ) -> SufficiencyVerdict:
        numbered_chunks = format_numbered_chunks(chunks) or "（目前沒有檢索到任何資料）"
        prompt = SUFFICIENCY_PROMPT.format(
            standalone_query=standalone_query,
            sub_questions="、".join(sub_questions) if sub_questions else standalone_query,
            numbered_chunks=numbered_chunks,
            used_queries="、".join(used_queries) if used_queries else "（無）",
        )
        parsed = await generate_json(
            self.llm_service,
            prompt,
            required_keys=["sufficient"],
            fallback=None,
        )
        if parsed is None:
            logger.warning("Sufficiency JSON parse failed; treating as sufficient (vanilla behavior)")
            return SufficiencyVerdict(sufficient=True, fallback_used=True, reason="JSON 解析失敗，退化為 vanilla 行為")

        suggested_queries = []
        for q in parsed.get("suggested_queries") or []:
            q = str(q).strip()
            if q and q not in suggested_queries and q not in used_queries:
                suggested_queries.append(q)

        return SufficiencyVerdict(
            # 嚴格解析：字串 "false" 不可被 bool() 反轉成 True（會提前終止檢索迴圈）
            sufficient=parse_bool_field(parsed.get("sufficient"), default=True),
            answerable_sub_questions=[str(x) for x in parsed.get("answerable_sub_questions") or []],
            missing_information=[str(x) for x in parsed.get("missing_information") or []],
            suggested_queries=suggested_queries,
            reason=str(parsed.get("reason", "")),
        )
