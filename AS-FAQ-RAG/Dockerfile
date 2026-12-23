# 使用官方的 Python 基礎映像
FROM python:3.11-slim

# 設定工作目錄
WORKDIR /app

# 安裝CPU版本的 PyTorch(節省image大小)
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu

# 複製 requirements.txt 並安裝依賴
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 安裝 Git (用於從 GitHub 下載資料)
RUN apt-get update && apt-get install -y git && apt-get clean

# 建立非 root 使用者（UID 1000）
RUN useradd -r -u 1000 -m -d /app appuser

# 複製專案檔案
COPY . .

# 建立必要目錄並設定權限
RUN mkdir -p /app/temp /app/hf_cache /app/data && \
    chown -R appuser:appuser /app

# 設置啟動腳本的執行權限
RUN chmod +x /app/start.sh

# 以非 root 使用者執行
USER appuser
ENV HF_HOME=/app/hf_cache

# 暴露應用程式埠
EXPOSE 8000

# 容器健康檢查：初始化失敗（如 gated 模型缺 HF_TOKEN）時 /health 回 503，
# 容器標為 unhealthy——讓「手動 docker compose 部署」也能從 docker compose ps
# 看出異常。initializing 視為 healthy，
# 首次建索引/下載模型可達數分鐘，屬正常過渡，不應觸發警報。
# 探測埠跟隨 PORT 環境變數（預設 8000）。要改容器內部埠請把 PORT 設在
# compose 同目錄的 .env——compose 的 ports 映射與 environment: 的 PORT 傳遞
# 由同一 interpolation 來源解出，映射與容器內埠自動同步。不要只傳 --port=
# 參數給 entrypoint——healthcheck 是獨立行程，看不到 start.sh 解析出的參數埠。
HEALTHCHECK --interval=60s --timeout=10s --retries=3 --start-period=30s \
    CMD ["python", "scripts/healthcheck.py", "--docker"]

# 使用啟動腳本同時啟動 API 和自動更新服務
ENTRYPOINT ["/app/start.sh"]