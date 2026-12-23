# AS萬事通 泡泡 Widget — 站台接入說明

把 AS萬事通 以「右下角浮動泡泡」嵌入任一站台,只需貼一行 `<script>`。

## 接入方式

### 標準版(一行)

在 host 頁面的版型樣板(如 Rails 的 `application.html.erb`)`</body>` 前加入:

```html
<script src="https://<chatbot-domain>/js/launcher.js" data-scope="demo" async></script>
```

適用於「host 頁的訪客都連得到 chatbot 網域」的情境(兩者同為內網、或 chatbot 對外開放)。

### 延遲注入版 — chatbot 網域有 IP 限制時使用

若 chatbot 服務限內網 IP、host 站卻對外開放,且防火牆對外網連線是「默默丟包」(DROP,連線 pending 至 timeout)而非快速拒絕:標準版會讓外網訪客的分頁 spinner 轉到 timeout(20~75 秒)、並拖延 host 頁的 `load` 事件(`async` 不擋渲染,但 load 要等所有資源定案)。此時改用「`load` 後才注入」的版本:

```html
<script>
(function () {
  function inject() {
    var s = document.createElement('script');
    s.src = 'https://<chatbot-domain>/js/launcher.js';
    s.async = true;
    s.setAttribute('data-scope', 'demo');
    document.body.appendChild(s);
  }
  if (document.readyState === 'complete') { inject(); }
  else { window.addEventListener('load', inject); }
})();
</script>
```

- 外網訪客:頁面載入不受影響,只剩背景一條逾時請求與一行 console 錯誤,且不會出現泡泡(預期行為)。
- 內網使用者:泡泡等整頁載完才出現(晚幾秒),對聊天 widget 通常可接受。
- launcher.js 以 `document.currentScript` 讀取 `data-scope`,動態注入下運作相同。
- 若網路端日後把擋法改為快速拒絕(REJECT / 403),即可換回標準版。

### 共通說明

- `<chatbot-domain>`:AS萬事通前端服務的網域。
- `data-scope`:嵌入站台 / 處室標記(例:`demo`)。**v1 僅作 analytics 來源標記,不影響回答內容**(所有站台仍回答全部資料);未來可用於分處室過濾。
- launcher 會在右下角建立泡泡按鈕,點擊開啟 iframe 聊天面板(載入 `/widget?scope=<scope>`),全部包在 Shadow DOM 內,不污染 host 站 CSS。

## 運作與安全

- 聊天面板是 iframe,內部與 chatbot 服務**同源**,故聊天 API 全程不需 CORS。
- chatbot 服務以 CSP `frame-ancestors` 控制可嵌入來源,由 `FRAME_ANCESTORS` 環境變數設定(空白／逗號分隔)。**預設僅 `'self'`(同源);要讓其他站台嵌入,需設定例如 `FRAME_ANCESTORS=self https://*.example.org`**。(`self` 不要加單引號:程式會自動補回,加了會被 docker compose 的 `env_file` 解析器截斷,線上只剩 `frame-ancestors 'self'`。)此標頭僅在 `NODE_ENV=production` 發送;本機開發(`NODE_ENV=development`)刻意不發,以便用 `file://` 或其他 localhost port 當 host 頁做本機嵌入測試。
  - **萬用字元層級:** 依 CSP 規格,`https://*.example.org` 匹配**所有層級**子網域(如 `www.example.org`、`a.b.example.org`),多層子網域不需額外設定。**不涵蓋**的是裸網域(`example.org`,無子網域)與 `file://` 本機頁(origin = `null`):裸網域可於 `FRAME_ANCESTORS` 另列,`file://` 則無法以 frame-ancestors 白名單。
  - **`file://` 測試的適用範圍:** `file://` 宿主頁只在「目標 chatbot **不送** frame-ancestors」時可用——即上面說的本機 dev server(`NODE_ENV=development`)。若要對**有送此標頭的環境**(production 模式)做嵌入測試,`file://` 會被擋,須改用白名單內的網址型 host 頁。
- 行動裝置上聊天面板自動全螢幕。

## host 站若本身有嚴格 CSP

若 host 站自己設有 Content-Security-Policy,需放行 chatbot 服務來源:

```
script-src https://<chatbot-domain>;
frame-src  https://<chatbot-domain>;
```

(聊天請求在 iframe 內同源,故 host 站的 `connect-src` 無需調整。)

若使用「延遲注入版」且 host 站的 `script-src` 不允許 inline script,把注入 snippet 存成 host 站自家的小 js 檔再以 `<script src>` 引入,或以 nonce/hash 放行該 inline 段。

## scope 白名單(選填)

chatbot 前端可用環境變數 `ALLOWED_SCOPES`(逗號分隔)限制接受的 scope 值;未設定時僅做字元 / 長度檢查。未知 / 不合法的 scope 會被丟棄,不影響聊天。
