// launcher.js — AS萬事通 泡泡 widget 載入器。
// 由任一站台以一行 <script src=".../launcher.js" data-scope="demo" async></script> 引入。
// 在 host 頁面右下角注入「泡泡按鈕 + iframe 聊天面板」，全部包在 Shadow DOM 內避免污染 host CSS。
// iframe 載入 chatbot 服務的 /widget（與 chatbot 同源），故聊天 API 全程同源、不需 CORS。
(function () {
    'use strict';

    if (window.__AS_FAQ_WIDGET_LOADED__) return;
    window.__AS_FAQ_WIDGET_LOADED__ = true;

    var WIDGET_NS = 'as-faq-widget';

    // 取得本腳本的 <script> 與其來源 origin（iframe 與資源都指向 chatbot 服務）
    var script = document.currentScript;
    if (!script) {
        var all = document.getElementsByTagName('script');
        script = all[all.length - 1];
    }
    var scope = (script.getAttribute('data-scope') || '').trim();
    var origin;
    try {
        origin = new URL(script.src, window.location.href).origin;
    } catch (e) {
        origin = '';
    }
    var widgetUrl = origin + '/widget' + (scope ? ('?scope=' + encodeURIComponent(scope)) : '');

    function build() {
        var host = document.createElement('div');
        host.id = 'as-faq-widget-root';
        host.style.cssText = 'position:fixed;z-index:2147483647;';
        (document.body || document.documentElement).appendChild(host);
        var root = host.attachShadow ? host.attachShadow({ mode: 'open' }) : host;

        var style = document.createElement('style');
        style.textContent = [
            ':host{all:initial;}',
            '*{box-sizing:border-box;font-family:system-ui,-apple-system,"Noto Sans TC",sans-serif;}',
            '.asw-bubble{position:fixed;right:20px;bottom:20px;width:60px;height:60px;border:none;border-radius:50%;',
            'background:#1769aa;color:#fff;cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.25);',
            // z-index 需高於面板：手機全螢幕面板(DOM 在後)否則會蓋住泡泡(關閉鈕)。
            'display:flex;align-items:center;justify-content:center;transition:transform .15s ease;z-index:2;}',
            '.asw-bubble:hover{transform:scale(1.06);}',
            '.asw-bubble svg{width:30px;height:30px;fill:#fff;}',
            '.asw-panel{position:fixed;right:20px;bottom:92px;width:384px;height:600px;max-height:calc(100vh - 112px);',
            'background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 8px 32px rgba(0,0,0,.28);',
            'display:none;}',
            '.asw-panel.open{display:block;}',
            '.asw-iframe{width:100%;height:100%;border:none;display:block;}',
            // 桌機：開啟時泡泡留在原位當關閉鈕，始終顯示（不依賴 iframe，ready 後也不消失）。
            '@media (max-width:480px){',
            '.asw-panel.open{right:0;bottom:0;width:100vw;height:100vh;max-height:100vh;border-radius:0;}',
            // 行動裝置面板全螢幕：開啟即顯示泡泡(關閉鈕)於右上角當失效保險，避開底部輸入/送出列；
            // widget 回報 ready(掛 .asw-ready)後才隱藏，改用 iframe 內建關閉鈕。
            // iframe 連不上時收不到 ready → 泡泡持續顯示，確保面板永遠能關。
            '.asw-bubble.open{top:12px;right:12px;bottom:auto;width:48px;height:48px;}',
            '.asw-bubble.open svg{width:24px;height:24px;}',
            '.asw-bubble.open.asw-ready{display:none;}',
            '}'
        ].join('');
        root.appendChild(style);

        // 泡泡按鈕（內嵌 SVG，避免額外請求 / 跨源資源限制）；開啟時改顯示關閉(X)圖示。
        var ICON_CHAT = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 2H4a2 2 0 0 0-2 2v18l4-4h14a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2zM7 9h10v2H7V9zm0 4h7v2H7v-2z"/></svg>';
        var ICON_CLOSE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.3 5.71a1 1 0 0 0-1.41 0L12 10.59 7.11 5.7A1 1 0 0 0 5.7 7.11L10.59 12 5.7 16.89a1 1 0 1 0 1.41 1.41L12 13.41l4.89 4.89a1 1 0 0 0 1.41-1.41L13.41 12l4.89-4.89a1 1 0 0 0 0-1.4z"/></svg>';
        var bubble = document.createElement('button');
        bubble.className = 'asw-bubble';
        bubble.type = 'button';
        bubble.setAttribute('aria-label', '開啟 AS萬事通');
        bubble.innerHTML = ICON_CHAT;
        root.appendChild(bubble);

        var panel = document.createElement('div');
        panel.className = 'asw-panel';
        // 對話框語意（無障礙）：role=dialog + 可及名稱。modal 行為(背景 inert + 移焦點)
        // 僅在手機全螢幕套用；桌機是小浮窗(非 modal)，不搶焦點、不鎖背景。
        panel.setAttribute('role', 'dialog');
        panel.setAttribute('aria-label', 'AS萬事通 對話視窗');
        var iframe = document.createElement('iframe');
        iframe.className = 'asw-iframe';
        iframe.title = 'AS萬事通';
        iframe.setAttribute('allow', 'clipboard-write');
        panel.appendChild(iframe);
        root.appendChild(panel);

        var open = false;
        var loaded = false;
        // 全螢幕(手機)斷點：此時面板等同 modal，需鎖背景 + 把焦點關進面板。
        var mqlFull = window.matchMedia('(max-width:480px)');
        var inertedEls = []; // 記錄被我們設為 inert 的 host 元素，關閉時精準還原

        // modal 時把 host 頁其餘內容設 inert + aria-hidden（鍵盤與報讀皆無法進入背景）。
        // widget 自身(泡泡+面板)都在 host 元素的 Shadow DOM 內，跳過 host 即保留可操作。
        // 僅處理「原本沒有」這些屬性的元素，避免覆蓋 host 站台既有狀態。
        function setBackgroundInert(on) {
            if (on) {
                inertedEls = [];
                var sibs = (document.body || document.documentElement).children;
                for (var i = 0; i < sibs.length; i++) {
                    var el = sibs[i];
                    if (el === host || el.hasAttribute('aria-hidden') || el.inert) continue;
                    el.setAttribute('aria-hidden', 'true');
                    el.inert = true;
                    inertedEls.push(el);
                }
            } else {
                for (var j = 0; j < inertedEls.length; j++) {
                    inertedEls[j].removeAttribute('aria-hidden');
                    inertedEls[j].inert = false;
                }
                inertedEls = [];
            }
        }

        function setOpen(v) {
            open = v;
            if (v && !loaded) {
                loaded = true;
                iframe.src = widgetUrl; // 首次開啟才載入 iframe（省資源）
            }
            panel.classList.toggle('open', v);
            bubble.classList.toggle('open', v);
            bubble.innerHTML = v ? ICON_CLOSE : ICON_CHAT;
            bubble.setAttribute('aria-label', v ? '關閉 AS萬事通' : '開啟 AS萬事通');

            // 焦點管理：手機(modal)開啟→鎖背景並把焦點移入面板(同源 iframe 即聊天介面)；
            // 關閉→還原焦點到觸發鈕(泡泡)，避免焦點殘留在 display:none 元素。桌機非 modal 不搶焦點。
            var modal = v && mqlFull.matches;
            setBackgroundInert(modal);
            if (modal) {
                try { iframe.focus(); } catch (e) {}
            } else if (!v) {
                try { bubble.focus(); } catch (e) {}
            }
        }

        bubble.addEventListener('click', function () { setOpen(!open); });

        // 開啟中跨越全螢幕斷點（手機↔桌機、旋轉螢幕）時，重新套用 modal/inert 狀態：
        // 桌機→手機要鎖背景並把焦點收進面板；手機→桌機要解除 inert，
        // 否則 host 頁會殘留 inert+aria-hidden，整站在小浮窗背後卡死無法操作。
        function syncModalState() {
            if (!open) return;
            var modal = mqlFull.matches;
            setBackgroundInert(modal);
            if (modal) {
                try { iframe.focus(); } catch (e) {}
            }
        }
        if (mqlFull.addEventListener) {
            mqlFull.addEventListener('change', syncModalState);
        } else if (mqlFull.addListener) {
            mqlFull.addListener(syncModalState); // 舊版 Safari 後備
        }

        // Esc 關閉：焦點在 host/泡泡時於此攔截；焦點在 iframe 內時鍵盤事件不冒泡到父頁，
        // 改由 widget.js 端攔截後 postMessage('close')。
        document.addEventListener('keydown', function (e) {
            if (open && (e.key === 'Escape' || e.key === 'Esc')) setOpen(false);
        });

        // 接收 widget（iframe 內）訊息：僅信任 chatbot origin 且命名空間相符者
        window.addEventListener('message', function (e) {
            if (origin && e.origin !== origin) return;
            var d = e.data;
            if (!d || d.source !== WIDGET_NS) return;
            // 失效保險：開啟即顯示泡泡(關閉鈕)，收到 ready(widget 已就緒)才隱藏改用 iframe 內建關閉鈕；
            // iframe 連不上時收不到 ready → 泡泡持續顯示，確保面板永遠能關。
            if (d.type === 'ready') bubble.classList.add('asw-ready');
            if (d.type === 'close') setOpen(false);
        });
    }

    if (document.body) {
        build();
    } else {
        document.addEventListener('DOMContentLoaded', build);
    }
})();
