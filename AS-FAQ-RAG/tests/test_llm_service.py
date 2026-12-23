import os
import pytest
from unittest.mock import patch, MagicMock, AsyncMock
import asyncio
from utils.respond import LLMService, LLMProvider, CONFIG

# 測試 LLMService 類別，確保不同 LLM 提供者（Gemini、OpenAI、Groq、Ollama）可以正常初始化和生成回應。

class TestLLMService:
    """LLMService 的單元測試"""

    # 測試 _setup_provider
    @patch('utils.respond.genai')
    def test_gemini_setup(self, mock_genai):
        """測試 Gemini 提供者初始化"""
        with patch.dict(os.environ, {"GOOGLE_API_KEY": "test-key"}):
            with patch.dict(CONFIG, {"GOOGLE_API_KEY": "test-key"}):
                service = LLMService(LLMProvider.GEMINI)
                mock_genai.Client.assert_called_once_with(api_key="test-key")

    @patch('utils.respond.openai')
    def test_openai_setup(self, mock_openai):
        """測試 OpenAI 提供者初始化（官方端點，無 base_url）"""
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
            with patch.dict(CONFIG, {"OPENAI_API_KEY": "test-key", "OPENAI_BASE_URL": ""}):
                service = LLMService(LLMProvider.OPENAI)
                mock_openai.OpenAI.assert_called_once_with(api_key="test-key", base_url=None)

    @patch('utils.respond.openai')
    def test_openai_setup_self_hosted_no_key(self, mock_openai):
        """測試自架 OpenAI 相容端點（如 vLLM）：有 base_url 時免金鑰，自動補 dummy"""
        with patch.dict(CONFIG, {"OPENAI_API_KEY": "", "OPENAI_BASE_URL": "http://vllm:8003/v1"}):
            service = LLMService(LLMProvider.OPENAI)
            mock_openai.OpenAI.assert_called_once_with(api_key="EMPTY", base_url="http://vllm:8003/v1")

    @patch('utils.respond.Groq')
    def test_groq_setup(self, mock_groq):
        """測試 Groq 提供者初始化"""
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}):
            with patch.dict(CONFIG, {"GROQ_API_KEY": "test-key"}):
                service = LLMService(LLMProvider.GROQ)
                mock_groq.assert_called_once_with(api_key="test-key")

    # 測試 generate_response 方法
    @patch('utils.respond.httpx.AsyncClient')
    def test_ollama_generate_response(self, mock_async_client):
        """測試 Ollama 生成回應"""
        mock_response = MagicMock()
        mock_response.json.return_value = {"response": "模擬回應"}

        mock_client_instance = MagicMock()
        mock_client_instance.post = AsyncMock(return_value=mock_response)
        mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
        mock_client_instance.__aexit__ = AsyncMock(return_value=None)
        mock_async_client.return_value = mock_client_instance

        service = LLMService(LLMProvider.OLLAMA)
        loop = asyncio.get_event_loop()
        result = loop.run_until_complete(service.generate_response("測試提示"))

        assert result == "模擬回應"
        mock_client_instance.post.assert_called_once()

    @patch('utils.respond.genai')
    def test_gemini_generate_response(self, mock_genai):
        """測試 Gemini 生成回應"""
        # 設置模擬返回值（新 SDK：genai.Client().models.generate_content()）
        mock_client_instance = MagicMock()
        mock_response = MagicMock()
        mock_response.text = "模擬 Gemini 回應"
        mock_client_instance.models.generate_content.return_value = mock_response
        mock_genai.Client.return_value = mock_client_instance

        # 創建服務並調用方法
        with patch.dict(os.environ, {"GOOGLE_API_KEY": "test-key"}):
            with patch.dict(CONFIG, {"GOOGLE_API_KEY": "test-key"}):
                service = LLMService(LLMProvider.GEMINI)
                loop = asyncio.get_event_loop()
                result = loop.run_until_complete(service.generate_response("測試提示"))

        # 驗證結果
        assert result == "模擬 Gemini 回應"
        mock_client_instance.models.generate_content.assert_called_once()

    def test_missing_api_key(self):
        """測試缺少 API 密鑰時的錯誤處理"""
        with patch.dict(CONFIG, {"GOOGLE_API_KEY": ""}):
            with pytest.raises(ValueError, match="GOOGLE_API_KEY not set"):
                LLMService(LLMProvider.GEMINI)

        # 無 base_url（官方端點）且無金鑰才強制 raise；自架端點有 base_url 時免金鑰
        with patch.dict(CONFIG, {"OPENAI_API_KEY": "", "OPENAI_BASE_URL": ""}):
            with pytest.raises(ValueError, match="OPENAI_API_KEY not set"):
                LLMService(LLMProvider.OPENAI)

        with patch.dict(CONFIG, {"GROQ_API_KEY": ""}):
            with pytest.raises(ValueError, match="GROQ_API_KEY not set"):
                LLMService(LLMProvider.GROQ)

    @patch('utils.respond.httpx.AsyncClient')
    def test_ollama_uses_configured_timeout(self, mock_async_client):
        """測試 Ollama 使用 CONFIG 中的 timeout 設定"""
        mock_response = MagicMock()
        mock_response.json.return_value = {"response": "回應", "prompt_eval_count": 10, "eval_count": 20}

        mock_client_instance = MagicMock()
        mock_client_instance.post = AsyncMock(return_value=mock_response)
        mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
        mock_client_instance.__aexit__ = AsyncMock(return_value=None)
        mock_async_client.return_value = mock_client_instance

        with patch.dict(CONFIG, {"LLM_REQUEST_TIMEOUT": 60}):
            service = LLMService(LLMProvider.OLLAMA)
            loop = asyncio.get_event_loop()
            loop.run_until_complete(service.generate_response("測試"))

            call_kwargs = mock_client_instance.post.call_args
            assert call_kwargs.kwargs["timeout"] == 60

    @patch('utils.respond.httpx.AsyncClient')
    def test_webui_uses_configured_timeout(self, mock_async_client):
        """測試 WebUI 使用 CONFIG 中的 timeout 設定"""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "choices": [{"message": {"content": "回應"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20}
        }

        mock_client_instance = MagicMock()
        mock_client_instance.post = AsyncMock(return_value=mock_response)
        mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
        mock_client_instance.__aexit__ = AsyncMock(return_value=None)
        mock_async_client.return_value = mock_client_instance

        with patch.dict(CONFIG, {"LLM_REQUEST_TIMEOUT": 90}):
            service = LLMService(LLMProvider.WEBUI)
            loop = asyncio.get_event_loop()
            loop.run_until_complete(service.generate_response("測試"))

            call_kwargs = mock_client_instance.post.call_args
            assert call_kwargs.kwargs["timeout"] == 90

    # ---- generate_response 進入時重置 last_token_usage（#1 / D4a）----

    @patch('utils.respond.genai')
    def test_generate_response_resets_usage_on_429(self, mock_genai):
        """429 分支回字串不寫 usage：進入時重置，殘值不遺留"""
        mock_client_instance = MagicMock()
        mock_client_instance.models.generate_content.side_effect = Exception(
            "429 Resource has been exhausted (e.g. check quota)."
        )
        mock_genai.Client.return_value = mock_client_instance

        with patch.dict(CONFIG, {"GOOGLE_API_KEY": "test-key"}):
            service = LLMService(LLMProvider.GEMINI)
            # 模擬前一次呼叫遺留的 usage
            service.last_token_usage = {"input_tokens": 5, "output_tokens": 5}
            loop = asyncio.get_event_loop()
            result = loop.run_until_complete(service.generate_response("測試"))

        assert "🔄" in result  # 429 友善訊息
        assert service.last_token_usage == {"input_tokens": 0, "output_tokens": 0}

    @patch('utils.respond.genai')
    def test_generate_response_resets_usage_when_no_usage_metadata(self, mock_genai):
        """回應無 usage_metadata 時，last_token_usage 為重置後的 0，而非殘值"""
        mock_client_instance = MagicMock()
        mock_response = MagicMock()
        mock_response.text = "回應"
        mock_response.usage_metadata = None  # 供應商未附 usage
        mock_client_instance.models.generate_content.return_value = mock_response
        mock_genai.Client.return_value = mock_client_instance

        with patch.dict(CONFIG, {"GOOGLE_API_KEY": "test-key"}):
            service = LLMService(LLMProvider.GEMINI)
            service.last_token_usage = {"input_tokens": 5, "output_tokens": 5}
            loop = asyncio.get_event_loop()
            result = loop.run_until_complete(service.generate_response("測試"))

        assert result == "回應"
        assert service.last_token_usage == {"input_tokens": 0, "output_tokens": 0}
