// widget.js — 泡泡 widget 專屬膠水：關閉鈕與 launcher 的 postMessage 溝通。
// 新對話由 chatbot.js 官方實作處理（session_id 保留不換），此處不重複綁定。
(function () {
    'use strict';

    var WIDGET_NS = 'as-faq-widget';

    // 與 launcher 溝通（控制訊息，非敏感）；launcher 端以 data.source 命名空間驗證來源。
    function postToParent(type) {
        if (window.parent && window.parent !== window) {
            window.parent.postMessage({ source: WIDGET_NS, type: type }, '*');
        }
    }

    $('#widget-close').on('click', function () {
        postToParent('close');
    });

    // Esc 關閉：焦點在聊天介面內時，鍵盤事件不會冒泡到父頁，故由 iframe 端攔截並通知 launcher 收合。
    $(document).on('keydown', function (e) {
        if (e.key === 'Escape' || e.key === 'Esc') postToParent('close');
    });

    // 通知 launcher：iframe 已載入就緒
    postToParent('ready');
})();
