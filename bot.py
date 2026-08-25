"""Telegram bot pre nika-content-agent."""
import logging
import os
import random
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

import content_generator
import log_store
import scheduler

load_dotenv()

TOKEN = os.environ["NIKA_TELEGRAM_TOKEN"]
CHAT_ID = os.environ.get("NIKA_CHAT_ID")

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)  # inak loguje URL s tokenom
logger = logging.getLogger(__name__)

STATUS_LABELS = {
    "ready_to_post": "✅ ready to post",
    "needs_edit": "✏️ over draft",
    "rejected": "❌ zahodené",
}


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(f"Žijem. Chat ID: {update.effective_chat.id}")


async def echo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(update.message.text)


def pick_article(group_name: str) -> str:
    all_slugs = content_generator.list_article_slugs()
    if not all_slugs:
        raise RuntimeError("Znalostná báza neobsahuje žiadne články.")
    used = log_store.used_slugs_for_group(group_name)
    candidates = [s for s in all_slugs if s not in used] or all_slugs
    return random.choice(candidates)


def find_group(name: str) -> dict | None:
    groups = scheduler.load_groups()
    name_lower = name.strip().lower()
    for group in groups:
        if group["name"].lower() == name_lower:
            return group
    for group in groups:
        if name_lower in group["name"].lower():
            return group
    return None


async def send_draft(chat_id: int, context: ContextTypes.DEFAULT_TYPE, group: dict) -> None:
    slug = pick_article(group["name"])
    draft_text = content_generator.generate_post(slug, group["name"])

    entry_id = uuid.uuid4().hex[:10]
    log_store.append(
        {
            "id": entry_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "group": group["name"],
            "slug": slug,
            "draft": draft_text,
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
    await context.bot.send_message(
        chat_id=chat_id,
        text=f"📋 Skupina: {group['name']}\nČlánok: {slug}\n\n{draft_text}",
        reply_markup=keyboard,
    )


async def draft_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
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


async def daily_check(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not CHAT_ID:
        logger.warning("NIKA_CHAT_ID nie je nastavené, scheduler nemá kam písať.")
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
    app.add_handler(CallbackQueryHandler(on_reaction, pattern=r"^react:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, echo))

    if app.job_queue is not None:
        app.job_queue.run_daily(
            daily_check, time=time(hour=9, minute=0, tzinfo=ZoneInfo("Europe/Bratislava"))
        )
    else:
        logger.warning("JobQueue nie je dostupný — scheduler nebude bežať.")

    app.run_polling()


if __name__ == "__main__":
    main()
