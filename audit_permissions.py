"""Informe de permisos del bot para la configuración activa; no cambia grupos."""
from __future__ import annotations
import asyncio
import os
from telegram import Bot
from config import load_config

async def main() -> None:
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN no está definida")
    config = load_config()
    async with Bot(token) as bot:
        bot_id = (await bot.get_me()).id
        for group in config["groups"]:
            if not group.get("membership_management"):
                print(f"{group['id']}: PENDIENTE — no habilitado para gestión")
                continue
            member = await bot.get_chat_member(group["chat_id"], bot_id)
            status = "OK" if getattr(member, "can_restrict_members", False) else "FALTA expulsar/restringir"
            print(f"{group['id']}: {status}")

if __name__ == "__main__":
    asyncio.run(main())
