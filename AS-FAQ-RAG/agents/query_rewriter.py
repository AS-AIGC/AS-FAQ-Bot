"""
② Query Rewriter（查詢改寫 / 分解）

- 簡單問題（is_complex=false）：直接用 Triage 輸出的 search_queries，不會走到這裡。
- 複合問題（is_complex=true）：額外一次 fast LLM 呼叫，把問題分解為子問題與檢索查詢。
- 第二輪之後：不再呼叫此 agent，直接採用 Sufficiency Agent 回饋的 suggested_queries。
"""

import logging
from typing import List, Tuple

from agents.prompts import QUERY_DECOMPOSE_PROMPT
from agents.schemas import TriageResult
from utils.llm_json import generate_json

logger = logging.getLogger(__name__)


class QueryRewriter:
    """複合問題分解 agent：使用 fast LLM 做一次 JSON 輸出呼叫"""

    def __init__(self, llm_service, max_fanout: int = 4):
        self.llm_service = llm_service
        self.max_fanout = max_fanout

    async def run(self, triage: TriageResult) -> Tuple[List[str], List[str]]:
        """
        分解複合問題

        Returns:
            (search_queries, sub_questions)：
            檢索查詢清單（上限 max_fanout）與子問題清單（供 Sufficiency 逐項檢查）。
            解析失敗時 fallback 回 Triage 的輸出（退化為 vanilla 行為）。
        """
        fallback = (triage.search_queries, [triage.standalone_query])

        prompt = QUERY_DECOMPOSE_PROMPT.format(
            standalone_query=triage.standalone_query,
            max_fanout=self.max_fanout,
        )
        parsed = await generate_json(
            self.llm_service,
            prompt,
            required_keys=["sub_questions"],
            fallback=None,
        )
        if parsed is None or not isinstance(parsed.get("sub_questions"), list):
            logger.warning("Query decompose JSON parse failed; using triage search_queries")
            return fallback

        sub_questions: List[str] = []
        per_sub_queries: List[List[str]] = []
        for item in parsed["sub_questions"][:self.max_fanout]:
            if not isinstance(item, dict):
                continue
            question = str(item.get("question") or "").strip()
            queries = [str(q).strip() for q in (item.get("queries") or []) if str(q).strip()]
            if not question and not queries:
                continue
            sub_questions.append(question or (queries[0] if queries else ""))
            per_sub_queries.append(queries or ([question] if question else []))

        if not sub_questions:
            return fallback

        # round-robin 取各子問題的查詢，確保每個子問題至少貢獻一個查詢，總量上限 max_fanout
        search_queries: List[str] = []
        round_idx = 0
        while len(search_queries) < self.max_fanout:
            added_this_round = False
            for queries in per_sub_queries:
                if round_idx < len(queries):
                    q = queries[round_idx]
                    if q not in search_queries:
                        search_queries.append(q)
                        added_this_round = True
                    if len(search_queries) >= self.max_fanout:
                        break
            if not added_this_round:
                break
            round_idx += 1

        if not search_queries:
            return fallback

        return search_queries, sub_questions
