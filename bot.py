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
# Fail closed: removal actions remain limited to the explicit test allowlist.
# Removing this restriction requires a separately reviewed code change.
RGE_TRANSITION_TEST_ONLY = True
RGE_TRANSITION_TEST_IDS = {int(value) for value in os.getenv("RGE_TRANSITION_TEST_IDS", "").split(",") if value.strip().isdigit()}
NOTIFICATIONS_ENABLED = False


def keyboard(rows: list[list[InlineKeyboardButton]], back: str | None = None) -> InlineKeyboardMarkup:
    if back:
        rows.append([InlineKeyboardButton("← Volver", callback_data=back)])
    return InlineKeyboardMarkup(rows)


def flag(code: str) -> str:
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in code)


def countries_keyboard() -> InlineKeyboardMarkup:
    buttons = [InlineKeyboardButton(f"{flag(item['id'])} {item['label']}", callback_data=f"country:{item['id']}") for item in CONFIG["countries"]]
    # Give long country names a full row, keeping the original order.
    rows = []
    for button in buttons:
        if rows and len(rows[-1]) == 1 and max(len(rows[-1][0].text), len(button.text)) <= 16:
            rows[-1].append(button)
        else:
            rows.append([button])
    return InlineKeyboardMarkup(rows)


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



CATALOG_ENV = "RGE_DESTINATIONS_20261220"


def catalog():
    """Only private deployment configuration contains invitations."""
    import re
    current = os.environ.get(CATALOG_ENV)
    if current is None and os.getenv("RAILWAY_ENVIRONMENT_ID"):
        raise ValueError("Falta el catálogo privado del servicio")
    if current is not None:
        source = json.loads(current)
    else:
        # Keep isolated development fixtures compatible outside Railway.
        legacy = json.loads(os.getenv("RGE_GROUP_LINKS", "{}"))
        themes = json.loads(os.getenv("RGE_GENERAL_LINKS", "{}"))
        source = {g["id"]: [g["label"], (themes if g["category"] in {"theme", "boys"} else legacy).get(g["id"])]
                  for g in CONFIG["groups"]}
    chats = json.loads(os.getenv("RGE_GROUP_CHATS", "{}"))
    result = {}
    for g in CONFIG["groups"]:
        key = g["id"]
        if key not in source or g["category"] not in {"theme", "boys", "territory", "age", "hispanoamerica"}:
            continue
        label, url = source[key]
        if not url and current is None:
            continue
        if not isinstance(label, str) or not label.strip() or not re.fullmatch(r"https://t\.me/\+[\w-]{12,64}", url, re.ASCII):
            raise ValueError("Nombre o invitación no válidos")
        chat = chats.get(key)
        if chat is not None and (type(chat) is not int or chat >= 0):
            raise ValueError("ID de grupo no válido")
        if any(x["url"] == url or (chat and x["chat_id"] == chat) for x in result.values()):
            raise ValueError("Destino duplicado")
        result[key] = dict(g, enabled=True, status="controlled", label=label, url=url, chat_id=chat)
    if current is not None and (set(source) != set(result) or not result):
        raise ValueError("Catálogo incompleto o desconocido")
    return result


def verify_catalog():
    """In-memory release checks. No users, database mutations or Telegram calls."""
    groups = list(catalog().values())
    def require(ok):
        if not ok:
            raise RuntimeError("Falló la comprobación de destinos")
    def count(items, kind):
        return sum(g["category"] == kind for g in items)
    def profile(country, province, age):
        return target_groups(CONFIG, country, province, date.today().year - age, groups)[1]
    require(len(groups) == 32 and len(general_groups({g["id"]: g for g in groups})) == 10)
    require(count(groups, "territory") == 17 and count(groups, "age") == 4 and count(groups, "hispanoamerica") == 1)
    for zone in territory_options(CONFIG):
        for province in zone["coverage"]:
            matches = [g["id"] for g in profile("ES", province, 25) if g["category"] == "territory"]
            require(matches == [zone["id"]])
    for age, expected in ((18,"18_30"), (30,"18_30"), (31,"31_40"), (40,"31_40"),
                          (41,"41_50"), (50,"41_50"), (51,"50_plus")):
        selected = profile("ES", "Madrid", age)
        require([g["age_range"] for g in selected if g["category"] == "age"] == [expected])
        require(len(selected) == 12 and len(profile("MX", None, age)) == 12)
    require(not profile("ES", "Madrid", 17) and not profile("MX", None, 17))
    require(count(profile("MX", None, 25), "hispanoamerica") == 1)
    cards = group_cards(groups, admin=True)
    links = [b.url for _, markup in cards for row in markup.inline_keyboard for b in row if b.url]
    require(len(links) == len(set(links)) == len(groups))
    LOGGER.warning("RGE 20261220 OK: 32 destinos, 17 zonas, 4 edades, 10 generales, 1 regional. "
                   "ES/MX, fronteras 18/30/31/40/41/50/51, menor 0, vista admin 32. "
                   "Admins configurados: %d. Grupos con ID: %d. Avisos OFF.",
                   len(ADMIN_IDS), sum(bool(g["chat_id"]) for g in groups))


async def my_id(update, context):
    await update.effective_message.reply_text(f"Tu ID de Telegram es {update.effective_user.id}.")


def adult_profile(row):
    return bool(row and row["estado"] == "active" and row["birth_year"]
                and date.today().year - row["birth_year"] >= 18)


def menu_for(groups, admin=False, spain=False):
    rows = [[InlineKeyboardButton(g["label"], url=g["url"])] for g in groups]
    if spain and not admin:
        rows.append([InlineKeyboardButton("Elegir o cambiar provincia", callback_data="change_province")])
    rows.append([InlineKeyboardButton("Inicio", callback_data="start")])
    return InlineKeyboardMarkup(rows)


def group_cards(groups, *, admin=False, spain=False, province=None):
    zones = [g for g in groups if g["category"] == "territory"]
    regions = [g for g in groups if g["category"] == "hispanoamerica"]
    ages = [g for g in groups if g["category"] == "age"]
    general = [g for g in groups if g["category"] in {"theme", "boys"}]
    cards = []
    def add(title, items, actions=None):
        rows = [[InlineKeyboardButton(g["label"], url=g["url"])] for g in items]
        if actions:
            rows.append(actions)
        cards.append((title, rows))
    if zones or (spain and not admin):
        heading = "📍 *Provincias*" if admin else "📍 *Tu provincia*"
        if not admin and province:
            heading += f"  ·  {province}"
        actions = None if admin else [InlineKeyboardButton("Cambiar provincia" if zones else "Elegir provincia", callback_data="change_province")]
        add(heading, zones, actions)
    if regions:
        add("🌎 *Hispanoamérica*", regions)
    if ages:
        add("👥 *Rangos de edad*" if admin else "👥 *Tu rango de edad*", ages)
    if general:
        add("🌈 *Grupos generales*\nElige los que te interesen.", general)
    if not cards:
        cards.append(("No hay grupos disponibles para este perfil.", []))
    cards[-1][1].append([InlineKeyboardButton("↩ Inicio", callback_data="start")])
    return [(title, InlineKeyboardMarkup(rows)) for title, rows in cards]


async def show_groups(update, groups, **options):
    cards = group_cards(list(groups), **options)
    await _reply(update, *cards[0])
    for title, markup in cards[1:]:
        await update.effective_message.reply_text(title, reply_markup=markup, parse_mode=ParseMode.MARKDOWN,
                                                  disable_notification=True, disable_web_page_preview=True)


def pending_check(context):
    return "country" in context.user_data and not context.user_data.get("verified")


async def directory(update, context):
    uid = update.effective_user.id
    if uid not in ADMIN_IDS or pending_check(context) or not adult_profile(await get_user(uid)):
        await _reply(update, "Acceso reservado a administradores verificados. Usa /start para identificarte.")
        return
    await show_groups(update, catalog().values(), admin=True)


def general_groups(registry):
    return [g for g in registry.values() if g["category"] in {"theme", "boys"}]


async def general_directory(update, context):
    if pending_check(context) or not adult_profile(await get_user(update.effective_user.id)):
        await _reply(update, "Completa la comprobación de mayoría de edad con /start.")
        return
    await show_groups(update, general_groups(catalog()))


def transition_allowed(uid, changes):
    return not (
        RGE_TRANSITION_TEST_ONLY and uid not in RGE_TRANSITION_TEST_IDS
        and any(changes[action] for action in ("age_ban", "province_kick_unban"))
    )


async def retire_previous(api, uid, old, new, registry):
    if uid in ADMIN_IDS:
        return True
    changes = membership_transition(old, new, CONFIG)
    if not transition_allowed(uid, changes):
        LOGGER.info("Cambio pendiente: modo de prueba aislado")
        return False
    if RGE_TRANSITION_TEST_ONLY and sum(len(changes[action]) for action in ("age_ban", "province_kick_unban")) > 1:
        LOGGER.info("Cambio pendiente: más de una retirada en la misma prueba")
        return False
    for action in ("age_ban", "province_kick_unban"):
        for key in changes[action]:
            group = registry.get(key)
            if not group or not group["chat_id"]:
                LOGGER.warning("Cambio pendiente en %s por falta de ID", key)
                return False
            chat = group["chat_id"]
            try:
                me = await api.get_chat_member(chat, api.id)
                if not getattr(me, "can_restrict_members", False):
                    return False
                current = await api.get_chat_member(chat, uid)
                if current.status in {"administrator", "creator"}:
                    return False
                if action == "age_ban":
                    if current.status != "kicked" and not await api.ban_chat_member(chat, uid):
                        return False
                elif current.status not in {"left", "kicked"}:
                    # Telegram unbanChatMember without only_if_banned removes a
                    # current participant and leaves them free to return.
                    if not await api.unban_chat_member(chat, uid, only_if_banned=False):
                        return False
            except TelegramError:
                LOGGER.warning("Telegram no confirmó el cambio en %s", key)
                return False
    return True


async def registered_profile(update, context, registry, *, age_step=False):
    user, data = update.effective_user, context.user_data
    uid, country, year = user.id, data["country"], data["birth_year"]
    if not data.get("verified") or date.today().year - year < 18:
        return
    previous = await get_user(uid)
    old = list(previous["assigned_groups"]) if previous else []
    if uid in ADMIN_IDS:
        # Keep prior ordinary memberships separate from admin entitlements.
        await save_user(uid, user.username, country, None, year, None, old)
        data.clear()
        await directory(update, context)
        return
    province = data.get("province")
    if age_step and country == "ES" and previous and previous["country_code"] == "ES":
        province = previous["province"]
    band, groups = target_groups(CONFIG, country, province, year, list(registry.values()))
    ids = [g["id"] for g in groups if g["category"] not in {"theme", "boys"}]
    if not any(g["category"] == "age" for g in groups) or (province and not any(g["category"] == "territory" for g in groups)):
        await _reply(update, "Destino pendiente de verificación. Conservamos tu asignación anterior. Aquí tienes los grupos generales.", menu_for(general_groups(registry)))
        return
    if not await retire_previous(context.bot, uid, old, ids, registry):
        data.clear()
        await _reply(update, "Cambio pendiente de permisos en el grupo anterior. No se ha concedido otro acceso. Aquí tienes los grupos generales.", menu_for(general_groups(registry)))
        return
    await save_user(uid, user.username, country, province, year, band["id"], ids)
    data.clear()
    await show_groups(update, groups, spain=country == "ES", province=province)


async def preview(update, context):
    """Private admin-only dry run. Never write profiles or change memberships."""
    uid = update.effective_user.id
    if uid not in ADMIN_IDS or pending_check(context) or not adult_profile(await get_user(uid)):
        return
    if len(context.args) != 1 or not context.args[0].isascii() or not context.args[0].isdigit() or len(context.args[0]) != 4:
        await _reply(update, "Usa /prueba seguido del año de nacimiento.")
        return
    year = int(context.args[0])
    if not 1900 <= year < date.today().year - 18:
        await _reply(update, "Prueba sin enlace. Mayoría de edad sin confirmar.")
        return
    band, groups = target_groups(CONFIG, "ES", None, year, list(catalog().values()))
    await show_groups(update, groups)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.callback_query:
        await update.callback_query.answer()
    context.user_data.clear()
    await _reply(update, "🌈 *Red Gay España*\n\nElige tu país para encontrar tus grupos.\n\nConsulta tu ID con /miid.", countries_keyboard())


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
    previous = await get_user(user.id)
    old = list(previous["assigned_groups"]) if previous else []
    await save_user(user.id, user.username, previous["country_code"] if previous else context.user_data.get("country"),
                    previous["province"] if previous else None, context.user_data.get("birth_year"), None, old, "minor_blocked")
    context.user_data.clear()
    await _reply(update, "No podemos ofrecer accesos a menores de edad.")


async def after_age_verified(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["verified"] = True
    if catalog() or update.effective_user.id in ADMIN_IDS:
        await registered_profile(update, context, catalog(), age_step=True)
        return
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
    if catalog() or user.id in ADMIN_IDS:
        await registered_profile(update, context, catalog())
        return
    available = [_record_to_dict(row) for row in await enabled_destinations()]
    selected_range, destinations = target_groups(CONFIG, country, province, birth_year, available)
    target_ids = [item["id"] for item in destinations]
    previous = await get_user(user.id)
    previous_ids = list(previous["assigned_groups"]) if previous else []
    # La política de transición necesita solo categoría e id de los destinos, incluidos los previos.
    action_config = {**CONFIG, "groups": CONFIG["groups"] + available}
    transitions = membership_transition(previous_ids, target_ids, action_config)
    if not transition_allowed(user.id, transitions):
        LOGGER.info("Cambio pendiente: modo de prueba aislado")
        await _reply(update, "Cambio pendiente de verificación. Conservamos tu asignación anterior.")
        return
    if RGE_TRANSITION_TEST_ONLY and any(transitions[action] for action in ("age_ban", "province_kick_unban")):
        LOGGER.info("Cambio pendiente: ruta heredada no habilitada para pruebas")
        await _reply(update, "Cambio pendiente de verificación. Conservamos tu asignación anterior.")
        return
    if not actions_enabled() and any(transitions[action] for action in ("age_ban", "province_kick_unban")):
        LOGGER.info("Cambio pendiente: operaciones de membresía desactivadas")
        await _reply(update, "Cambio pendiente de verificación. Conservamos tu asignación anterior.")
        return
    destination_by_id = {item["id"]: item for item in available}
    operations = await apply_transition(context.bot, user.id, transitions, destination_by_id)
    confirmed = {"province_kick_unban": "Expulsado y desbloqueado",
                 "age_ban": "Expulsado y bloqueado por cambio de edad"}
    if any(operations.get(key) != confirmed[action]
           for action in confirmed for key in transitions[action]):
        LOGGER.warning("Cambio pendiente: transición sin confirmación completa")
        await _reply(update, "Cambio pendiente de verificación. Conservamos tu asignación anterior.")
        return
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
    if query.from_user.id in ADMIN_IDS:
        await directory(update, context)
        return
    record = await get_user(query.from_user.id)
    if pending_check(context) or not record or record["estado"] != "active" or record["country_code"] != "ES":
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
    privileged = (request.from_user.id in ADMIN_IDS and destination_id in catalog()
                  and adult_profile(await get_user(request.from_user.id)))
    allowed = bool(destination_id in eligible and destination["enabled"] and destination["status"] == "controlled" and (privileged or await is_assigned(request.from_user.id, destination_id)))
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
    if application.bot.username.lower() != "redgayespanabot":
        raise RuntimeError("Identidad del bot no autorizada")
    if os.getenv(CATALOG_ENV):
        verify_catalog()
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
    for zone in territory_options(CONFIG):
        if zone["id"] == "territory_andalucia_occidental":
            zone["coverage"] = ["Almería", "Cádiz", "Córdoba", "Granada", "Huelva", "Jaén",
                                "Málaga", "Sevilla", "Ceuta", "Melilla"]
    catalog()
    app = Application.builder().token(token).post_init(on_startup).post_shutdown(on_shutdown).build()
    app.add_handler(CommandHandler("start", start, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("miid", my_id, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("generales", general_directory, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("enlaces", directory, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("prueba", preview, filters=filters.ChatType.PRIVATE))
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

