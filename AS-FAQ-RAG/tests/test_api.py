import pytest
import asyncio
import json
from datetime import datetime
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from api import (
    app, stream_response, generate_response, CONFIG,
    _extract_request_params, _detect_answer_language, _log_analytics,
)

# 測試 FastAPI 端點，確保問答 API 可以正常工作，包括成功案例和錯誤處理。

client = TestClient(app)


class TestAPI:
    """API 端點的單元測試"""

    @pytest.mark.asyncio
    @patch('api.analytics_service', None)
    @patch('api.qa_system')
    async def test_stream_response_success(self, mock_qa_system):
        """測試成功的響應流（SSE streaming），包含 status 事件"""
        # 模擬 QA 系統的串流回應（含 status 事件）
        async def mock_stream(query, chat_history):
            yield {"type": "status", "zh": "正在分析您的問題...", "en": "Analyzing your question..."}
            yield {"type": "status", "zh": "正在搜尋相關知識...", "en": "Searching for relevant knowledge..."}
            yield {"type": "sources", "content": ["來源1", "來源2"]}
            yield {"type": "status", "zh": "正在生成回答...", "en": "Generating response..."}
            yield {"type": "chunk", "content": "模擬"}
            yield {"type": "chunk", "content": "回答"}
            yield {"type": "done", "answer": "模擬回答", "chat_history": chat_history}

        mock_qa_system.search_and_answer_stream = mock_stream

        # 獲取流回應
        generator = stream_response("測試問題", [])
        chunks = []
        async for chunk in generator:
            chunks.append(chunk)

        # 驗證結果（3 status + 1 sources + 2 chunk + 1 done = 7）
        assert len(chunks) == 7
        assert '"type": "status"' in chunks[0]
        assert '"type": "sources"' in chunks[2]
        assert '"type": "done"' in chunks[6]
        assert '"token_usage"' in chunks[6]

    @pytest.mark.asyncio
    @patch('api.analytics_service', None)
    @patch('api.qa_system')
    async def test_stream_response_status_passthrough(self, mock_qa_system):
        """測試 status 事件正確 pass-through 為 SSE data: 格式"""
        async def mock_stream(query, chat_history):
            yield {"type": "status", "zh": "正在搜尋相關知識...", "en": "Searching for relevant knowledge..."}
            yield {"type": "done", "answer": "", "chat_history": chat_history}

        mock_qa_system.search_and_answer_stream = mock_stream

        generator = stream_response("測試問題", [])
        chunks = []
        async for chunk in generator:
            chunks.append(chunk)

        assert '"type": "status"' in chunks[0]
        assert '"zh":' in chunks[0]
        assert '"en":' in chunks[0]
        assert chunks[0].startswith("data: ")

    @pytest.mark.asyncio
    @patch('api.analytics_service', None)
    @patch('api.qa_system')
    async def test_stream_response_error(self, mock_qa_system):
        """測試錯誤處理"""
        # 模擬錯誤情況
        async def mock_stream(query, chat_history):
            raise Exception("測試錯誤")
            yield  # make it a generator

        mock_qa_system.search_and_answer_stream = mock_stream

        # 獲取流回應
        generator = stream_response("測試問題", [])
        response = await anext(generator)

        # 驗證結果
        assert '"type": "error"' in response
        assert "An internal error has occurred!" in response

    @pytest.mark.asyncio
    @patch('api.analytics_service', None)
    @patch('api.qa_system')
    async def test_stream_response_stops_after_error(self, mock_qa_system):
        """測試串流在錯誤後正確停止，不會繼續 yield 損壞的 SSE"""
        async def mock_stream(query, chat_history):
            raise Exception("LLM 服務不可用")
            yield  # make it a generator

        mock_qa_system.search_and_answer_stream = mock_stream

        generator = stream_response("測試問題", [])
        chunks = []
        async for chunk in generator:
            chunks.append(chunk)

        # 應該只有一個 error 事件，不會有後續的損壞資料
        assert len(chunks) == 1
        assert '"type": "error"' in chunks[0]

    @pytest.mark.asyncio
    @patch('api.analytics_service')
    @patch('api.qa_system')
    async def test_stream_response_with_analytics(self, mock_qa_system, mock_analytics):
        """測試帶 session_id 的串流回應與 analytics 記錄"""
        async def mock_stream(query, chat_history):
            yield {"type": "sources", "content": ["來源"]}
            yield {"type": "done", "answer": "回答", "chat_history": chat_history}

        mock_qa_system.search_and_answer_stream = mock_stream
        mock_qa_system.get_current_model_name.return_value = "test-model"
        mock_analytics.enabled = True
        mock_analytics.log_query = AsyncMock()

        generator = stream_response("問題", [], "test-session-123")
        chunks = []
        async for chunk in generator:
            chunks.append(chunk)

        mock_analytics.log_query.assert_called_once()
        call_kwargs = mock_analytics.log_query.call_args
        assert call_kwargs.kwargs["session_id"] == "test-session-123"

    @pytest.mark.asyncio
    @patch('api.analytics_service', None)
    @patch('api.qa_system')
    async def test_generate_response_success(self, mock_qa_system):
        """測試 generate_response 成功"""
        mock_qa_system.search_and_answer = AsyncMock(
            return_value=("模擬回答", ["來源1"], {"input_tokens": 10, "output_tokens": 20})
        )

        import json
        generator = generate_response("測試問題", [])
        response = await anext(generator)
        data = json.loads(response)
        assert data["answer"] == "模擬回答"

    @patch('api.qa_system')
    def test_ask_question_endpoint(self, mock_qa_system):
        """測試 /ask 端點"""
        mock_qa_system.search_and_answer = AsyncMock(
            return_value=("測試回答", ["來源1"], {"input_tokens": 10, "output_tokens": 20})
        )

        response = client.post("/ask", json={"question": "測試問題"})

        assert response.status_code == 200
        mock_qa_system.search_and_answer.assert_called_once_with("測試問題", [])

    def test_ask_question_missing_question(self):
        """測試缺少問題時的錯誤處理"""
        response = client.post("/ask", json={})

        assert response.status_code == 200
        data = response.json()
        assert "error" in data
        assert data["error"] == "Question not provided"

    def test_get_embedding_info(self):
        """測試 /api/rag/embedding-info 端點"""
        response = client.get("/api/rag/embedding-info")

        assert response.status_code == 200
        data = response.json()
        assert "embedding_model" in data
        assert data["embedding_model"] == CONFIG["VECTOR_MODEL"]
        # 語料版本欄位：無 FAQ_data clone / 無向量 DB 時須為
        # null 而非缺欄或報錯
        assert "faq_data_commit" in data
        assert "index_built_from_commit" in data
        assert "data_updated_at" in data

    def test_get_embedding_info_null_data_version(self, tmp_path, monkeypatch):
        """無 FAQ_data clone、無向量 DB 的 instance：新欄位為 null 且端點 200

        chdir 到空目錄隔離本機環境
        （工作目錄可能真的有 FAQ_data clone 與 vector_database.bin）。
        """
        monkeypatch.chdir(tmp_path)
        with patch.dict(CONFIG, {"VECTOR_DB_PATH": str(tmp_path / "missing.bin")}):
            response = client.get("/api/rag/embedding-info")

        assert response.status_code == 200
        data = response.json()
        assert data["embedding_model"] == CONFIG["VECTOR_MODEL"]
        assert data["faq_data_commit"] is None
        assert data["index_built_from_commit"] is None
        assert data["data_updated_at"] is None

    def test_get_embedding_info_with_data_version(self, tmp_path, monkeypatch):
        """測試 embedding-info 在有 FAQ_data clone、向量 DB 與 sidecar 時回傳版本資訊"""
        fake_hash = "a" * 40
        built_hash = "b" * 40  # 刻意與 HEAD 不同：模擬索引落後語料，兩欄位須各自回報
        git_dir = tmp_path / "FAQ_data" / ".git"
        (git_dir / "refs" / "heads").mkdir(parents=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git_dir / "refs" / "heads" / "main").write_text(fake_hash + "\n", encoding="utf-8")
        db_path = tmp_path / "vector_database.bin"
        db_path.write_bytes(b"fake")
        (tmp_path / "vector_database.bin.meta.json").write_text(
            json.dumps({"model": "m", "built_from_commit": built_hash}),
            encoding="utf-8",
        )

        monkeypatch.chdir(tmp_path)
        with patch.dict(CONFIG, {"VECTOR_DB_PATH": str(db_path)}):
            response = client.get("/api/rag/embedding-info")

        assert response.status_code == 200
        data = response.json()
        assert data["faq_data_commit"] == fake_hash
        assert data["index_built_from_commit"] == built_hash
        # ISO 8601 且含時區偏移，datetime 可直接解析
        assert datetime.fromisoformat(data["data_updated_at"]).tzinfo is not None

    def test_get_llm_info(self):
        """測試 /api/rag/llm-info 端點"""
        response = client.get("/api/rag/llm-info")

        assert response.status_code == 200
        data = response.json()
        assert "llm_provider" in data
        assert data["llm_provider"] == CONFIG["DEFAULT_LLM_PROVIDER"].value

    @pytest.mark.asyncio
    @patch('api.analytics_service', None)
    @patch('api.qa_system')
    async def test_stream_response_partial_then_error(self, mock_qa_system):
        """測試串流部分回應後發生錯誤，確認 error 事件後停止"""
        async def mock_stream(query, chat_history):
            yield {"type": "sources", "content": ["來源"]}
            yield {"type": "chunk", "content": "部分"}
            raise Exception("中途錯誤")

        mock_qa_system.search_and_answer_stream = mock_stream

        generator = stream_response("測試問題", [])
        chunks = []
        async for chunk in generator:
            chunks.append(chunk)

        assert len(chunks) == 3  # sources + chunk + error
        assert '"type": "sources"' in chunks[0]
        assert '"type": "chunk"' in chunks[1]
        assert '"type": "error"' in chunks[2]

    @pytest.mark.asyncio
    @patch('api.analytics_service')
    @patch('api.qa_system')
    async def test_stream_response_analytics_logged_on_error(self, mock_qa_system, mock_analytics):
        """測試串流錯誤時 analytics 仍然被記錄"""
        async def mock_stream(query, chat_history):
            raise Exception("錯誤")
            yield

        mock_qa_system.search_and_answer_stream = mock_stream
        mock_qa_system.get_current_model_name.return_value = "test-model"
        mock_analytics.log_query = AsyncMock()

        generator = stream_response("問題", [], "session-1")
        async for _ in generator:
            pass

        mock_analytics.log_query.assert_called_once()
        call_kwargs = mock_analytics.log_query.call_args.kwargs
        assert call_kwargs["status"] == "error"

    @pytest.mark.asyncio
    @patch('api.analytics_service', None)
    @patch('api.qa_system')
    async def test_concurrent_ask_requests(self, mock_qa_system):
        """測試並發請求不互相干擾"""
        async def mock_answer(query, chat_history):
            await asyncio.sleep(0.01)
            return f"回答-{query}", ["來源"], {"input_tokens": 1, "output_tokens": 1}

        mock_qa_system.search_and_answer = mock_answer

        import json
        results = []
        for i in range(5):
            gen = generate_response(f"問題{i}", [])
            resp = await anext(gen)
            results.append(json.loads(resp))

        assert len(results) == 5
        for i, r in enumerate(results):
            assert r["answer"] == f"回答-問題{i}"


class TestHelpers:
    """API helper 函式的單元測試"""

    def test_extract_request_params_full(self):
        """測試完整參數解析"""
        data = {
            "question": "測試",
            "chat_history": [{"User": "hi", "Assistant": "hello"}],
            "session_id": "abc-123",
            "source": "web",
            "scope": "its",
        }
        query, history, sid, source, scope = _extract_request_params(data)
        assert query == "測試"
        assert len(history) == 1
        assert sid == "abc-123"
        assert source == "web"
        assert scope == "its"

    def test_extract_request_params_defaults(self):
        """測試預設值"""
        query, history, sid, source, scope = _extract_request_params({"question": "hi"})
        assert query == "hi"
        assert history == []
        assert sid is None
        assert source == "unknown"
        assert scope == ""  # 未帶 scope 時為空字串（向後相容）

    def test_extract_request_params_scope_strips_whitespace(self):
        """測試合法 scope 會被去除前後空白（後端防禦，前端另有白名單）"""
        _, _, _, _, scope = _extract_request_params(
            {"question": "hi", "scope": "  its-1  "}
        )
        assert scope == "its-1"

    def test_extract_request_params_scope_rejects_overlong(self):
        """測試超過 64 字元的 scope 會被拒（回退空字串，不靜默截斷）"""
        _, _, _, _, scope = _extract_request_params(
            {"question": "hi", "scope": "a" * 100}
        )
        assert scope == ""

    def test_extract_request_params_scope_rejects_formula_injection(self):
        """測試含非白名單字元的 scope 會被拒，避免 Google Sheets 公式注入。

        /ask 可被直接呼叫繞過前端白名單；scope 以 USER_ENTERED 寫入試算表，
        若以 = / + / - / @ 開頭會被當公式執行。後端必須獨立驗證字元集。
        """
        for malicious in ['=HYPERLINK("http://evil")', "+1+1", "@SUM(A1)",
                          "-A1", "-1-1",  # 開頭 - 同為公式觸發字元，須一併拒絕
                          "its space", "drop;table", "中文"]:
            _, _, _, _, scope = _extract_request_params(
                {"question": "hi", "scope": malicious}
            )
            assert scope == "", f"{malicious!r} 應被拒為空字串"

    def test_extract_request_params_scope_allows_internal_hyphen(self):
        """合法 key 內部含連字號/底線仍放行（只有「開頭」才禁），不誤傷 its-1。"""
        for ok in ["its", "its-1", "dgbas", "a_b-c", "9its"]:
            _, _, _, _, scope = _extract_request_params(
                {"question": "hi", "scope": ok}
            )
            assert scope == ok, f"{ok!r} 應被視為合法 scope"

    def test_detect_answer_language_chinese(self):
        """測試中文偵測"""
        assert _detect_answer_language("這是中文回答") == "zh"

    def test_detect_answer_language_english(self):
        """測試英文偵測"""
        assert _detect_answer_language("This is English") == "en"

    def test_detect_answer_language_mixed(self):
        """測試中英混合（含中文字元應判定為 zh）"""
        assert _detect_answer_language("Hello 你好") == "zh"

    @pytest.mark.asyncio
    async def test_log_analytics_when_service_none(self):
        """測試 analytics_service 為 None 時不報錯"""
        with patch('api.analytics_service', None):
            await _log_analytics(
                "q", "a", "zh", None, [], 1.0, [], {}, "success", "web"
            )

    @pytest.mark.asyncio
    async def test_scope_logged_to_analytics(self):
        """測試 scope 會被帶入 analytics（per-站台來源標記）"""
        mock_service = AsyncMock()
        with patch('api.analytics_service', mock_service), \
             patch('api.qa_system') as mock_qa:
            mock_qa.get_current_model_name.return_value = "test-model"
            await _log_analytics(
                "q", "a", "zh", None, [], 1.0, [], {}, "success", "web",
                scope="its",
            )
        mock_service.log_query.assert_awaited_once()
        assert mock_service.log_query.await_args.kwargs["scope"] == "its"

    @pytest.mark.asyncio
    @patch('api.analytics_service', None)
    @patch('api.qa_system')
    async def test_scope_not_used_for_retrieval(self, mock_qa_system):
        """v1：scope 只作標記，MUST NOT 進入檢索（search 只收到 query/chat_history）"""
        received = {}

        async def mock_stream(query, chat_history):
            received["args"] = (query, chat_history)
            yield {"type": "done", "answer": "", "chat_history": chat_history}

        mock_qa_system.search_and_answer_stream = mock_stream

        generator = stream_response("測試問題", [], scope="its")
        async for _ in generator:
            pass

        # search 只應收到 query 與 chat_history，scope 不參與檢索（不同 scope 範圍相同）
        assert received["args"] == ("測試問題", [])


class TestHealthEndpoint:
    """/health 端點：區分 ok / initializing / error 三態。

    背景：初始化在背景執行緒進行，其他 metadata 端點只讀 CONFIG，初始化
    死掉（如 gated 模型缺 HF_TOKEN）也回 200。/health 是唯一能讓 CI smoke
    test 與監控看出「已失敗、不會恢復」的端點。
    """

    def test_health_ok(self):
        with patch('api.qa_system') as mock_qa:
            mock_qa.init_error = None
            mock_qa.is_initialized = True
            resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "initialized": True}

    def test_health_initializing(self):
        """初始化進行中：200 + initializing（首次建索引可達數分鐘，非錯誤）"""
        with patch('api.qa_system') as mock_qa:
            mock_qa.init_error = None
            mock_qa.is_initialized = False
            resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "initializing", "initialized": False}

    def test_health_init_error_returns_503(self):
        """初始化失敗：503 + status=error，供 smoke test / healthcheck 立即失敗。

        init_error 原文不得出現在 response body——原始例外可能含內部路徑等
        細節，只該留在服務端 log（uvicorn 終端 / docker logs）。
        """
        with patch('api.qa_system') as mock_qa:
            mock_qa.init_error = "無法載入模型 x：這是 gated 模型但未設定 HF_TOKEN"
            mock_qa.is_initialized = False
            resp = client.get("/health")
        assert resp.status_code == 503
        body = resp.json()
        assert body == {"status": "error", "initialized": False}
        assert "HF_TOKEN" not in resp.text  # 原始例外內容不外洩
