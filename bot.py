"""Telegram bot pre nika-content-agent."""
import asyncio
import difflib
import json
import logging
import os
import random
import unicodedata
import uuid
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import content_check
import content_generator
import fb_audit
import hook_review
import log_store
import reel_schvalenie
import scheduler

load_dotenv()

TOKEN = os.environ["NIKA_TELEGRAM_TOKEN"]
CHAT_ID = os.environ.get("NIKA_CHAT_ID")

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)  # inak loguje URL s tokenom
logging.getLogger("apscheduler").setLevel(logging.WARNING)  # job každých 30 s by zahltil log
logger = logging.getLogger(__name__)

TELEGRAM_MAX = 4000
MIN_ZNAKOV_NA_KONTROLU = 60
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_config.json")


def _config(section: str) -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f).get(section, {})
    except (OSError, ValueError):
        return {}


def is_owner(update: Update) -> bool:
    """Bot je verejne dohľadateľný; kontrola aj drafty volajú platené API,
    preto reaguje len na Michalov chat (NIKA_CHAT_ID)."""
    return bool(CHAT_ID) and update.effective_chat is not None \
        and str(update.effective_chat.id) == str(CHAT_ID)


async def send_long(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str) -> None:
    """Telegram berie max 4096 znakov — dlhý report rozdelíme po odsekoch."""
    chunk = ""
    for part in text.split("\n\n"):
        if chunk and len(chunk) + len(part) + 2 > TELEGRAM_MAX:
            await context.bot.send_message(chat_id=chat_id, text=chunk)
            chunk = ""
        chunk = f"{chunk}\n\n{part}" if chunk else part[:TELEGRAM_MAX]
    if chunk:
        await context.bot.send_message(chat_id=chat_id, text=chunk)


STATUS_LABELS = {
    "ready_to_post": "✅ ready to post",
    "needs_edit": "✏️ over draft",
    "rejected": "❌ zahodené",
}


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(f"Žijem. Chat ID: {update.effective_chat.id}")


def _text_after_command(update: Update) -> str:
    """Text za príkazom so zachovanými riadkami (context.args ich zahodí).
    Ak je príkaz odpoveďou na správu, kontroluje sa tá správa."""
    message = update.message
    if message.reply_to_message and (message.reply_to_message.text or message.reply_to_message.caption):
        return message.reply_to_message.text or message.reply_to_message.caption
    parts = (message.text or "").split(maxsplit=1)
    return parts[1] if len(parts) > 1 else ""


async def run_check(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, kind: str) -> None:
    await update.message.reply_text("Kontrolujem podľa pravidiel Niky…")
    result = await asyncio.to_thread(content_check.check, text, kind, "telegram")
    await send_long(context, update.effective_chat.id, content_check.format_report(result))


async def kontrola_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        return
    kind = "reel" if (update.message.text or "").lower().startswith("/kontrolareel") else "post"
    text = _text_after_command(update)
    if not text.strip():
        await update.message.reply_text(
            "Pošli text od Muse takto:\n/kontrola <text príspevku>\n/kontrolareel <text videa>\n\n"
            "Alebo text len vlož do chatu, skontrolujem ho ako príspevok.")
        return
    await run_check(update, context, text, kind)


async def plain_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Vložený text od Muse sa skontroluje rovno ako príspevok."""
    if not is_owner(update):
        return
    text = update.message.text or ""
    if len(text.strip()) < MIN_ZNAKOV_NA_KONTROLU:
        await update.message.reply_text(
            "Na kontrolu mi vlož celý text príspevku (alebo /kontrolareel pre video).")
        return
    await run_check(update, context, text, "post")


async def audit_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        return
    await update.message.reply_text("Kontrolujem nové príspevky na FB stránke…")
    report = await asyncio.to_thread(fb_audit.run)
    await send_long(context, update.effective_chat.id, report or "Nič nové na FB stránke. ✅")


async def daily_audit(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not CHAT_ID:
        return
    try:
        report = await asyncio.to_thread(fb_audit.run)
    except Exception:
        logger.exception("Denná kontrola FB zlyhala")
        report = "⚠️ Denná kontrola FB stránky zlyhala, pozri log bota."
    if report:
        await send_long(context, int(CHAT_ID), report)
        _zapis_udalost(report.split("\n", 1)[0])


def _zapis_udalost(text: str) -> None:
    """Gabo nevidí správy iných botov — do jeho denníka udalostí len prvý riadok."""
    try:
        import sys
        sys.path.insert(0, "/home/michal/.nanobot")
        import gabo_udalosti
        gabo_udalosti.zapis("nika_kontrola", text)
    except Exception:
        pass


def pick_article(group: dict) -> str:
    all_slugs = content_generator.list_article_slugs(group.get("kategorie"))
    if not all_slugs:
        all_slugs = content_generator.list_article_slugs()
    if not all_slugs:
        raise RuntimeError("Znalostná báza neobsahuje žiadne články.")
    used = log_store.used_slugs_for_group(group["name"])
    candidates = [s for s in all_slugs if s not in used] or all_slugs
    return random.choice(candidates)


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.strip().lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def find_group(name: str) -> dict | None:
    groups = scheduler.load_groups()
    needle = _normalize(name)
    for group in groups:
        if _normalize(group["name"]) == needle:
            return group
    for group in groups:
        if needle in _normalize(group["name"]):
            return group
    normalized_names = [_normalize(g["name"]) for g in groups]
    close = difflib.get_close_matches(needle, normalized_names, n=1, cutoff=0.6)
    if close:
        for group, normalized in zip(groups, normalized_names):
            if normalized == close[0]:
                return group

    # slovne porovnanie pre kratsie/ciastocne dopyty (napr. "majster" vs "majstor u svom domu")
    needle_words = needle.split()
    best_group, best_score = None, 0.0
    for group, normalized in zip(groups, normalized_names):
        name_words = normalized.split()
        score = sum(
            max((difflib.SequenceMatcher(None, nw, cw).ratio() for cw in name_words), default=0)
            for nw in needle_words
        ) / len(needle_words)
        if score > best_score:
            best_group, best_score = group, score
    if best_score >= 0.75:
        return best_group
    return None


async def send_draft(chat_id: int, context: ContextTypes.DEFAULT_TYPE, group: dict) -> None:
    slug = pick_article(group)
    original_draft = content_generator.generate_post(slug, group["name"])

    entry_id = uuid.uuid4().hex[:10]
    hook = hook_review.review(original_draft, kind="post", draft_id=entry_id)
    draft_text = hook.final_text
    log_store.append(
        {
            "id": entry_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "group": group["name"],
            "slug": slug,
            "draft": draft_text,
            "draft_original": original_draft,
            "hook_review": "ok" if hook.promise_ok else ("promise_fail" if hook.ok else "failed"),
            "status": "sent",
        }
    )

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅", callback_data=f"react:ready:{entry_id}"),
                InlineKeyboardButton("✏️", callback_data=f"react:edit:{entry_id}"),
                InlineKeyboardButton("❌", callback_data=f"react:reject:{entry_id}"),
            ]
        ]
    )
    warning = "⚠️ SKONTROLUJ HOOK — návrh nesedel s obsahom\n" if hook.ok and not hook.promise_ok else ""
    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"{warning}📋 Skupina: {group['name']}\nČlánok: {slug}\n\n{draft_text}"
            f"\n\n──────────\n{hook_review.format_note(hook)}"
        ),
        reply_markup=keyboard,
    )


async def draft_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        return
    if not context.args:
        names = "\n".join(f"- {g['name']}" for g in scheduler.load_groups())
        await update.message.reply_text(
            f"Zadaj názov skupiny: /draft <skupina>\n\nDostupné skupiny:\n{names}"
        )
        return

    group = find_group(" ".join(context.args))
    if group is None:
        await update.message.reply_text("Taká skupina sa nenašla, skontroluj groups_config.json.")
        return

    await update.message.reply_text("Pripravujem draft...")
    try:
        await send_draft(update.effective_chat.id, context, group)
    except Exception:
        logger.exception("Generovanie draftu zlyhalo")
        await update.message.reply_text("Generovanie draftu zlyhalo, skús neskôr.")


async def on_reaction(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    if not is_owner(update):
        return

    _, action, entry_id = query.data.split(":", 2)
    status = {"ready": "ready_to_post", "edit": "needs_edit", "reject": "rejected"}.get(action)
    if status is None:
        return

    entry = log_store.update_status(entry_id, status)
    if entry is None:
        await query.edit_message_reply_markup(reply_markup=None)
        return

    original_text = query.message.text or ""
    await query.edit_message_text(text=f"{original_text}\n\n— {STATUS_LABELS[status]}")


async def reely_na_schvalenie(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Pošle Michalovi hotové Reely od Muse s tlačidlami Zverejniť / Zamietnuť."""
    if not CHAT_ID:
        return
    for subor, data in await asyncio.to_thread(reel_schvalenie.caka_na_odoslanie):
        cid = data["check_id"]
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Zverejniť", callback_data=f"reel:ok:{cid}"),
            InlineKeyboardButton("❌ Zamietnuť", callback_data=f"reel:no:{cid}"),
        ]])
        try:
            with open(data["video"], "rb") as video:
                await context.bot.send_video(
                    chat_id=int(CHAT_ID), video=video, supports_streaming=True,
                    caption=reel_schvalenie.popis_spravy(data), reply_markup=keyboard,
                    read_timeout=120, write_timeout=120)
        except Exception:
            logger.exception("Poslanie Reelu %s na schválenie zlyhalo", cid[-8:])
            continue     # skúsi sa znova o 30 s
        reel_schvalenie.oznac_odoslane(subor)
        _zapis_udalost(f"🎬 Reel od Muse na schválenie ({cid[-8:]})")


async def on_reel_decision(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    if not is_owner(update):
        return
    _, akcia, cid = query.data.split(":", 2)
    rozhodnutie = reel_schvalenie.zapis_rozhodnutie(cid, akcia)
    if rozhodnutie is None:
        return
    stav = ("⏳ Zverejňujem s označením AI… výsledok príde v správe."
            if rozhodnutie == "zverejnit" else "❌ Zamietnuté, na FB nejde.")
    await query.edit_message_caption(
        caption=f"{query.message.caption or ''}\n\n— {stav}"[:1024], reply_markup=None)


async def daily_check(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not CHAT_ID:
        logger.warning("NIKA_CHAT_ID nie je nastavené, scheduler nemá kam písať.")
        return
    if not _config("skupiny_drafty").get("enabled", True):
        return
    for group in scheduler.due_groups():
        try:
            await send_draft(int(CHAT_ID), context, group)
        except Exception:
            logger.exception("Automatický draft pre skupinu %s zlyhal", group["name"])


def main() -> None:
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("draft", draft_command))
    app.add_handler(CommandHandler(["kontrola", "kontrolareel"], kontrola_command))
    app.add_handler(CommandHandler("fb", audit_command))
    app.add_handler(CallbackQueryHandler(on_reaction, pattern=r"^react:"))
    app.add_handler(CallbackQueryHandler(on_reel_decision, pattern=r"^reel:(ok|no):[0-9a-f]{32}$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, plain_text))

    if app.job_queue is not None:
        app.job_queue.run_daily(
            daily_check, time=time(hour=9, minute=0, tzinfo=ZoneInfo("Europe/Bratislava"))
        )
        app.job_queue.run_repeating(reely_na_schvalenie, interval=30, first=10)
        # posty idú von okolo 20:00-20:30, kontrola po nich
        app.job_queue.run_daily(
            daily_audit, time=time(hour=21, minute=30, tzinfo=ZoneInfo("Europe/Bratislava"))
        )
    else:
        logger.warning("JobQueue nie je dostupný — scheduler nebude bežať.")

    app.run_polling()


if __name__ == "__main__":
    main()
