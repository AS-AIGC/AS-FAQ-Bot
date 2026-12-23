"""
LLM JSON 輸出解析工具

所有 agentic agent 的 JSON 呼叫一律走 generate_json()：
strip markdown code fence → json.loads → 必要欄位驗證 → 失敗重試 → 再失敗回傳 fallback。
任何解析失敗都不會讓請求失敗，由各 agent 定義的 fallback 退化成 vanilla 行為。
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 抓出 ```json ... ``` 或 ``` ... ``` code fence 內容
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def parse_json_response(text: str) -> Optional[Dict[str, Any]]:
    """
    從 LLM 回應文字解析 JSON 物件

    Args:
        text: LLM 原始回應（可能包含 code fence 或前後雜訊）

    Returns:
        解析後的 dict，失敗回傳 None
    """
    if not text:
        return None
    candidate = text.strip()

    fence_match = _CODE_FENCE_RE.search(candidate)
    if fence_match:
        candidate = fence_match.group(1).strip()

    # 直接解析
    try:
        result = json.loads(candidate)
        return result if isinstance(result, dict) else None
    except json.JSONDecodeError:
        pass

    # 退而求其次：抓第一個 { 到最後一個 } 的區段（容忍前後雜訊）
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start != -1 and end > start:
        try:
            result = json.loads(candidate[start:end + 1])
            return result if isinstance(result, dict) else None
        except json.JSONDecodeError:
            pass

    return None


def parse_bool_field(value: Any, default: bool) -> bool:
    """
    嚴格解析 LLM 輸出的布林欄位。

    LLM 可能回傳字串 "false" 而非布林 false，直接 bool() 轉型會把它反轉成 True
    （非空字串皆為 truthy）。只接受 bool 與 "true"/"false" 字串，其他一律回傳 default。
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
    return default


async def generate_json(
    llm_service,
    prompt: str,
    required_keys: Optional[List[str]] = None,
    retries: int = 1,
    fallback: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    呼叫 LLM 並解析 JSON 輸出，失敗時重試，仍失敗回傳 fallback

    Args:
        llm_service: LLMService 實例（需有 async generate_response）
        prompt: 要求 JSON 輸出的 prompt
        required_keys: 解析結果必須包含的欄位，缺少視為失敗
        retries: 失敗後的重試次數
        fallback: 全部失敗時的回傳值

    Returns:
        解析並驗證後的 dict，或 fallback

    Token 計量：解析失敗會重試（多次 LLM 呼叫），但呼叫端（orchestrator
    `_add_tokens` / vanilla `_accumulate_tokens`）只讀一次 `last_token_usage`。
    此處累加每次呼叫的 usage，回傳前把 `last_token_usage` 覆寫為總和，使含
    retry 的一次操作被完整計入。依賴 `generate_response` 進入時重置 usage
    （見 respond.py），否則無 usage 的 attempt 會重複計入殘值。

    累加與寫回都放在 `finally`：每次呼叫一結束（成功或丟例外）就累加，函式
    不論從哪個出口離開都寫回總和——之後在迴圈裡加新的 continue／return 分支，
    也不會漏計。
    """
    acc = {"input_tokens": 0, "output_tokens": 0}
    try:
        for attempt in range(retries + 1):
            try:
                response = await llm_service.generate_response(prompt)
            except Exception as e:
                logger.warning(f"generate_json LLM call failed (attempt {attempt + 1}): {e}")
                continue
            finally:
                # 在 continue 之前就會執行：成功或失敗都把這次的 usage 加進去
                _accumulate_usage(acc, llm_service)

            parsed = parse_json_response(response)
            if parsed is None:
                logger.warning(f"generate_json parse failed (attempt {attempt + 1}): {response[:200] if response else response}")
                continue

            if required_keys and any(key not in parsed for key in required_keys):
                missing = [key for key in required_keys if key not in parsed]
                logger.warning(f"generate_json missing keys {missing} (attempt {attempt + 1})")
                continue

            return parsed

        return fallback
    finally:
        _set_usage(llm_service, acc)


def _accumulate_usage(acc: Dict[str, int], llm_service) -> None:
    """把該次呼叫的 last_token_usage 累加到 acc"""
    usage = getattr(llm_service, "last_token_usage", None) or {}
    acc["input_tokens"] += usage.get("input_tokens", 0)
    acc["output_tokens"] += usage.get("output_tokens", 0)


def _set_usage(llm_service, acc: Dict[str, int]) -> None:
    """把累計 usage 寫回 last_token_usage，供呼叫端一次讀取到含 retry 的總和"""
    llm_service.last_token_usage = dict(acc)
