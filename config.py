"""Carga y valida la configuración editable de grupos; no hay destinos en la lógica."""
from __future__ import annotations
import json
import os
from pathlib import Path
from typing import Any

class ConfigError(ValueError):
    pass

def load_config(path: str | None = None) -> dict[str, Any]:
    config_path = Path(path or os.getenv("GROUPS_CONFIG_PATH", "groups_config.json"))
    with config_path.open(encoding="utf-8") as handle:
        config = json.load(handle)
    # La política exige un grupo propio para cada país hispano. Se materializan
    # como destinos por crear, nunca como enlaces ofrecidos.
    template = config.get("country_group_template")
    if template:
        existing = {item.get("country") for item in config.get("groups", []) if item.get("category") == "country"}
        for country in config.get("countries", []):
            if country.get("kind") == "hispanic" and country["id"] not in existing:
                config["groups"].append({
                    "id": f"country_{country['id'].lower()}", "label": f"{country['label']} Gay",
                    "country": country["id"], **template,
                })
    _validate(config)
    return config

def _validate(config: dict[str, Any]) -> None:
    absent = {"countries", "age_ranges", "groups"}.difference(config)
    if absent:
        raise ConfigError(f"Faltan campos de configuración: {', '.join(sorted(absent))}")
    ids = [group.get("id") for group in config["groups"]]
    if None in ids or len(ids) != len(set(ids)):
        raise ConfigError("Cada grupo necesita un id único")
    for group in config["groups"]:
        if not group.get("enabled"):
            continue
        required = ("chat_id", "filter_mode", "bot_admin_verified", "can_manage_join_requests")
        missing = [field for field in required if not group.get(field)]
        if group.get("status") != "controlled" or missing:
            raise ConfigError(
                f"{group['id']}: activar exige estado controlled, chat_id y filtro real verificado "
                "(filter_mode, bot_admin_verified, can_manage_join_requests)"
            )
        if group.get("category") in {"territory", "country", "hispanoamerica", "age"} and not group.get("can_restrict_members"):
            raise ConfigError(f"{group['id']}: falta permiso can_restrict_members para gestionar cambios")

def group_by_id(config: dict[str, Any], group_id: str) -> dict[str, Any] | None:
    return next((item for item in config["groups"] if item["id"] == group_id), None)

def active_groups(config: dict[str, Any], *, category: str | None = None, country: str | None = None) -> list[dict[str, Any]]:
    return [item for item in config["groups"] if item.get("enabled") and item.get("status") == "controlled" and (category is None or item.get("category") == category) and (country is None or item.get("country") == country)]

def territory_options(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Territorios auditados; no inventa provincias sin destino controlado."""
    return [item for item in config["groups"] if item.get("category") == "territory" and item.get("country") == "ES" and item.get("status") == "controlled"]

def country_by_id(config: dict[str, Any], country_id: str) -> dict[str, Any] | None:
    return next((item for item in config["countries"] if item["id"] == country_id), None)
