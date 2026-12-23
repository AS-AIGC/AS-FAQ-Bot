# utils

Core modules of the AS-FAQ-RAG back end. For installation and settings, see the [AS-FAQ-RAG README](../README.md).

| File | What it does |
|------|--------------|
| `respond.py` | `SearchQASystem` (FAISS search, HyDE, reranking, answer generation) and `LLMService` (Gemini, OpenAI, Groq, Ollama, Open WebUI) |
| `update_data.py` | Downloads the repository in `REPO_URL` and merges its CSV files into one |
| `analytics.py` | Optional usage logging to Google Sheets |
| `data_version.py` | Reports which data version the index was built from |
| `lang.py`, `llm_json.py` | Helpers for language detection and for parsing JSON from LLM output |

## Using `SearchQASystem` directly

Run this from the `AS-FAQ-RAG/` directory, after setting up `.env` and `combined_context_en.csv`:

```python
import asyncio
import time

from utils.respond import SearchQASystem, LLMProvider

# Uses DEFAULT_LLM_PROVIDER from .env unless llm_provider is given
qa_system = SearchQASystem(llm_provider=LLMProvider.OLLAMA)

# Models and the index load in a background thread
while not qa_system.is_initialized:
    if qa_system.init_error:
        raise RuntimeError(qa_system.init_error)
    time.sleep(1)

answer, sources, token_usage = asyncio.run(
    qa_system.search_and_answer("如何申請 VPN？", chat_history=[])
)
print(answer)
```

Pass `debug=True` for detailed logs. Use `search_and_answer_stream()` for streaming output.

## CSV format

Required columns: `title`, `context`, `url`. Optional: `contact`, `category`. See `combined_context_en.csv.example`.
