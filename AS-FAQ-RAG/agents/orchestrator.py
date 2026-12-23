"""
Orchestrator（流程控制狀態機）

刻意不用 LLM：流程分支是固定的、可測試的。

流程：
① Triage（fast LLM）→ chitchat / out_of_scope 短路直接回覆
② Query Rewriter（僅 is_complex 時 +1 次 fast LLM）
③ Retriever 扇出檢索（無 LLM）
④ Sufficiency（fast LLM）→ 不足且未達上限 → 以 suggested_queries 回到 ③
⑤ Synthesizer（主 LLM）→ 附引用編號的 grounded 答案

迴圈三重終止條件：輪數上限（MAX_RETRIEVAL_ITERATIONS）、
suggested_queries 去重後為空、新一輪沒有檢索到任何新 chunk。
"""

import json
import logging
from dataclasses import asdict
from typing import Dict, List

from agents.query_rewriter import QueryRewriter
from agents.retriever import AgenticRetriever
from agents.schemas import (
    AgenticResult,
    AgenticTrace,
    IterationRecord,
    RetrievedChunk,
    SufficiencyVerdict,
    TriageResult,
)
from agents.sufficiency import SufficiencyAgent
from agents.synthesizer import CitationStreamRewriter, Synthesizer, finalize_streamed_answer
from agents.triage import TriageAgent
from utils.respond import CONFIG, HYDE_STATUS_MESSAGES, run_retrieval

logger = logging.getLogger(__name__)

# meta 意圖的歷史視窗上限倍率：meta 需要比 MAX_HISTORY_ROUND 更長的視窗
# 才能回答「我之前問了哪些問題」，但仍以 MAX_HISTORY_ROUND 的倍數設上限，
# 防止 client 送無上限 history 灌爆 prompt（token 成本放大）
_META_HISTORY_MULTIPLIER = 10


def _status_event(key: str) -> dict:
    """組出與 vanilla 路徑相同格式的雙語 SSE status 事件"""
    msgs = HYDE_STATUS_MESSAGES.get(key, {})
    return {"type": "status", "zh": msgs.get("zh", ""), "en": msgs.get("en", "")}


class AgenticOrchestrator:
    """Agentic RAG 流程控制：協調各 agent，控制迭代迴圈"""

    def __init__(self, llm_service, fast_llm_service, qa_system):
        """
        Args:
            llm_service: 主 LLM（synthesis 用）
            fast_llm_service: 快速 LLM（triage / rewrite / sufficiency 用）
            qa_system: SearchQASystem 實例（共用向量庫、embedding model、reranker）
        """
        self.qa = qa_system
        self.main_llm = llm_service
        self.fast_llm = fast_llm_service
        self.triage_agent = TriageAgent(fast_llm_service)
        self.rewriter = QueryRewriter(fast_llm_service, max_fanout=CONFIG["MAX_FANOUT_QUERIES"])
        self.retriever = AgenticRetriever(qa_system)
        self.sufficiency_agent = SufficiencyAgent(fast_llm_service)
        self.synthesizer = Synthesizer(llm_service)

    # ---- 共用小工具 ----

    def _category_list(self) -> List[str]:
        """從載入資料動態取得 distinct categories（保持出現順序）"""
        categories = []
        for row in self.qa._db.data:
            category = (row.get("category") or "").strip()
            if category and category not in categories:
                categories.append(category)
        return categories

    @staticmethod
    def _add_tokens(total: Dict[str, int], llm_service) -> None:
        """把該 service 最後一次 LLM 呼叫的 token 累加到 total"""
        usage = getattr(llm_service, "last_token_usage", {}) or {}
        total["input_tokens"] += usage.get("input_tokens", 0)
        total["output_tokens"] += usage.get("output_tokens", 0)

    @staticmethod
    def _tail(items: List[Dict], n: int) -> List[Dict]:
        """取最後 n 筆；n<=0 時回傳空清單（避免 items[-0:] 退化成回傳全部）"""
        return items[-n:] if n > 0 else []

    @classmethod
    def _history_slice(cls, chat_history: List[Dict]) -> List[Dict]:
        return cls._tail(chat_history, CONFIG["MAX_HISTORY_ROUND"])

    @classmethod
    def _meta_history_slice(cls, chat_history: List[Dict]) -> List[Dict]:
        """meta 意圖的較長歷史視窗：MAX_HISTORY_ROUND 的 10 倍為上限"""
        return cls._tail(chat_history, CONFIG["MAX_HISTORY_ROUND"] * _META_HISTORY_MULTIPLIER)

    @staticmethod
    def _log_trace(trace: AgenticTrace, meta: dict) -> None:
        """結構化 trace log（JSON lines），供事後稽核與評估集收集"""
        try:
            record = {"meta": meta, "trace": asdict(trace)}
            logger.info("AGENTIC_TRACE %s", json.dumps(record, ensure_ascii=False, default=str))
        except Exception as e:
            logger.warning(f"Failed to log agentic trace: {e}")

    @staticmethod
    def _build_meta(triage: TriageResult, trace: AgenticTrace, verdict, llm_calls: int) -> dict:
        return {
            "agentic": True,
            "intent": triage.intent,
            "categories": triage.categories,
            "iterations": len(trace.iterations),
            "sufficient": verdict.sufficient if verdict else None,
            "llm_calls": llm_calls,
        }

    @staticmethod
    def _normalize_queries(queries: List[str], used_queries: List[str]) -> List[str]:
        """去空白、去重、排除已用過的查詢，並截斷到單輪實際搜尋上限"""
        normalized: List[str] = []
        for q in queries:
            q = (q or "").strip()
            if q and q not in normalized and q not in used_queries:
                normalized.append(q)
        return normalized[:CONFIG["MAX_FANOUT_QUERIES"]]

    # ---- 檢索迭代迴圈（run / run_stream 共用）----

    async def _prepare_queries(self, triage: TriageResult, token_usage: dict) -> tuple:
        """
        決定第一輪檢索查詢：簡單問題用 triage 輸出（不額外呼叫 LLM），
        複合問題多一次 rewrite fast LLM 呼叫

        Returns:
            (queries, sub_questions, llm_calls)
        """
        llm_calls = 0
        sub_questions = [triage.standalone_query]
        queries = triage.search_queries
        if triage.is_complex:
            queries, sub_questions = await self.rewriter.run(triage)
            self._add_tokens(token_usage, self.fast_llm)
            llm_calls += 1
        return queries, sub_questions, llm_calls

    async def _retrieval_loop(self, triage, sub_questions, initial_queries, token_usage, trace):
        """
        檢索 ↔ 充分性判斷迭代迴圈（async generator，run / run_stream 共用）

        Yields:
            {"event": "status", "key": ...}   — 階段狀態（run_stream 轉為 SSE 事件，run 忽略）
            {"event": "result", "chunks": [...], "verdict": ..., "llm_calls": n} — 最後一筆
        """
        max_iterations = max(1, CONFIG["MAX_RETRIEVAL_ITERATIONS"])
        chunks: List[RetrievedChunk] = []
        chunk_ids: set = set()
        used_queries: List[str] = []
        queries = list(initial_queries)
        verdict = None
        llm_calls = 0

        for iteration in range(max_iterations):
            # chunk 預算已滿：再檢索也放不進 prompt，直接進 Synthesis
            if len(chunks) >= CONFIG["MAX_CONTEXT_CHUNKS"]:
                break

            # 正規化 + 去重 + 截斷到實際會被搜尋的數量，used_queries 才不會記入沒搜過的查詢
            queries = self._normalize_queries(queries, used_queries)
            if not queries:
                break

            yield {"event": "status", "key": "searching" if iteration == 0 else "searching_more"}
            # fanout 為 CPU-bound（encode / index.search / reranker.predict）同步運算，
            # 經全行程共用的 CPU 閘門移到工作執行緒（見 utils/respond.py 的
            # run_retrieval）：不卡 event loop，也不會跟其他檢索同時呼叫共用模型。
            # fanout 入口自行取 _db 快照，執行期間的原子抽換不影響本次一致性（見 design D2）。
            new_chunks = await run_retrieval(
                self.retriever.fanout,
                queries,
                triage.categories,
                rerank_query=triage.standalone_query,
                exclude_ids=frozenset(chunk_ids),
            )
            # 進入 prompt 的 chunk 總量硬上限（跨輪共用預算）
            budget = CONFIG["MAX_CONTEXT_CHUNKS"] - len(chunks)
            new_chunks = new_chunks[:max(0, budget)]

            used_queries.extend(queries)
            chunks.extend(new_chunks)
            chunk_ids.update(c.doc_id for c in new_chunks)
            trace.iterations.append(IterationRecord(queries=list(queries), added_count=len(new_chunks)))

            yield {"event": "status", "key": "checking_sufficiency"}
            verdict = await self.sufficiency_agent.run(
                triage.standalone_query, sub_questions, chunks, used_queries,
            )
            self._add_tokens(token_usage, self.fast_llm)
            llm_calls += 1
            trace.verdicts.append(verdict)

            if verdict.sufficient:
                break
            if not verdict.suggested_queries:
                break
            # 新一輪（非首輪）完全沒撈到新 chunk → 防止空轉，直接進 Synthesis；
            # 首輪 0 chunk（全被 threshold 過濾）仍給第二輪機會用新查詢補救
            if iteration > 0 and not new_chunks:
                break
            queries = verdict.suggested_queries

        if verdict is None:
            verdict = SufficiencyVerdict(sufficient=True, reason="未執行檢索（無可用查詢）")
            trace.verdicts.append(verdict)

        yield {"event": "result", "chunks": chunks, "verdict": verdict, "llm_calls": llm_calls}

    # ---- 非串流主流程 ----

    async def run(self, query: str, chat_history: List[Dict]) -> AgenticResult:
        """非串流版本（/ask 端點用），介面行為對齊 vanilla search_and_answer"""
        token_usage = {"input_tokens": 0, "output_tokens": 0}
        trace = AgenticTrace(original_query=query)
        llm_calls = 0
        history = self._history_slice(chat_history)

        # ① Triage（fast LLM 呼叫 #1：語言偵測 + 意圖 + 路由 + 脈絡改寫）
        triage = await self.triage_agent.run(query, history, self._category_list())
        self._add_tokens(token_usage, self.fast_llm)
        llm_calls += 1
        trace.triage = triage

        # meta / chitchat / out_of_scope 短路：跳過整個檢索流程。
        # meta（詢問對話本身，如「我之前問了哪些問題」）使用較長的歷史視窗
        # （MAX_HISTORY_ROUND 的 10 倍上限，防止無上限 history 灌爆 prompt）
        if triage.intent != "faq":
            reply_history = self._meta_history_slice(chat_history) if triage.intent == "meta" else history
            answer = await self.synthesizer.direct_reply(query, triage, reply_history)
            self._add_tokens(token_usage, self.main_llm)
            llm_calls += 1
            chat_history.append({"User": query, "Assistant": answer})
            meta = self._build_meta(triage, trace, None, llm_calls)
            self._log_trace(trace, meta)
            return AgenticResult(answer=answer, sources=[], token_usage=token_usage, meta=meta, trace=trace)

        # ② Query Rewriter（僅複合問題）
        queries, sub_questions, calls = await self._prepare_queries(triage, token_usage)
        llm_calls += calls

        # ③④ 檢索 ↔ 充分性判斷迴圈（忽略 status 事件）
        chunks, verdict = [], None
        async for event in self._retrieval_loop(triage, sub_questions, queries, token_usage, trace):
            if event["event"] == "result":
                chunks, verdict = event["chunks"], event["verdict"]
                llm_calls += event["llm_calls"]

        # ⑤ Synthesis（主 LLM）
        answer, sources = await self.synthesizer.run(triage, chunks, verdict, history)
        self._add_tokens(token_usage, self.main_llm)
        llm_calls += 1

        chat_history.append({"User": query, "Assistant": answer})
        meta = self._build_meta(triage, trace, verdict, llm_calls)
        self._log_trace(trace, meta)
        return AgenticResult(answer=answer, sources=sources, token_usage=token_usage, meta=meta, trace=trace)

    # ---- 串流主流程 ----

    async def run_stream(self, query: str, chat_history: List[Dict]):
        """
        串流版本（/ask/stream 端點用）。

        Yields:
            與 vanilla search_and_answer_stream 相同格式的事件 dict
            （status / sources / chunk / done），done 事件額外附 sources（實際引用項）與 meta。
        """
        token_usage = {"input_tokens": 0, "output_tokens": 0}
        trace = AgenticTrace(original_query=query)
        llm_calls = 0
        history = self._history_slice(chat_history)

        # ① Triage
        yield _status_event("analyzing")
        triage = await self.triage_agent.run(query, history, self._category_list())
        self._add_tokens(token_usage, self.fast_llm)
        llm_calls += 1
        trace.triage = triage

        # meta / chitchat / out_of_scope 短路：跳過整個檢索流程。
        # meta（詢問對話本身）使用較長的歷史視窗（MAX_HISTORY_ROUND 的 10 倍上限）
        if triage.intent != "faq":
            reply_history = self._meta_history_slice(chat_history) if triage.intent == "meta" else history
            yield {"type": "sources", "content": []}
            yield _status_event("generating")
            answer = ""
            async for text in self.synthesizer.direct_reply_stream(query, triage, reply_history):
                answer += text
                yield {"type": "chunk", "content": text}
            self._add_tokens(token_usage, self.main_llm)
            llm_calls += 1
            chat_history.append({"User": query, "Assistant": answer})
            meta = self._build_meta(triage, trace, None, llm_calls)
            self._log_trace(trace, meta)
            yield {
                "type": "done", "answer": answer, "chat_history": chat_history,
                "token_usage": token_usage, "sources": [], "meta": meta,
            }
            return

        # ② Query Rewriter（僅複合問題）
        queries, sub_questions, calls = await self._prepare_queries(triage, token_usage)
        llm_calls += calls

        # ③④ 檢索 ↔ 充分性判斷迴圈（status 事件即時轉發）
        chunks, verdict = [], None
        async for event in self._retrieval_loop(triage, sub_questions, queries, token_usage, trace):
            if event["event"] == "status":
                yield _status_event(event["key"])
            elif event["event"] == "result":
                chunks, verdict = event["chunks"], event["verdict"]
                llm_calls += event["llm_calls"]

        # 回傳來源資料（全部進入 prompt 的 chunk，與 vanilla 行為一致；
        # done 事件另附實際被引用的 sources）
        yield {"type": "sources", "content": [c.to_legacy_source() for c in chunks]}

        if not chunks:
            yield _status_event("no_results")

        # ⑤ Synthesis（主 LLM 串流）：引用編號經 CitationStreamRewriter 即時重編，
        # 使用者從一開始就只看到 [1] 起跳的編號，無 done 重新渲染的閃動
        yield _status_event("generating")
        prompt, presented_chunks = self.synthesizer.build_prompt(triage, chunks, verdict, history)
        rewriter = CitationStreamRewriter(len(presented_chunks))
        answer = ""
        async for text in self.main_llm.generate_response_stream(prompt):
            emitted = rewriter.feed(text)
            if emitted:
                answer += emitted
                yield {"type": "chunk", "content": emitted}
        tail = rewriter.flush()
        if tail:
            answer += tail
            yield {"type": "chunk", "content": tail}
        self._add_tokens(token_usage, self.main_llm)
        llm_calls += 1

        # 後處理：參考資料 footer 與實際引用的 sources（正文已即時重編，不需再改寫）
        cited_sources, footer = finalize_streamed_answer(rewriter, presented_chunks, triage.is_chinese)
        if footer:
            answer += footer
            yield {"type": "chunk", "content": footer}
        chat_history.append({"User": query, "Assistant": answer})
        meta = self._build_meta(triage, trace, verdict, llm_calls)
        self._log_trace(trace, meta)
        yield {
            "type": "done", "answer": answer, "chat_history": chat_history,
            "token_usage": token_usage, "sources": cited_sources, "meta": meta,
        }
