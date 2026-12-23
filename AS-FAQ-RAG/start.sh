#!/bin/bash

# 預設不啟用自動更新
ENABLE_AUTO_UPDATE=0
# 埠預設跟隨 PORT 環境變數（--port= 參數仍可覆寫）。Docker HEALTHCHECK 是
# 獨立行程、看不到此處解析的埠，故容器改埠請設 PORT 環境變數（compose 的
# env_file 會注入 .env 的 PORT），uvicorn 與 healthcheck 才會一致。
PORT="${PORT:-8000}"

# 檢查參數
for arg in "$@"
  do
    if [ "$arg" = "--auto-update" ]; then
      ENABLE_AUTO_UPDATE=1
    fi
    if [[ $arg == --port=* ]]; then
      PORT="${arg#--port=}"
    fi
  done

# 若未指定參數，則檢查環境變數
if [ "$ENABLE_AUTO_UPDATE" = "0" ] && [ "$ENABLE_AUTO_UPDATE_ENV" = "1" ]; then
  ENABLE_AUTO_UPDATE=1
fi

if [ "$ENABLE_AUTO_UPDATE" = "1" ]; then
  echo "自動更新已啟用"
  python auto_update.py &
else
  echo "自動更新未啟用"
fi

# 背景監看初始化結果：初始化在背景執行緒進行，uvicorn 起來不代表系統可用。
# 原始碼部署沒有 CI smoke test 也沒有 Docker HEALTHCHECK，初始化失敗（如
# gated 模型缺 HF_TOKEN）若只留在 log 很容易漏看，故輪詢 /health 並在失敗時
# 於 console 印醒目警告（Docker 內執行時警告也會進 container logs）。
python scripts/healthcheck.py --watch --port="$PORT" &

# 啟動 API 服務在前台運行
## dev
# exec uvicorn api:app --reload --reload-exclude ".venv" --reload-exclude ".git" --host 0.0.0.0 --port $PORT
## prod
exec uvicorn api:app --host 0.0.0.0 --port $PORT
