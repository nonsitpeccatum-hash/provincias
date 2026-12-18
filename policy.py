"""Reglas puras y verificables: edad, asignación y cambios de grupos."""
from __future__ import annotations
from datetime import date
from config import active_groups, country_by_id

def age_from_year(birth_year: int, today: date | None = None) -> int:
    current_year = (today or date.today()).year
    if birth_year < 1900 or birth_year > current_year:
        raise ValueError("El año de nacimiento no es válido")
    return current_year - birth_year

def age_range(config: dict, age: int) -> dict | None:
    for item in config["age_ranges"]:
        if age >= item["min_age"] and (item.get("max_age") is None or age <= item["max_age"]):
            return item
    return None

def _value(group: dict, key: str, default=None):
    return group.get(key, default)


def target_groups(config: dict, country_id: str, province: str | None, birth_year: int,
                  groups: list[dict] | None = None) -> tuple[dict, list[dict]]:
    age = age_from_year(birth_year)
    if age < 18:
        return {"id": "minor", "label": "Menor de edad"}, []
    country = country_by_id(config, country_id)
    if not country:
        raise ValueError("País no disponible")
    candidates = groups if groups is not None else active_groups(config)
    candidates = [group for group in candidates if _value(group, "enabled", True) and _value(group, "status") == "controlled"]
    targets: list[dict] = []
    if country["kind"] == "spain" and province:
        targets += [g for g in candidates if _value(g, "category") == "territory" and _value(g, "country_code", _value(g, "country")) == "ES" and province in _value(g, "coverage", [])]
        targets += [g for g in candidates if _value(g, "category") == "feed" and province in _value(g, "coverage", [])]
    elif country["kind"] == "hispanic":
        targets += [g for g in candidates if _value(g, "category") == "country" and _value(g, "country_code", _value(g, "country")) == country_id]
        targets += [g for g in candidates if _value(g, "category") == "hispanoamerica"]
    selected_range = age_range(config, age)
    if selected_range:
        targets += [g for g in candidates if _value(g, "category") == "age" and _value(g, "age_range") == selected_range["id"]]
    targets += [g for g in candidates if _value(g, "category") in {"theme", "boys"}]
    return selected_range or {"id": "unknown", "label": "Sin rango"}, targets

def membership_transition(previous_ids: list[str], new_ids: list[str], config: dict) -> dict[str, list[str]]:
    previous, current = set(previous_ids), set(new_ids)
    by_id = {item["id"]: item for item in config["groups"]}
    actions = {"invite": sorted(current - previous), "province_kick_unban": [], "age_ban": []}
    for group_id in sorted(previous - current):
        category = by_id.get(group_id, {}).get("category")
        if category == "age": actions["age_ban"].append(group_id)
        elif category in {"territory", "feed", "country", "hispanoamerica"}: actions["province_kick_unban"].append(group_id)
    return actions
