"""Previsão do tempo pelo Open-Meteo (gratuito, sem chave)."""
import time
from datetime import date

import httpx

from . import db

WMO = {
    0: "céu limpo", 1: "predomínio de sol", 2: "parcialmente nublado", 3: "nublado",
    45: "neblina", 48: "neblina com geada",
    51: "garoa fraca", 53: "garoa", 55: "garoa forte", 56: "garoa congelante", 57: "garoa congelante",
    61: "chuva fraca", 63: "chuva", 65: "chuva forte", 66: "chuva congelante", 67: "chuva congelante",
    71: "neve fraca", 73: "neve", 75: "neve forte", 77: "granizo fino",
    80: "pancadas de chuva fracas", 81: "pancadas de chuva", 82: "pancadas de chuva fortes",
    85: "pancadas de neve", 86: "pancadas de neve fortes",
    95: "trovoadas", 96: "trovoadas com granizo", 99: "trovoadas com granizo",
}
_geo_cache: dict[str, dict] = {}
_forecast_cache: dict[str, tuple[float, dict]] = {}


async def geocode(city: str) -> dict | None:
    city = (city or "").split(",")[0].strip()
    if not city:
        return None
    key = city.lower()
    if key in _geo_cache:
        return _geo_cache[key]
    params = {"name": city, "count": 5, "language": "pt", "format": "json"}
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get("https://geocoding-api.open-meteo.com/v1/search", params=params)
    results = resp.json().get("results") or []
    if not results:
        return None
    country = (db.get_setting("weather_country") or "").upper()
    preferred = [r for r in results if r.get("country_code") == country] or results
    place = preferred[0]
    info = {"name": place["name"], "lat": place["latitude"], "lon": place["longitude"],
            "region": place.get("admin1", ""), "country": place.get("country", "")}
    _geo_cache[key] = info
    return info


async def forecast(place: dict) -> dict:
    key = f"{place['lat']},{place['lon']}"
    cached = _forecast_cache.get(key)
    if cached and time.time() - cached[0] < 900:
        return cached[1]
    params = {
        "latitude": place["lat"], "longitude": place["lon"], "timezone": "auto", "forecast_days": 7,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
    }
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get("https://api.open-meteo.com/v1/forecast", params=params)
    resp.raise_for_status()
    data = resp.json()
    _forecast_cache[key] = (time.time(), data)
    return data


def _day_name(offset: int, day: date) -> str:
    if offset == 0:
        return "hoje"
    if offset == 1:
        return "amanhã"
    from .agenda import DIAS
    return DIAS[day.weekday()]


async def get_weather(city: str | None = None, day_offset: int = 0) -> dict:
    """Dados estruturados (usados pela IA)."""
    city = city or db.get_setting("weather_city")
    place = await geocode(city)
    if not place:
        return {"erro": f"não encontrei a cidade {city}"}
    data = await forecast(place)
    daily = data["daily"]
    day_offset = max(0, min(6, day_offset))
    result = {
        "cidade": place["name"], "estado": place["region"],
        "dia": daily["time"][day_offset],
        "condicao": WMO.get(daily["weather_code"][day_offset], "tempo variável"),
        "maxima": round(daily["temperature_2m_max"][day_offset]),
        "minima": round(daily["temperature_2m_min"][day_offset]),
        "chance_chuva": daily["precipitation_probability_max"][day_offset],
    }
    if day_offset == 0 and data.get("current"):
        cur = data["current"]
        result.update({
            "agora_temperatura": round(cur["temperature_2m"]),
            "agora_sensacao": round(cur["apparent_temperature"]),
            "agora_condicao": WMO.get(cur["weather_code"], ""),
            "agora_umidade": cur["relative_humidity_2m"],
        })
    return result


async def describe(city: str | None = None, day_offset: int = 0, short=False, quiet=False) -> str:
    """Frase pronta para falar. Com quiet=True, devolve "" em caso de erro."""
    try:
        w = await get_weather(city, day_offset)
    except Exception:
        return "" if quiet else "Não consegui consultar a previsão do tempo agora."
    if "erro" in w:
        return "" if quiet else f"Não encontrei a cidade {city}."
    day = date.fromisoformat(w["dia"])
    quando = _day_name(day_offset, day)
    chuva = w["chance_chuva"]
    chuva_txt = f", com {chuva}% de chance de chuva" if chuva is not None and chuva >= 20 else ""
    if short:
        return f"{w['condicao'].capitalize()}, máxima de {w['maxima']} e mínima de {w['minima']} graus{chuva_txt}."
    texto = ""
    if day_offset == 0 and "agora_temperatura" in w:
        texto = f"Agora em {w['cidade']} faz {w['agora_temperatura']} graus, {w['agora_condicao']}. "
        texto += f"Hoje a máxima é de {w['maxima']} e a mínima de {w['minima']} graus{chuva_txt}."
    else:
        texto = (f"{quando.capitalize()} em {w['cidade']}: {w['condicao']}, "
                 f"máxima de {w['maxima']} e mínima de {w['minima']} graus{chuva_txt}.")
    return texto


def offset_for(day: date) -> int:
    return (day - db.now().date()).days


def weekday_offset(weekday: int) -> int:
    today = db.now().date()
    return (weekday - today.weekday()) % 7 or 7

