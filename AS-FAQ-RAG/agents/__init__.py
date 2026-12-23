"""
Agentic RAG agents package

多代理 RAG 流程：
Triage（分診）→ Query Rewriter（查詢改寫）→ Retriever（搜尋扇出）
→ Sufficiency（充分性判斷）→ Synthesizer（有依據的最終生成），
由 Orchestrator（程式狀態機，非 LLM）控制整體流程。

設計原則：任何 agent 失效都退化成現行 vanilla 行為，不能讓請求失敗。
AGENTIC_MODE=false 時本 package 完全不會被載入。
"""
