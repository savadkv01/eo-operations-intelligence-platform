"""Shared METAR present-weather token parsing."""

DUST_WEATHER_CODES = frozenset({"DU", "SA", "BLDU", "BLSA", "DS", "SS", "PO"})


def parse_present_weather(text: str | None) -> list[str] | None:
    if not text or not text.strip() or text.strip().upper() == "M":
        return None
    tokens = (token.lstrip("+-") for token in text.upper().replace(",", " ").split())
    return [token for token in tokens if token in DUST_WEATHER_CODES]
