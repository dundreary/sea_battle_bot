import os
import logging
import re
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import ContextTypes
import config

logger = logging.getLogger(__name__)

L10N = {
    'ru': {'text': ' <b>Добро пожаловать!</b>\n\nДоступны игры:\n Морской бой\n Шашки\n Покер в кости\n Нарды\n Дурак\n\nНажми кнопку ниже, чтобы открыть ', 'btn': ' Открыть игры'},
    'uk': {'text': ' <b>Ласкаво просимо!</b>\n\nДоступні ігри:\n Морський бій\n Шашки\n Покер у кості\n Нарди\n Дурак\n\nНатисни кнопку нижче, щоб відкрити ', 'btn': ' Відкрити ігри'},
    'en': {'text': ' <b>Welcome!</b>\n\nAvailable games:\n Sea Battle\n Checkers\n Poker Dice\n Backgammon\n Durak\n\nTap the button below to open ', 'btn': ' Open Games'},
}

def _lang_code(user):
    try:
        lc = (user.language_code or 'ru')[:2]
        return 'uk' if lc in ('uk', 'ua') else 'en' if lc.startswith('en') else 'ru'
    except Exception:
        return 'ru'

def _(user, key):
    lc = _lang_code(user)
    return L10N.get(lc, L10N['ru']).get(key, key)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    base = config.WEBAPP_URL or os.getenv("RENDER_EXTERNAL_URL", "")
    user = update.effective_user
    if not base:
        logger.error("start: WEBAPP_URL/RENDER_EXTERNAL_URL is not configured; "
                     "sending /start without a WebApp button")
        await update.message.reply_text(_(user, 'text'), parse_mode="HTML")
        return
    parts = urlparse(base)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["v"] = "2"
    # Deep link: /start CODE opens the Mini App with the invite code already
    # in the start parameter, so the client can auto-join that exact game.
    payload = ""
    if context.args:
        candidate = str(context.args[0]).strip().upper()
        if re.fullmatch(r"[A-Z0-9]{4,8}", candidate):
            payload = candidate
    if payload:
        query["startapp"] = payload
    else:
        query.pop("startapp", None)
    url = urlunparse(parts._replace(query=urlencode(query)))
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton(_(user, 'btn'), web_app=WebAppInfo(url=url))
    ]])
    await update.message.reply_text(_(user, 'text'), reply_markup=kb, parse_mode="HTML")

SHARE_L10N = {
    'ru': '- Код игры: <b>{}</b>\n\nОткройте игру и нажмите « Ввести код»',
    'uk': '- Код гри: <b>{}</b>\n\nВідкрийте гру та натисніть « Ввести код»',
    'en': '- Game code: <b>{}</b>\n\nOpen the game and tap « Enter Code»',
}

async def web_app_data(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = update.message.web_app_data.data.strip().upper()
    user = update.effective_user
    lc = _lang_code(user)
    share = SHARE_L10N.get(lc, SHARE_L10N['ru']).format(data)
    await update.message.reply_text(share, parse_mode="HTML")
