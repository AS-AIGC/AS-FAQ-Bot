"""查詢 /health 的探測腳本，供 CI smoke test、Docker HEALTHCHECK 與啟動腳本使用。

用 exit code 區分狀態，讓呼叫端能對「已失敗」立即終止、對「初始化中」
繼續等待——這是 /api/rag/llm-info 做不到的（它只讀 CONFIG，初始化死掉也回 200）。

Exit codes:
    0 — status ok（初始化完成）
    1 — 服務無法連線或回應無法解析
    2 — 初始化已失敗（不會自行恢復；失敗原因只在服務端 log，
        /health 不回傳原始例外以免外洩內部細節）
    3 — 初始化仍在進行中

參數：
    --port=N      探測埠（start.sh --port 轉傳用）。未給時跟隨 PORT 環境變數，
                  再退 8000——Docker HEALTHCHECK 是獨立行程，看不到 start.sh
                  解析出的埠，統一以 PORT 環境變數為共同來源（compose 的
                  env_file 會把 .env 的 PORT 注入容器環境），改埠才不會讓
                  healthcheck 探錯埠而永遠 unhealthy。
    --watch       監看模式：輪詢直到 ok/error/逾時才結束，失敗印醒目警告。
                  供 start.sh / start.bat 背景執行——原始碼部署沒有 CI smoke
                  test 也沒有 Docker HEALTHCHECK，這是唯一的自動訊號。
                  可用 --interval=秒 與 --attempts=次數 調整（預設 10s × 30）。
    --docker      供 Dockerfile HEALTHCHECK 使用。Docker 只認 0=healthy、
                  1=unhealthy（2 為保留值不可用），且 initializing 屬正常過渡
                  （首次建索引/下載模型可達數分鐘），不應標成 unhealthy——
                  故映射為 ok/initializing → 0，其餘 → 1。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request


def _parse_arg(argv, name, default):
    prefix = f"--{name}="
    for a in argv:
        if a.startswith(prefix):
            return a[len(prefix):]
    return default


def probe(url):
    """單次探測，回傳 (exit_code, message)。"""
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            body = json.load(resp)
    except urllib.error.HTTPError as e:
        # /health 對初始化失敗回 503，body 仍是 JSON
        try:
            body = json.load(e)
        except Exception:
            return 1, f"unparseable HTTP {e.code} response"
    except Exception as e:
        return 1, f"unreachable: {e}"

    status = body.get("status")
    if status == "ok":
        return 0, "status=ok"
    if status == "error":
        return 2, (
            "status=error（初始化已失敗，原因見服務端 log："
            "docker compose logs api 或 uvicorn 終端輸出）"
        )
    if status == "initializing":
        return 3, "status=initializing"
    return 1, f"unexpected status: {status!r}"


def watch(url, interval, attempts):
    """輪詢直到有結論：初始化在背景執行緒進行，uvicorn 起來不代表系統可用。

    失敗（如 gated 模型缺 HF_TOKEN）立即印醒目警告並結束；ok 印一行就緒；
    連續 attempts×interval 秒仍在初始化/連不上則印提示後結束——首次建索引
    可能更久，不視為失敗。
    """
    for _ in range(attempts):
        time.sleep(interval)
        rc, msg = probe(url)
        if rc == 0:
            print("[healthcheck] 系統初始化完成，服務就緒", flush=True)
            return 0
        if rc == 2:
            banner = "!" * 68
            print(
                f"\n{banner}\n"
                f"[healthcheck] 系統初始化失敗，服務無法回答問題（不會自行恢復）：\n"
                f"{msg}\n{banner}\n",
                file=sys.stderr, flush=True,
            )
            return 2
    print(
        f"[healthcheck] {attempts * interval} 秒後初始化仍未完成"
        f"（可能在下載模型/建索引），請稍後手動執行 "
        f"python scripts/healthcheck.py 確認",
        flush=True,
    )
    return 3


def _default_port():
    """未給 --port 時的預設埠：跟隨 PORT 環境變數，否則 8000。

    Docker HEALTHCHECK 與 start.sh/uvicorn 是不同行程，無法共享 shell 變數；
    以 PORT 環境變數為共同來源，容器改埠只需設一處（見模組 docstring）。

    空字串也退回 8000——.env 留空占位（PORT=）時 compose env_file 會注入
    空字串，start.sh 的 ${PORT:-8000} 對此退回 8000，此處必須同步，
    否則 uvicorn 跑 8000、healthcheck 探 http://localhost:/health（port 80）
    而永遠 unhealthy。
    """
    return os.environ.get("PORT") or "8000"


def _docker_rc(rc):
    """--docker 模式的 exit code 映射：Docker 只認 0=healthy、1=unhealthy
    （2 為保留值不可用），且 initializing 屬正常過渡不應標 unhealthy，
    故 ok/initializing → 0，其餘 → 1（見模組 docstring）。"""
    return 0 if rc in (0, 3) else 1


def main():
    port = _parse_arg(sys.argv, "port", _default_port())
    url = f"http://localhost:{port}/health"
    if "--watch" in sys.argv:
        interval = float(_parse_arg(sys.argv, "interval", "10"))
        attempts = int(_parse_arg(sys.argv, "attempts", "30"))
        return watch(url, interval, attempts)
    rc, msg = probe(url)
    print(msg)
    return rc


if __name__ == "__main__":
    rc = main()
    if "--docker" in sys.argv:
        rc = _docker_rc(rc)
    sys.exit(rc)
