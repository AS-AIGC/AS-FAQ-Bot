const chatInput = $('#chat-input');
const chatSubmit = $('#chat-submit');
const chatMessages = $('#chat-messages');
const newChatBtn = $('#new-chat-btn');
let chatHistory = []; // 本地對話歷史紀錄

// Session ID 管理
// 生成 UUID v4 (with fallback for older browsers)
function generateUUID() {
    // 使用 crypto.randomUUID() 如果可用 (需要 HTTPS 或 localhost)
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
        return crypto.randomUUID();
    }

    // Fallback: 非 HTTPS 時沒有 randomUUID，改用 getRandomValues 生成 UUID v4
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
    return hex.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, '$1-$2-$3-$4-$5');
}

// 初始化或讀取 session ID
let sessionId = localStorage.getItem('chat_session_id');
if (!sessionId) {
    sessionId = generateUUID();
    localStorage.setItem('chat_session_id', sessionId);
}

// 重新生成 session ID 的函數 (用於開始新對話)
function resetSessionId() {
    sessionId = generateUUID();
    localStorage.setItem('chat_session_id', sessionId);
    console.log('New session started:', sessionId);
}

// 嵌入站台 scope：泡泡 widget 以 /widget?scope=xxx 載入時帶入;整頁站無此參數。
// 僅作後端 analytics 來源標記(v1 不影響檢索)。限定安全字元,否則視為空。
function getWidgetScope() {
    try {
        const s = new URLSearchParams(window.location.search).get('scope') || '';
        return /^[a-zA-Z0-9_-]{1,32}$/.test(s) ? s : '';
    } catch (e) {
        return '';
    }
}
const widgetScope = getWidgetScope();

// 載入語言資源並切換語言
const langToggle = $('#lang-toggle');
const langText = $('#lang-text');
let currentLanguage = 'zh-TW';
let languages = {};

// 載入語言 JSON
$.getJSON('./js/lang.json', function (langData) {
    languages = langData;
    
    function updateLanguage(lang) {
        currentLanguage = lang;
        $('#chat-header h3').text(languages[lang].welcome);
        $('#chat-input').attr('placeholder', languages[lang].ask);
        $('#chat-submit').text(languages[lang].submit);
        $('#disclaimer').text(languages[lang].disclaimer);
        $('#terms').text(languages[lang].terms);
        $('#tos-link').text(languages[lang].tosLink)
            .attr('href', lang === 'en' ? 'tos.html#en' : 'tos.html#zh-tw');
        $('#start-chat').text(languages[lang].startChat);
        newChatBtn.attr('title', languages[lang].newChatTitle);

        // 更新語言顯示文字
        langText.text(lang === 'zh-TW' ? 'En' : '中');
        
        // 更新預設問題的文字
        $('.question').each(function() {
            if (lang === 'en') {
                $(this).text($(this).data('question-en'));
            } else {
                $(this).text($(this).data('question'));
            }
        });

        // 套用 data-i18n 純文字 key
        $('[data-i18n]').each(function() {
            const key = $(this).data('i18n');
            const value = languages[lang] && languages[lang][key];
            if (typeof value === 'string') {
                $(this).text(value);
            }
        });

        // 套用 data-i18n-list（陣列 → <li>，支援 HTML 內容經 DOMPurify 淨化）
        $('[data-i18n-list]').each(function() {
            const key = $(this).data('i18n-list');
            const items = languages[lang] && languages[lang][key];
            if (Array.isArray(items)) {
                const $ul = $(this).empty();
                items.forEach(function(item) {
                    const safeHtml = DOMPurify.sanitize(item);
                    const $bullet = $('<span>').addClass('bullet');
                    const $content = $('<span>').addClass('flex-1').html(safeHtml);
                    $content.find('a').attr('target', '_blank').attr('rel', 'noopener noreferrer');
                    $ul.append($('<li>').append($bullet).append($content));
                });
            }
        });

        // 更新 <html lang>（協助輔助技術與搜尋引擎）
        $('html').attr('lang', lang);

        // 儲存語言偏好設定
        localStorage.setItem('preferred-language', lang);
    }

    // 初始化語言
    const savedLanguage = localStorage.getItem('preferred-language') || 'zh-TW';
    updateLanguage(savedLanguage);

    // 切換語言按鈕事件處理
    langToggle.on('click', function () {
        const newLanguage = currentLanguage === 'zh-TW' ? 'en' : 'zh-TW';
        updateLanguage(newLanguage);
    });
});

// 開始新對話：清除對話歷史、還原初始 UI（session_id 保留不換）
newChatBtn.on('click', function () {
    chatHistory = [];
    $('#chat-messages').children().not('#initial-prompt, #start-chat').remove();
    $('#start-chat').addClass('hidden');
    newChatBtn.prop('disabled', true);
});

// 點擊預設問題
$('.question').on("click", function () {
    // 根據當前選擇的語言來決定使用哪個版本的問題
    const question = (currentLanguage === 'en') ? $(this).data('question-en') : $(this).data('question');
    chatInput.val(question);
    chatSubmit.trigger('click');
});

// 送出問題
chatSubmit.on('click', function () {
    // divider出現
    $('.divider').removeClass('hidden');
    let message = chatInput.val().trim();
    
    // 前端輸入驗證和消毒
    if (!message) return;
    
    // 檢查長度限制
    if (message.length > 1000) {
        alert(languages[currentLanguage].messageTooLong || '問題過長，請縮短至1000字元以內');
        return;
    }
    
    // 檢查是否包含潛在的注入攻擊模式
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
        /javascript:/i
    ];
    
    for (let pattern of dangerousPatterns) {
        if (pattern.test(message)) {
            alert(languages[currentLanguage].invalidInput || '輸入包含不允許的內容');
            return;
        }
    }
    
    // 移除潛在的危險字元
    message = message
        .replace(/[\$\{\}]/g, '') // 移除 MongoDB 操作符
        .trim();
    
    // 使用 DOMPurify 進行最終消毒
    message = DOMPurify.sanitize(message);
    
    if (!message) return;

    chatMessages.scrollTop(chatMessages.prop('scrollHeight'));

    chatInput.val('');

    // 送出按鈕變成loding，然後disable，取消enter送出，避免重複送出
    // 使用安全的方式創建DOM元素，避免HTML拼接
    $('#chat-submit').empty(); // 先清空現有內容
    const loadingSpan = $('<span>', { 
        class: 'loading loading-bars loading-sm' 
    });
    $('#chat-submit').append(loadingSpan);
    $('#chat-submit').prop('disabled', true);
    chatInput.prop('disabled', true);
    $('.question').prop('disabled', true);
    newChatBtn.prop('disabled', true);

    onUserRequest(message);
});

// 按Enter送出問題
chatInput.on('keyup', function (event) {
    if (event.key === 'Enter') {
        chatSubmit.click();
    }
});

// 處理用戶輸入
async function onUserRequest(message) {
    // Handle user request here
    console.log('User request:', message);

    // Sanitize the user message before displaying it
    const sanitizedMessage = DOMPurify.sanitize(message);

    // 使用安全的方式創建DOM元素，避免HTML拼接
    const messageElement = $('<div>', { class: 'flex justify-end mb-3' });
    const chatDiv = $('<div>', { class: 'chat chat-end' });
    const bubbleDiv = $('<div>', { class: 'chat-bubble max-w-full text-lg break-words' });

    // 安全地設置內容
    bubbleDiv.text(sanitizedMessage);
    chatDiv.append(bubbleDiv);
    messageElement.append(chatDiv);

    chatMessages.append(messageElement);
    chatMessages.scrollTop(chatMessages.prop('scrollHeight'));

    chatInput.val('');
    const randomId = Math.random().toString(36).substr(2, 9);
    reply('', randomId);

    // 使用串流 API
    try {
        const response = await fetch('/askbot', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                question: message,
                chat_history: chatHistory,
                session_id: sessionId,
                ...(widgetScope ? { scope: widgetScope } : {})
            })
        });

        if (!response.ok) {
            if (response.status === 429) {
                throw new Error(languages[currentLanguage].tooManyRequests);
            }
            throw new Error('Network Error: ' + response.status);
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let fullAnswer = '';
        let receivedChatHistory = null;
        let receivedSources = null;
        let buffer = ''; // 用於處理跨 chunk 的不完整資料
        let isFirstChunk = true; // 追蹤是否為第一個 chunk
        let streamError = null; // 追蹤串流錯誤
        const chatBubble = $('#' + randomId).find('.chat-bubble');

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;

            // 將新資料加入緩衝區
            buffer += decoder.decode(value, { stream: true });

            // 以 \n\n 分割 SSE 事件
            const events = buffer.split('\n\n');
            // 最後一個可能是不完整的，保留在緩衝區
            buffer = events.pop() || '';

            for (const event of events) {
                const lines = event.split('\n');
                for (const line of lines) {
                    if (line.startsWith('data: ')) {
                        try {
                            const data = JSON.parse(line.slice(6));

                            if (data.type === 'status') {
                                // 根據介面語言選擇訊息
                                const statusContent = (currentLanguage === 'en') ? (data.en || data.zh || '') : (data.zh || data.en || '');
                                chatBubble.empty();
                                const statusEl = $('<span>')
                                    .addClass('flex items-center text-sm opacity-60 italic');
                                const statusText = $('<span>').text(statusContent);
                                const dots = $('<span>').addClass('loading loading-dots loading-xs ml-1');
                                statusEl.append(statusText).append(dots);
                                chatBubble.append(statusEl);
                                chatMessages.scrollTop(chatMessages.prop('scrollHeight'));
                            } else if (data.type === 'sources') {
                                // 儲存來源資訊
                                receivedSources = data.sources;
                            } else if (data.type === 'chunk') {
                                // 第一個 chunk 時清除 loading 動畫
                                if (isFirstChunk) {
                                    chatBubble.empty();
                                    isFirstChunk = false;
                                }
                                // 逐字顯示
                                fullAnswer += data.content;
                                // 使用 marked 解析並用 DOMPurify 淨化
                                const rawHtml = marked.parse(fullAnswer);
                                const safeHtml = DOMPurify.sanitize(rawHtml);
                                chatBubble.html(safeHtml);
                                // 讓所有超連結在新分頁開啟
                                chatBubble.find('a').attr('target', '_blank').attr('rel', 'noopener noreferrer');
                                // 自動捲動到最新內容
                                chatMessages.scrollTop(chatMessages.prop('scrollHeight'));
                            } else if (data.type === 'done') {
                                // 串流結束，取得完整回應
                                if (data.chat_history) {
                                    receivedChatHistory = data.chat_history;
                                }
                                if (data.answer) {
                                    fullAnswer = data.answer;
                                }
                            } else if (data.type === 'error') {
                                streamError = new Error(data.message || 'Stream error');
                            }
                        } catch (parseError) {
                            // 忽略解析錯誤，可能是不完整的 JSON
                            console.warn('Parse error:', parseError);
                        }
                    }
                }
                if (streamError) break;
            }
            if (streamError) break;
        }

        // 串流過程中收到錯誤，拋出讓外層 catch 處理
        if (streamError) {
            throw streamError;
        }

        // 最終渲染完整答案
        if (fullAnswer) {
            console.log('Answer:', fullAnswer);
            const rawHtml = marked.parse(fullAnswer);
            const safeHtml = DOMPurify.sanitize(rawHtml);
            chatBubble.html(safeHtml);
            chatBubble.find('a').attr('target', '_blank').attr('rel', 'noopener noreferrer');
        }

        // 更新對話歷史
        if (receivedChatHistory) {
            chatHistory = receivedChatHistory;
        } else {
            chatHistory.push({
                "User": message,
                "Assistant": fullAnswer
            });
        }

        // 恢復輸入狀態
        $('#chat-submit').text(languages[currentLanguage].submit);
        $('#chat-submit').prop('disabled', false);
        chatInput.prop('disabled', false);
        $('.question').prop('disabled', false);
        newChatBtn.prop('disabled', false);

    } catch (error) {
        // Sanitize the error message before inserting into HTML
        const sanitizedErrorMessage = DOMPurify.sanitize(error.message);
        $('#' + randomId).find('.chat-bubble').text(languages[currentLanguage].error + sanitizedErrorMessage);
        // 恢復輸入狀態
        $('#chat-submit').text(languages[currentLanguage].submit);
        $('#chat-submit').prop('disabled', false);
        chatInput.prop('disabled', false);
        $('.question').prop('disabled', false);
        newChatBtn.prop('disabled', false);
    }
}

// 顯示回覆
function reply(message, id) {
    // 使用安全的方式創建DOM元素，避免HTML拼接
    const replyElement = $('<div>', { class: 'flex mb-3' });
    const chatDiv = $('<div>', { class: 'chat chat-start' }).attr('id', id);
    const bubbleDiv = $('<div>', { class: 'chat-bubble bg-gray-300 text-black max-w-full text-lg break-words' });
    const loadingSpan = $('<span>', { class: 'loading loading-dots loading-md' });
    
    bubbleDiv.append(loadingSpan);
    chatDiv.append(bubbleDiv);
    replyElement.append(chatDiv);
    
    chatMessages.append(replyElement);
    chatMessages.scrollTop(chatMessages.prop('scrollHeight'));
}