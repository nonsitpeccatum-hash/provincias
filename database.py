"""PostgreSQL: perfiles, destinos editables, solicitudes y avisos.

La URL solo viene de Railway: DATABASE_URL (o el nombre histórico
URL_DE_LA_BASE_DE_DATOS). Nunca se guarda una credencial en el repositorio.
"""
from __future__ import annotations

import json
import os
from typing import Any, Iterable

import asyncpg

DATABASE_URL = os.getenv("DATABASE_URL") or os.getenv("URL_DE_LA_BASE_DE_DATOS")
_pool: asyncpg.Pool | None = None


async def init_pool() -> None:
    global _pool
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL o URL_DE_LA_BASE_DE_DATOS no está definida")
    _pool = await asyncpg.create_pool(dsn=DATABASE_URL, min_size=1, max_size=5)
    async with _pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS usuarios (
                telegram_id BIGINT PRIMARY KEY,
                username TEXT,
                country_code TEXT,
                province TEXT,
                birth_year SMALLINT,
                age_range TEXT,
                assigned_groups JSONB NOT NULL DEFAULT '[]'::jsonb,
                estado TEXT NOT NULL DEFAULT 'active',
                acepta_avisos BOOLEAN NOT NULL DEFAULT TRUE,
                fecha_alta TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS estado TEXT NOT NULL DEFAULT 'active';
            ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS acepta_avisos BOOLEAN NOT NULL DEFAULT TRUE;
            ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS assigned_groups JSONB NOT NULL DEFAULT '[]'::jsonb;

            CREATE TABLE IF NOT EXISTS destinos (
                id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                label TEXT NOT NULL,
                country_code TEXT,
                age_range TEXT,
                coverage JSONB NOT NULL DEFAULT '[]'::jsonb,
                status TEXT NOT NULL,
                enabled BOOLEAN NOT NULL DEFAULT FALSE,
                chat_id BIGINT,
                filter_mode TEXT,
                bot_admin_verified BOOLEAN NOT NULL DEFAULT FALSE,
                can_restrict_members BOOLEAN NOT NULL DEFAULT FALSE,
                can_manage_join_requests BOOLEAN NOT NULL DEFAULT FALSE,
                workflow TEXT,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE TABLE IF NOT EXISTS solicitudes_union (
                id BIGSERIAL PRIMARY KEY,
                telegram_id BIGINT NOT NULL,
                chat_id BIGINT NOT NULL,
                destination_id TEXT REFERENCES destinos(id),
                decision TEXT NOT NULL,
                reason TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE TABLE IF NOT EXISTS envios_avisos (
                id BIGSERIAL PRIMARY KEY,
                telegram_id BIGINT NOT NULL REFERENCES usuarios(telegram_id) ON DELETE CASCADE,
                event_type TEXT NOT NULL,
                payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                status TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
        """)


async def close_pool() -> None:
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


def _require_pool() -> asyncpg.Pool:
    if not _pool:
        raise RuntimeError("Base de datos no inicializada")
    return _pool


async def seed_destinations(groups: Iterable[dict[str, Any]]) -> None:
    """Inserta la semilla sin sobrescribir ediciones realizadas desde la base."""
    async with _require_pool().acquire() as conn:
        for item in groups:
            await conn.execute("""
                INSERT INTO destinos (id, category, label, country_code, age_range, coverage, status, enabled, chat_id,
                                      filter_mode, bot_admin_verified, can_restrict_members, can_manage_join_requests,
                                      workflow, metadata)
                VALUES ($1,$2,$3,$4,$5,$6::jsonb,$7,$8,$9,$10,$11,$12,$13,$14,$15::jsonb)
                ON CONFLICT (id) DO NOTHING
            """, item["id"], item.get("category"), item.get("label"), item.get("country"), item.get("age_range"),
                 json.dumps(item.get("coverage", [])), item.get("status", "confirm"), item.get("enabled", False),
                 item.get("chat_id"), item.get("filter_mode"), item.get("bot_admin_verified", False),
                 item.get("can_restrict_members", False), item.get("can_manage_join_requests", False),
                 item.get("workflow"), json.dumps({key: value for key, value in item.items() if key not in {
                     "id", "category", "label", "country", "age_range", "coverage", "status", "enabled", "chat_id",
                     "filter_mode", "bot_admin_verified", "can_restrict_members", "can_manage_join_requests", "workflow"}}))


async def enabled_destinations() -> list[asyncpg.Record]:
    async with _require_pool().acquire() as conn:
        return await conn.fetch("""
            SELECT * FROM destinos WHERE enabled = TRUE AND status = 'controlled'
            AND chat_id IS NOT NULL AND bot_admin_verified = TRUE AND can_manage_join_requests = TRUE
        """)


async def get_destination_by_chat(chat_id: int) -> asyncpg.Record | None:
    async with _require_pool().acquire() as conn:
        return await conn.fetchrow("SELECT * FROM destinos WHERE chat_id = $1", chat_id)


async def get_user(telegram_id: int) -> asyncpg.Record | None:
    async with _require_pool().acquire() as conn:
        return await conn.fetchrow("SELECT * FROM usuarios WHERE telegram_id = $1", telegram_id)


async def save_user(telegram_id: int, username: str | None, country_code: str | None, province: str | None,
                    birth_year: int | None, age_range: str | None, assigned_groups: list[str], estado: str = "active") -> None:
    async with _require_pool().acquire() as conn:
        await conn.execute("""
            INSERT INTO usuarios (telegram_id, username, country_code, province, birth_year, age_range, assigned_groups, estado)
            VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8)
            ON CONFLICT (telegram_id) DO UPDATE SET username=EXCLUDED.username, country_code=EXCLUDED.country_code,
              province=EXCLUDED.province, birth_year=EXCLUDED.birth_year, age_range=EXCLUDED.age_range,
              assigned_groups=EXCLUDED.assigned_groups, estado=EXCLUDED.estado, updated_at=NOW()
        """, telegram_id, username, country_code, province, birth_year, age_range, json.dumps(assigned_groups), estado)


async def is_assigned(telegram_id: int, destination_id: str) -> bool:
    record = await get_user(telegram_id)
    return bool(record and record["estado"] == "active" and destination_id in (record["assigned_groups"] or []))


async def log_join_request(telegram_id: int, chat_id: int, destination_id: str | None, decision: str, reason: str) -> None:
    async with _require_pool().acquire() as conn:
        await conn.execute("INSERT INTO solicitudes_union (telegram_id, chat_id, destination_id, decision, reason) VALUES ($1,$2,$3,$4,$5)", telegram_id, chat_id, destination_id, decision, reason)


async def set_notice_consent(telegram_id: int, accepted: bool) -> None:
    async with _require_pool().acquire() as conn:
        await conn.execute("UPDATE usuarios SET acepta_avisos=$2, updated_at=NOW() WHERE telegram_id=$1", telegram_id, accepted)


async def recipients(country_code: str | None = None, age_range: str | None = None) -> list[int]:
    clauses, values = ["acepta_avisos = TRUE", "estado = 'active'"], []
    if country_code:
        values.append(country_code); clauses.append(f"country_code = ${len(values)}")
    if age_range:
        values.append(age_range); clauses.append(f"age_range = ${len(values)}")
    async with _require_pool().acquire() as conn:
        rows = await conn.fetch("SELECT telegram_id FROM usuarios WHERE " + " AND ".join(clauses), *values)
    return [row["telegram_id"] for row in rows]


async def log_notification(telegram_id: int, event_type: str, payload: dict[str, Any], status: str) -> None:
    async with _require_pool().acquire() as conn:
        await conn.execute("INSERT INTO envios_avisos (telegram_id,event_type,payload,status) VALUES ($1,$2,$3::jsonb,$4)", telegram_id, event_type, json.dumps(payload), status)
