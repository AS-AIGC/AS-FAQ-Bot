import os
import sys
import pytest
from unittest.mock import MagicMock, AsyncMock

# 設定測試環境，提供模擬（mock）對象以便測試時使用。

# 將專案根目錄添加到 Python 路徑
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# analytics 一律關閉，**且必須在這裡設而不是用 fixture**。
#
# 原因：`AnalyticsService` 是在 `get_analytics_service()` 第一次被呼叫時建構的，
# 建構當下就從環境變數讀 `ENABLE_ANALYTICS` 決定 `enabled`，之後是 singleton。
# fixture 在測試開始後才跑，那時已經來不及。這裡是 conftest 模組層，早於任何
# 測試模組 import，而 `utils/respond.py` 的 `load_dotenv()` 沒有帶
# `override=True`，所以本機 `.env` 覆蓋不掉這一行。
#
# 沒有這道的話，本機 `.env` 開了 analytics 時，測試會真的寫進正式的 Google Sheet。
#
# 需要測 analytics 本身的測試自行以 `patch.dict('os.environ', ...)` 開啟
# （`tests/test_analytics.py` 已經是這樣做，且 worksheet 都有 mock）。
os.environ["ENABLE_ANALYTICS"] = "false"


@pytest.fixture(autouse=True)
def force_vanilla_mode(monkeypatch):
    """
    測試不受本機 .env 的 AGENTIC_MODE 影響：預設一律走 vanilla 路徑。
    需要測試 agentic 行為的測試自行以 patch.dict(CONFIG, {"AGENTIC_MODE": True}) 開啟。
    """
    from utils.respond import CONFIG
    monkeypatch.setitem(CONFIG, "AGENTIC_MODE", False)

@pytest.fixture
def mock_llm_service():
    """提供 LLMService 的 Mock 對象以便測試"""
    mock_service = MagicMock()
    # 使用 AsyncMock 以模擬異步 generate_response 方法
    mock_service.generate_response = AsyncMock(return_value="這是一個模擬的 LLM 回應")
    return mock_service

@pytest.fixture
def mock_sentence_transformer():
    """提供 SentenceTransformer 的 Mock 對象以便測試"""
    mock_transformer = MagicMock()
    mock_transformer.encode.return_value = [[0.1, 0.2, 0.3, 0.4, 0.5]]
    return mock_transformer

@pytest.fixture
def mock_faiss_index():
    """提供 FAISS Index 的 Mock 對象以便測試"""
    mock_index = MagicMock()
    mock_index.search.return_value = ([0.1, 0.2, 0.3], [[0, 1, 2]])
    return mock_index