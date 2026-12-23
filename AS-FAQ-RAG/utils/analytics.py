"""
Google Sheets Analytics Service for AS-FAQ-RAG
Records usage logs to Google Sheets for tracking and analysis.
"""

import os
import json
import logging
import time
import asyncio
import threading
from datetime import datetime
from typing import Dict, List, Optional, Any
from google.oauth2.service_account import Credentials
import gspread

logger = logging.getLogger(__name__)


class AnalyticsService:
    """
    Service for logging API usage to Google Sheets.

    Records: timestamp, query, answer, language, model_name, session_id,
             chat_history, response_time, source_content, source_count, status
    """

    HEADER_ROW = [
        "時間戳記", "問題", "回答", "語言", "模型名稱",
        "Session ID", "對話歷史", "回應時間(秒)", "來源內容", "來源數量",
        "狀態", "Input Tokens", "Output Tokens", "互動管道", "嵌入站台"
    ]

    # Sheets 單格上限 50,000 字，超過整列會被拒（重試也一樣）；留點餘裕
    MAX_CELL_CHARS = 49000
    TRUNCATED_SUFFIX = "…（截斷）"

    # 補表頭失敗後隔多久再試：永久性失敗（表頭被保護、權限不足）時，
    # 不能讓每筆寫入都多打好幾次 API、在鎖底下排隊而撞到讀取額度
    HEADER_RETRY_SECONDS = 600

    # Column widths in pixels (matching 工作表1 layout)
    # Only non-default widths are listed; default is 100px
    COLUMN_WIDTHS = {
        0: 136,   # A: 時間戳記
        1: 101,   # B: 問題
        2: 483,   # C: 回答
        3: 54,    # D: 語言
        7: 83,    # H: 回應時間(秒)
        8: 328,   # I: 來源內容
        9: 60,    # J: 來源數量
    }

    def __init__(self):
        """Initialize the analytics service."""
        self.enabled = os.getenv("ENABLE_ANALYTICS", "false").lower() == "true"
        self.client: Optional[gspread.Client] = None
        self.sheet = None
        self._worksheet_cache: Dict[str, Any] = {}
        # 寫入走 thread pool：當月第一批同時進來時，取得/補表頭只能做一次
        self._worksheet_lock = threading.Lock()
        # month_key → 何時可以再試補表頭（time.monotonic）；不在表內＝已補好
        self._header_retry_at: Dict[str, float] = {}
        self.sheet_id = os.getenv("GOOGLE_SHEET_ID")

        if not self.enabled:
            logger.info("Analytics is disabled (ENABLE_ANALYTICS=false)")
            return

        if not self.sheet_id:
            logger.warning("GOOGLE_SHEET_ID not set. Analytics will be disabled.")
            self.enabled = False
            return

        try:
            self._initialize_client()
            logger.info(f"Analytics service initialized successfully. Sheet ID: {self.sheet_id}")
        except Exception as e:
            logger.error(f"Failed to initialize analytics service: {e}")
            self.enabled = False

    def _initialize_client(self):
        """Initialize Google Sheets client from environment variable JSON credentials."""
        credentials_json = os.getenv("GOOGLE_CREDENTIALS_JSON")

        if not credentials_json:
            raise ValueError("GOOGLE_CREDENTIALS_JSON not found in environment variables")

        try:
            # Parse JSON credentials from environment variable
            credentials_dict = json.loads(credentials_json)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON in GOOGLE_CREDENTIALS_JSON: {e}")

        # Create credentials object
        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive"
        ]
        credentials = Credentials.from_service_account_info(
            credentials_dict,
            scopes=scopes
        )

        # Initialize gspread client
        self.client = gspread.authorize(credentials)

        # Open the sheet
        try:
            self.sheet = self.client.open_by_key(self.sheet_id)
        except gspread.SpreadsheetNotFound:
            raise ValueError(f"Spreadsheet with ID {self.sheet_id} not found. Check GOOGLE_SHEET_ID.")
        except gspread.exceptions.APIError as e:
            raise ValueError(f"API error accessing spreadsheet: {e}")

    def _get_or_create_monthly_worksheet(self):
        """
        Get or create a worksheet for the current month (e.g., '2026-03').
        New worksheets are inserted at index 0 (leftmost) so the most recent
        month always appears first.
        """
        month_key = datetime.now().strftime("%Y-%m")

        # Return cached worksheet if available (and its header is complete)
        cached = self._worksheet_cache.get(month_key)
        if cached is not None and month_key not in self._header_retry_at:
            return cached

        with self._worksheet_lock:
            # 等鎖期間別的執行緒可能已經處理好了
            worksheet = self._worksheet_cache.get(month_key)
            if worksheet is None:
                worksheet, ready = self._open_or_create_worksheet(month_key)
                self._worksheet_cache[month_key] = worksheet
            elif month_key not in self._header_retry_at:
                return worksheet
            elif time.monotonic() < self._header_retry_at[month_key]:
                return worksheet          # 退避中，資料照寫
            else:
                ready = self._ensure_header(worksheet)
            # 補表頭碰到暫時性錯誤：過一段時間再試。不重試的話這個 process
            # 整個月都不會再補，篩選範圍也一直沒延伸
            if ready:
                self._header_retry_at.pop(month_key, None)
            else:
                self._header_retry_at[month_key] = (
                    time.monotonic() + self.HEADER_RETRY_SECONDS)
            return worksheet

    def _open_or_create_worksheet(self, month_key: str):
        """回傳 (worksheet, ready)；ready=False 表示表頭還沒補好、該再試。"""
        # Check if worksheet already exists
        existing = [ws.title for ws in self.sheet.worksheets()]
        if month_key in existing:
            worksheet = self.sheet.worksheet(month_key)
            return worksheet, self._ensure_header(worksheet)

        # Create new worksheet at position 0 (leftmost)
        worksheet = self.sheet.add_worksheet(
            title=month_key, rows=1000, cols=len(self.HEADER_ROW)
        )
        worksheet.append_row(self.HEADER_ROW, value_input_option="RAW")
        # Apply formatting: freeze, column widths, basic filter
        self._apply_worksheet_formatting(worksheet)
        # Move to leftmost position
        self.sheet.reorder_worksheets(
            [worksheet] + [ws for ws in self.sheet.worksheets() if ws.id != worksheet.id]
        )
        logger.info(f"Created new monthly worksheet: {month_key}")
        return worksheet, True

    def _ensure_header(self, worksheet) -> bool:
        """月中新增欄位時，替已存在的當月分頁補上缺的表頭（只補不改）。

        篩選範圍也要一起延伸：分頁建立時的篩選器只涵蓋舊欄位，用它排序時
        新欄不會跟著動，資料就對錯列。

        回傳 False 只代表暫時性失敗、值得下一筆再試；表頭跟預期對不上
        （有人手動改過）時不動它，記 warning 後回傳 True，免得每筆都重試。
        失敗都只記 log：表頭少一格不該擋掉資料寫入。
        """
        try:
            header = worksheet.row_values(1)
            total = len(self.HEADER_ROW)
            if header[:total] != self.HEADER_ROW[:len(header)]:
                logger.warning(
                    f"Unexpected header in {worksheet.title}, "
                    f"not adding columns: {header}")
                return True
            if len(header) >= total:
                return True
            if worksheet.col_count < total:
                worksheet.add_cols(total - worksheet.col_count)
            start = len(header) + 1
            # 順序重要：先延伸篩選、**最後**才寫表頭。表頭是「補完了沒」的
            # 判準，先寫好的話，篩選延伸失敗後重試會看到表頭完整就當作完成，
            # 篩選永遠停在舊欄位。篩選重做幾次都無害。
            self.sheet.batch_update({"requests": [
                self._clip_request(worksheet.id, start - 1),
                self._basic_filter_request(worksheet.id),
            ]})
            # 給左上角錨點即可，整列陣列會往右寫
            worksheet.update(
                [self.HEADER_ROW[start - 1:]],
                range_name=gspread.utils.rowcol_to_a1(1, start),
                value_input_option="RAW",
            )
            logger.info(f"Added missing header columns to {worksheet.title}")
            return True
        except Exception as e:
            logger.warning(f"Failed to add missing header columns: {e}")
            return False

    def _clip_request(self, sheet_id: int, start_col: int = 0) -> dict:
        """CLIP 換行，讓列高固定不被長文字撐開。

        不帶 endRowIndex（＝整欄，含之後新增的列）：快取的 row_count 會過期，
        有人刪過列時還會超出範圍，讓整個 batch_update 失敗。
        """
        return {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 0,
                    "startColumnIndex": start_col,
                    "endColumnIndex": len(self.HEADER_ROW)
                },
                "cell": {
                    "userEnteredFormat": {
                        "wrapStrategy": "CLIP"
                    }
                },
                "fields": "userEnteredFormat.wrapStrategy"
            }
        }

    def _basic_filter_request(self, sheet_id: int) -> dict:
        """涵蓋全部欄位的篩選器（依時間戳記、語言排序）。"""
        return {
            "setBasicFilter": {
                "filter": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "startColumnIndex": 0,
                        "endColumnIndex": len(self.HEADER_ROW)
                    },
                    "sortSpecs": [
                        {"dimensionIndex": 0, "sortOrder": "ASCENDING"},
                        {"dimensionIndex": 3, "sortOrder": "ASCENDING"},
                    ]
                }
            }
        }

    def _apply_worksheet_formatting(self, worksheet):
        """
        Apply standard formatting to a worksheet:
        - Freeze header row (row 1)
        - Set custom column widths
        - Fix row height to 21px with CLIP text wrapping
        - Add basic filter with sort specs (col A ascending, col D ascending)
        """
        sheet_id = worksheet.id
        row_count = worksheet.row_count
        requests = []

        # Freeze header row
        requests.append({
            "updateSheetProperties": {
                "properties": {
                    "sheetId": sheet_id,
                    "gridProperties": {"frozenRowCount": 1}
                },
                "fields": "gridProperties.frozenRowCount"
            }
        })

        # Set custom column widths
        for col_index, width in self.COLUMN_WIDTHS.items():
            requests.append({
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": col_index,
                        "endIndex": col_index + 1
                    },
                    "properties": {"pixelSize": width},
                    "fields": "pixelSize"
                }
            })

        # Fix all row heights to 21px
        requests.append({
            "updateDimensionProperties": {
                "range": {
                    "sheetId": sheet_id,
                    "dimension": "ROWS",
                    "startIndex": 0,
                    "endIndex": row_count
                },
                "properties": {"pixelSize": 21},
                "fields": "pixelSize"
            }
        })

        # Set text wrapping to CLIP so rows don't auto-expand
        requests.append(self._clip_request(sheet_id))

        # Add basic filter with sort specs
        requests.append(self._basic_filter_request(sheet_id))

        self.sheet.batch_update({"requests": requests})
        logger.info(f"Applied formatting to worksheet: {worksheet.title}")

    def _fit_cell(self, value):
        """截到 Sheets 單格上限內：來源全文加上長對話歷史可能超過，
        超過的話整列被拒，重試也一樣，這一輪紀錄就整列遺失。"""
        if isinstance(value, str) and len(value) > self.MAX_CELL_CHARS:
            keep = self.MAX_CELL_CHARS - len(self.TRUNCATED_SUFFIX)
            return value[:keep] + self.TRUNCATED_SUFFIX
        return value

    def _format_timestamp(self) -> str:
        """Format current timestamp in ISO 8601 format with timezone."""
        return datetime.now().astimezone().isoformat()

    def _format_sources(self, sources: List[str]) -> str:
        """
        Format sources into readable text for Sheet cell.
        Extracts titles and contexts from formatted source strings.
        Each source as: "Title: {title}\nContext: {context}\n\n"
        """
        if not sources:
            return ""

        # Extract titles and contexts from formatted strings
        # Format: "## Title \n\n{title}\n\n## Context \n\n{context}\n\n## Source \n\n{url}"
        formatted_sources = []
        for idx, source in enumerate(sources, 1):
            try:
                # dict 形狀：{title, url}，或帶內文的 chunk（title / context / url）
                if isinstance(source, dict):
                    title = str(source.get("title") or "").strip() or "N/A"
                    context = str(source.get("context") or "").strip()
                    url = str(source.get("url") or "").strip() or "N/A"
                    lines = [f"[{idx}] Title: {title}"]
                    if context:
                        lines.append(f"Context: {context}")
                    lines.append(f"URL: {url}")
                    formatted_sources.append("\n".join(lines))
                elif isinstance(source, str) and "## Title" in source:
                    # Extract title
                    title_start = source.find("## Title") + len("## Title \n\n")
                    title_end = source.find("\n\n## Context")

                    # Extract context
                    context_start = source.find("## Context") + len("## Context \n\n")
                    context_end = source.find("\n\n## Source")

                    if title_start > 0 and title_end > title_start:
                        title = source[title_start:title_end].strip()
                    else:
                        title = "N/A"

                    if context_start > 0 and context_end > context_start:
                        context = source[context_start:context_end].strip()
                    else:
                        context = "N/A"

                    # Format: [序號] Title: xxx\nContext: xxx
                    formatted_sources.append(f"[{idx}] Title: {title}\nContext: {context}")
            except Exception as e:
                logger.warning(f"Failed to extract content from source: {e}")
                continue

        return "\n\n".join(formatted_sources) if formatted_sources else "N/A"

    def _get_source_count(self, sources: List[str]) -> int:
        """Get the count of sources."""
        return len(sources) if sources else 0

    def _format_chat_history(self, chat_history: List[Dict[str, str]]) -> str:
        """
        Format chat history into JSON string for Sheet cell.

        Args:
            chat_history: List of conversation exchanges with User/Assistant keys

        Returns:
            JSON string representation of chat history
        """
        if not chat_history:
            return "[]"

        try:
            # 太長時從最舊的回合丟起，維持合法 JSON：交給 _fit_cell 從中間
            # 截斷的話，之後用 json.loads 讀這欄的腳本都會失敗
            history = list(chat_history)
            out = json.dumps(history, ensure_ascii=False)
            while len(out) > self.MAX_CELL_CHARS and len(history) > 1:
                history.pop(0)
                out = json.dumps(history, ensure_ascii=False)
            if len(out) > self.MAX_CELL_CHARS:
                # 只剩一輪還是太長：截掉這一輪裡的長字串
                entry = history[0] if isinstance(history[0], dict) else {}
                budget = self.MAX_CELL_CHARS // 2 - 200
                history = [{
                    k: (v[:budget] + self.TRUNCATED_SUFFIX
                        if isinstance(v, str) and len(v) > budget else v)
                    for k, v in entry.items()}]
                out = json.dumps(history, ensure_ascii=False)
            if len(out) > self.MAX_CELL_CHARS:
                # 跳脫字元（\n、引號）讓 JSON 膨脹超過預算：寧可空也不寫壞的
                logger.warning("Chat history too long for one cell, dropped")
                return "[]"
            return out
        except Exception as e:
            logger.warning(f"Failed to format chat history: {e}")
            return "[]"

    async def log_query(
        self,
        query: str,
        answer: str,
        language: str,
        model_name: str,
        session_id: str,
        chat_history: List[Dict[str, str]],
        response_time: float,
        sources: List[str],
        input_tokens: int = 0,
        output_tokens: int = 0,
        status: str = "success",
        source: str = "unknown",
        scope: str = ""
    ):
        """
        Log a query to Google Sheets asynchronously.

        Args:
            query: User's question
            answer: Generated answer
            language: Detected language (zh/en)
            model_name: LLM model name (e.g., "gpt-4o", "gemini-2.0-flash-001")
            session_id: Session ID for tracking user conversations
            chat_history: List of conversation history exchanges
            response_time: Time taken to generate response (seconds)
            sources: List of formatted source strings
            input_tokens: Number of input tokens used
            output_tokens: Number of output tokens used
            status: Status of the request (success/error)
            source: Interaction source (web/telegram)
            scope: Embedding site/department tag from the widget (e.g. "its");
                   empty for the full-page site or Telegram. Used for per-site
                   usage analytics only (does not affect retrieval in v1).
        """
        if not self.enabled:
            return

        # Run the blocking operation in a thread pool
        await asyncio.get_event_loop().run_in_executor(
            None,
            self._log_query_sync,
            query,
            answer,
            language,
            model_name,
            session_id,
            chat_history,
            response_time,
            sources,
            input_tokens,
            output_tokens,
            status,
            source,
            scope
        )

    def _log_query_sync(
        self,
        query: str,
        answer: str,
        language: str,
        model_name: str,
        session_id: str,
        chat_history: List[Dict[str, str]],
        response_time: float,
        sources: List[str],
        input_tokens: int,
        output_tokens: int,
        status: str,
        source: str,
        scope: str = ""
    ):
        """
        Synchronous method to log query to Google Sheets.
        Called by log_query() in a thread pool.
        """
        try:
            # Prepare row data matching sheet columns:
            # 時間戳記 | 問題 | 回答 | 語言 | 模型名稱 | Session ID | 對話歷史 | 回應時間(秒) | 來源內容 | 來源數量 | 狀態 | Input Tokens | Output Tokens | 互動管道 | 嵌入站台
            row_data = [
                self._format_timestamp(),
                query,
                answer,
                language,
                model_name,
                session_id,
                self._format_chat_history(chat_history),
                round(response_time, 3),  # Round to 3 decimal places
                self._format_sources(sources),
                self._get_source_count(sources),
                status,
                input_tokens,
                output_tokens,
                source,
                scope,
            ]
            row_data = [self._fit_cell(v) for v in row_data]

            # Append row to monthly worksheet
            # RAW：問題、回答都可能以「=」開頭（使用者輸入或模型輸出），
            # USER_ENTERED 會讓 Sheets 當公式執行（例如 IMPORTDATA 外送表內
            # 資料）。Telegram 不經過 Express 的輸入驗證。
            worksheet = self._get_or_create_monthly_worksheet()
            worksheet.append_row(row_data, value_input_option="RAW")

            logger.info(f"Logged query to analytics: status={status}, response_time={response_time:.3f}s")

        except gspread.exceptions.APIError as e:
            logger.error(f"Google Sheets API error while logging: {e}")
            # Retry once after a brief delay
            try:
                time.sleep(1)
                # 重新取分頁：APIError 也可能是取分頁時丟的，那時還沒有 worksheet
                worksheet = self._get_or_create_monthly_worksheet()
                worksheet.append_row(row_data, value_input_option="RAW")
                logger.info("Retry successful")
            except Exception as retry_error:
                logger.error(f"Retry failed: {retry_error}")

        except Exception as e:
            logger.error(f"Unexpected error logging to analytics: {e}")


# Global analytics service instance
_analytics_service: Optional[AnalyticsService] = None


def get_analytics_service() -> AnalyticsService:
    """Get or create the global analytics service instance."""
    global _analytics_service
    if _analytics_service is None:
        _analytics_service = AnalyticsService()
    return _analytics_service
