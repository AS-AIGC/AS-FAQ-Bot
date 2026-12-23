/**
 * AS萬事通 Telegram Bot
 *
 * 透過 Telegram 與 AS-FAQ-RAG 後端 API 對話。
 * 使用 Telegraf 框架 + axios SSE 串流消費。
 */

const { Telegraf, Markup } = require('telegraf');
const axios = require('axios');
const { HttpsProxyAgent } = require('https-proxy-agent');
const botLang = require('./bot-lang.json');

const STREAM_UPDATE_INTERVAL = parseFloat(process.env.TELEGRAM_STREAM_INTERVAL || '1.0') * 1000;
const MAX_HISTORY_ROUNDS = parseInt(process.env.TELEGRAM_MAX_HISTORY_ROUNDS || '20', 10);
const MAX_MESSAGE_LENGTH = 4096;
const DEFAULT_LANG = 'zh-TW';
const SUPPORTED_LANGS = Object.keys(botLang);
const PLATFORM = 'telegram';

// ─── Conversation History Manager ────────────────────────────────────────────

class ConversationHistoryManager {
  constructor(maxRounds = MAX_HISTORY_ROUNDS) {
    /** @type {Map<number, Array<{User: string, Assistant: string}>>} */
    this._histories = new Map();
    /** @type {Map<number, string>} */
    this._languages = new Map();
    this.maxRounds = maxRounds;
  }

  getHistory(chatId) {
    return [...(this._histories.get(chatId) || [])];
  }

  clearHistory(chatId) {
    this._histories.delete(chatId);
  }

  syncFromApi(chatId, apiHistory) {
    if (Array.isArray(apiHistory) && apiHistory.length > 0) {
      this._histories.set(chatId, apiHistory.slice(-this.maxRounds));
    }
  }

  getLang(chatId) {
    return this._languages.get(chatId) || DEFAULT_LANG;
  }

  setLang(chatId, lang) {
    this._languages.set(chatId, lang);
  }
}

// ─── i18n Helper ────────────────────────────────────────────────────────────

/**
 * Detect language from Telegram's language_code.
 * zh / zh-hans / zh-hant → zh-TW, everything else → en.
 */
function detectLang(languageCode) {
  if (!languageCode) return DEFAULT_LANG;
  const lc = languageCode.toLowerCase();
  return lc.startsWith('zh') ? 'zh-TW' : 'en';
}

/**
 * Get a translated string for a given chatId.
 * Looks up `{platform}.{key}` first, then falls back to `{key}`.
 */
function t(historyManager, chatId, key) {
  const lang = historyManager.getLang(chatId);
  const strings = botLang[lang] || botLang[DEFAULT_LANG];
  return strings[`${PLATFORM}.${key}`] || strings[key] || botLang[DEFAULT_LANG][key] || key;
}

// ─── Message Splitting ───────────────────────────────────────────────────────

function splitLongMessage(text, maxLength = MAX_MESSAGE_LENGTH) {
  if (text.length <= maxLength) return [text];

  const parts = [];
  let remaining = text;

  while (remaining.length > 0) {
    if (remaining.length <= maxLength) {
      parts.push(remaining);
      break;
    }
    let splitPos = remaining.lastIndexOf('\n\n', maxLength);
    if (splitPos === -1) splitPos = remaining.lastIndexOf('\n', maxLength);
    if (splitPos === -1) splitPos = maxLength;

    parts.push(remaining.slice(0, splitPos));
    remaining = remaining.slice(splitPos).replace(/^\n+/, '');
  }

  return parts;
}

// ─── Safe Message Editing ────────────────────────────────────────────────────

async function safeEditMessage(ctx, chatId, messageId, text) {
  const truncated = text.slice(0, MAX_MESSAGE_LENGTH);
  try {
    await ctx.telegram.editMessageText(chatId, messageId, null, truncated);
  } catch (err) {
    const msg = (err.description || err.message || '').toLowerCase();
    if (msg.includes('message is not modified') || msg.includes('not modified')) {
      // Content identical — normal during throttled updates
    } else if (err.parameters && err.parameters.retry_after) {
      await new Promise((r) => setTimeout(r, err.parameters.retry_after * 1000));
      try {
        await ctx.telegram.editMessageText(chatId, messageId, null, truncated);
      } catch (_) {
        // Give up after one retry
      }
    } else {
      console.warn(`[Telegram Bot] Could not edit message: ${err.message}`);
    }
  }
}

// ─── SSE Stream Consumer ─────────────────────────────────────────────────────

async function streamResponse(backendUrl, question, chatHistory, sessionId, callbacks) {
  const apiUrl = `${backendUrl}/ask/stream`;
  const payload = { question, chat_history: chatHistory, session_id: sessionId, source: 'telegram' };

  const response = await axios.post(apiUrl, payload, {
    timeout: 120000,
    headers: {
      'Content-Type': 'application/json',
      'User-Agent': 'AS-FAQ-Telegram-Bot',
      'Accept': 'text/event-stream',
    },
    responseType: 'stream',
  });

  let buffer = '';

  return new Promise((resolve, reject) => {
    response.data.on('data', (chunk) => {
      buffer += chunk.toString();
      const events = buffer.split('\n\n');
      buffer = events.pop() || '';

      for (const event of events) {
        for (const line of event.split('\n')) {
          if (line.startsWith('data: ')) {
            try {
              const data = JSON.parse(line.slice(6));
              if (data.type === 'chunk') callbacks.onChunk(data.content || '');
              else if (data.type === 'done') callbacks.onDone(data);
              else if (data.type === 'error') callbacks.onError(data.content);
            } catch (_) {
              // Ignore malformed JSON
            }
          }
        }
      }
    });

    response.data.on('end', resolve);
    response.data.on('error', reject);
  });
}

// ─── Bot Initialization ──────────────────────────────────────────────────────

function initTelegramBot(backendUrl) {
  const token = process.env.TELEGRAM_BOT_TOKEN;
  if (!token) {
    console.warn('[Telegram Bot] TELEGRAM_BOT_TOKEN is not set. Bot will not start.');
    return null;
  }

  const proxyUrl = process.env.HTTPS_PROXY || process.env.https_proxy;
  const agent = proxyUrl ? new HttpsProxyAgent(proxyUrl) : undefined;
  if (proxyUrl) console.log(`[Telegram Bot] Using proxy: ${proxyUrl}`);

  const bot = new Telegraf(token, { telegram: { agent } });
  const historyManager = new ConversationHistoryManager();

  // ── Helper: auto-detect language on first interaction ─────────────────
  function ensureLang(ctx) {
    const chatId = ctx.chat.id;
    if (!historyManager._languages.has(chatId)) {
      historyManager.setLang(chatId, detectLang(ctx.from.language_code));
    }
  }

  // ── Commands ─────────────────────────────────────────────────────────────
  // Every handler must return (or await) its Telegram API promise so that errors
  // reach bot.catch. A detached rejection (user blocked the bot, expired button)
  // ends the whole Node process by default, and the web chat stops with it.

  bot.start((ctx) => {
    ensureLang(ctx);
    return ctx.reply(t(historyManager, ctx.chat.id, 'startWelcome'));
  });

  bot.help((ctx) => {
    ensureLang(ctx);
    return ctx.reply(t(historyManager, ctx.chat.id, 'helpMessage'));
  });

  bot.command('clear', (ctx) => {
    ensureLang(ctx);
    historyManager.clearHistory(ctx.chat.id);
    return ctx.reply(t(historyManager, ctx.chat.id, 'clearConfirm'));
  });

  bot.command('lang', (ctx) => {
    ensureLang(ctx);
    const chatId = ctx.chat.id;
    const arg = ctx.message.text.replace(/^\/lang\s*/, '').trim();

    if (!arg) {
      return ctx.reply(
        t(historyManager, chatId, 'langSelect'),
        Markup.inlineKeyboard([
          Markup.button.callback('中文（繁體）', 'lang:zh-TW'),
          Markup.button.callback('English', 'lang:en'),
        ])
      );
    }
    if (!SUPPORTED_LANGS.includes(arg)) {
      return ctx.reply(t(historyManager, chatId, 'langUnsupported'));
    }

    historyManager.setLang(chatId, arg);
    return ctx.reply(t(historyManager, chatId, 'langSwitched'));
  });

  bot.action(/^lang:(.+)$/, (ctx) => {
    const lang = ctx.match[1];
    const chatId = ctx.chat.id;

    if (!SUPPORTED_LANGS.includes(lang)) {
      return ctx.answerCbQuery(t(historyManager, chatId, 'langUnsupported'));
    }

    historyManager.setLang(chatId, lang);
    // Sent together: an expired button fails answerCbQuery, but the message must still update
    return Promise.all([
      ctx.answerCbQuery(),
      ctx.editMessageText(t(historyManager, chatId, 'langSwitched')),
    ]);
  });

  bot.command('suggest', (ctx) => {
    ensureLang(ctx);
    const chatId = ctx.chat.id;
    return ctx.reply(
      t(historyManager, chatId, 'suggestPrompt'),
      Markup.inlineKeyboard([
        [Markup.button.callback(t(historyManager, chatId, 'suggestQ1'), 'suggest:1')],
        [Markup.button.callback(t(historyManager, chatId, 'suggestQ2'), 'suggest:2')],
        [Markup.button.callback(t(historyManager, chatId, 'suggestQ3'), 'suggest:3')],
      ])
    );
  });

  bot.action(/^suggest:(\d+)$/, async (ctx) => {
    const chatId = ctx.chat.id;
    const question = t(historyManager, chatId, `suggestQ${ctx.match[1]}`);
    await ctx.answerCbQuery();
    await ctx.editMessageText(question);
    await handleQuestion(ctx, chatId, question);
  });

  // ── Question Handler (shared by text messages & suggest buttons) ───────

  async function handleQuestion(ctx, chatId, question) {
    const history = historyManager.getHistory(chatId);

    const sent = await ctx.reply(t(historyManager, chatId, 'processing'));
    const messageId = sent.message_id;

    let accumulatedText = '';
    let lastUpdateTime = Date.now();

    try {
      const sessionId = `telegram-${chatId}`;
      await streamResponse(backendUrl, question, history, sessionId, {
        onChunk(content) {
          accumulatedText += content;
          const now = Date.now();
          if (now - lastUpdateTime >= STREAM_UPDATE_INTERVAL) {
            safeEditMessage(ctx, chatId, messageId, accumulatedText + ' ⏳...');
            lastUpdateTime = now;
          }
        },
        onDone(data) {
          const apiHistory = data.chat_history || [];
          historyManager.syncFromApi(chatId, apiHistory);
        },
        onError(errorMsg) {
          const msg = errorMsg || t(historyManager, chatId, 'unknownError');
          safeEditMessage(ctx, chatId, messageId, `❌ ${msg}`);
        },
      });

      const finalText = accumulatedText.trim() || t(historyManager, chatId, 'noResponse');
      const parts = splitLongMessage(finalText);

      await safeEditMessage(ctx, chatId, messageId, parts[0]);
      for (let i = 1; i < parts.length; i++) {
        await ctx.reply(parts[i]);
      }
    } catch (err) {
      console.error('[Telegram Bot] Stream error:', err.message);
      const errorMsg =
        err.code === 'ECONNREFUSED'
          ? t(historyManager, chatId, 'errorConnectionRefused')
          : err.code === 'ETIMEDOUT' || err.code === 'ECONNABORTED'
            ? t(historyManager, chatId, 'errorTimeout')
            : t(historyManager, chatId, 'errorInternal');
      await safeEditMessage(ctx, chatId, messageId, errorMsg);
    }
  }

  // ── Message Handler ────────────────────────────────────────────────────

  bot.on('text', async (ctx) => {
    // Skip if this is a command (already handled above)
    if (ctx.message.text.startsWith('/')) return;

    // Group chat: only respond when @mentioned or replied to
    const chatType = ctx.chat.type;
    if (chatType === 'group' || chatType === 'supergroup') {
      const botUsername = ctx.botInfo.username.toLowerCase();
      let shouldRespond = false;

      // Check @mention
      const entities = ctx.message.entities || [];
      for (const entity of entities) {
        if (entity.type === 'mention') {
          const mention = ctx.message.text
            .slice(entity.offset, entity.offset + entity.length)
            .toLowerCase();
          if (mention === `@${botUsername}`) {
            shouldRespond = true;
            break;
          }
        }
      }

      // Check reply to bot
      if (
        !shouldRespond &&
        ctx.message.reply_to_message &&
        ctx.message.reply_to_message.from &&
        ctx.message.reply_to_message.from.id === ctx.botInfo.id
      ) {
        shouldRespond = true;
      }

      if (!shouldRespond) return;
    }

    // Extract question (remove @mention if present)
    const botUsername = ctx.botInfo.username || '';
    const question = ctx.message.text
      .replace(new RegExp(`@${botUsername}\\s*`, 'gi'), '')
      .trim();

    if (!question) return;

    const chatId = ctx.chat.id;
    ensureLang(ctx);
    await handleQuestion(ctx, chatId, question);
  });

  // ── Error Handler ──────────────────────────────────────────────────────

  bot.catch((err) => {
    console.error('[Telegram Bot] Uncaught error:', err.message);
  });

  // ── Launch ─────────────────────────────────────────────────────────────

  bot.telegram.setMyCommands([
    { command: 'start', description: '顯示歡迎訊息 / Show welcome message' },
    { command: 'help', description: '使用說明 / Usage instructions' },
    { command: 'suggest', description: '預設問題 / Suggested questions' },
    { command: 'clear', description: '清除對話記錄 / Clear history' },
    { command: 'lang', description: '切換語言 / Switch language' },
  ]).catch((err) => console.warn('[Telegram Bot] Failed to set commands:', err.message));

  bot
    .launch({ dropPendingUpdates: true })
    .catch((err) => console.error('[Telegram Bot] Failed to start:', err.message));

  console.log(botLang[DEFAULT_LANG][`${PLATFORM}.botStarted`]);

  // Graceful shutdown
  process.once('SIGINT', () => { bot.stop('SIGINT'); process.exit(0); });
  process.once('SIGTERM', () => { bot.stop('SIGTERM'); process.exit(0); });

  return bot;
}

module.exports = { initTelegramBot };
