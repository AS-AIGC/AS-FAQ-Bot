"""
Agentic RAG agents 單元測試

涵蓋：JSON 解析 fallback、各 agent 的輸出驗證與退化行為、
引用抽取、orchestrator 迴圈終止條件、chitchat 短路、SearchQASystem 委派。
"""

import asyncio
import threading
import numpy as np
import pytest
from unittest.mock import patch, MagicMock, AsyncMock

from agents.schemas import (
    AgenticResult,
    RetrievedChunk,
    SufficiencyVerdict,
    TriageResult,
)
from agents.retriever import AgenticRetriever
from agents.triage import TriageAgent, fallback_triage, detect_language_by_rule
from agents.query_rewriter import QueryRewriter
from agents.sufficiency import SufficiencyAgent
from agents.synthesizer import (
    CitationStreamRewriter,
    Synthesizer,
    extract_citation_numbers,
    finalize_answer,
    finalize_streamed_answer,
    renumber_citations,
)
from agents.orchestrator import AgenticOrchestrator
from utils.llm_json import parse_json_response, generate_json, parse_bool_field
from utils.respond import CONFIG


def make_llm(responses):
    """建立回傳指定回應序列的 mock LLMService"""
    mock = MagicMock()
    if isinstance(responses, list):
        mock.generate_response = AsyncMock(side_effect=responses)
    else:
        mock.generate_response = AsyncMock(return_value=responses)
    mock.last_token_usage = {"input_tokens": 1, "output_tokens": 2}
    return mock


def make_chunk(doc_id, title="標題", contact="王小姐 1234"):
    return RetrievedChunk(
        doc_id=doc_id, title=f"{title}{doc_id}", context=f"內容{doc_id}",
        url=f"http://example.com/{doc_id}", category="資訊服務", contact=contact,
    )


def make_llm_usage_seq(steps, initial_usage=None):
    """建立每次呼叫都改寫 last_token_usage 的 mock LLMService。

    steps: list of (response_or_Exception, usage_dict)。模擬真實 generate_response
    的契約——進入時重置、有 usage 才寫（usage={0,0} 代表該次 429/無 usage）：
    每次呼叫先把 last_token_usage 設為該次 usage，再回傳 response 或 raise。
    initial_usage: 呼叫前的殘留值（模擬前一個共用 singleton 的操作遺留）。
    """
    mock = MagicMock()
    seq = iter(steps)

    def _call(prompt):
        resp, usage = next(seq)
        mock.last_token_usage = dict(usage)
        if isinstance(resp, Exception):
            raise resp
        return resp

    mock.generate_response = AsyncMock(side_effect=_call)
    mock.last_token_usage = dict(initial_usage or {"input_tokens": 0, "output_tokens": 0})
    return mock


# ---------- utils/llm_json ----------

class TestParseJsonResponse:

    def test_plain_json(self):
        assert parse_json_response('{"a": 1}') == {"a": 1}

    def test_code_fence(self):
        text = '```json\n{"a": 1}\n```'
        assert parse_json_response(text) == {"a": 1}

    def test_code_fence_without_lang(self):
        text = '```\n{"a": 1}\n```'
        assert parse_json_response(text) == {"a": 1}

    def test_surrounding_noise(self):
        text = '好的，以下是結果：\n{"a": 1}\n以上。'
        assert parse_json_response(text) == {"a": 1}

    def test_invalid_json_returns_none(self):
        assert parse_json_response("這不是 JSON") is None

    def test_non_dict_returns_none(self):
        assert parse_json_response('[1, 2, 3]') is None

    def test_empty_returns_none(self):
        assert parse_json_response("") is None
        assert parse_json_response(None) is None


class TestGenerateJson:

    @pytest.mark.asyncio
    async def test_success_first_try(self):
        llm = make_llm('{"key": "value"}')
        result = await generate_json(llm, "prompt", required_keys=["key"])
        assert result == {"key": "value"}
        assert llm.generate_response.await_count == 1

    @pytest.mark.asyncio
    async def test_retry_then_success(self):
        llm = make_llm(["不是 JSON", '{"key": "value"}'])
        result = await generate_json(llm, "prompt", required_keys=["key"], retries=1)
        assert result == {"key": "value"}
        assert llm.generate_response.await_count == 2

    @pytest.mark.asyncio
    async def test_all_failed_returns_fallback(self):
        llm = make_llm(["bad", "bad"])
        result = await generate_json(llm, "prompt", retries=1, fallback={"x": 1})
        assert result == {"x": 1}

    @pytest.mark.asyncio
    async def test_missing_required_keys_returns_fallback(self):
        llm = make_llm(['{"other": 1}', '{"other": 2}'])
        result = await generate_json(llm, "prompt", required_keys=["key"], retries=1, fallback=None)
        assert result is None

    @pytest.mark.asyncio
    async def test_llm_exception_returns_fallback(self):
        llm = MagicMock()
        llm.generate_response = AsyncMock(side_effect=Exception("boom"))
        result = await generate_json(llm, "prompt", retries=1, fallback={"safe": True})
        assert result == {"safe": True}

    # ---- token 計量：retry 累計（#1）----

    @pytest.mark.asyncio
    async def test_retry_accumulates_usage(self):
        """retry 後 last_token_usage 為各次呼叫的總和，而非只留最後一次"""
        llm = make_llm_usage_seq([
            ("不是 JSON", {"input_tokens": 10, "output_tokens": 20}),
            ('{"key": "v"}', {"input_tokens": 3, "output_tokens": 5}),
        ])
        result = await generate_json(llm, "prompt", required_keys=["key"], retries=1)
        assert result == {"key": "v"}
        assert llm.last_token_usage == {"input_tokens": 13, "output_tokens": 25}

    @pytest.mark.asyncio
    async def test_no_usage_attempt_not_double_counted(self):
        """某次呼叫無 usage（429）時貢獻 0，不重複計入前一次殘值"""
        llm = make_llm_usage_seq([
            ("不是 JSON", {"input_tokens": 10, "output_tokens": 20}),
            # 第二次命中 429：真實 generate_response 進入已重置、429 分支不寫 → {0,0}
            ("🔄 系統目前請求過多", {"input_tokens": 0, "output_tokens": 0}),
        ])
        result = await generate_json(llm, "prompt", required_keys=["key"], retries=1, fallback={"f": 1})
        assert result == {"f": 1}
        # 若無 D4a 重置，殘值會讓第二次再加一遍成 {20,40}
        assert llm.last_token_usage == {"input_tokens": 10, "output_tokens": 20}

    @pytest.mark.asyncio
    async def test_cross_agent_residual_not_counted(self):
        """共用 singleton 上前一個操作的殘值不被本次計入"""
        llm = make_llm_usage_seq(
            [("🔄 429", {"input_tokens": 0, "output_tokens": 0})],
            initial_usage={"input_tokens": 7, "output_tokens": 7},
        )
        result = await generate_json(llm, "prompt", required_keys=["key"], retries=0, fallback={"f": 1})
        assert result == {"f": 1}
        assert llm.last_token_usage == {"input_tokens": 0, "output_tokens": 0}

    @pytest.mark.asyncio
    async def test_single_success_usage_unchanged(self):
        """單次成功：總和等於該次用量（vanilla 單次路徑語意不變）"""
        llm = make_llm_usage_seq([
            ('{"key": "v"}', {"input_tokens": 4, "output_tokens": 6}),
        ])
        result = await generate_json(llm, "prompt", required_keys=["key"])
        assert result == {"key": "v"}
        assert llm.last_token_usage == {"input_tokens": 4, "output_tokens": 6}

    @pytest.mark.asyncio
    async def test_all_failed_fallback_reports_actual_usage(self):
        """全失敗回 fallback，計量為各次實際消耗總和"""
        llm = make_llm_usage_seq([
            ("bad", {"input_tokens": 2, "output_tokens": 3}),
            ("bad", {"input_tokens": 5, "output_tokens": 7}),
        ])
        result = await generate_json(llm, "prompt", retries=1, fallback={"x": 1})
        assert result == {"x": 1}
        assert llm.last_token_usage == {"input_tokens": 7, "output_tokens": 10}


class TestParseBoolField:

    def test_strict_parsing(self):
        assert parse_bool_field(True, default=False) is True
        assert parse_bool_field(False, default=True) is False
        # 字串 "false" 不可被 bool() 反轉成 True
        assert parse_bool_field("false", default=True) is False
        assert parse_bool_field("True", default=False) is True
        # 無法辨識的值一律回傳 default
        assert parse_bool_field("yes", default=False) is False
        assert parse_bool_field(None, default=True) is True
        assert parse_bool_field(1, default=False) is False


# ---------- Triage Agent ----------

class TestTriageAgent:

    def test_detect_language_by_rule(self):
        assert detect_language_by_rule("如何申請 VPN") == "zh-TW"
        assert detect_language_by_rule("How to apply for VPN") == "en"

    def test_fallback_triage_is_vanilla_behavior(self):
        result = fallback_triage("如何申請 VPN？")
        assert result.intent == "faq"
        assert result.standalone_query == "如何申請 VPN？"
        assert result.search_queries == ["如何申請 VPN？"]
        assert result.categories == []
        assert result.language == "zh-TW"
        assert result.fallback_used is True

    @pytest.mark.asyncio
    async def test_valid_json_output(self):
        llm = make_llm(
            '{"language": "zh-TW", "intent": "faq", "standalone_query": "申請 VPN 後多久核准？",'
            ' "categories": ["資訊服務"], "search_queries": ["VPN 核准 時間", "VPN approval time"],'
            ' "is_complex": false}'
        )
        agent = TriageAgent(llm)
        result = await agent.run("那要多久？", [{"User": "如何申請 VPN？", "Assistant": "..."}], ["資訊服務", "人事"])
        assert result.intent == "faq"
        assert result.standalone_query == "申請 VPN 後多久核准？"
        assert result.categories == ["資訊服務"]
        assert result.search_queries == ["VPN 核准 時間", "VPN approval time"]
        assert result.fallback_used is False

    @pytest.mark.asyncio
    async def test_invalid_json_falls_back(self):
        llm = make_llm(["亂回答", "還是亂回答"])
        agent = TriageAgent(llm)
        result = await agent.run("如何申請 VPN？", [], ["資訊服務"])
        assert result.fallback_used is True
        assert result.intent == "faq"
        assert result.search_queries == ["如何申請 VPN？"]

    @pytest.mark.asyncio
    async def test_meta_intent_accepted(self):
        llm = make_llm('{"language": "zh-TW", "intent": "meta", "standalone_query": "我之前問了哪些問題"}')
        agent = TriageAgent(llm)
        result = await agent.run("我之前問了哪些問題", [], ["資訊服務"])
        assert result.intent == "meta"

    @pytest.mark.asyncio
    async def test_invalid_intent_and_categories_sanitized(self):
        llm = make_llm(
            '{"language": "中文", "intent": "weird_intent", "standalone_query": "Q",'
            ' "categories": ["不存在的分類", "資訊服務"], "search_queries": []}'
        )
        agent = TriageAgent(llm)
        result = await agent.run("Q", [], ["資訊服務"])
        assert result.intent == "faq"                  # 不合法 intent → faq
        assert result.categories == ["資訊服務"]       # 不在清單內的分類被過濾
        assert result.search_queries == ["Q"]          # 空 search_queries → standalone_query
        assert result.language == "zh-TW"

    @pytest.mark.asyncio
    async def test_string_false_is_complex_not_inverted(self):
        llm = make_llm(
            '{"language": "zh-TW", "intent": "faq", "standalone_query": "Q", "is_complex": "false"}'
        )
        agent = TriageAgent(llm)
        result = await agent.run("Q", [], [])
        assert result.is_complex is False


# ---------- Query Rewriter ----------

class TestQueryRewriter:

    @pytest.fixture
    def triage(self):
        return TriageResult(
            standalone_query="報到要準備什麼文件、員工證可以借書嗎？",
            search_queries=["原始查詢"],
            is_complex=True,
        )

    @pytest.mark.asyncio
    async def test_decompose_round_robin_capped(self, triage):
        llm = make_llm(
            '{"sub_questions": ['
            '{"question": "報到文件", "queries": ["報到 文件", "onboarding documents"]},'
            '{"question": "員工證借書", "queries": ["員工證 借書", "staff card library"]}'
            ']}'
        )
        rewriter = QueryRewriter(llm, max_fanout=3)
        queries, sub_questions = await rewriter.run(triage)
        assert sub_questions == ["報到文件", "員工證借書"]
        # round-robin：每個子問題先各取第一個查詢，再輪第二個，上限 3
        assert queries == ["報到 文件", "員工證 借書", "onboarding documents"]

    @pytest.mark.asyncio
    async def test_invalid_json_falls_back_to_triage_queries(self, triage):
        llm = make_llm(["bad", "bad"])
        rewriter = QueryRewriter(llm, max_fanout=4)
        queries, sub_questions = await rewriter.run(triage)
        assert queries == ["原始查詢"]
        assert sub_questions == [triage.standalone_query]

    @pytest.mark.asyncio
    async def test_empty_sub_questions_falls_back(self, triage):
        llm = make_llm('{"sub_questions": []}')
        rewriter = QueryRewriter(llm, max_fanout=4)
        queries, sub_questions = await rewriter.run(triage)
        assert queries == ["原始查詢"]


# ---------- Sufficiency Agent ----------

class TestSufficiencyAgent:

    @pytest.mark.asyncio
    async def test_insufficient_with_suggestions(self):
        llm = make_llm(
            '{"sufficient": false, "answerable_sub_questions": ["申請流程"],'
            ' "missing_information": ["借書權限"], "suggested_queries": ["員工證 借書", "已用過"],'
            ' "reason": "缺少借書資訊"}'
        )
        agent = SufficiencyAgent(llm)
        verdict = await agent.run("Q", ["Q"], [make_chunk(1)], used_queries=["已用過"])
        assert verdict.sufficient is False
        assert verdict.missing_information == ["借書權限"]
        # 與 used_queries 重複的建議查詢被剔除
        assert verdict.suggested_queries == ["員工證 借書"]

    @pytest.mark.asyncio
    async def test_invalid_json_treated_as_sufficient(self):
        llm = make_llm(["bad", "bad"])
        agent = SufficiencyAgent(llm)
        verdict = await agent.run("Q", ["Q"], [], used_queries=[])
        assert verdict.sufficient is True
        assert verdict.fallback_used is True

    @pytest.mark.asyncio
    async def test_string_false_not_treated_as_sufficient(self):
        # 字串 "false" 不可被 bool() 反轉成 True（會提前終止檢索迴圈）
        llm = make_llm(
            '{"sufficient": "false", "missing_information": ["x"], "suggested_queries": ["q2"]}'
        )
        agent = SufficiencyAgent(llm)
        verdict = await agent.run("Q", ["Q"], [make_chunk(1)], used_queries=["q1"])
        assert verdict.sufficient is False
        assert verdict.suggested_queries == ["q2"]


# ---------- Retriever ----------

class TestAgenticRetriever:

    def test_wrong_category_routing_keeps_correct_doc_reachable(self):
        # 0~8 為「人事」，9 為「資訊服務」且是正確文件；
        # triage 錯誤路由到「人事」→ 相符者足以塞滿候選池，
        # 正確文件仍須保留在池中由 reranker 決勝（可達性不可被破壞）
        data = [
            {"title": f"t{i}", "context": f"c{i}", "url": "", "category": "人事", "contact": ""}
            for i in range(9)
        ]
        data.append({"title": "VPN 申請", "context": "正確文件", "url": "", "category": "資訊服務", "contact": ""})

        qa = MagicMock()
        qa.debug = False
        # retriever 改透過 qa._encode_texts（封裝 e5/gemma prompt 策略）編碼查詢
        qa._encode_texts.return_value = np.ones((1, 4), dtype="float32")
        qa._db.data = data
        qa._db.index.search.return_value = (None, np.array([list(range(10))]))
        qa.reranker.predict.side_effect = lambda pairs: [
            5.0 if "正確文件" in p[1] else 0.5 for p in pairs
        ]

        retriever = AgenticRetriever(qa)
        with patch.dict(CONFIG, {"MAX_CONTEXT_CHUNKS": 2, "TOP_K_RESULTS": 5, "RERANKER_THRESHOLD": -2.1}):
            chunks = retriever.fanout(["VPN"], ["人事"], rerank_query="如何申請 VPN？")

        assert any(c.doc_id == 9 for c in chunks)


# ---------- Synthesizer ----------

class TestSynthesizer:

    def test_extract_citation_numbers_grouped(self):
        # 模型常見的合併寫法：[2, 3, 4, 7] 與 [2、3]
        assert extract_citation_numbers("請登錄系統 [2, 3, 4, 7]。") == [2, 3, 4, 7]
        assert extract_citation_numbers("見 [2、3] 與 [1]。") == [1, 2, 3]

    def test_renumber_single_citation_starts_from_one(self):
        # 只引用一筆但位於 prompt 第 8 位 → [8] 重編為 [1]
        chunks = [make_chunk(i) for i in range(1, 9)]
        answer, cited = renumber_citations("VPN 服務說明 [8]。", chunks)
        assert answer == "VPN 服務說明 [1]。"
        assert cited == [(1, chunks[7])]

    def test_renumber_grouped_citation_rewritten_as_singles(self):
        chunks = [make_chunk(i) for i in range(1, 9)]
        answer, cited = renumber_citations("三大類型 [7]。請登錄系統 [2, 3, 4, 7]。", chunks)
        # 依首次出現順序重編：7→1、2→2、3→3、4→4；合併寫法改為單編號格式
        assert answer == "三大類型 [1]。請登錄系統 [2][3][4][1]。"
        assert [n for n, _ in cited] == [1, 2, 3, 4]
        assert cited[0][1] is chunks[6]   # 新 [1] = 原第 7 筆

    def test_renumber_out_of_range_kept_as_is(self):
        chunks = [make_chunk(1)]
        answer, cited = renumber_citations("見 [1] 與 [99]。", chunks)
        assert answer == "見 [1] 與 [99]。"
        assert cited == [(1, chunks[0])]

    def test_finalize_answer_appends_footer_with_links(self):
        chunks = [make_chunk(1), make_chunk(2), make_chunk(3)]
        answer, sources, footer = finalize_answer("見 [3]。", chunks, zh=True)
        assert answer.startswith("見 [1]。")
        assert "參考資料" in footer
        assert "[1] [標題3](http://example.com/3)" in footer
        assert answer.endswith(footer)
        assert len(sources) == 1
        assert "標題3" in sources[0]

    def test_finalize_answer_no_citation_falls_back_to_all(self):
        chunks = [make_chunk(1), make_chunk(2)]
        answer, sources, footer = finalize_answer("答案沒有任何引用標註。", chunks, zh=True)
        assert answer == "答案沒有任何引用標註。"
        assert footer == ""
        assert len(sources) == 2


class TestCitationStreamRewriter:

    @staticmethod
    def run_stream(rewriter, chunks):
        """模擬串流：逐 chunk feed，回傳放行文字的串接結果"""
        out = "".join(rewriter.feed(c) for c in chunks)
        return out + rewriter.flush()

    def test_single_citation_renumbered_in_stream(self):
        rewriter = CitationStreamRewriter(num_chunks=8)
        assert self.run_stream(rewriter, ["VPN 服務說明 [8]。"]) == "VPN 服務說明 [1]。"
        assert rewriter.mapping == {8: 1}

    def test_bracket_split_across_chunks(self):
        rewriter = CitationStreamRewriter(num_chunks=8)
        # "[" 與 "8]" 被切在不同 chunk
        assert self.run_stream(rewriter, ["說明 [", "8]。"]) == "說明 [1]。"

    def test_grouped_citation_split_across_chunks(self):
        rewriter = CitationStreamRewriter(num_chunks=8)
        out = self.run_stream(rewriter, ["三大類型 [7]。請登錄 [2, ", "3, 4, 7]。"])
        assert out == "三大類型 [1]。請登錄 [2][3][4][1]。"

    def test_markdown_link_passes_through(self):
        rewriter = CitationStreamRewriter(num_chunks=8)
        text = "詳見 [連線說明](https://its.sinica.edu.tw/pages/1685) 喔"
        assert self.run_stream(rewriter, [text]) == text
        assert rewriter.mapping == {}

    def test_markdown_link_split_across_chunks(self):
        rewriter = CitationStreamRewriter(num_chunks=8)
        out = self.run_stream(rewriter, ["[連線", "說明](https://example.com)"])
        assert out == "[連線說明](https://example.com)"

    def test_out_of_range_kept_as_is(self):
        rewriter = CitationStreamRewriter(num_chunks=1)
        assert self.run_stream(rewriter, ["見 [1] 與 [99]。"]) == "見 [1] 與 [99]。"
        assert rewriter.mapping == {1: 1}

    def test_unclosed_bracket_flushed_at_end(self):
        rewriter = CitationStreamRewriter(num_chunks=8)
        assert self.run_stream(rewriter, ["結尾未閉合 [8"]) == "結尾未閉合 [8"

    def test_long_pending_released(self):
        rewriter = CitationStreamRewriter(num_chunks=8)
        # 純數字暫扣超過上限 → 視為非引用放行，不會卡住串流
        text = "[" + "1" * 40
        out = rewriter.feed(text)
        assert out.startswith("[")

    def test_finalize_streamed_answer_footer_and_sources(self):
        chunks = [make_chunk(i) for i in range(1, 9)]
        rewriter = CitationStreamRewriter(num_chunks=8)
        self.run_stream(rewriter, ["說明 [8]。"])
        sources, footer = finalize_streamed_answer(rewriter, chunks, zh=True)
        assert len(sources) == 1
        assert "標題8" in sources[0]
        assert "[1] [標題8](http://example.com/8)" in footer

    def test_finalize_streamed_answer_no_citation_fallback(self):
        chunks = [make_chunk(1), make_chunk(2)]
        rewriter = CitationStreamRewriter(num_chunks=2)
        self.run_stream(rewriter, ["沒有引用。"])
        sources, footer = finalize_streamed_answer(rewriter, chunks, zh=True)
        assert len(sources) == 2
        assert footer == ""

    def test_legacy_source_format_matches_vanilla(self):
        chunk = make_chunk(1)
        legacy = chunk.to_legacy_source()
        assert legacy == (
            "## Title \n\n標題1\n\n## Context \n\n內容1\n\n## Source \n\nhttp://example.com/1"
        )

    def test_build_prompt_reverses_chunks_and_collects_contacts(self):
        synthesizer = Synthesizer(make_llm("x"))
        triage = TriageResult(language="zh-TW", standalone_query="Q")
        chunks = [make_chunk(1, contact="A"), make_chunk(2, contact="B")]
        verdict = SufficiencyVerdict(sufficient=False, missing_information=["借書權限"])
        prompt, presented = synthesizer.build_prompt(triage, chunks, verdict, [])
        # 最相關（chunk 1）放最後
        assert presented[0].doc_id == 2
        assert presented[-1].doc_id == 1
        assert "借書權限" in prompt
        assert "A" in prompt and "B" in prompt
        # 多個窗口時需附上承辦項目（title／category），讓使用者知道來源與負責範圍
        assert "承辦：標題1／資訊服務" in prompt

    def test_build_prompt_single_contact_omits_scope(self):
        synthesizer = Synthesizer(make_llm("x"))
        triage = TriageResult(language="zh-TW", standalone_query="Q")
        # 同一窗口去重後只剩一個 → 不需列出承辦項目
        chunks = [make_chunk(1, contact="A"), make_chunk(2, contact="A")]
        verdict = SufficiencyVerdict(sufficient=False, missing_information=["借書權限"])
        prompt, _ = synthesizer.build_prompt(triage, chunks, verdict, [])
        assert "A" in prompt
        assert "承辦：" not in prompt

    def test_build_direct_reply_prompt_meta_includes_history(self):
        synthesizer = Synthesizer(make_llm("x"))
        triage = TriageResult(language="zh-TW", intent="meta", standalone_query="我之前問了哪些問題")
        history = [{"User": "如何申請 VPN？", "Assistant": "請至資訊服務處網站申請。"}]
        prompt = synthesizer.build_direct_reply_prompt("我之前問了哪些問題", triage, history)
        # meta 用專屬 prompt，必須帶入對話歷史內容
        assert "如何申請 VPN？" in prompt
        assert "對話歷史" in prompt

    def test_build_direct_reply_prompt_chitchat_includes_history(self):
        synthesizer = Synthesizer(make_llm("x"))
        triage = TriageResult(language="zh-TW", intent="chitchat", standalone_query="你好")
        history = [{"User": "如何申請 VPN？", "Assistant": "請至資訊服務處網站申請。"}]
        prompt = synthesizer.build_direct_reply_prompt("你好", triage, history)
        assert "如何申請 VPN？" in prompt

    @pytest.mark.asyncio
    async def test_run_returns_cited_sources_and_appends_footer(self):
        synthesizer = Synthesizer(make_llm("依據規定申請 [2]。"))
        triage = TriageResult(language="zh-TW", standalone_query="Q")
        chunks = [make_chunk(1), make_chunk(2)]
        answer, sources = await synthesizer.run(triage, chunks, None, [])
        # presented 順序為 [chunk2, chunk1]，[2] 指向 chunk1；重編後為 [1]
        assert answer.startswith("依據規定申請 [1]。")
        assert "參考資料" in answer
        assert "[1] [標題1](http://example.com/1)" in answer
        assert len(sources) == 1
        assert "標題1" in sources[0]


# ---------- Orchestrator ----------

def make_orchestrator(triage_result, verdicts, fanout_results, synth_answer="答案 [1]"):
    """建立全 mock 的 orchestrator：不打 LLM、不碰 FAISS"""
    main_llm = make_llm(synth_answer)
    fast_llm = make_llm("{}")
    qa_system = MagicMock()
    qa_system._db.data = [{"category": "資訊服務"}, {"category": "人事"}]

    orchestrator = AgenticOrchestrator(main_llm, fast_llm, qa_system)
    orchestrator.triage_agent.run = AsyncMock(return_value=triage_result)
    orchestrator.sufficiency_agent.run = AsyncMock(side_effect=verdicts)
    orchestrator.retriever.fanout = MagicMock(side_effect=fanout_results)
    return orchestrator


class TestOrchestrator:

    @pytest.fixture
    def faq_triage(self):
        return TriageResult(
            language="zh-TW", intent="faq",
            standalone_query="如何申請 VPN？",
            search_queries=["VPN 申請"],
        )

    @pytest.mark.asyncio
    async def test_sufficient_first_round_stops(self, faq_triage):
        orchestrator = make_orchestrator(
            faq_triage,
            verdicts=[SufficiencyVerdict(sufficient=True)],
            fanout_results=[[make_chunk(1)]],
        )
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 2}):
            result = await orchestrator.run("如何申請 VPN？", [])
        assert orchestrator.retriever.fanout.call_count == 1
        assert result.meta["iterations"] == 1
        assert result.meta["sufficient"] is True
        assert result.meta["agentic"] is True

    @pytest.mark.asyncio
    async def test_insufficient_triggers_second_round(self, faq_triage):
        orchestrator = make_orchestrator(
            faq_triage,
            verdicts=[
                SufficiencyVerdict(sufficient=False, suggested_queries=["VPN 核准 時間"]),
                SufficiencyVerdict(sufficient=True),
            ],
            fanout_results=[[make_chunk(1)], [make_chunk(2)]],
        )
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 2}):
            result = await orchestrator.run("如何申請 VPN？", [])
        assert orchestrator.retriever.fanout.call_count == 2
        # 第二輪使用 sufficiency 建議的查詢
        second_call_queries = orchestrator.retriever.fanout.call_args_list[1][0][0]
        assert second_call_queries == ["VPN 核准 時間"]
        assert result.meta["iterations"] == 2

    @pytest.mark.asyncio
    async def test_max_iterations_hard_limit(self, faq_triage):
        orchestrator = make_orchestrator(
            faq_triage,
            verdicts=[
                SufficiencyVerdict(sufficient=False, suggested_queries=["q2"]),
                SufficiencyVerdict(sufficient=False, suggested_queries=["q3"]),
            ],
            fanout_results=[[make_chunk(1)], [make_chunk(2)]],
        )
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 2}):
            result = await orchestrator.run("如何申請 VPN？", [])
        # 即使仍 insufficient，達輪數上限即停
        assert orchestrator.retriever.fanout.call_count == 2
        assert result.meta["sufficient"] is False

    @pytest.mark.asyncio
    async def test_no_suggested_queries_stops(self, faq_triage):
        orchestrator = make_orchestrator(
            faq_triage,
            verdicts=[SufficiencyVerdict(sufficient=False, suggested_queries=[])],
            fanout_results=[[make_chunk(1)]],
        )
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 3}):
            await orchestrator.run("如何申請 VPN？", [])
        assert orchestrator.retriever.fanout.call_count == 1

    @pytest.mark.asyncio
    async def test_no_new_chunks_in_second_round_stops(self, faq_triage):
        orchestrator = make_orchestrator(
            faq_triage,
            verdicts=[
                SufficiencyVerdict(sufficient=False, suggested_queries=["q2"]),
                SufficiencyVerdict(sufficient=False, suggested_queries=["q3"]),
            ],
            fanout_results=[[make_chunk(1)], []],   # 第二輪沒有新 chunk
        )
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 3}):
            await orchestrator.run("如何申請 VPN？", [])
        # 第二輪 added=0 → 防空轉，不進第三輪
        assert orchestrator.retriever.fanout.call_count == 2

    @pytest.mark.asyncio
    async def test_budget_full_skips_second_round(self, faq_triage):
        orchestrator = make_orchestrator(
            faq_triage,
            verdicts=[SufficiencyVerdict(sufficient=False, suggested_queries=["q2"])],
            fanout_results=[[make_chunk(1), make_chunk(2)]],
        )
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 3, "MAX_CONTEXT_CHUNKS": 2}):
            await orchestrator.run("如何申請 VPN？", [])
        # 第一輪就拿滿 chunk 預算 → 不再檢索、不再多叫一次 sufficiency
        assert orchestrator.retriever.fanout.call_count == 1
        assert orchestrator.sufficiency_agent.run.await_count == 1

    @pytest.mark.asyncio
    async def test_used_queries_only_records_searched(self, faq_triage):
        # triage 給 3 個查詢但單輪上限 2 → 第一輪只搜 q1、q2
        faq_triage.search_queries = ["q1", "q2", "q3"]
        orchestrator = make_orchestrator(
            faq_triage,
            verdicts=[
                SufficiencyVerdict(sufficient=False, suggested_queries=["q3"]),
                SufficiencyVerdict(sufficient=True),
            ],
            fanout_results=[[make_chunk(1)], [make_chunk(2)]],
        )
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 2, "MAX_FANOUT_QUERIES": 2}):
            await orchestrator.run("如何申請 VPN？", [])
        first_queries = orchestrator.retriever.fanout.call_args_list[0][0][0]
        second_queries = orchestrator.retriever.fanout.call_args_list[1][0][0]
        assert first_queries == ["q1", "q2"]
        # q3 第一輪被截斷沒搜過，不應被記為已用 → 第二輪建議 q3 仍會執行
        assert second_queries == ["q3"]

    @pytest.mark.asyncio
    async def test_duplicate_suggested_queries_stops(self, faq_triage):
        orchestrator = make_orchestrator(
            faq_triage,
            # 建議查詢與第一輪已用的完全相同 → 去重後為空 → 停止
            verdicts=[SufficiencyVerdict(sufficient=False, suggested_queries=["VPN 申請"])],
            fanout_results=[[make_chunk(1)]],
        )
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 3}):
            await orchestrator.run("如何申請 VPN？", [])
        assert orchestrator.retriever.fanout.call_count == 1

    @pytest.mark.asyncio
    async def test_chitchat_short_circuits_retrieval(self):
        triage = TriageResult(language="zh-TW", intent="chitchat", standalone_query="你好")
        orchestrator = make_orchestrator(triage, verdicts=[], fanout_results=[])
        result = await orchestrator.run("你好", [])
        orchestrator.retriever.fanout.assert_not_called()
        orchestrator.sufficiency_agent.run.assert_not_called()
        assert result.sources == []
        assert result.meta["intent"] == "chitchat"
        # triage + direct reply = 2 次 LLM 呼叫
        assert result.meta["llm_calls"] == 2

    @pytest.mark.asyncio
    async def test_meta_intent_uses_extended_history(self):
        triage = TriageResult(language="zh-TW", intent="meta", standalone_query="我之前問了哪些問題")
        orchestrator = make_orchestrator(triage, verdicts=[], fanout_results=[])
        orchestrator.synthesizer.direct_reply = AsyncMock(return_value="你問過 VPN 申請與門禁問題。")
        chat_history = [{"User": f"問題{i}", "Assistant": f"回答{i}"} for i in range(5)]
        original_history = list(chat_history)
        with patch.dict(CONFIG, {"MAX_HISTORY_ROUND": 2}):
            await orchestrator.run("我之前問了哪些問題", chat_history)
        orchestrator.retriever.fanout.assert_not_called()
        # meta 收到完整 5 輪（在 10 倍視窗內），不是近 2 輪切片
        passed_history = orchestrator.synthesizer.direct_reply.await_args[0][2]
        assert passed_history == original_history

    @pytest.mark.asyncio
    async def test_meta_intent_history_capped_at_multiplier(self):
        triage = TriageResult(language="zh-TW", intent="meta", standalone_query="我之前問了哪些問題")
        orchestrator = make_orchestrator(triage, verdicts=[], fanout_results=[])
        orchestrator.synthesizer.direct_reply = AsyncMock(return_value="你問過很多問題。")
        chat_history = [{"User": f"問題{i}", "Assistant": f"回答{i}"} for i in range(25)]
        original_history = list(chat_history)
        with patch.dict(CONFIG, {"MAX_HISTORY_ROUND": 2}):
            await orchestrator.run("我之前問了哪些問題", chat_history)
        # 超長 history 以 MAX_HISTORY_ROUND * 10 = 20 輪為上限（取最後 20 輪）
        passed_history = orchestrator.synthesizer.direct_reply.await_args[0][2]
        assert len(passed_history) == 20
        assert passed_history == original_history[-20:]

    @pytest.mark.asyncio
    async def test_chitchat_uses_sliced_history(self):
        triage = TriageResult(language="zh-TW", intent="chitchat", standalone_query="你好")
        orchestrator = make_orchestrator(triage, verdicts=[], fanout_results=[])
        orchestrator.synthesizer.direct_reply = AsyncMock(return_value="你好！")
        chat_history = [{"User": f"問題{i}", "Assistant": f"回答{i}"} for i in range(5)]
        with patch.dict(CONFIG, {"MAX_HISTORY_ROUND": 2}):
            await orchestrator.run("你好", chat_history)
        passed_history = orchestrator.synthesizer.direct_reply.await_args[0][2]
        assert passed_history is not chat_history
        assert len(passed_history) == 2

    def test_history_slice_zero_returns_empty(self):
        # MAX_HISTORY_ROUND=0：不可因 list[-0:] 退化成回傳全部
        chat_history = [{"User": f"問題{i}", "Assistant": f"回答{i}"} for i in range(5)]
        with patch.dict(CONFIG, {"MAX_HISTORY_ROUND": 0}):
            assert AgenticOrchestrator._history_slice(chat_history) == []
            assert AgenticOrchestrator._meta_history_slice(chat_history) == []

    @pytest.mark.asyncio
    async def test_run_stream_meta_uses_extended_history(self):
        triage = TriageResult(language="zh-TW", intent="meta", standalone_query="我之前問了哪些問題")
        orchestrator = make_orchestrator(triage, verdicts=[], fanout_results=[])
        captured = {}

        async def fake_direct_stream(query, triage_arg, history):
            captured["history"] = history
            yield "你問過 VPN 申請。"
        orchestrator.synthesizer.direct_reply_stream = fake_direct_stream

        chat_history = [{"User": f"問題{i}", "Assistant": f"回答{i}"} for i in range(5)]
        original_history = list(chat_history)
        with patch.dict(CONFIG, {"MAX_HISTORY_ROUND": 2}):
            events = [e async for e in orchestrator.run_stream("我之前問了哪些問題", chat_history)]
        orchestrator.retriever.fanout.assert_not_called()
        # meta 收到完整 5 輪（在 10 倍視窗內），不是近 2 輪切片
        assert captured["history"] == original_history
        assert events[-1]["type"] == "done"
        assert events[-1]["meta"]["intent"] == "meta"

    @pytest.mark.asyncio
    async def test_chat_history_appended(self, faq_triage):
        orchestrator = make_orchestrator(
            faq_triage,
            verdicts=[SufficiencyVerdict(sufficient=True)],
            fanout_results=[[make_chunk(1)]],
        )
        chat_history = []
        result = await orchestrator.run("如何申請 VPN？", chat_history)
        assert len(chat_history) == 1
        assert chat_history[0]["User"] == "如何申請 VPN？"
        assert chat_history[0]["Assistant"] == result.answer

    @pytest.mark.asyncio
    async def test_run_stream_event_sequence(self, faq_triage):
        orchestrator = make_orchestrator(
            faq_triage,
            verdicts=[SufficiencyVerdict(sufficient=True)],
            fanout_results=[[make_chunk(1)]],
        )

        async def fake_stream(prompt):
            yield "答案 "
            yield "[1]"
        orchestrator.main_llm.generate_response_stream = fake_stream

        events = []
        async for event in orchestrator.run_stream("如何申請 VPN？", []):
            events.append(event)

        types = [e["type"] for e in events]
        assert types[0] == "status"            # analyzing
        assert "sources" in types
        assert "chunk" in types
        assert types[-1] == "done"
        done = events[-1]
        # 串流結束後補發參考資料 footer chunk，done.answer 為含 footer 的完整答案
        assert done["answer"].startswith("答案 [1]")
        assert "參考資料" in done["answer"]
        footer_chunk = events[-2]
        assert footer_chunk["type"] == "chunk"
        assert "[1] [標題1](http://example.com/1)" in footer_chunk["content"]
        assert done["meta"]["agentic"] is True
        assert isinstance(done["sources"], list)

    @pytest.mark.asyncio
    async def test_run_stream_chitchat_short_circuit(self):
        triage = TriageResult(language="zh-TW", intent="out_of_scope", standalone_query="股票會漲嗎")
        orchestrator = make_orchestrator(triage, verdicts=[], fanout_results=[])

        async def fake_stream(prompt):
            yield "這不在我的服務範圍喔"
        orchestrator.main_llm.generate_response_stream = fake_stream

        events = []
        async for event in orchestrator.run_stream("股票會漲嗎", []):
            events.append(event)

        orchestrator.retriever.fanout.assert_not_called()
        done = events[-1]
        assert done["type"] == "done"
        assert done["meta"]["intent"] == "out_of_scope"
        assert done["sources"] == []

    def test_category_list_distinct_ordered(self, faq_triage):
        orchestrator = make_orchestrator(faq_triage, verdicts=[], fanout_results=[])
        orchestrator.qa._db.data = [
            {"category": "資訊服務"}, {"category": "人事"},
            {"category": "資訊服務"}, {"category": ""},
        ]
        assert orchestrator._category_list() == ["資訊服務", "人事"]


# ---------- 檢索 executor 化（#3：不阻塞 event loop）----------

class TestRetrievalExecutor:
    """fanout 經 asyncio.to_thread 移出 event loop 的行為（agentic 路徑）"""

    def _triage(self):
        return TriageResult(
            language="zh-TW", intent="faq",
            standalone_query="如何申請 VPN？", search_queries=["VPN 申請"],
        )

    @pytest.mark.asyncio
    async def test_fanout_runs_off_event_loop_thread(self):
        """fanout 在工作執行緒執行，而非 event loop thread"""
        loop_thread = threading.get_ident()
        seen = {}

        def rec_fanout(*args, **kwargs):
            seen["thread"] = threading.get_ident()
            return [make_chunk(1)]

        orchestrator = make_orchestrator(
            self._triage(),
            verdicts=[SufficiencyVerdict(sufficient=True)],
            fanout_results=[[make_chunk(1)]],
        )
        orchestrator.retriever.fanout = MagicMock(side_effect=rec_fanout)
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 2}):
            await orchestrator.run("如何申請 VPN？", [])
        assert seen["thread"] != loop_thread

    @pytest.mark.asyncio
    async def test_fanout_exception_propagates(self):
        """executor 中檢索拋例外時，經 await 傳回呼叫端（不被吞沒）"""
        orchestrator = make_orchestrator(
            self._triage(),
            verdicts=[SufficiencyVerdict(sufficient=True)],
            fanout_results=[[make_chunk(1)]],
        )
        orchestrator.retriever.fanout = MagicMock(
            side_effect=RuntimeError("encode failed（模擬 gemma 不相容 raise）")
        )
        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 2}):
            with pytest.raises(RuntimeError, match="encode failed"):
                await orchestrator.run("如何申請 VPN？", [])

    @pytest.mark.asyncio
    async def test_event_loop_progresses_during_slow_retrieval(self):
        """慢檢索在 executor 執行期間，event loop 仍能推進其他 async 任務。

        以 Event 交握確定性驗證（非時序）：若檢索阻塞 loop，ticker 永遠跑不到、
        Event 不會被 set，fanout 的 wait 逾時 → 測試失敗。
        """
        ticker_ran = threading.Event()

        def slow_fanout(*args, **kwargs):
            # 只有在 loop 未被阻塞、能執行 ticker 並 set 時才會解除等待
            assert ticker_ran.wait(timeout=3.0), "event loop 被檢索阻塞，ticker 未能執行"
            return [make_chunk(1)]

        orchestrator = make_orchestrator(
            self._triage(),
            verdicts=[SufficiencyVerdict(sufficient=True)],
            fanout_results=[[make_chunk(1)]],
        )
        orchestrator.retriever.fanout = MagicMock(side_effect=slow_fanout)

        async def ticker():
            await asyncio.sleep(0.05)
            ticker_ran.set()

        with patch.dict(CONFIG, {"MAX_RETRIEVAL_ITERATIONS": 2}):
            run_task = asyncio.create_task(orchestrator.run("如何申請 VPN？", []))
            tick_task = asyncio.create_task(ticker())
            result, _ = await asyncio.gather(run_task, tick_task)
        assert ticker_ran.is_set()
        assert result.meta["sufficient"] is True

    def test_fanout_binds_db_snapshot_once(self):
        """fanout 入口只取一次 _db 快照，執行全程用同一份（D2 不變式）"""
        data = [
            {"title": f"t{i}", "context": f"c{i}", "url": "",
             "category": "資訊服務", "contact": ""}
            for i in range(10)
        ]

        class CountingQA:
            def __init__(self, db):
                self._db_obj = db
                self.db_access_count = 0
                self.debug = False
                self.st_model = object()  # 非 None → 略過 _initialize_models
                self.reranker = MagicMock()
                self.reranker.predict.side_effect = lambda pairs: [1.0] * len(pairs)

            def _encode_texts(self, texts, role):
                return np.ones((len(texts), 4), dtype="float32")

            @property
            def _db(self):
                self.db_access_count += 1
                return self._db_obj

        db_obj = MagicMock()
        db_obj.data = data
        db_obj.index.search.return_value = (None, np.array([list(range(10))]))
        qa = CountingQA(db_obj)

        retriever = AgenticRetriever(qa)
        with patch.dict(CONFIG, {"MAX_CONTEXT_CHUNKS": 2, "TOP_K_RESULTS": 5,
                                 "RERANKER_THRESHOLD": -2.1, "MAX_FANOUT_QUERIES": 4}):
            chunks = retriever.fanout(["VPN"], [], rerank_query="如何申請 VPN？")
        assert qa.db_access_count == 1
        assert len(chunks) > 0


# ---------- SearchQASystem 委派 ----------

class TestSearchQASystemAgenticDelegation:

    @pytest.mark.asyncio
    async def test_search_and_answer_delegates_to_orchestrator(self):
        from utils.respond import SearchQASystem

        with patch.object(SearchQASystem, "__init__", lambda self: None):
            system = SearchQASystem()
            system.is_initialized = True
            system._reload_db_if_updated = MagicMock()
            system._log_query_result = MagicMock()
            system.orchestrator = MagicMock()
            system.orchestrator.run = AsyncMock(return_value=AgenticResult(
                answer="答案", sources=["src"],
                token_usage={"input_tokens": 1, "output_tokens": 2},
                meta={"agentic": True},
            ))

            answer, sources, token_usage = await system.search_and_answer("Q", [])

        assert answer == "答案"
        assert sources == ["src"]
        assert system.last_agentic_meta == {"agentic": True}
        system.orchestrator.run.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_uninitialized_returns_loading_message(self):
        from utils.respond import SearchQASystem

        with patch.object(SearchQASystem, "__init__", lambda self: None):
            system = SearchQASystem()
            system.is_initialized = False
            system.orchestrator = MagicMock()

            answer, sources, token_usage = await system.search_and_answer("如何申請？", [])

        assert "載入中" in answer
        assert sources == []
        system.orchestrator.run.assert_not_called()

    @pytest.mark.asyncio
    async def test_stream_delegates_and_records_meta(self):
        from utils.respond import SearchQASystem

        async def fake_run_stream(query, chat_history):
            yield {"type": "status", "zh": "分析", "en": "analyzing"}
            yield {"type": "done", "answer": "答案", "chat_history": chat_history,
                   "token_usage": {"input_tokens": 1, "output_tokens": 2},
                   "sources": ["src"], "meta": {"agentic": True}}

        with patch.object(SearchQASystem, "__init__", lambda self: None):
            system = SearchQASystem()
            system.is_initialized = True
            system._reload_db_if_updated = MagicMock()
            system._log_query_result = MagicMock()
            system.orchestrator = MagicMock()
            system.orchestrator.run_stream = fake_run_stream

            events = []
            async for event in system.search_and_answer_stream("Q", []):
                events.append(event)

        assert events[-1]["type"] == "done"
        assert system.last_agentic_meta == {"agentic": True}
