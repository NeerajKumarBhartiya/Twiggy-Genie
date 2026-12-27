"""Per-chat ranking over filtered MCP results. Never ingest catalogue descriptions."""
from datetime import datetime, timedelta, timezone
import re
import secrets
import asyncio
import logging
from time import monotonic, time
from email.utils import parsedate_to_datetime

from dataclasses import dataclass, field

import httpx

from backend.genie.selection import CHOICES

# Only fixed city centres go to Open-Meteo. Cache entries and locks are bounded.
_CENTRES = {
    "Bengaluru": (12.97, 77.59), "Chennai": (13.08, 80.27),
    "Delhi": (28.61, 77.21), "Hyderabad": (17.39, 78.49),
    "Mumbai": (19.08, 72.88), "Pune": (18.52, 73.86),
}
_weather_cache = {}
_weather_lock = asyncio.Lock()
_retry_at = 0.0


def _retry_seconds(value):
    if value:
        try:
            if value.isascii() and value.isdigit():
                return max(60, int(value[:12]))
            return max(60, parsedate_to_datetime(value).timestamp() - time())
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    return 900


def _recent(saved, cached):
    if cached and monotonic() - saved < 3600:
        return cached | {"stale": True}
    return {}


async def city_weather(city):
    """Return a public ranking hint, with a short cooldown on failure."""
    if city not in _CENTRES:
        return {}
    global _retry_at
    now = monotonic()
    saved, retry, cached = _weather_cache.get(city, (0, 0, {}))
    if cached and now - saved < 900:
        return cached
    if now < max(_retry_at, retry):
        return _recent(saved, cached)
    if _weather_lock.locked():
        # Briefly share an in-flight lookup instead of dropping simultaneous requests.
        try:
            async with asyncio.timeout(0.8), _weather_lock:
                pass
        except TimeoutError:
            return _recent(saved, cached)
        saved, retry, cached = _weather_cache.get(city, (0, 0, {}))
        now = monotonic()
        if cached and now - saved < 900:
            return cached
        if now < max(_retry_at, retry) or _weather_lock.locked():
            return _recent(saved, cached)
    async with _weather_lock:
        lat, lon = _CENTRES[city]
        try:
            async with asyncio.timeout(4), httpx.AsyncClient(timeout=3.5, trust_env=False) as client:
                response = await client.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={"latitude": lat, "longitude": lon,
                            "current": "temperature_2m,precipitation"},
                )
                response.raise_for_status()
                current = response.json()["current"]
                temp, rain = current["temperature_2m"], current["precipitation"]
                if type(temp) not in (int, float) or type(rain) not in (int, float):
                    raise ValueError
                if not (-60 <= temp <= 60 and 0 <= rain <= 500):
                    raise ValueError
                hint = "rain" if rain > 0 else "heat" if temp >= 32 else ""
                result = {"city": city, "celsius": temp, "hint": hint}
        except (httpx.HTTPError, TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            logging.getLogger(__name__).warning("City weather fallback %s %s status=%s",
                                               city, type(exc).__name__, status)
            if status == 429:
                delay = _retry_seconds(exc.response.headers.get("Retry-After"))
                _retry_at = monotonic() + delay
            _weather_cache[city] = (saved, monotonic() + 60, cached)
            return _recent(saved, cached)
        _weather_cache[city] = (monotonic(), 0, result)
        return result


MODES = {
    "more": {"more", "more options", "show more", "other restaurants", "kuch aur",
             "kuch aur dikhao", "aur dikhao", "कुछ और दिखाओ", "और दिखाओ"},
    "different": {"something different", "different cuisine", "another cuisine",
                  "kuch alag", "kuch alag dikhao", "कुछ अलग"},
    "cheap": {"cheaper", "cheaper options", "something cheaper", "sasta",
              "kuch sasta", "sasta dikhao", "कुछ सस्ता"},
    "surprise": {"surprise me", "surprise me please", "tum decide karo"},
    "exclude": {"i don't like this restaurant", "i don’t like this restaurant",
                "skip this restaurant", "ye restaurant nahi", "यह रेस्टोरेंट नहीं"},
}


def mode_for(text):
    return next((key for key, forms in MODES.items() if text in forms), None)


# Soft signals only. Never turn an inferred mood into a dietary rule.
OCCASIONS = {
    "rain": r"rainy day|baarish|बारिश",
    "heat": r"hot weather|garmi|गर्मी",
    "quick": r"quick (?:bite|lunch|meal)|in a hurry|jaldi kuch|जल्दी कुछ",
    "group": r"family dinner|group meal|party|friends ke saath|परिवार के साथ",
    "comfort": r"comfort food|rough day|feeling low|ghar jaisa|घर जैसा",
    "sweet": r"sweet tooth|sweet cravings?|something sweet|meetha|मीठा",
    "light": r"light meal|something light|kuch halka|कुछ हल्का",
    "breakfast": r"breakfast|nashta|नाश्ता",
    "lunch": r"lunch|dopahar ka khana|दोपहर का खाना",
    "snack": r"evening snacks?|snacks?|shaam ka nashta|शाम का नाश्ता",
    "dinner": r"dinner|raat ka khana|रात का खाना",
}
# Cuisine affinities are heuristics, not claims about individual dishes.
AFFINITY = {
    "rain": {"Street Food", "North Indian", "South Indian"},
    "heat": {"Desserts", "Healthy"},
    "breakfast": {"South Indian", "Healthy"},
    "lunch": {"North Indian", "South Indian", "Biryani"},
    "snack": {"Street Food", "Desserts"},
    "dinner": {"North Indian", "Biryani", "Chinese", "Seafood"},
    "comfort": {"North Indian", "South Indian", "Biryani"},
    "sweet": {"Desserts"}, "light": {"Healthy"},
}


def meal_period(hour):
    if 5 <= hour < 11:
        return "breakfast"
    if 11 <= hour < 16:
        return "lunch"
    if 16 <= hour < 19:
        return "snack"
    return "dinner" if 19 <= hour < 23 else ""


def occasion(words, *, exact=False):
    for key, pattern in OCCASIONS.items():
        if exact:
            if re.fullmatch(r"(?:(?:suggest|recommend|show)(?: me)? restaurants for |i need (?:a )?)?(?:"
                            + pattern + r")", words):
                return key
        elif re.search(r"(?:^|[ ,])(?:" + pattern + r")(?=$|[ ,.!?।])", words):
            return key
    return ""


def discovery_mode(words):
    if occasion(words, exact=True) in {"quick", "group", "comfort", "heat", "rain"} or words in {"picks for me", "what should i eat now"}:
        return "more"
    if mode_for(words) == "surprise":
        return "surprise"
    if words in {"show restaurants", "suggest restaurants", "restaurants", "restaurant dikhao",
                 "restaurants dikhao", "रेस्टोरेंट दिखाओ"}:
        return "more"
    return None


def asks_for_list(words):
    return bool(re.search(r"\b(?:show|suggest|find|recommend)(?: me)? (?:[a-z]+ ){0,3}restaurants\b", words))


def selected(rows, answer):
    for index, row in enumerate(rows):
        if answer in CHOICES[index] or answer == row["restaurant_name"].casefold():
            return row
    return None


@dataclass
class Preferences:
    # Store IDs only. A fresh Shopping instance belongs to one session and chat.
    recent: tuple | None = None
    seen: set = field(default_factory=set)
    excluded: set = field(default_factory=set)
    cuisines: set = field(default_factory=set)

    votes: dict = field(default_factory=dict, repr=False)
    context: str = ""
    weather: str = ""

    def record(self, rows):
        for row in rows:
            self.seen.add(row["restaurant_id"])
            if row.get("cuisine"):
                self.cuisines.add(row["cuisine"])

    def rank(self, items, filters, mode, omit, ceiling=None):
        """Rank eligible options. Lowest menu price and fastest ETA are independent."""
        pool = []
        for item in items:
            rid = item["restaurant_id"]
            if rid in self.excluded or rid in omit:
                continue
            price = item.get("min_price_paise", item.get("price_paise"))
            eta = item.get("fastest_eta_minutes", item.get("eta_minutes"))
            if price is None or eta is None or not item.get("restaurant_name"):
                continue
            if ceiling is not None and price >= ceiling:
                continue
            row = dict(restaurant_id=rid, restaurant_name=item["restaurant_name"],
                       cuisine=item["cuisine"], restaurant_rating=item["restaurant_rating"],
                       min_price_paise=price, fastest_eta_minutes=eta)
            row["matching_dishes"] = item.get("matching_dishes", 1)
            pool.append(row)
        if mode == "different":
            pool = [r for r in pool if r["cuisine"] not in self.cuisines]
        if not pool:
            return []
        high = filters.max_unit_paise or max(r["min_price_paise"] for r in pool) or 1
        slow = max(r["fastest_eta_minutes"] for r in pool) or 1
        depth = max(r["matching_dishes"] for r in pool) or 1
        # Learn cuisine affinity only from eligible rows, never descriptions.
        taste = {}
        for row in pool:
            rid, cuisine = row["restaurant_id"], row["cuisine"]
            weight = self.votes.get(rid, int(rid in (self.recent or ())))
            taste[cuisine] = taste.get(cuisine, 0) + weight
        period = self.context or meal_period(datetime.now(timezone(timedelta(hours=5, minutes=30))).hour)
        for row in pool:
            rid, cuisine = row["restaurant_id"], row["cuisine"]
            vote = self.votes.get(rid, 0)
            reasons = []
            bonus = 0
            if vote == 1:
                reasons.append("liked")
                bonus += 18
            elif not vote and rid in (self.recent or ()):
                reasons.append("ordered")
            elif not vote and taste[cuisine] > 0:
                reasons.append("taste")
            bonus += max(-6, min(6, 3 * taste[cuisine]))
            if cuisine in AFFINITY.get(period, ()):
                reasons.append(period)
                bonus += 12 if self.context else 4
            if not self.context and cuisine in AFFINITY.get(self.weather, ()):
                reasons.append(self.weather)
                bonus += 8
            if period == "quick":
                bonus += 28 * (1 - row["fastest_eta_minutes"] / slow)
                reasons.append("quick")
            elif period == "group":
                bonus += 20 * row["matching_dishes"] / depth
                reasons.append("group")
            if filters.max_unit_paise:
                row["price_cap"] = filters.max_unit_paise
            row["reasons"] = reasons
            row["_bonus"] = bonus

        def display(row):
            return {k: v for k, v in row.items() if k != "_bonus"}

        chosen = []
        while pool and len(chosen) < 3:
            cuisines = {r["cuisine"] for r in chosen}

            def score(r):
                rid = r["restaurant_id"]
                # Count only dishes already matching the active filters.
                match = r["matching_dishes"] / depth
                points = (r["_bonus"] + 30 * match + 20 * (1 - r["min_price_paise"] / high)
                          + 20 * r["restaurant_rating"] / 5
                          + 15 * (1 - r["fastest_eta_minutes"] / slow)
                          + 10 * (rid in (self.recent or ()) and not self.votes.get(rid))
                          + 5 * (r["cuisine"] not in cuisines))
                return (self.votes.get(rid) == -1, rid in self.seen, r["min_price_paise"] if mode == "cheap" else 0,
                        -points, rid)

            pool.sort(key=score)
            if mode == "surprise":
                fresh = [r for r in pool if r["restaurant_id"] not in self.seen]
                options = fresh or pool
                preferred = [r for r in options if self.votes.get(r["restaurant_id"]) != -1]
                return [display(secrets.choice((preferred or options)[:3]))]
            chosen.append(display(pool.pop(0)))
        return chosen


_forecasts = {}
_forecast_lock = asyncio.Lock()
_forecast_retry = 0.0


def _hourly(payload):
    """Keep a bounded series so an hour change needs no new provider call."""
    rows = payload["properties"]["timeseries"]
    if not isinstance(rows, list):
        raise ValueError("Invalid forecast series")
    series = {}
    for entry in rows[:48]:
        try:
            start = datetime.fromisoformat(entry["time"])
            data = entry["data"]
            temp = data["instant"]["details"]["air_temperature"]
            rain = data["next_1_hours"]["details"]["precipitation_amount"]
            if (start.tzinfo is not None and type(temp) in (int, float)
                    and type(rain) in (int, float) and -60 <= temp <= 60 and 0 <= rain <= 500):
                series[start] = (temp, rain)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    if not series:
        raise ValueError("Invalid forecast")
    return series


def _current_hour(city, series):
    now = datetime.now(timezone.utc)
    for start, (temp, rain) in series.items():
        if timedelta(0) <= now - start < timedelta(hours=1):
            return {"city": city, "source": "met.no", "celsius": temp,
                    "hint": "rain" if rain > 0 else "heat" if temp >= 32 else ""}
    return {}


async def weather_hint(city):
    """Try a city-centre forecast when the primary has no usable reading."""
    global _forecast_retry
    if city not in _CENTRES:
        return {}
    now = monotonic()
    saved, retry, cached = _forecasts.get(city, (0, 0, {}))
    if cached and now < retry:
        current = _current_hour(city, cached)
        if current:
            return current
    primary = await city_weather(city)
    if primary or monotonic() < max(retry, _forecast_retry) or _forecast_lock.locked():
        return primary
    async with _forecast_lock:
        saved, retry, cached = _forecasts.get(city, (0, 0, {}))
        if monotonic() < max(retry, _forecast_retry):
            return _current_hour(city, cached) if monotonic() < retry else {}
        lat, lon = _CENTRES[city]
        try:
            async with asyncio.timeout(3), httpx.AsyncClient(timeout=2.5, trust_env=False) as client:
                response = await client.get(
                    "https://api.met.no/weatherapi/locationforecast/2.0/compact",
                    params={"lat": lat, "lon": lon},
                    headers={"User-Agent": "TwiggyGenie/1.0 github.com/NeerajKumarBhartiya/Twiggy-Genie"},
                )
                response.raise_for_status()
                series = _hourly(response.json())
                ttl = 900
                if response.headers.get("Expires"):
                    ttl = max(ttl, parsedate_to_datetime(response.headers["Expires"]).timestamp() - time())
                _forecasts[city] = (monotonic(), monotonic() + ttl, series)
                return _current_hour(city, series)
        except (httpx.HTTPError, TimeoutError, OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status == 429:
                _forecast_retry = monotonic() + _retry_seconds(exc.response.headers.get("Retry-After"))
            logging.getLogger(__name__).warning("Forecast unavailable %s %s status=%s",
                                               city, type(exc).__name__, status)
            _forecasts[city] = (0, monotonic() + 300, {})
            return {}
