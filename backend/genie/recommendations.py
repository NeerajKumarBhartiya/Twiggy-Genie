"""Per-chat ranking over filtered MCP results. Never ingest catalogue descriptions."""
import re
import secrets
from dataclasses import dataclass, field

from backend.genie.selection import CHOICES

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


def discovery_mode(words):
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
        chosen = []
        while pool and len(chosen) < 3:
            cuisines = {r["cuisine"] for r in chosen}

            def score(r):
                rid = r["restaurant_id"]
                # Count only dishes already matching the active filters.
                match = r["matching_dishes"] / depth
                points = (30 * match + 20 * (1 - r["min_price_paise"] / high)
                          + 20 * r["restaurant_rating"] / 5
                          + 15 * (1 - r["fastest_eta_minutes"] / slow)
                          + 10 * (rid in (self.recent or ()))
                          + 5 * (r["cuisine"] not in cuisines))
                return (rid in self.seen, r["min_price_paise"] if mode == "cheap" else 0,
                        -points, rid)

            pool.sort(key=score)
            if mode == "surprise":
                fresh = [r for r in pool if r["restaurant_id"] not in self.seen]
                return [secrets.choice((fresh or pool)[:3])]
            chosen.append(pool.pop(0))
        return chosen
