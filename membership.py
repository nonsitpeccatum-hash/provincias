"""Operaciones Telegram cerradas por defecto.

El enlace se crea por usuario con solicitud de unión. El bot decide la solicitud
en join_requests.py; nunca se entrega un enlace fijo compartido.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from telegram import Bot


def actions_enabled() -> bool:
    return os.getenv("MEMBERSHIP_ACTIONS_ENABLED", "false").lower() == "true"


async def issue_join_link(bot: Bot, destination: Any, user_id: int) -> str | None:
    if not actions_enabled() or not destination["can_manage_join_requests"]:
        return None
    name = f"rge-{destination['id']}-{user_id}"[-32:]
    link = await bot.create_chat_invite_link(
        chat_id=destination["chat_id"], name=name,
        creates_join_request=True, expire_date=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    return link.invite_link


async def apply_transition(bot: Bot, user_id: int, transition: dict[str, list[str]], destinations: dict[str, Any]) -> dict[str, str]:
    """Cambio territorial = expulsar y desbloquear; edad = expulsar y baneo."""
    if not actions_enabled():
        return {"safety": "No ejecutado: MEMBERSHIP_ACTIONS_ENABLED=false"}
    result: dict[str, str] = {}
    bot_id = (await bot.get_me()).id
    for action in ("province_kick_unban", "age_ban"):
        for destination_id in transition.get(action, []):
            target = destinations.get(destination_id)
            if not target or not target["chat_id"] or not target["can_restrict_members"]:
                result[destination_id] = "Pendiente: no hay permiso de expulsar verificado"
                continue
            member = await bot.get_chat_member(target["chat_id"], bot_id)
            if not getattr(member, "can_restrict_members", False):
                result[destination_id] = "Pendiente: Telegram no confirma permiso de expulsar"
                continue
            current = await bot.get_chat_member(target["chat_id"], user_id)
            if current.status in {"kicked", "administrator", "creator"}:
                result[destination_id] = "Estado previo protegido"
                continue
            await bot.ban_chat_member(target["chat_id"], user_id)
            if action == "province_kick_unban":
                await bot.unban_chat_member(target["chat_id"], user_id, only_if_banned=True)
                result[destination_id] = "Expulsado y desbloqueado"
            else:
                result[destination_id] = "Expulsado y bloqueado por cambio de edad"
    return result
