const express = require('express');
const rateLimit = require('express-rate-limit');
const path = require('path');
const axios = require('axios');
const helmet = require('helmet'); // 引入 helmet
const { body, validationResult } = require('express-validator');
const validator = require('validator');
const morgan = require('morgan');
const rfs = require('rotating-file-stream');
const fs = require('fs');
require('dotenv').config();

const app = express();

// 建立 logs 目錄（如果不存在）
const logsDir = path.join(__dirname, 'logs');
if (!fs.existsSync(logsDir)) {
  fs.mkdirSync(logsDir);
}

// 建立日誌輪替串流
const accessLogStream = rfs.createStream('access.log', {
  interval: '1d', // 每天輪替一次
  path: logsDir,
  compress: 'gzip' // 壓縮舊日誌節省空間
  // 不設定 maxFiles，永久保留所有日誌
});
// logs 目錄寫不進去（例如掛載的資料夾權限不符）時只記警告，不讓整個服務當掉
accessLogStream.on('error', (err) => {
  console.error('Cannot write access log:', err.message);
});

// 使用 morgan 記錄所有請求到檔案（nginx combined 格式）
app.use(morgan('combined', { stream: accessLogStream }));

// 同時輸出到 console（開發時方便查看）
if (process.env.NODE_ENV !== 'production') {
  app.use(morgan('dev'));
}

// CSP frame-ancestors 白名單：控制哪些站台可用 iframe 嵌入本服務（泡泡 widget）。
// 可由 FRAME_ANCESTORS 環境變數（空白／逗號分隔的 CSP ancestor-source）覆寫，不必改碼。
// 預設僅 'self'（同源）；要讓其他站台嵌入，於 .env 設定例如 FRAME_ANCESTORS=self https://*.example.org。
// 解析後判空回退：避免 FRAME_ANCESTORS=" " 之類（truthy 但無有效值）解析成空陣列，
// 讓 helmet 送出無來源的 frame-ancestors 而擋掉「全部」嵌入（含同源）。
// 另註：依 CSP 規格 *.example.org 匹配所有層級子網域；裸網域與 file://（origin=null）無法以 frame-ancestors 白名單。
//
// 引號正規化：CSP 關鍵字（self/none）在 helmet 必須帶單引號（"'self'"），host/scheme 來源則不可加引號。
// 不同 .env 解析器對引號處理不一致：npm dotenv 會保留 FRAME_ANCESTORS='self' ... 的單引號，但
// docker compose 的 env_file 解析器會把開頭的單引號吃掉，容器內變成 self（無引號）→ helmet 啟動即丟
// "self should be quoted" 讓服務崩潰。故先剝掉外圍引號，再對關鍵字補回單引號，使解析對兩種來源都穩健。
const CSP_ANCESTOR_KEYWORDS = new Set(['self', 'none']);
function normalizeAncestorSource(token) {
  const bare = token.replace(/^['"]+|['"]+$/g, '');
  return CSP_ANCESTOR_KEYWORDS.has(bare.toLowerCase()) ? `'${bare.toLowerCase()}'` : bare;
}
const DEFAULT_FRAME_ANCESTORS = ["'self'"];
const parsedFrameAncestors = (process.env.FRAME_ANCESTORS || '')
  .split(/[\s,]+/)
  .map(s => s.trim())
  .map(normalizeAncestorSource)
  // filter 置於 normalize 之後：引號-only token（如 "''"）剝完會變空字串，
  // 須在此濾掉，否則空字串會混入而繞過下方的空值回退（helmet 會送出無來源的 frame-ancestors）。
  .filter(Boolean);
const FRAME_ANCESTORS = parsedFrameAncestors.length ? parsedFrameAncestors : DEFAULT_FRAME_ANCESTORS;

// 根據環境決定是否使用 helmet 和 HSTS
if (process.env.NODE_ENV === 'production') {
  // 在生產環境中使用完整的 helmet 配置
  app.use(
    helmet({
      strictTransportSecurity: {
        maxAge: 31536000, // 設定 HSTS max-age 為一年 (單位為秒)
        includeSubDomains: true, // 套用到所有子網域
        preload: true // 允許預載入 HSTS 清單
      },
      contentSecurityPolicy: {
        directives: {
          defaultSrc: ["'self'"],
          scriptSrc: ["'self'"], // 已移除 'unsafe-inline'，所有腳本均為外部檔案
          styleSrc: ["'self'", "'unsafe-inline'"], // 允許內聯樣式（HTML style 屬性）
          imgSrc: ["'self'", "data:", "https:"],
          connectSrc: ["'self'"],
          fontSrc: ["'self'"],
          objectSrc: ["'none'"],
          mediaSrc: ["'self'"],
          frameSrc: ["'none'"],
          // 允許被指定站台以 iframe 嵌入本服務（泡泡 widget）；可嵌入來源由上方 FRAME_ANCESTORS 控制
          // （預設僅 'self'）。
          // 用 frame-ancestors 取代 X-Frame-Options：可白名單、且現代瀏覽器優先採用。
          frameAncestors: FRAME_ANCESTORS
        }
      },
      // 停用 X-Frame-Options：helmet 預設會發 X-Frame-Options: SAMEORIGIN，
      // 會擋掉其他站台的跨源嵌入。改由上方 CSP frame-ancestors 單一控制可嵌入來源。
      xFrameOptions: false,
      crossOriginEmbedderPolicy: { policy: 'require-corp' } // COEP 標頭
    })
  );
}

// 在所有環境都加上基本安全標頭
app.use((req, res, next) => {
  // 防止 MIME type sniffing
  res.set('X-Content-Type-Options', 'nosniff');
  // 註：原本的 X-Frame-Options: DENY 會完全擋掉 iframe 嵌入，已移除，改由 production 的
  // helmet CSP frame-ancestors 白名單控制可嵌入來源。
  // 本機開發（NODE_ENV !== 'production'）刻意「不」發 frame-ancestors：
  //   1. 正式部署一律要設 NODE_ENV=production，此分支只給開發者本機使用。
  //   2. 本機 widget 嵌入 demo 以 file://（origin=null）或其他 localhost
  //      port 當 host 頁，frame-ancestors 白名單無法涵蓋 null / 任意 port，硬加反而會擋掉
  //      本機跨源嵌入測試（瀏覽器報 frame-ancestors violation）。
  // XSS 防護 (現代瀏覽器預設啟用，但明確設定更安全)
  res.set('X-XSS-Protection', '1; mode=block');
  // 查閱者原則 - 只傳送來源網域，不包含路徑和查詢參數
  res.set('Referrer-Policy', 'strict-origin-when-cross-origin');
  next();
});

// 泡泡 widget 載入器：唯一被外部站台「跨源當作 <script> 載入」的資源。
// helmet 預設 Cross-Origin-Resource-Policy: same-origin，會讓瀏覽器以
// ERR_BLOCKED_BY_RESPONSE.NotSameOrigin 擋掉跨源載入。
// 故僅此檔改為 cross-origin（公開、可嵌入任何站台的 JS，無機密）；其餘資源維持 same-origin。
// 須置於 express.static 之前，否則靜態中介軟體會先回應而不套用此標頭。
app.get('/js/launcher.js', (req, res) => {
  res.set('Cross-Origin-Resource-Policy', 'cross-origin');
  res.sendFile(path.join(__dirname, 'src', 'js', 'launcher.js'));
});

// 瀏覽器端函式庫直接由 node_modules 提供（單一事實來源 = package.json / lockfile，
// Dependabot / Renovate 可直接偵測版本與 CVE），不再 commit minified 檔到 src/vendor，
// 避免手動維護與版本漂移。CSP script-src 'self' 不受影響（仍為同源服務）。
// 須置於 express.static 之前，否則靜態中介軟體會先回應而吃掉這些路由。
// 註：部分套件有 exports map，未開放的子路徑無法用 require.resolve 直接解析
//（marked 即是），故 marked 改以套件根目錄（經 package.json）再 join 定位。
// marked 16.x 起移除根目錄預壓縮的 marked.min.js，僅保留未壓縮 UMD（lib/marked.umd.js），
// 故此處對應 lib/marked.umd.js（gzip 後體積與舊 min 相近）。
// 若 Dependabot 提出大版本升級 PR 改動瀏覽器產物路徑，需一併更新下方路徑。
// 路由名一律取磁碟檔名（path.basename），不自訂別名 → 路由名 = 實體檔名 = 函式庫內
// //# sourceMappingURL 的基底，三者一致，故同名 .map 可無特例地一併 serve。
// 注意：dompurify 的 dist 檔名是 purify.min.js（HTML 須以 vendor/purify.min.js 引用）。
const markedRoot = path.dirname(require.resolve('marked/package.json'));
const VENDOR_LIBS = [
  require.resolve('jquery/dist/jquery.min.js'),
  require.resolve('dompurify/dist/purify.min.js'),
  path.join(markedRoot, 'lib', 'marked.umd.js'),
];
// 啟動時即驗證每個檔案存在（require.resolve 的子路徑失敗會在上方拋錯；marked 走
// path.join 不檢查存在性，故此處統一 existsSync 把關 → 缺檔立即 fail-fast，不會變成
// request 時才出現的靜默 404）。
for (const file of VENDOR_LIBS) {
  if (!fs.existsSync(file)) throw new Error(`vendor lib missing: ${file}`);
  app.get('/vendor/' + path.basename(file), (req, res) => res.sendFile(file));
  // 一併 serve 同名 source map（若存在）：DevTools 會依檔內 //# sourceMappingURL 自動抓取，
  // 缺檔會在 log 留下 404。皆為公開 OSS 函式庫，無機密。
  const mapFile = file + '.map';
  if (fs.existsSync(mapFile)) {
    app.get('/vendor/' + path.basename(mapFile), (req, res) => res.sendFile(mapFile));
  }
}

// 提供靜態文件 (HTML, CSS)，tailwindcss
app.use(express.static(path.join(__dirname, 'src')));
// 移除 Express 預設的 X-Powered-By 標頭
app.disable('x-powered-by');

app.get('/health', (req, res) => { res.send('ok'); });

app.get('/', (req, res) => {
  res.sendFile(path.join(__dirname, 'src', 'index.html'));
});

// 泡泡 widget 精簡聊天頁（由 launcher.js 以 iframe 載入；可帶 ?scope=xxx）
app.get('/widget', (req, res) => {
  res.sendFile(path.join(__dirname, 'src', 'widget.html'));
});

// 建立一個 limiter 實例
const limiter = rateLimit({
  windowMs: process.env.RATE_LIMIT_MINUTE * 60 * 1000, // 1 分鐘的時間窗口
  max: process.env.RATE_LIMIT_MAX_REQUEST, // 每個 IP 最多允許 100 次請求
  message: '請求過多，請稍後再試。' // 超出限制時返回的訊息
});

// 解析 JSON 請求體的中介軟體，限制請求大小
app.use(express.json({ 
  limit: '10mb',
  verify: (req, res, buf) => {
    // 檢查請求體是否包含潛在的惡意內容
    const body = buf.toString();
    if (body.includes('$where') || body.includes('eval(') || body.includes('function(')) {
      const error = new Error('Request contains potentially malicious content');
      error.status = 400;
      throw error;
    }
  }
}));

// 只對 api 路由套用速率限制
app.use('/eip/askbot', limiter);
app.use('/askbot', limiter);

// scope：嵌入站台 / 處室標記（泡泡 widget 透過 data-scope 帶入）。
// v1 僅作 analytics 來源標記，不影響後端檢索（所有站台仍回答全部資料）。
// 驗證：限定安全字元與長度；若設定 ALLOWED_SCOPES（逗號分隔白名單）則僅接受清單內值；
// 未設定時（scope 清單尚未定案）僅做字元/長度檢查。未知 / 不合法 → 回退空字串，不轉發。
const ALLOWED_SCOPES = (process.env.ALLOWED_SCOPES || '')
  .split(',')
  .map(s => s.trim())
  .filter(Boolean);
const SCOPE_PATTERN = /^[a-zA-Z0-9_-]{1,32}$/;

function normalizeScope(raw) {
  if (typeof raw !== 'string') return '';
  const s = raw.trim();
  if (!SCOPE_PATTERN.test(s)) return '';
  if (ALLOWED_SCOPES.length > 0 && !ALLOWED_SCOPES.includes(s)) return '';
  return s;
}

// 輸入驗證中介軟體
const validateInput = [
  body('question')
    .isLength({ min: 1, max: 1000 })
    .withMessage('問題長度必須在 1-1000 字元之間')
    .matches(/^[\u4e00-\u9fff\u3400-\u4dbf\u0020-\u007e\u00a0-\u00ff\u0100-\u017f\u0180-\u024f\u1e00-\u1eff\u2000-\u206f\u2070-\u209f\u20a0-\u20cf\u2100-\u214f\u2150-\u218f\u2190-\u21ff\u2200-\u22ff\u2300-\u23ff\u2400-\u243f\u2440-\u245f\u2460-\u24ff\u2500-\u257f\u2580-\u259f\u25a0-\u25ff\u2600-\u26ff\u2700-\u27bf\u27c0-\u27ef\u27f0-\u27ff\u2800-\u28ff\u2900-\u297f\u2980-\u29ff\u2a00-\u2aff\u2b00-\u2bff\u2e80-\u2eff\u2f00-\u2fdf\u2ff0-\u2fff\u3000-\u303f\u3040-\u309f\u30a0-\u30ff\u3100-\u312f\u3130-\u318f\u3190-\u319f\u31a0-\u31bf\u31c0-\u31ef\u31f0-\u31ff\u3200-\u32ff\u3300-\u33ff\u3400-\u4dbf\u4dc0-\u4dff\u4e00-\u9fff\ua000-\ua48f\ua490-\ua4cf\ua4d0-\ua4ff\ua500-\ua63f\ua640-\ua69f\ua6a0-\ua6ff\ua700-\ua71f\ua720-\ua7ff\ua800-\ua82f\ua830-\ua83f\ua840-\ua87f\ua880-\ua8df\ua8e0-\ua8ff\ua900-\ua92f\ua930-\ua95f\ua960-\ua97f\ua980-\ua9df\ua9e0-\ua9ff\uaa00-\uaa5f\uaa60-\uaa7f\uaa80-\uaadf\uaae0-\uaaff\uab00-\uab2f\uab30-\uab6f\uab70-\uabbf\uabc0-\uabff\uac00-\ud7af\ud7b0-\ud7ff\uf900-\ufaff\ufb00-\ufb4f\ufb50-\ufdff\ufe00-\ufe0f\ufe10-\ufe1f\ufe20-\ufe2f\ufe30-\ufe4f\ufe50-\ufe6f\ufe70-\ufeff\uff00-\uffef]*$/)
    .withMessage('問題包含不允許的字元')
    .customSanitizer(value => {
      // 移除潛在的 NoSQL 注入字元
      return validator.escape(value)
        .replace(/[\$\{\}]/g, '') // 移除 MongoDB 操作符
        .replace(/javascript:/gi, '') // 移除 JavaScript 協議
        .replace(/<script[^>]*>.*?<\/script>/gi, '') // 移除 script 標籤
        .trim();
    }),
  body('chat_history')
    .optional()
    .isArray({ max: 50 })
    .withMessage('對話歷史格式錯誤或過長')
    .custom((value) => {
      if (value && Array.isArray(value)) {
        for (let item of value) {
          if (typeof item !== 'object' ||
              !item.hasOwnProperty('User') ||
              !item.hasOwnProperty('Assistant') ||
              typeof item.User !== 'string' ||
              typeof item.Assistant !== 'string' ||
              item.User.length > 1000 ||
              item.Assistant.length > 5000) {
            throw new Error('對話歷史項目格式錯誤');
          }
        }
      }
      return true;
    }),
  body('session_id')
    .optional()
    .isUUID(4)
    .withMessage('Session ID 必須是有效的 UUID v4 格式')
  // 註:scope 不在此用 express-validator 驗證——一律交給下方 normalizeScope 容錯處理
  // (字元/長度/白名單檢查 + 不合法則回退空字串、不轉發),避免不合法 scope 反而讓整則
  // 聊天請求回 400(與「不合法 scope 不影響聊天」的設計相違)。
];

app.post(['/eip/askbot', '/askbot'], validateInput, async (req, res) => { // "/eip/askbot" for webui dev, "/askbot" for local pc dev
  // 檢查驗證結果
  const errors = validationResult(req);
  if (!errors.isEmpty()) {
    return res.status(400).json({
      error: '輸入驗證失敗',
      details: errors.array().map(err => err.msg)
    });
  }

  const { question, chat_history, session_id, scope } = req.body;
  const normalizedScope = normalizeScope(scope);

  // 額外的安全檢查
  if (!question || typeof question !== 'string') {
    return res.status(400).json({ error: '請提供有效的問題' });
  }

  // 檢查問題是否包含潛在的注入攻擊模式
  const dangerousPatterns = [
    /\$where/i,
    /\$regex/i,
    /\$ne/i,
    /\$gt/i,
    /\$lt/i,
    /\$in/i,
    /\$nin/i,
    /\$exists/i,
    /\$or/i,
    /\$and/i,
    /eval\s*\(/i,
    /function\s*\(/i,
    /this\./i,
    /db\./i,
    /collection\./i,
    /<script[^>]*>/i,
    /javascript:/i,
    /on\w+\s*=/i,
    /vbscript:/i,
    /data:/i,
    /&#/i,
    /&lt;script/i,
    /&gt;/i
  ];

  for (let pattern of dangerousPatterns) {
    if (pattern.test(question)) {
      console.warn(`Potential NoSQL injection attempt detected: ${question.replace(/[\r\n]/g, '')}`);
      return res.status(400).json({ error: '輸入包含不允許的內容' });
    }
  }

  const currentChatHistory = chat_history || [];

  // 設定 SSE 串流回應標頭
  res.setHeader('Content-Type', 'text/event-stream');
  res.setHeader('Cache-Control', 'no-cache');
  res.setHeader('Connection', 'keep-alive');
  res.setHeader('X-Accel-Buffering', 'no'); // 禁用 nginx 緩衝
  res.flushHeaders();

  try {
    const apiUrl = `${process.env.BACKEND_URL}/ask/stream`;
    const payload = {
      question: question,
      chat_history: currentChatHistory,
      source: 'web'
    };

    // 嵌入站台標記（v1 僅作 analytics 來源標記）；空值不帶,維持向後相容
    if (normalizedScope) {
      payload.scope = normalizedScope;
    }

    if (session_id) {
      payload.session_id = session_id;
    }

    const response = await axios.post(apiUrl, payload, {
      timeout: 90000,
      headers: {
        'Content-Type': 'application/json',
        'User-Agent': 'AS-FAQ-Web-ChatBot',
        'Accept': 'text/event-stream'
      },
      responseType: 'stream'
    });

    // 使用 pipe 直接轉發串流
    response.data.pipe(res);

    response.data.on('error', (err) => {
      console.error('Stream error:', err.message);
      res.write(`data: ${JSON.stringify({ type: 'error', message: 'Stream error' })}\n\n`);
      res.end();
    });

    // 處理客戶端斷開連接
    req.on('close', () => {
      response.data.destroy();
    });

  } catch (error) {
    console.error('Error calling stream API:', error.message);

    if (error.code === 'ECONNREFUSED' || error.code === 'ETIMEDOUT') {
      res.write(`data: ${JSON.stringify({ type: 'error', message: '服務暫時無法使用，請稍後再試' })}\n\n`);
    } else {
      res.write(`data: ${JSON.stringify({ type: 'error', message: 'API 呼叫失敗' })}\n\n`);
    }
    res.end();
  }
});

// API 路由禁止快取中介軟體
app.use('/api', (req, res, next) => {
  res.set('Cache-Control', 'no-store, no-cache, must-revalidate');
  res.set('Pragma', 'no-cache');
  res.set('Expires', '0');
  next();
});

// 獲取嵌入模型資訊的 endpoint
app.get(['/api/rag/embedding-info'], async (req, res) => {
  try {
    const apiUrl = `${process.env.BACKEND_URL}/api/rag/embedding-info`;
    const response = await axios.get(apiUrl);
    res.json(response.data);
  } catch (error) {
    console.error('Error fetching embedding info:', error);
    res.status(500).json({ error: '無法獲取嵌入模型資訊' });
  }
});

// 獲取 LLM 模型資訊的 endpoint
app.get(['/api/rag/llm-info'], async (req, res) => {
  try {
    const apiUrl = `${process.env.BACKEND_URL}/api/rag/llm-info`;
    const response = await axios.get(apiUrl);
    res.json(response.data);
  } catch (error) {
    console.error('Error fetching LLM info:', error);
    res.status(500).json({ error: '無法獲取 LLM 模型資訊' });
  }
});

// ─── Telegram Bot ────────────────────────────────────────────────────────────
if (process.env.TELEGRAM_BOT_TOKEN) {
  const { initTelegramBot } = require('./src/js/telegram-bot');
  initTelegramBot(process.env.BACKEND_URL);
}

const port = 3000;
app.listen(port, () => {
  console.log(`Server is running on http://localhost:${port}`);
});
