"""Persistencia de perfiles, destinos, solicitudes y avisos.

PostgreSQL es el almacén operativo. ``TEST_SQLITE_PATH`` habilita únicamente
una base SQLite efímera para el servicio aislado de pruebas, sin acceder a la
base ni a los datos de producción.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable

import aiosqlite
import asyncpg

DATABASE_URL = os.getenv("DATABASE_URL") or os.getenv("URL_DE_LA_BASE_DE_DATOS")
TEST_SQLITE_PATH = os.getenv("TEST_SQLITE_PATH")
_pool: asyncpg.Pool | None = None
_sqlite: aiosqlite.Connection | None = None


def _sqlite_mode() -> bool:
    return bool(TEST_SQLITE_PATH and not DATABASE_URL)


async def init_pool() -> None:
    """Inicializa PostgreSQL o la base efímera de pruebas, nunca ambas."""
    global _pool, _sqlite
    if DATABASE_URL:
        _pool = await asyncpg.create_pool(dsn=DATABASE_URL, min_size=1, max_size=5)
        async with _pool.acquire() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS usuarios (
                    telegram_id BIGINT PRIMARY KEY, username TEXT, country_code TEXT, province TEXT,
                    birth_year SMALLINT, age_range TEXT, assigned_groups JSONB NOT NULL DEFAULT '[]'::jsonb,
                    estado TEXT NOT NULL DEFAULT 'active', acepta_avisos BOOLEAN NOT NULL DEFAULT TRUE,
                    fecha_alta TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                CREATE TABLE IF NOT EXISTS destinos (
                    id TEXT PRIMARY KEY, category TEXT NOT NULL, label TEXT NOT NULL, country_code TEXT,
                    age_range TEXT, coverage JSONB NOT NULL DEFAULT '[]'::jsonb, status TEXT NOT NULL,
                    enabled BOOLEAN NOT NULL DEFAULT FALSE, chat_id BIGINT, filter_mode TEXT,
                    bot_admin_verified BOOLEAN NOT NULL DEFAULT FALSE, can_restrict_members BOOLEAN NOT NULL DEFAULT FALSE,
                    can_manage_join_requests BOOLEAN NOT NULL DEFAULT FALSE, workflow TEXT,
                    metadata JSONB NOT NULL DEFAULT '{}'::jsonb, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                CREATE TABLE IF NOT EXISTS solicitudes_union (
                    id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL, chat_id BIGINT NOT NULL,
                    destination_id TEXT REFERENCES destinos(id), decision TEXT NOT NULL, reason TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                CREATE TABLE IF NOT EXISTS envios_avisos (
                    id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL REFERENCES usuarios(telegram_id) ON DELETE CASCADE,
                    event_type TEXT NOT NULL, payload JSONB NOT NULL DEFAULT '{}'::jsonb, status TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
            """)
        return
    if not _sqlite_mode():
        raise RuntimeError("Define DATABASE_URL/URL_DE_LA_BASE_DE_DATOS o TEST_SQLITE_PATH solo en pruebas")
    sqlite_path = Path(TEST_SQLITE_PATH).expanduser()
    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    _sqlite = await aiosqlite.connect(sqlite_path)
    _sqlite.row_factory = aiosqlite.Row
    await _sqlite.executescript("""
        CREATE TABLE IF NOT EXISTS usuarios (
            telegram_id INTEGER PRIMARY KEY, username TEXT, country_code TEXT, province TEXT,
            birth_year INTEGER, age_range TEXT, assigned_groups TEXT NOT NULL DEFAULT '[]',
            estado TEXT NOT NULL DEFAULT 'active', acepta_avisos INTEGER NOT NULL DEFAULT 1,
            fecha_alta TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS destinos (
            id TEXT PRIMARY KEY, category TEXT NOT NULL, label TEXT NOT NULL, country_code TEXT,
            age_range TEXT, coverage TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0, chat_id INTEGER, filter_mode TEXT,
            bot_admin_verified INTEGER NOT NULL DEFAULT 0, can_restrict_members INTEGER NOT NULL DEFAULT 0,
            can_manage_join_requests INTEGER NOT NULL DEFAULT 0, workflow TEXT, metadata TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE IF NOT EXISTS solicitudes_union (
            id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL, chat_id INTEGER NOT NULL,
            destination_id TEXT, decision TEXT NOT NULL, reason TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS envios_avisos (
            id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL, event_type TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
    """)
    await _sqlite.commit()


async def close_pool() -> None:
    global _pool, _sqlite
    if _pool:
        await _pool.close()
        _pool = None
    if _sqlite:
        await _sqlite.close()
        _sqlite = None


def _require_pool() -> asyncpg.Pool:
    if not _pool:
        raise RuntimeError("Base PostgreSQL no inicializada")
    return _pool


def _require_sqlite() -> aiosqlite.Connection:
    if not _sqlite:
        raise RuntimeError("Base SQLite de pruebas no inicializada")
    return _sqlite


def _metadata(item: dict[str, Any]) -> str:
    known = {"id", "category", "label", "country", "age_range", "coverage", "status", "enabled", "chat_id",
             "filter_mode", "bot_admin_verified", "can_restrict_members", "can_manage_join_requests", "workflow"}
    return json.dumps({key: value for key, value in item.items() if key not in known})


async def seed_destinations(groups: Iterable[dict[str, Any]]) -> None:
    """Inserta la semilla sin sobrescribir las ediciones de la base."""
    if _sqlite_mode():
        conn = _require_sqlite()
        for item in groups:
            await conn.execute("""
                INSERT OR IGNORE INTO destinos
                (id,category,label,country_code,age_range,coverage,status,enabled,chat_id,filter_mode,
                 bot_admin_verified,can_restrict_members,can_manage_join_requests,workflow,metadata)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (item["id"], item.get("category"), item.get("label"), item.get("country"), item.get("age_range"),
                  json.dumps(item.get("coverage", [])), item.get("status", "confirm"), int(item.get("enabled", False)),
                  item.get("chat_id"), item.get("filter_mode"), int(item.get("bot_admin_verified", False)),
                  int(item.get("can_restrict_members", False)), int(item.get("can_manage_join_requests", False)),
                  item.get("workflow"), _metadata(item)))
        await conn.commit()
        return
    async with _require_pool().acquire() as conn:
        for item in groups:
            await conn.execute("""
                INSERT INTO destinos (id,category,label,country_code,age_range,coverage,status,enabled,chat_id,filter_mode,
                 bot_admin_verified,can_restrict_members,can_manage_join_requests,workflow,metadata)
                VALUES ($1,$2,$3,$4,$5,$6::jsonb,$7,$8,$9,$10,$11,$12,$13,$14,$15::jsonb) ON CONFLICT (id) DO NOTHING
            """, item["id"], item.get("category"), item.get("label"), item.get("country"), item.get("age_range"),
                 json.dumps(item.get("coverage", [])), item.get("status", "confirm"), item.get("enabled", False), item.get("chat_id"),
                 item.get("filter_mode"), item.get("bot_admin_verified", False), item.get("can_restrict_members", False),
                 item.get("can_manage_join_requests", False), item.get("workflow"), _metadata(item))


async def enabled_destinations() -> list[Any]:
    query = "SELECT * FROM destinos WHERE enabled = 1 AND status = 'controlled' AND chat_id IS NOT NULL AND bot_admin_verified = 1 AND can_manage_join_requests = 1"
    if _sqlite_mode():
        async with _require_sqlite().execute(query) as cursor:
            return await cursor.fetchall()
    async with _require_pool().acquire() as conn:
        return await conn.fetch(query.replace(" = 1", " = TRUE"))


async def get_destination_by_chat(chat_id: int) -> Any | None:
    if _sqlite_mode():
        async with _require_sqlite().execute("SELECT * FROM destinos WHERE chat_id = ?", (chat_id,)) as cursor:
            return await cursor.fetchone()
    async with _require_pool().acquire() as conn:
        return await conn.fetchrow("SELECT * FROM destinos WHERE chat_id = $1", chat_id)


async def get_user(telegram_id: int) -> Any | None:
    if _sqlite_mode():
        async with _require_sqlite().execute("SELECT * FROM usuarios WHERE telegram_id = ?", (telegram_id,)) as cursor:
            row = await cursor.fetchone()
        return _decode_user(row)
    async with _require_pool().acquire() as conn:
        return await conn.fetchrow("SELECT * FROM usuarios WHERE telegram_id = $1", telegram_id)


def _decode_user(row: Any | None) -> Any | None:
    if row and isinstance(row["assigned_groups"], str):
        item = dict(row)
        item["assigned_groups"] = json.loads(item["assigned_groups"])
        return item
    return row


async def save_user(telegram_id: int, username: str | None, country_code: str | None, province: str | None,
                    birth_year: int | None, age_range: str | None, assigned_groups: list[str], estado: str = "active") -> None:
    if _sqlite_mode():
        conn = _require_sqlite()
        await conn.execute("""
            INSERT INTO usuarios (telegram_id,username,country_code,province,birth_year,age_range,assigned_groups,estado)
            VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(telegram_id) DO UPDATE SET username=excluded.username,
            country_code=excluded.country_code, province=excluded.province, birth_year=excluded.birth_year,
            age_range=excluded.age_range, assigned_groups=excluded.assigned_groups, estado=excluded.estado,
            updated_at=CURRENT_TIMESTAMP
        """, (telegram_id, username, country_code, province, birth_year, age_range, json.dumps(assigned_groups), estado))
        await conn.commit()
        return
    async with _require_pool().acquire() as conn:
        await conn.execute("""
            INSERT INTO usuarios (telegram_id,username,country_code,province,birth_year,age_range,assigned_groups,estado)
            VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8) ON CONFLICT (telegram_id) DO UPDATE SET username=EXCLUDED.username,
            country_code=EXCLUDED.country_code, province=EXCLUDED.province, birth_year=EXCLUDED.birth_year,
            age_range=EXCLUDED.age_range, assigned_groups=EXCLUDED.assigned_groups, estado=EXCLUDED.estado,updated_at=NOW()
        """, telegram_id, username, country_code, province, birth_year, age_range, json.dumps(assigned_groups), estado)


async def is_assigned(telegram_id: int, destination_id: str) -> bool:
    record = await get_user(telegram_id)
    return bool(record and record["estado"] == "active" and destination_id in (record["assigned_groups"] or []))


async def log_join_request(telegram_id: int, chat_id: int, destination_id: str | None, decision: str, reason: str) -> None:
    if _sqlite_mode():
        conn = _require_sqlite()
        await conn.execute("INSERT INTO solicitudes_union (telegram_id,chat_id,destination_id,decision,reason) VALUES (?,?,?,?,?)", (telegram_id, chat_id, destination_id, decision, reason))
        await conn.commit()
        return
    async with _require_pool().acquire() as conn:
        await conn.execute("INSERT INTO solicitudes_union (telegram_id,chat_id,destination_id,decision,reason) VALUES ($1,$2,$3,$4,$5)", telegram_id, chat_id, destination_id, decision, reason)


async def set_notice_consent(telegram_id: int, accepted: bool) -> None:
    if _sqlite_mode():
        conn = _require_sqlite()
        await conn.execute("UPDATE usuarios SET acepta_avisos=?,updated_at=CURRENT_TIMESTAMP WHERE telegram_id=?", (int(accepted), telegram_id))
        await conn.commit()
        return
    async with _require_pool().acquire() as conn:
        await conn.execute("UPDATE usuarios SET acepta_avisos=$2,updated_at=NOW() WHERE telegram_id=$1", telegram_id, accepted)


async def recipients(country_code: str | None = None, age_range: str | None = None) -> list[int]:
    if _sqlite_mode():
        clauses, values = ["acepta_avisos = 1", "estado = 'active'"], []
        if country_code:
            clauses.append("country_code = ?")
            values.append(country_code)
        if age_range:
            clauses.append("age_range = ?")
            values.append(age_range)
        async with _require_sqlite().execute("SELECT telegram_id FROM usuarios WHERE " + " AND ".join(clauses), values) as cursor:
            return [row["telegram_id"] for row in await cursor.fetchall()]
    clauses, values = ["acepta_avisos = TRUE", "estado = 'active'"], []
    if country_code:
        values.append(country_code)
        clauses.append(f"country_code = ${len(values)}")
    if age_range:
        values.append(age_range)
        clauses.append(f"age_range = ${len(values)}")
    async with _require_pool().acquire() as conn:
        rows = await conn.fetch("SELECT telegram_id FROM usuarios WHERE " + " AND ".join(clauses), *values)
    return [row["telegram_id"] for row in rows]


async def log_notification(telegram_id: int, event_type: str, payload: dict[str, Any], status: str) -> None:
    if _sqlite_mode():
        conn = _require_sqlite()
        await conn.execute("INSERT INTO envios_avisos (telegram_id,event_type,payload,status) VALUES (?,?,?,?)", (telegram_id, event_type, json.dumps(payload), status))
        await conn.commit()
        return
    async with _require_pool().acquire() as conn:
        await conn.execute("INSERT INTO envios_avisos (telegram_id,event_type,payload,status) VALUES ($1,$2,$3::jsonb,$4)", telegram_id, event_type, json.dumps(payload), status)
