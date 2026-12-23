import pytest
import json
from unittest.mock import patch, MagicMock
from utils.analytics import AnalyticsService, get_analytics_service


class TestAnalyticsServiceInit:
    """AnalyticsService 初始化測試"""

    @patch.dict('os.environ', {'ENABLE_ANALYTICS': 'false'}, clear=False)
    def test_disabled_by_default(self):
        """ENABLE_ANALYTICS=false 時應停用"""
        service = AnalyticsService()
        assert service.enabled is False

    @patch.dict('os.environ', {
        'ENABLE_ANALYTICS': 'true', 'GOOGLE_SHEET_ID': ''
    }, clear=False)
    def test_disabled_when_sheet_id_missing(self):
        """GOOGLE_SHEET_ID 未設定時應自動停用"""
        service = AnalyticsService()
        assert service.enabled is False

    @patch.dict('os.environ', {
        'ENABLE_ANALYTICS': 'true',
        'GOOGLE_SHEET_ID': 'test-sheet-id',
        'GOOGLE_CREDENTIALS_JSON': '',
    }, clear=False)
    def test_disabled_when_credentials_missing(self):
        """未設定 credentials 時應自動停用"""
        service = AnalyticsService()
        assert service.enabled is False

    @patch.dict('os.environ', {
        'ENABLE_ANALYTICS': 'true',
        'GOOGLE_SHEET_ID': 'test-sheet-id',
        'GOOGLE_CREDENTIALS_JSON': 'invalid-json',
    }, clear=False)
    def test_disabled_when_credentials_invalid(self):
        service = AnalyticsService()
        assert service.enabled is False


class TestFormatSources:
    """_format_sources 測試"""

    def setup_method(self):
        with patch.dict('os.environ', {'ENABLE_ANALYTICS': 'false'}):
            self.service = AnalyticsService()

    def test_empty_sources(self):
        assert self.service._format_sources([]) == ""

    def test_format_valid_source(self):
        source = "## Title \n\n測試標題\n\n## Context \n\n測試內容\n\n## Source \n\nhttps://example.com"
        result = self.service._format_sources([source])
        assert "測試標題" in result
        assert "測試內容" in result
        assert "[1]" in result

    def test_format_multiple_sources(self):
        sources = [
            "## Title \n\n標題1\n\n## Context \n\n內容1\n\n## Source \n\nurl1",
            "## Title \n\n標題2\n\n## Context \n\n內容2\n\n## Source \n\nurl2",
        ]
        result = self.service._format_sources(sources)
        assert "[1]" in result
        assert "[2]" in result
        assert "標題1" in result
        assert "標題2" in result

    def test_format_malformed_source(self):
        """格式不正確的 source 不應導致錯誤"""
        result = self.service._format_sources(["some random text"])
        assert result == "N/A" or result == ""

    def test_format_dict_source(self):
        """dict 型 source（{title, url}）不可落成 N/A"""
        result = self.service._format_sources(
            [{"title": "VPN 申請", "url": "https://its.example.edu.tw/vpn"}])
        assert result == (
            "[1] Title: VPN 申請\nURL: https://its.example.edu.tw/vpn")

    def test_format_dict_source_keeps_context(self):
        """dict 型 chunk 帶內文時不可丟掉 Context"""
        result = self.service._format_sources([{
            "title": "VPN 申請", "context": "請洽資訊處",
            "url": "https://its.example.edu.tw/vpn"}])
        assert result == ("[1] Title: VPN 申請\nContext: 請洽資訊處\n"
                          "URL: https://its.example.edu.tw/vpn")


class TestFormatChatHistory:
    """_format_chat_history 測試"""

    def setup_method(self):
        with patch.dict('os.environ', {'ENABLE_ANALYTICS': 'false'}):
            self.service = AnalyticsService()

    def test_empty_history(self):
        assert self.service._format_chat_history([]) == "[]"

    def test_valid_history(self):
        history = [{"User": "你好", "Assistant": "您好！"}]
        result = self.service._format_chat_history(history)
        parsed = json.loads(result)
        assert len(parsed) == 1
        assert parsed[0]["User"] == "你好"

    def test_history_with_chinese(self):
        """確保中文不會被 escape"""
        history = [{"User": "中央研究院在哪裡？", "Assistant": "中央研究院位於台北市南港區。"}]
        result = self.service._format_chat_history(history)
        assert "中央研究院" in result


class TestFormatTimestamp:
    """_format_timestamp 測試"""

    def setup_method(self):
        with patch.dict('os.environ', {'ENABLE_ANALYTICS': 'false'}):
            self.service = AnalyticsService()

    def test_returns_iso_format(self):
        ts = self.service._format_timestamp()
        # ISO 8601 格式應包含 T 分隔符
        assert "T" in ts


class TestGetSourceCount:
    """_get_source_count 測試"""

    def setup_method(self):
        with patch.dict('os.environ', {'ENABLE_ANALYTICS': 'false'}):
            self.service = AnalyticsService()

    def test_empty(self):
        assert self.service._get_source_count([]) == 0

    def test_with_sources(self):
        assert self.service._get_source_count(["a", "b", "c"]) == 3

    def test_none(self):
        assert self.service._get_source_count(None) == 0


class TestLogQuerySync:
    """_log_query_sync 重試邏輯測試"""

    def setup_method(self):
        with patch.dict('os.environ', {'ENABLE_ANALYTICS': 'false'}):
            self.service = AnalyticsService()
            self.service.enabled = True

    @patch('utils.analytics.time.sleep')
    def test_retry_on_api_error(self, mock_sleep):
        """API 錯誤時應重試一次"""
        import gspread.exceptions
        mock_worksheet = MagicMock()
        mock_worksheet.append_row.side_effect = [
            gspread.exceptions.APIError(MagicMock(status_code=429)),
            None  # 重試成功
        ]
        self.service._get_or_create_monthly_worksheet = MagicMock(return_value=mock_worksheet)

        self.service._log_query_sync(
            query="test",
            answer="answer",
            language="zh",
            model_name="test-model",
            session_id="session-1",
            chat_history=[],
            response_time=1.234,
            sources=[],
            input_tokens=100,
            output_tokens=50,
            status="success",
            source="web"
        )

        assert mock_worksheet.append_row.call_count == 2
        mock_sleep.assert_called_once_with(1)

    def test_success_without_retry(self):
        """正常情況不應重試"""
        mock_worksheet = MagicMock()
        self.service._get_or_create_monthly_worksheet = MagicMock(return_value=mock_worksheet)

        self.service._log_query_sync(
            query="test",
            answer="answer",
            language="en",
            model_name="test-model",
            session_id="session-1",
            chat_history=[],
            response_time=0.5,
            sources=[],
            input_tokens=0,
            output_tokens=0,
            status="success",
            source="web"
        )

        mock_worksheet.append_row.assert_called_once()

    @patch('utils.analytics.time.sleep')
    def test_retry_when_opening_worksheet_hits_api_error(self, mock_sleep):
        """APIError 也可能在取分頁時發生：重試要重新取分頁，不能用未指派的變數"""
        import gspread.exceptions
        mock_worksheet = MagicMock()
        self.service._get_or_create_monthly_worksheet = MagicMock(
            side_effect=[
                gspread.exceptions.APIError(MagicMock(status_code=429)),
                mock_worksheet])

        self.service._log_query_sync(
            query="q", answer="a", language="zh", model_name="m",
            session_id="s", chat_history=[], response_time=0.1,
            sources=[], input_tokens=0, output_tokens=0,
            status="success", source="web")

        mock_worksheet.append_row.assert_called_once()

    def test_long_chat_history_stays_valid_json(self):
        """對話歷史太長時從最舊的丟，結果仍是合法 JSON（截斷字串會壞掉）"""
        history = [{"User": f"q{i}", "Assistant": "x" * 10000}
                   for i in range(10)]
        out = self.service._format_chat_history(history)
        assert len(out) <= AnalyticsService.MAX_CELL_CHARS
        parsed = json.loads(out)
        assert parsed[-1]["User"] == "q9"
        assert len(parsed) < 10

    def test_single_huge_history_entry_stays_valid_json(self):
        history = [{"User": "q", "Assistant": "x" * 60000}]
        out = self.service._format_chat_history(history)
        assert len(out) <= AnalyticsService.MAX_CELL_CHARS
        assert json.loads(out)[0]["User"] == "q"

    def test_long_cell_is_truncated_under_sheets_limit(self):
        """單格超過 Sheets 上限（50,000 字）整列會被拒：要截斷而不是遺失"""
        mock_worksheet = MagicMock()
        self.service._get_or_create_monthly_worksheet = MagicMock(
            return_value=mock_worksheet)

        self.service._log_query_sync(
            query="q", answer="a" * 60000, language="zh",
            model_name="m", session_id="s", chat_history=[],
            response_time=0.1, sources=[], input_tokens=0,
            output_tokens=0, status="success", source="web")

        row = mock_worksheet.append_row.call_args.args[0]
        assert len(row[2]) <= AnalyticsService.MAX_CELL_CHARS
        assert row[2].endswith("…（截斷）")
        assert row[1] == "q"

    def test_row_matches_header_and_is_written_raw(self):
        """欄數與表頭一致，且以 RAW 寫入"""
        mock_worksheet = MagicMock()
        self.service._get_or_create_monthly_worksheet = MagicMock(
            return_value=mock_worksheet)

        self.service._log_query_sync(
            query="=1+1", answer="a", language="zh",
            model_name="m", session_id="s", chat_history=[],
            response_time=0.1, sources=[], input_tokens=0,
            output_tokens=0, status="success", source="web", scope="demo")

        row = mock_worksheet.append_row.call_args.args[0]
        # 照原樣寫入：「=」開頭的使用者輸入或模型回答不可被當成公式執行
        assert mock_worksheet.append_row.call_args.kwargs[
            "value_input_option"] == "RAW"
        assert AnalyticsService.HEADER_ROW[-1] == "嵌入站台"
        assert len(row) == len(AnalyticsService.HEADER_ROW)
        assert row[1] == "=1+1"
        assert row[-1] == "demo"


class TestMonthlyWorksheet:
    """_get_or_create_monthly_worksheet 測試"""

    def setup_method(self):
        with patch.dict('os.environ', {'ENABLE_ANALYTICS': 'false'}):
            self.service = AnalyticsService()

    @patch('utils.analytics.datetime')
    def test_creates_new_worksheet(self, mock_datetime):
        """當月工作表不存在時應建立並移到最左邊"""
        mock_datetime.now.return_value.strftime.return_value = "2026-03"

        mock_existing_ws = MagicMock()
        mock_existing_ws.title = "2026-02"
        mock_existing_ws.id = 1

        mock_new_ws = MagicMock()
        mock_new_ws.id = 2

        mock_sheet = MagicMock()
        mock_sheet.worksheets.return_value = [mock_existing_ws]
        mock_sheet.add_worksheet.return_value = mock_new_ws
        self.service.sheet = mock_sheet

        result = self.service._get_or_create_monthly_worksheet()

        assert result == mock_new_ws
        mock_sheet.add_worksheet.assert_called_once_with(
            title="2026-03", rows=1000, cols=len(AnalyticsService.HEADER_ROW)
        )
        mock_new_ws.append_row.assert_called_once()
        mock_sheet.reorder_worksheets.assert_called_once()

    @patch('utils.analytics.datetime')
    def test_returns_existing_worksheet(self, mock_datetime):
        """當月工作表已存在時應直接回傳"""
        mock_datetime.now.return_value.strftime.return_value = "2026-03"

        mock_ws = MagicMock()
        mock_ws.title = "2026-03"

        mock_sheet = MagicMock()
        mock_sheet.worksheets.return_value = [mock_ws]
        mock_sheet.worksheet.return_value = mock_ws
        self.service.sheet = mock_sheet

        result = self.service._get_or_create_monthly_worksheet()

        assert result == mock_ws
        mock_sheet.add_worksheet.assert_not_called()

    @patch('utils.analytics.datetime')
    def test_existing_worksheet_gets_missing_header(self, mock_datetime):
        """月中上線新欄位：舊分頁表頭少一欄，要補上表頭（必要時加欄）"""
        mock_datetime.now.return_value.strftime.return_value = "2026-10"
        header = AnalyticsService.HEADER_ROW

        mock_ws = MagicMock()
        mock_ws.title = "2026-10"
        mock_ws.col_count = len(header) - 1
        mock_ws.row_values.return_value = header[:-1]

        mock_sheet = MagicMock()
        mock_sheet.worksheets.return_value = [mock_ws]
        mock_sheet.worksheet.return_value = mock_ws
        self.service.sheet = mock_sheet

        self.service._get_or_create_monthly_worksheet()

        mock_ws.add_cols.assert_called_once_with(1)
        # 一次寫完缺的表頭，不是一格一次 API
        mock_ws.update.assert_called_once_with(
            [[header[-1]]], range_name="O1", value_input_option="RAW")
        # 篩選範圍要延伸到新欄，否則用篩選器排序時新欄不跟著動 → 資料錯位
        requests = mock_sheet.batch_update.call_args.args[0]["requests"]
        flt = [r for r in requests if "setBasicFilter" in r]
        assert flt[0]["setBasicFilter"]["filter"]["range"][
            "endColumnIndex"] == len(header)
        # CLIP 不帶列數：快取的 row_count 可能過期（有人刪列就超出範圍、
        # 整個 batch 失敗），不指定就是整欄
        clip = [r for r in requests if "repeatCell" in r]
        assert "endRowIndex" not in clip[0]["repeatCell"]["range"]

    @patch('utils.analytics.datetime')
    def test_header_fix_failure_is_retried_next_write(self, mock_datetime):
        """補表頭碰到暫時性錯誤：不可快取分頁，否則整個月都不會再補"""
        mock_datetime.now.return_value.strftime.return_value = "2026-10"
        header = AnalyticsService.HEADER_ROW

        mock_ws = MagicMock()
        mock_ws.title = "2026-10"
        mock_ws.col_count = len(header)
        mock_ws.row_values.return_value = header[:-1]
        mock_ws.update.side_effect = [Exception("429"), None]

        mock_sheet = MagicMock()
        mock_sheet.worksheets.return_value = [mock_ws]
        mock_sheet.worksheet.return_value = mock_ws
        self.service.sheet = mock_sheet

        clock = [1000.0]
        with patch('utils.analytics.time.monotonic',
                   side_effect=lambda: clock[0]):
            assert self.service._get_or_create_monthly_worksheet() == mock_ws
            # 退避期間內不重試：永久性失敗時不能每筆寫入都多打好幾次 API
            self.service._get_or_create_monthly_worksheet()
            assert mock_ws.update.call_count == 1
            clock[0] += AnalyticsService.HEADER_RETRY_SECONDS + 1
            self.service._get_or_create_monthly_worksheet()
            assert mock_ws.update.call_count == 2
            # 成功後不再重試
            clock[0] += AnalyticsService.HEADER_RETRY_SECONDS + 1
            self.service._get_or_create_monthly_worksheet()
            assert mock_ws.update.call_count == 2

    @patch('utils.analytics.datetime')
    def test_filter_extended_before_header_written(self, mock_datetime):
        """先延伸篩選、再寫表頭：延伸失敗時表頭不能先寫好，
        否則重試時看到表頭完整就當作完成，篩選永遠停在舊欄位"""
        mock_datetime.now.return_value.strftime.return_value = "2026-10"
        header = AnalyticsService.HEADER_ROW

        mock_ws = MagicMock()
        mock_ws.title = "2026-10"
        mock_ws.col_count = len(header)
        mock_ws.row_values.return_value = header[:-1]

        mock_sheet = MagicMock()
        mock_sheet.worksheets.return_value = [mock_ws]
        mock_sheet.worksheet.return_value = mock_ws
        mock_sheet.batch_update.side_effect = Exception("503")
        self.service.sheet = mock_sheet

        assert self.service._ensure_header(mock_ws) is False
        mock_ws.update.assert_not_called()

    @patch('utils.analytics.datetime')
    def test_unexpected_header_is_left_alone(self, mock_datetime):
        """表頭跟預期對不上（有人手動改過）：不補、不覆蓋，也不每次重試"""
        mock_datetime.now.return_value.strftime.return_value = "2026-10"
        header = AnalyticsService.HEADER_ROW

        mock_ws = MagicMock()
        mock_ws.title = "2026-10"
        mock_ws.col_count = len(header)
        mock_ws.row_values.return_value = header[:-2] + ["備註"]

        mock_sheet = MagicMock()
        mock_sheet.worksheets.return_value = [mock_ws]
        mock_sheet.worksheet.return_value = mock_ws
        self.service.sheet = mock_sheet

        self.service._get_or_create_monthly_worksheet()

        mock_ws.update.assert_not_called()
        mock_ws.add_cols.assert_not_called()
        assert "2026-10" in self.service._worksheet_cache

    @patch('utils.analytics.datetime')
    def test_concurrent_cache_miss_adds_columns_once(self, mock_datetime):
        """部署後第一批寫入同時進來：只能補一次欄位"""
        import threading
        mock_datetime.now.return_value.strftime.return_value = "2026-10"
        header = AnalyticsService.HEADER_ROW

        mock_ws = MagicMock()
        mock_ws.title = "2026-10"
        mock_ws.col_count = len(header) - 1
        mock_ws.row_values.return_value = header[:-1]

        mock_sheet = MagicMock()
        mock_sheet.worksheets.return_value = [mock_ws]
        mock_sheet.worksheet.return_value = mock_ws
        self.service.sheet = mock_sheet

        threads = [threading.Thread(
            target=self.service._get_or_create_monthly_worksheet)
            for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        mock_ws.add_cols.assert_called_once_with(1)

    @patch('utils.analytics.datetime')
    def test_existing_worksheet_with_full_header_untouched(self, mock_datetime):
        mock_datetime.now.return_value.strftime.return_value = "2026-10"
        header = AnalyticsService.HEADER_ROW

        mock_ws = MagicMock()
        mock_ws.title = "2026-10"
        mock_ws.col_count = len(header)
        mock_ws.row_values.return_value = list(header)

        mock_sheet = MagicMock()
        mock_sheet.worksheets.return_value = [mock_ws]
        mock_sheet.worksheet.return_value = mock_ws
        self.service.sheet = mock_sheet

        self.service._get_or_create_monthly_worksheet()

        mock_ws.add_cols.assert_not_called()
        mock_ws.update.assert_not_called()

    @patch('utils.analytics.datetime')
    def test_caches_worksheet(self, mock_datetime):
        """應快取工作表，避免重複查詢"""
        mock_datetime.now.return_value.strftime.return_value = "2026-03"

        mock_ws = MagicMock()
        self.service._worksheet_cache["2026-03"] = mock_ws

        result = self.service._get_or_create_monthly_worksheet()

        assert result == mock_ws


class TestLogQueryAsync:
    """log_query 非同步測試"""

    @pytest.mark.asyncio
    async def test_skips_when_disabled(self):
        """停用時不應執行任何操作"""
        with patch.dict('os.environ', {'ENABLE_ANALYTICS': 'false'}):
            service = AnalyticsService()
        service._log_query_sync = MagicMock()

        await service.log_query(
            query="test", answer="ans", language="zh",
            model_name="m", session_id="s",
            chat_history=[], response_time=1.0,
            sources=[], input_tokens=0, output_tokens=0,
            status="success"
        )

        service._log_query_sync.assert_not_called()


class TestGetAnalyticsService:
    """get_analytics_service singleton 測試"""

    def test_returns_same_instance(self):
        """應回傳同一個 instance"""
        import utils.analytics as mod
        mod._analytics_service = None
        with patch.dict('os.environ', {'ENABLE_ANALYTICS': 'false'}):
            s1 = get_analytics_service()
            s2 = get_analytics_service()
        assert s1 is s2
        # 清理
        mod._analytics_service = None
