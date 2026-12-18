"""Red Gay España. Servicio independiente."""
from __future__ import annotations

import logging
import json
from pathlib import Path
import os
from datetime import date
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, ChatJoinRequestHandler, CommandHandler, ContextTypes, MessageHandler, filters

from config import country_by_id, load_config, territory_options
from database import (close_pool, enabled_destinations, get_destination_by_chat, get_user, init_pool,
                      is_assigned, log_join_request, log_notification, recipients, save_user,
                      seed_destinations, set_notice_consent)
from membership import actions_enabled, apply_transition, issue_join_link
from policy import membership_transition, target_groups

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
for noisy in ("httpx", "httpcore", "telegram"):
    logging.getLogger(noisy).setLevel(logging.CRITICAL)
LOGGER = logging.getLogger(__name__)
CONFIG: dict[str, Any] = {}
ADMIN_IDS = {int(value) for value in os.getenv("ADMIN_TELEGRAM_IDS", "").split(",") if value.strip().isdigit()}
NOTIFICATIONS_ENABLED = os.getenv("NOTIFICATIONS_ENABLED", "false").lower() == "true"


def keyboard(rows: list[list[InlineKeyboardButton]], back: str | None = None) -> InlineKeyboardMarkup:
    if back:
        rows.append([InlineKeyboardButton("← Volver", callback_data=back)])
    return InlineKeyboardMarkup(rows)


def countries_keyboard() -> InlineKeyboardMarkup:
    buttons = [InlineKeyboardButton(item["label"], callback_data=f"country:{item['id']}") for item in CONFIG["countries"]]
    return keyboard([buttons[index:index + 2] for index in range(0, len(buttons), 2)], "start")


def territories_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    names = sorted({p for zone in territory_options(CONFIG) for p in zone["coverage"]})
    choices = [{"id": name, "label": name} for name in names]
    per_page = 6
    chunk = choices[page * per_page:(page + 1) * per_page]
    rows = [[InlineKeyboardButton(item["label"], callback_data=f"province:{item['id']}")] for item in chunk]
    nav = []
    if page:
        nav.append(InlineKeyboardButton("‹ Anterior", callback_data=f"province_page:{page - 1}"))
    if (page + 1) * per_page < len(choices):
        nav.append(InlineKeyboardButton("Siguiente ›", callback_data=f"province_page:{page + 1}"))
    if nav:
        rows.append(nav)
    return keyboard(rows, "start")


async def _reply(update: Update, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)
    else:
        await update.effective_message.reply_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.callback_query:
        await update.callback_query.answer()
    context.user_data.clear()
    await _reply(update, "🌈 *Red Gay España*\n\nElige tu país.", countries_keyboard())


async def choose_country(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    country_id = query.data.split(":", 1)[1]
    if not country_by_id(CONFIG, country_id):
        await start(update, context)
        return
    context.user_data.clear()
    context.user_data["country"] = country_id
    context.user_data.pop("province", None)
    await _reply(update, "🎂 Escribe solo tu año de nacimiento.\nEjemplo: 1994", keyboard([], "start"))


async def choose_province_page(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    page = int(query.data.rsplit(":", 1)[1])
    await _reply(update, "📍 Elige tu zona.", territories_keyboard(page))


async def choose_province(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    territory_id = query.data.split(":", 1)[1]
    if not context.user_data.get("verified") or not any(territory_id in item["coverage"] for item in territory_options(CONFIG)):
        await start(update, context)
        return
    context.user_data["province"] = territory_id
    await complete(update, context)


async def _ask_adult_confirmation(update: Update) -> None:
    await _reply(update, "Este año cumples 18. ¿Ya los has cumplido?", keyboard([
        [InlineKeyboardButton("Sí, ya los cumplí", callback_data="adult18:yes")],
        [InlineKeyboardButton("No todavía", callback_data="adult18:no")],
    ], "start"))


async def year_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if "country" not in context.user_data:
        return
    try:
        birth_year = int((update.effective_message.text or "").strip())
        if birth_year < 1900 or birth_year > date.today().year:
            raise ValueError
    except ValueError:
        await update.effective_message.reply_text("Escribe un año válido de cuatro cifras.")
        return
    context.user_data.pop("verified", None)
    context.user_data["birth_year"] = birth_year
    nominal_age = date.today().year - birth_year
    if nominal_age < 18:
        await block_minor(update, context)
        return
    if nominal_age == 18:
        await _ask_adult_confirmation(update)
        return
    await after_age_verified(update, context)


async def adult18(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    if context.user_data.get("birth_year") != date.today().year - 18:
        return
    if query.data.endswith(":no"):
        await block_minor(update, context)
        return
    await after_age_verified(update, context)


async def block_minor(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    await save_user(user.id, user.username, context.user_data.get("country"), None, context.user_data.get("birth_year"), None, [], "minor_blocked")
    context.user_data.clear()
    await _reply(update, "No podemos ofrecer accesos a menores de edad.")


async def after_age_verified(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["verified"] = True
    if context.user_data["country"] == "ES":
        await _reply(update, "📍 Elige tu zona.", territories_keyboard())
    else:
        await complete(update, context)


def _record_to_dict(record: Any) -> dict[str, Any]:
    row = dict(record)
    if isinstance(row.get("coverage"), str):
        row["coverage"] = json.loads(row["coverage"])
    return row


async def complete(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    country, birth_year = context.user_data.get("country"), context.user_data.get("birth_year")
    province = context.user_data.get("province")
    if not country or not birth_year or not context.user_data.get("verified"):
        await start(update, context)
        return
    available = [_record_to_dict(row) for row in await enabled_destinations()]
    selected_range, destinations = target_groups(CONFIG, country, province, birth_year, available)
    target_ids = [item["id"] for item in destinations]
    previous = await get_user(user.id)
    previous_ids = list(previous["assigned_groups"]) if previous else []
    # La política de transición necesita solo categoría e id de los destinos, incluidos los previos.
    action_config = {**CONFIG, "groups": CONFIG["groups"] + available}
    transitions = membership_transition(previous_ids, target_ids, action_config)
    destination_by_id = {item["id"]: item for item in available}
    operations = await apply_transition(context.bot, user.id, transitions, destination_by_id)
    await save_user(user.id, user.username, country, province, birth_year, selected_range["id"], target_ids)

    lines = [f"✅ Perfil guardado. Rango: *{selected_range['label']}*."]
    if not destinations:
        lines.append("No hay destinos verificados disponibles para este perfil todavía.")
    else:
        lines.append("Solicita acceso a tus grupos:")
        for destination in destinations:
            try:
                link = await issue_join_link(context.bot, destination, user.id)
            except TelegramError as error:
                LOGGER.warning("No se pudo crear enlace para %s: %s", destination["id"], error.__class__.__name__)
                link = None
            suffix = " — presentación con foto" if destination.get("workflow") == "presentation_photo" else ""
            lines.append(f"• [{destination['label']}]({link}){suffix}" if link else f"• {destination['label']} — filtro pendiente de activar")
    if operations and "safety" not in operations:
        lines.append("Cambios: " + "; ".join(operations.values()))
    controls = [[InlineKeyboardButton("Cambiar provincia", callback_data="change_province")], [InlineKeyboardButton("Inicio", callback_data="start")]]
    await _reply(update, "\n".join(lines), InlineKeyboardMarkup(controls))
    context.user_data.clear()


async def change_province(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    record = await get_user(query.from_user.id)
    if not record or record["estado"] != "active" or record["country_code"] != "ES":
        await start(update, context)
        return
    context.user_data.update({"verified": True, "country": "ES", "birth_year": record["birth_year"]})
    await _reply(update, "📍 Elige tu nueva zona.", territories_keyboard())


async def join_request(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    request = update.chat_join_request
    if not actions_enabled():
        return
    destination = await get_destination_by_chat(request.chat.id)
    if not destination:
        return
    eligible = {row["id"] for row in await enabled_destinations()}
    destination_id = destination["id"] if destination else None
    allowed = bool(destination_id in eligible and destination["enabled"] and destination["status"] == "controlled" and await is_assigned(request.from_user.id, destination_id))
    if allowed:
        await request.approve()
        await log_join_request(request.from_user.id, request.chat.id, destination_id, "approved", "assigned_destination")
    else:
        await request.decline()
        await log_join_request(request.from_user.id, request.chat.id, destination_id, "rejected", "not_assigned_or_unverified")


async def stop_notices(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await set_notice_consent(update.effective_user.id, False)
    await update.effective_message.reply_text("Avisos desactivados. ")


async def notice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id not in ADMIN_IDS:
        return
    if not NOTIFICATIONS_ENABLED:
        await update.effective_message.reply_text("Avisos desactivados en este servicio de prueba.")
        return
    if len(context.args) < 2:
        await update.effective_message.reply_text("Uso: /aviso <tipo> <texto>")
        return
    event_type, message = context.args[0], " ".join(context.args[1:])
    sent = failed = 0
    for telegram_id in await recipients():
        try:
            await context.bot.send_message(telegram_id, message)
            await log_notification(telegram_id, event_type, {"message": message}, "sent")
            sent += 1
        except TelegramError as error:
            LOGGER.info("Aviso no entregado: %s", error.__class__.__name__)
            await log_notification(telegram_id, event_type, {"message": message}, "failed")
            failed += 1
    await update.effective_message.reply_text(f"Aviso registrado: {sent} enviados; {failed} no entregados.")


async def on_startup(application: Application) -> None:
    if application.bot.username.lower() not in {"redgaybot", "redgayespanabot"}:
        raise RuntimeError("Identidad del bot no autorizada")
    await init_pool()
    await seed_destinations(CONFIG["groups"])


async def on_shutdown(application: Application) -> None:
    await close_pool()


def main() -> None:
    global CONFIG
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN no está definida")
    mount = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
    if os.getenv("RAILWAY_ENVIRONMENT_ID") and (not mount or not Path(os.getenv("RGE_SQLITE_PATH", "")).resolve().is_relative_to(Path(mount).resolve()) or os.getenv("RGE_DATABASE_URL")):
        raise RuntimeError("Configura el volumen exclusivo para RGE")
    CONFIG = load_config()
    app = Application.builder().token(token).post_init(on_startup).post_shutdown(on_shutdown).build()
    app.add_handler(CommandHandler("start", start, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("stop", stop_notices, filters=filters.ChatType.PRIVATE))
    # La difusión permanece desconectada.
    app.add_handler(CallbackQueryHandler(start, pattern="^start$"))
    app.add_handler(CallbackQueryHandler(choose_country, pattern="^country:"))
    app.add_handler(CallbackQueryHandler(adult18, pattern="^adult18:"))
    app.add_handler(CallbackQueryHandler(choose_province_page, pattern="^province_page:"))
    app.add_handler(CallbackQueryHandler(change_province, pattern="^change_province$"))
    app.add_handler(CallbackQueryHandler(choose_province, pattern="^province:"))
    app.add_handler(ChatJoinRequestHandler(join_request))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, year_message))
    app.run_polling(allowed_updates=["message", "callback_query", "chat_join_request"])


if __name__ == "__main__":
    main()
