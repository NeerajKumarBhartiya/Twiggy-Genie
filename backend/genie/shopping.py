"""Server-side shopping turns for one authenticated MCP client and chat."""

import asyncio
import logging
import re
import secrets
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from math import ceil

from backend.commerce.lifecycle import STAGES

from backend.commerce.preview import CheckoutLimits, CheckoutQuote
from backend.commerce.search import SearchFilters
from backend.genie.approval import NO, YES, Decision
from backend.genie.conversation import Conversation
from backend.genie.mcp_search import profile_conflict, dish_request, explicit_exclusions, normalize_food, restaurant_request, search
from backend.genie.planner import Clarification, PlanningError
from backend.genie.recommendations import Preferences, asks_for_list, discovery_mode, mode_for, occasion, selected
from backend.genie.quantity import cart_command, quantity, requested_units, tracking_request
from backend.genie.selection import MenuFilters, _menu, _read, select_dish, shortlist
from backend.genie.swap import choose_swap, is_milder_request, swap_prompt
from backend.genie.swap_planner import suggest_swap


@dataclass(frozen=True)
class Reply:
    turn: str
    message: str
    options: tuple = ()
    cart: dict | None = None
    quote: dict | None = None
    order_id: str | None = None
    status: str | None = None
    cancellable: bool = False
    next_change_at: str | None = None
    needs_search: bool = False
    offer_alternatives: bool = False
    restaurants: tuple = ()
    browse: bool = False
    allergy_question: bool = False


def order_timing(state, now):
    """Expose only the checkout estimate and remaining simulator duration."""
    if state.get("status") in {"DELIVERED", "CANCELLED"}:
        return {}
    timing = {}
    quote = state.get("quote")
    eta = quote.get("eta_minutes") if isinstance(quote, dict) else None
    if type(eta) is int and eta > 0:
        timing["eta_minutes"] = eta
    try:
        elapsed = (now - datetime.fromisoformat(state["placed_at"])).total_seconds()
        if 0 <= elapsed < STAGES[-1][0]:
            timing["demo_seconds"] = ceil(STAGES[-1][0] - elapsed)
    except (KeyError, ValueError, TypeError, OverflowError):
        pass  # Never invent a countdown for an invalid timestamp.
    return timing


def _options(rows):
    keys = (
        "id",
        "name",
        "restaurant_name",
        "price_paise",
        "eta_minutes",
        "spice_level",
    )
    return tuple({key: row[key] for key in keys} for row in rows)


def preference_fallback(words, language):
    """Recover from unavailable planning without fabricating results or taking action."""
    words = words.rstrip("।")
    if re.fullmatch(
        r"(?:mera )?budget (?:bhi |thoda )?(?:kam|tight) hai|"
        r"(?:my )?budget is (?:low|tight)|(?:मेरा )?बजट (?:भी )?कम है", words
    ):
        return "budget", {
            "mix": "Theek hai, budget mein dekhte hain. Kitne rupaye tak?",
            "hi": "ठीक है, बजट में देखते हैं। कितने रुपये तक?",
            "en": "Let’s keep it affordable. What’s your budget in rupees?",
        }[language]
    if re.fullmatch(
        r"(?:aaj |mera )?mood (?:thoda )?(?:kharab|off) hai"
        r"(?:,? kuch (?:suggest karo|batao))?|"
        r"(?:मेरा )?मूड खराब है|i(?:'m| am) feeling (?:low|down)", words
    ):
        return "taste", {
            "mix": "Lagta hai aaj ka din mushkil raha. Kuch garam aur halka, ya kuch chatpata?",
            "hi": "लगता है आज का दिन मुश्किल रहा। कुछ गरम और हल्का या कुछ चटपटा?",
            "en": "Sounds like a rough day. Would you like something warm and light or spicy?",
        }[language]
    return None


def price_bound(words):
    caps = []
    words = re.sub(r"(?<=\d),(?=\d{3}\b)", "", words)
    words = re.sub(r"₹?(\d+(?:\.\d{1,2})?) or less\b", r"up to ₹\1", words)
    for op, amount in re.findall(
        r"\b(under|below|less than|up to|maximum|max)\s*(?:₹|rs\.?|inr)?\s*"
        r"(\d{1,7}(?:\.\d{1,2})?)(?!\d|[.,]\d|\s*(?:min|sec|hour|hr))", words
    ):
        whole, _, fraction = amount.partition(".")
        value = int(whole) * 100 + int(fraction.ljust(2, "0"))
        caps.append(max(0, value - int(op in {"under", "below", "less than"})))
    return min(caps, default=None)


def narrow_limits(words, filters, units):
    changes = {}
    cap = price_bound(words)
    if cap is not None:
        per_item = cap // units if re.search(r"\b(?:total|together|for all)\b", words) else cap
        old = filters.max_unit_paise
        changes["max_unit_paise"] = min(per_item, old) if old is not None else per_item
    times = [int(v) for v in re.findall(r"\b(\d{1,4})\s*(?:mins?|minutes?)\b", words)]
    if times:
        if filters.max_eta_minutes is not None:
            times.append(filters.max_eta_minutes)
        changes["max_eta_minutes"] = min(times)
    return changes, cap


class Shopping:
    """Keep one instance per active chat. The caller owns the client lifetime."""

    def __init__(self, client, *, session_key: bytes, chat: str):
        if not session_key or not chat:
            raise ValueError("Missing session or chat")
        self._client = client
        self._session = session_key
        self._chat = chat
        self._lock = asyncio.Lock()
        self._cart_limits = CheckoutLimits()
        self._browse_cap = None
        self.preferences = Preferences()
        self._group_menu = None
        self._last_order = None
        self._reset()

    def _reset(self):
        self._turn = secrets.token_urlsafe(20)
        self._shown = None
        self.share_items = []
        self._alternative = None
        self._picker = None
        self._named = False
        self._missing = None
        self._units = 1
        self._pending_units = None
        self._revision = None
        self._swap = None
        self._edit_saved = False
        self._checkout = None
        self._cancel = None
        self._menu = None

    @property
    def awaiting_restaurants(self):
        return self._named and self._alternative is not None

    def _context(self):
        return {"session_key": self._session, "chat": self._chat, "turn": self._turn}

    async def _dish_lookup(self, filters):
        args = filters.model_dump(exclude_none=True, exclude_unset=True)
        page = await _read(self._client, "search_restaurants", {**args, "limit": 100})
        if page["items"]:
            return await self._offer(page["items"], filters)
        self._named = True
        self._missing = filters.dish
        return self._ask_alternative(
            filters.model_copy(update={"dish": None}, deep=True),
            f"No {filters.dish} matched in this city with your filters. "
            "Show other restaurants for different dishes?",
        )

    async def find(self, text, required, *, api_key, transport=None, dialogue=None, restrictions=None,
                   cache_scope=None):
        """Offer restaurants or a dish shortlist. Never add automatically."""
        async with self._lock:
            self._reset()
            words = " ".join(text.casefold().split()).rstrip(".!?")
            count = requested_units(words)
            units = dialogue.units if dialogue and count == 1 else count
            changes, self._browse_cap = narrow_limits(words, required, units or 1)
            if changes:
                required = required.model_copy(update=changes)
            conflict = profile_conflict(words, *restrictions) if restrictions else None
            if conflict:
                kind, reason = conflict
                active = MenuFilters.model_validate(required.model_dump(exclude_unset=True))
                active.dish = None
                active.cuisine = None
                active.avoid = sorted(set(active.avoid) | explicit_exclusions(text)
                                      | (dialogue.exclusions if dialogue else set()))
                active._skip_paneer = bool(dialogue and dialogue.skip_paneer)
                if re.search(r"(?<!\S)(spicy|tikha|teekha|तीखा)(?!\S)", words) and "less spicy" not in words:
                    active.min_spice = max(active.min_spice, 3)
                self._units = units or 1
                cap = active.max_unit_paise
                price = "" if cap is None else f" (≤ ₹{cap / 100:.2f})"
                language = dialogue.language if dialogue else "en"
                if kind == "diet":
                    why = {"en": f"This request conflicts with your {reason} diet.",
                           "mix": f"Aapki profile {reason} hai, isliye yeh dish add nahi kar sakta.",
                           "hi": f"आपकी प्रोफ़ाइल {reason} है। यह खाना उसके अनुकूल नहीं है।"}
                else:
                    why = {"en": f"Your profile excludes {reason}, so I skipped this request.",
                           "mix": f"Aapki profile mein {reason} mana hai, isliye yeh dish skip ki.",
                           "hi": f"आपकी प्रोफ़ाइल में {reason} मना है, इसलिए यह विकल्प छोड़ दिया।"}
                ask = {"en": "Show compatible alternatives", "mix": "Doosre options dikhaun",
                       "hi": "इन शर्तों के अनुसार दूसरे विकल्प दिखाऊँ"}
                return self._ask_alternative(active, f"{why[language]} {ask[language]}{price}?")
            target, _ = restaurant_request(text)
            if dialogue:
                target = target or dialogue.restaurant
                dialogue.restaurant = target
            # Only bypass planning when every clause is understood. Branch names
            # can contain dish names, e.g. Dosa Co 25 serves North Indian food.
            branch = target and re.fullmatch(
                r"(?:please )?(?:order |get (?:me )?(?:something )?|show (veg(?:etarian)?) dishes )?"
                r"from " + re.escape(target) + r"((?:,? (?:(?:under|below) ₹?\d{1,6}|"
                r"within \d{1,4} (?:minutes?|mins?)|(?:without|avoid|no) "
                r"(?:peanuts?|dairy|milk|soy|eggs?)))+)", words)
            if (branch and units and not (dialogue and (dialogue.history or dialogue.recovering))
                    and (not branch[1] or required.diet in (None, "veg", "jain"))):
                checked = MenuFilters.model_validate(required.model_dump(exclude_unset=True))
                if branch[1] and not checked.diet:
                    checked.diet = "veg"
                avoid = set(checked.avoid)
                for clause in re.findall(r"(?:without|avoid|no) [a-z]+", branch[2]):
                    avoid.update(explicit_exclusions(clause))
                if dialogue:
                    avoid.update(dialogue.exclusions)
                    checked._skip_paneer = dialogue.skip_paneer
                checked.avoid = sorted(avoid)
                self._units = units
                args = checked.model_dump(exclude_unset=True, exclude_none=True)
                page = await _read(self._client, "search_restaurants", {**args, "limit": 100})
                matching = [r for r in page["items"] if r["restaurant_name"].casefold() == target]
                if matching:
                    return await self._offer(matching, checked)
                self._named = True
                return self._ask_alternative(checked, "No matching menu at that restaurant in this city. The branch may be unavailable or the filters may rule out its dishes. "
                                                 "Should I check other restaurants with the same filters?")
            hint = occasion(words)
            if hint or not (dialogue and (dialogue.history or dialogue.recovering)):
                self.preferences.context = hint
            if dialogue and not target and not required.dish and not required.cuisine:
                text = normalize_food(text)
                direct = dish_request(text, required)
                if direct and not dialogue.recovering and (not dialogue.history or dialogue.simple_preferences):
                    active = MenuFilters.model_validate(direct.model_dump(exclude_unset=True))
                    active._skip_paneer = dialogue.skip_paneer
                    active.avoid = sorted(set(active.avoid) | dialogue.exclusions)
                    self._units = units or 1
                    return await self._dish_lookup(active)
            discovery = None if target else discovery_mode(words)
            if discovery and (not dialogue or (not dialogue.history and not dialogue.recovering)):
                filters = MenuFilters.model_validate(required.model_dump(exclude_unset=True))
                if dialogue:
                    filters._skip_paneer = dialogue.skip_paneer
                return await self._restaurants(filters, discovery, set())
            if quantity(words) is not None:
                return Reply(
                    self._turn,
                    "Which dish should I look for first? You can set the quantity after choosing it.",
                    needs_search=True,
                )
            if re.fullmatch(
                r"(?:(?:please |can you |could you )?(?:order |suggest |recommend |get |find |show )(?:me )?)?"
                r"(?:anything|something|whatever)(?: (?:nice|good|tasty|delicious|yummy))?(?: please)?"
                r"|(?:please )?surprise me|(?:i am|i'm) hungry",
                words,
            ):
                return Reply(
                    self._turn,
                    "What dish or cuisine are you in the mood for?",
                    needs_search=True,
                )
            units = requested_units(words)
            if units is None:
                return Reply(
                    self._turn,
                    "Please specify one dish and quantity, for example “order 2 dosas” or “dosa under ₹100”.",
                    needs_search=True,
                )
            if dialogue and re.search(
                r"(?:^|[ ,])(?:(?:without|no|bina|बिना|avoid) (?:paneer|पनीर)|"
                r"(?:paneer|पनीर) (?:nahi|nahin|नहीं|मत|mat|ke bina|के बिना))(?=$|[ ,.!?।])",
                words,
            ):
                dialogue.skip_paneer = True
            # Standalone mood and budget openers need no model or catalogue request.
            if dialogue:
                preference = preference_fallback(words, dialogue.language)
                if (dialogue.simple_preferences and dialogue.topic == "budget"
                        and required.max_unit_paise is not None
                        and re.fullmatch(r"budget up to ₹[0-9]+", words)):
                    question = {
                        "mix": "Theek hai, isi budget mein dekhenge. Teekha, halka ya meetha?",
                        "hi": "ठीक है, इसी बजट में देखेंगे। तीखा, हल्का या मीठा?",
                        "en": "Got it. Would you like something spicy, light or sweet?",
                    }[dialogue.language]
                    dialogue.remember(text, question, "taste", required)
                    return Reply(self._turn, question, needs_search=True)
                if preference and (not dialogue.history or (
                    dialogue.simple_preferences and preference[0] == "budget"
                    and required.max_unit_paise is None
                )):
                    topic, question = preference
                    dialogue.remember(text, question, topic, required)
                    return Reply(self._turn, question, needs_search=True)
            # A preference alone is not a request for an arbitrary shortlist.
            if dialogue and dialogue.skip_paneer and re.fullmatch(
                r"(?:(?:mujhe|मुझे) )?(?:(?:no|without|bina|बिना) (?:paneer|पनीर)|"
                r"(?:paneer|पनीर) (?:nahi|nahin|नहीं)(?: chahiye| चाहिए)?)",
                words.rstrip("।"),
            ):
                budget = dialogue.topic == "budget" and required.max_unit_paise is None
                question = {
                    "mix": "Paneer wali dishes nahi dikhaunga. " + (
                        "Kitne rupaye tak dekhein?" if budget else "Kya khane ka mann hai?"),
                    "hi": "पनीर वाली डिश नहीं दिखाऊँगा। " + (
                        "कितने रुपये तक देखें?" if budget else "क्या खाने का मन है?"),
                    "en": "I’ll skip dishes named paneer. " + (
                        "What’s your budget?" if budget else "What sounds good?"),
                }[dialogue.language]
                dialogue.remember(text, question, "budget" if budget else "meal", required)
                return Reply(self._turn, question, needs_search=True)
            try:
                proposal, page = await search(
                    self._client, text, required, api_key=api_key, transport=transport,
                    dialogue=dialogue, cache_scope=cache_scope,
                )
            except Clarification as step:
                if dialogue is None:
                    raise
                dialogue.exclusions.update(explicit_exclusions(text))
                if units > 1:
                    dialogue.units = units
                allergy = bool(re.search(r"allerg|alergy|एलर्जी|एलर्ज़ी", step.question, re.I))
                dialogue.remember(text, step.question, "allergy" if allergy else step.topic, required)
                return Reply(self._turn, step.question, needs_search=True, allergy_question=allergy)
            except PlanningError as exc:
                if dialogue is None:
                    raise
                # Only emit fixed categories, never the exception body or customer text.
                reason = {
                    "Invalid preference question": "question_validation",
                    "Invalid or unsafe search proposal": "search_validation",
                    "Provider connection failed": "connection",
                    "Invalid restaurant search response": "catalogue_response",
                }.get(str(exc), "other")
                if re.fullmatch(r"Provider HTTP [1-5][0-9]{2}", str(exc)):
                    reason = "provider_" + str(exc)[-3:]
                logging.getLogger(__name__).warning("Genie planning failed: %s", reason)
                dialogue.exclusions.update(explicit_exclusions(text))
                fallback = preference_fallback(words, dialogue.language)
                if fallback:
                    topic, question = fallback
                    dialogue.remember(text, question, topic, required)
                    return Reply(self._turn, question, needs_search=True)
                # Keep the customer's limits even if a provider request fails.
                # Never replay the rejected request or an earlier cart operation.
                dialogue.recovering = True
                dialogue.filters = required.model_copy(deep=True)
                message = {
                    "hi": "अभी खोज पूरी नहीं हुई। डिश और बजट बताकर फिर कोशिश करें।",
                    "mix": "Abhi search nahi ho paayi. Dish aur budget batakar phir try karein.",
                    "en": "I couldn’t complete the search. Please try again with a dish and budget.",
                }[dialogue.language]
                return Reply(self._turn, message, needs_search=True)
            self._units = dialogue.units if dialogue and units == 1 else units
            filters = SearchFilters.model_validate(proposal.arguments)
            if dialogue and dialogue.skip_paneer:
                filters = MenuFilters.model_validate(proposal.arguments)
                filters._skip_paneer = True
            items = page["items"]
            if target:
                items = [
                    item
                    for item in items
                    if item["restaurant_name"].casefold() == target
                ]
                if not items:
                    self._named = True
                    return self._ask_alternative(
                        filters,
                        "No matching menu at that restaurant in this city. The branch may be unavailable or the filters may rule out its dishes. "
                        "Should I check other restaurants with the same filters?",
                    )
            if not items and (filters.dish or filters.cuisine):
                # Only relax model-proposed food preferences, never caller constraints.
                changes = {
                    key: None
                    for key in ("dish", "cuisine")
                    if getattr(filters, key) and not getattr(required, key)
                }
                if changes:
                    subject = "that dish" if filters.dish else "that cuisine"
                    return self._ask_alternative(
                        filters.model_copy(update=changes, deep=True),
                        f"I couldn't find {subject} within your limits. "
                        "Would you like to see alternatives with the same limits?",
                    )
            if not target and asks_for_list(words):
                return await self._restaurants(filters, "more", set(), items=items)
            if not target:
                items = [i for i in items if i["restaurant_id"] not in self.preferences.excluded]
                items.sort(key=lambda i: i["restaurant_id"] in self.preferences.seen)
            return await self._offer(items, filters)

    def _ask_alternative(self, filters, question):
        self._alternative = (filters, question, self._units)
        return Reply(self._turn, question, offer_alternatives=True)

    async def _restaurants(self, filters, mode, omit, *, items=None, ceiling=None):
        if ceiling is not None:
            if ceiling <= 1:
                return Reply(self._turn, "No cheaper match within your limits.", needs_search=True)
            cap = ceiling - 1
            if filters.max_unit_paise is not None:
                cap = min(filters.max_unit_paise, cap)
            filters = filters.model_copy(update={"max_unit_paise": cap}, deep=True)
        if items is None:
            args = filters.model_dump(exclude_none=True, exclude_unset=True)
            items = (await _read(self._client, "search_restaurants", {**args, "limit": 100}))["items"]
        choices = self.preferences.rank(items, filters, mode, omit, ceiling)
        # "Cheaper" can revisit a previous offer if no new venue qualifies.
        # Reuse the fresh filtered response. Explicit skips still apply in rank().
        if not choices and mode == "cheap" and omit and ceiling is not None:
            choices = self.preferences.rank(items, filters, mode, set(), ceiling)
        if isinstance(filters, MenuFilters) and filters._skip_paneer:
            # Name exclusions are local. Verify displayed prices against eligible dishes.
            verified = []
            for row in choices:
                dishes = await _menu(self._client, row["restaurant_id"], filters)
                if dishes:
                    verified.append(row | {
                        "min_price_paise": min(d["price_paise"] for d in dishes),
                        "fastest_eta_minutes": min(d["eta_minutes"] for d in dishes),
                        "matching_dishes": len(dishes),
                    })
            choices = verified
        if not choices:
            return Reply(self._turn, "No more matching restaurants. Try a new search.", needs_search=True)
        self.preferences.record(choices)
        self._picker = (choices, filters, omit | {r["restaurant_id"] for r in choices}, self._units)
        return Reply(self._turn, "Which restaurant would you like to explore?",
                     restaurants=tuple(choices), browse=True)

    async def _offer(self, items, filters, *, alternative=False):
        if not items:
            reason = "No matches within your limits."
            if filters.max_unit_paise is not None:
                reason = "No matches within your budget and other limits."
            return Reply(
                self._turn,
                reason + " What else would you like to search for?",
                needs_search=True,
            )
        restaurant = items[0]["restaurant_id"]
        shown, rows = await shortlist(
            self._client, restaurant, filters, **self._context()
        )
        if not shown:
            return Reply(
                self._turn,
                "That menu has changed. What would you like to search for?",
                needs_search=True,
            )
        self._shown = replace(shown, units=self._units)
        self.share_items = [
            {key: row.get(key) for key in ("name", "restaurant_name", "price_paise",
                                           "allergens", "veg_type", "jain_friendly", "spice_level")}
            for row in rows
        ]
        message = "Which dish would you like to add?"
        if alternative:
            message = "Here are alternatives. Choose a dish or say no to skip."
        if self._units > 1:
            message += f" Selecting one option adds {self._units} portions. Prices are per portion."
        self.preferences.record(items[:1])
        return Reply(self._turn, message, _options(rows), browse=True)

    async def usual(self, choices, filters):
        """Recheck availability, profile and current prices via the regular MCP menu."""
        async with self._lock:
            self._reset()
            for restaurant, dish in choices[:3]:
                shown, rows = await shortlist(
                    self._client, restaurant, filters, dish_id=dish, **self._context()
                )
                if shown:
                    self._shown = shown
                    return Reply(
                        self._turn,
                        "From your past orders, at today’s price. Select the dish to add one.",
                        _options(rows),
                    )
            message = (
                "Your recent favourites don’t match the current menu or limits."
                if choices else "I need a delivered order on a signed-in account first."
            )
            return Reply(self._turn, message + " What would you like?", needs_search=True)

    async def review_cart(self, restaurant, filters):
        """Resume an authenticated cart using trusted restaurant and search state."""
        async with self._lock:
            self._reset()
            cart = await _read(self._client, "view_cart", {})
            revision = cart.get("revision")
            if type(revision) is not int or revision < 0:
                raise ValueError("Invalid cart revision")
            self._revision = revision
            self._menu = (restaurant, filters.model_copy(deep=True))
            return Reply(self._turn, "Here is your cart.", cart=cart)

    async def resume_checkout(self, limits: CheckoutLimits):
        """Read the authenticated cart before issuing a new approval prompt."""
        async with self._lock:
            self._reset()
            cart = await _read(self._client, "view_cart", {})
            revision = cart.get("revision")
            if type(revision) is not int or revision < 0:
                raise ValueError("Invalid cart revision")
            if not cart.get("quantities") or cart.get("blocked_reason"):
                return Reply(self._turn, "Check your cart before checkout.")
            return await self._preview(revision, limits)

    def _bounded(self, requested):
        """Keep the stricter non-null bounds for this conversation's cart."""
        bounds = self._cart_limits.model_dump(exclude_none=True)
        for key, value in requested.model_dump(exclude_none=True).items():
            bounds[key] = min(value, bounds.get(key, value))
        return CheckoutLimits(**bounds)

    async def _preview(self, revision, limits, menu=None):
        limits = self._bounded(limits)
        guard = Conversation(self._session, self._chat)
        result = await _read(
            self._client, "preview_order", limits.model_dump(exclude_none=True)
        )
        if result.get("status") == "REJECTED" and result.get("reason") in (
            "total_limit_exceeded",
            "eta_limit_exceeded",
        ):
            cart = await _read(self._client, "view_cart", {})
            current = cart.get("revision")
            if (
                type(current) is not int
                or current != revision
                or not cart.get("quantities")
                or cart.get("blocked_reason")
            ):
                return Reply(self._turn, "Your cart changed. Please review it again.")
            # Restore editing only. A new preview is required for approval.
            self._revision = revision
            self._menu = menu
            self._cart_limits = limits
            message = "Delivery exceeds your time limit. Try a faster dish."
            if result["reason"] == "total_limit_exceeded":
                message = "Your cart exceeds your spending limit."
                total = (cart.get("totals") or {}).get("total_paise")
                if type(total) is int:
                    message = f"Your cart total of ₹{total / 100:,.2f} exceeds your spending limit."
                counts = list(cart["quantities"].values())
                if len(counts) == 1 and counts[0] > 1:
                    message += ' Try “Make it one” to reduce the quantity.'
                else:
                    message += " Try a cheaper dish."
            return Reply(self._turn, message, cart=cart)
        if result.get("status") != "PREVIEW":
            return Reply(
                self._turn, "Checkout unavailable. Please check your cart and limits."
            )
        quote = CheckoutQuote.model_validate(result["quote"])
        if quote.revision != revision or quote.limits != limits:
            return Reply(self._turn, "Cart or limits changed. Please review your cart.")
        total = quote.totals.total_paise
        self._turn = guard.preview(
            guard.invalidate(),
            confirmation_id=result["confirmation_id"],
            expires_at=datetime.fromisoformat(result["expires_at"]),
            revision=revision,
            total_paise=total,
        )
        self._checkout = (guard, quote)
        return Reply(
            self._turn,
            f"Total ₹{total // 100}.{total % 100:02d}, ETA {quote.eta_minutes} min. Place this order? Reply yes or no.",
            quote=quote.model_dump(),
        )

    async def _answer(self, pending, text, context):
        guard, quote = pending
        cart = await _read(self._client, "view_cart", {})
        turn = guard.reply(
            session_key=context["session_key"],
            conversation_id=context["chat"],
            reply_to=context["turn"],
            text=text,
            now=datetime.now(UTC),
            current_revision=cart.get("revision"),
        )
        if turn.decision is Decision.DECLINE:
            self._revision = cart.get("revision")
            return Reply(self._turn, "No order placed.", cart=cart)
        prompt = turn.claimed
        if prompt is None:
            return Reply(self._turn, "No order placed. Please review a fresh preview.")
        args = {"confirmation_id": prompt.confirmation_id, "confirmed": True}
        if prompt.extra_confirmation_id:
            args["extra_confirmation_id"] = prompt.extra_confirmation_id
        # A lost response must not trigger another placement.
        result = await _read(self._client, "place_order", args)
        status = result.get("status")
        if status == "AWAITING_EXTRA_CONFIRMATION":
            if CheckoutQuote.model_validate(result["quote"]) != quote:
                return Reply(
                    self._turn, "The quote changed. Please request a new preview."
                )
            total = quote.totals.total_paise
            self._turn = guard.challenge(
                turn,
                extra_id=result["extra_confirmation_id"],
                expires_at=datetime.fromisoformat(result["expires_at"]),
                revision=quote.revision,
                total_paise=total,
            )
            self._checkout = (guard, quote)
            reason = "above ₹2,000" if total > 200000 else "above your saved budget"
            return Reply(
                self._turn,
                f"₹{total // 100}.{total % 100:02d} is {reason}. Confirm again with a new yes?",
                quote=quote.model_dump(),
            )
        guard.finish(turn)
        if status == "PLACED" and result.get("order_id"):
            self._cart_limits = CheckoutLimits()
            self._last_order = str(result["order_id"])
            return Reply(
                self._turn, "Order placed.", order_id=self._last_order, status="PLACED"
            )
        if status == "REJECTED":
            return Reply(self._turn, "Order rejected. Please request a new preview.")
        return Reply(
            self._turn, "Order status unknown. Check orders before trying again."
        )

    async def _order_update(self, *, ask=False, cancel=False):
        oid = self._last_order
        if not oid:
            return Reply(self._turn, "There is no order to manage in this chat.")
        tool = "cancel_order" if cancel else "track_order"
        result = await _read(self._client, tool, {"order_id": oid})
        state = result.get("order")
        if (
            result.get("ok") is not True
            or not isinstance(state, dict)
            or state.get("order_id") != oid
        ):
            return Reply(
                self._turn, "I couldn't verify this order. Please track it again."
            )
        stage = state.get("status")
        labels = {
            "PLACED": "Order placed.",
            "ACCEPTED": "The restaurant accepted your order.",
            "PREPARING": "Your food is being prepared.",
            "OUT_FOR_DELIVERY": "Your order is out for delivery.",
            "DELIVERED": "Order delivered.",
            "CANCELLED": "Order cancelled.",
        }
        if stage not in labels or (cancel and stage != "CANCELLED"):
            return Reply(self._turn, "Please check the order status again.")
        allowed = stage in {"PLACED", "ACCEPTED"} and state.get("cancellable") is True
        message = labels[stage]
        if not ask and stage not in {"DELIVERED", "CANCELLED"}:
            timing = order_timing(state, datetime.now(UTC))
            if "eta_minutes" in timing:
                message += f" Original delivery estimate: {timing['eta_minutes']} min."
            if "demo_seconds" in timing:
                minutes, seconds = divmod(timing["demo_seconds"], 60)
                duration = " ".join(part for part in (
                    f"{minutes} min" if minutes else "", f"{seconds} sec" if seconds else ""
                ) if part)
                message += f" Demo time remaining: {duration}."
        if ask and allowed:
            self._cancel = oid
            message = f"Cancel your latest order ending in {oid[-6:]}? Reply yes or no."
        elif ask and stage != "CANCELLED":
            message += " Cancellation is closed."
        return Reply(
            self._turn,
            message,
            order_id=oid,
            status=stage,
            cancellable=allowed,
            next_change_at=state.get("next_change_at"),
        )

    def group_swap_requested(self, text):
        return self._group_menu is not None and is_milder_request(text)

    async def group_swap(self, text, displayed_revision):
        async with self._lock:
            self._reset()
            return await self._group_offer(text, displayed_revision)

    async def _group_offer(self, text, revision):
        # swap_prompt reads view_cart and the current profile-filtered MCP menu.
        expected, menu = self._group_menu
        if revision == expected:
            offer, rows, question = await swap_prompt(
                self._client, *menu, text, **self._context()
            )
            if offer is None or offer.revision == expected:
                self._revision, self._menu, self._swap = expected, menu, offer
                return Reply(self._turn, question, _options(rows))
        return Reply(self._turn, "Your cart changed. Please review it again.",
                     cart=await _read(self._client, "view_cart", {}))

    async def cart_request(self, command, displayed_revision, *, allow_edit=True):
        async with self._lock:
            self._reset()
            if not allow_edit or displayed_revision is None:
                # A quantity without a visible item needs clarification, never a write.
                if command[0] == "set" and not command[1]:
                    return Reply(self._turn, "Which dish should I look for first?", needs_search=True)
                command = ("view", "", None)
            return await self._cart_action(command, displayed_revision)

    async def receipts(self, lines, turn, period):
        async with self._lock:
            if turn is not None and turn != self._turn:
                return Reply("", "Please return to the latest message.")
            self._reset()
            title = "Yesterday’s orders" if period == "yesterday" else "Recent orders"
            body = "\n".join(lines) or "No orders found for this session or account."
            return Reply(self._turn, title + " (up to five)\n" + body, needs_search=True)

    async def track_latest(self, oid, turn=None):
        async with self._lock:
            if turn is not None and turn != self._turn:
                return Reply("", "Please return to the latest message.")
            self._reset()
            self._last_order = oid
            return await self._order_update()

    async def _cart_action(self, command, revision, menu=None):
        action, target, count = command
        if action != "view" and revision is None:
            return Reply(self._turn, "Please review the latest cart before editing.")
        cart = await _read(self._client, "view_cart", {})

        def respond(message):
            self._revision = cart["revision"]
            self._menu = menu if cart["quantities"] else None
            return Reply(self._turn, message, cart=cart)

        items = cart["quantities"]
        names = cart.get("names", {})
        if not items:
            if action == "set" and not target:
                return Reply(self._turn, "Your cart is empty. Which dish would you like?", needs_search=True)
            return respond("Your cart is empty.")
        if action == "view":
            labels = [f"{n} × {names.get(k, 'Dish')}" for k, n in items.items()]
            total = (cart.get("totals") or {}).get("subtotal_paise")
            subtotal = "" if total is None else f" · Subtotal ₹{total / 100:.2f}"
            return respond("Your cart: " + ", ".join(labels) + subtotal)
        if type(revision) is not int or revision != cart["revision"]:
            return respond("Please review the latest cart before editing.")
        args = {"expected_revision": revision}
        expected = {}
        message = "Cart cleared."
        if action != "clear":
            matches = [k for k in items if not target or k.casefold() == target or
                       re.search(r"(?<!\w)" + re.escape(target) + r"(?!\w)", names.get(k, "").casefold())]
            if len(matches) != 1:
                if action == "set" and len(matches) > 1:
                    self._pending_units = (count, tuple(matches), dict(names))
                    choices = ", ".join(f"{i}. {names.get(k, 'Dish')}" for i, k in enumerate(matches, 1))
                    return respond(f"Which dish should I change to {count}? " + choices)
                return respond("Which dish should I change? Use the controls beside the dish in your cart.")
            dish = matches[0]
            args["dish_id"] = dish
            expected = items.copy()
            if action == "minus":
                count = items[dish] - 1
                action = "set" if count else "remove"
            if action == "set":
                if count == items[dish]:
                    return respond(f"The quantity is already {count}.")
                args["quantity"] = expected[dish] = count
                message = f"Quantity updated to {count}."
            else:
                del expected[dish]
                message = "Dish removed."
        result = await _read(self._client, "add_to_cart", {**args, "action": action})
        saved = result.get("cart") or {}
        if (result.get("ok") is not True or saved.get("revision") != revision + 1
                or saved.get("quantities") != expected):
            cart = await _read(self._client, "view_cart", {})
            return respond("Please review the latest cart before editing.")
        cart = saved
        self._edit_saved = True
        if self._group_menu and self._group_menu[0] == revision:
            self._group_menu = (saved["revision"], self._group_menu[1]) if expected else None
        if not expected:
            self._cart_limits = CheckoutLimits()
        return respond(message)

    async def follow(
        self,
        text,
        *,
        turn,
        session_key,
        chat,
        api_key=None,
        transport=None,
        limits=None,
        displayed_revision=None,
    ):
        """Consume a displayed choice once. Never retry a write after a timeout."""
        async with self._lock:
            if (turn, session_key, chat) != (self._turn, self._session, self._chat):
                return Reply("", "Please return to the latest message.")
            shown, revision, context = self._shown, self._revision, self._context()
            cancellation = self._cancel
            pending = self._checkout
            picker, named = self._picker, self._named
            alternative = self._alternative
            missing = self._missing
            quantity_choice = self._pending_units
            menu, swap = self._menu, self._swap
            self._reset()
            answer = " ".join(text.casefold().split()).rstrip(".!?।")
            if answer in YES and not any((pending, cancellation, shown, picker, alternative, swap)):
                self._revision, self._menu = revision, menu
                return Reply(self._turn, "No active confirmation. Review your cart before placing an order.")
            if tracking_request(answer):
                return await self._order_update()
            command = cart_command(text)
            if quantity_choice and not command:
                count, keys, labels = quantity_choice
                if answer in {"no", "cancel", "stop", "nahi", "नहीं"}:
                    self._revision, self._menu = revision, menu
                    return Reply(self._turn, "No changes made to your cart.")
                ordinal = {"first": 1, "second": 2, "third": 3}
                key = re.sub(r" (?:one|item|wala)$", "", answer)
                pos = ordinal.get(key, int(key) if re.fullmatch(r"[1-9]\d?", key) else 0)
                if 1 <= pos <= len(keys):
                    command = ("set", keys[pos - 1].casefold(), count)
                elif len(key) >= 3 and key not in YES:
                    hits = [k for k in keys if re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)",
                                                       labels.get(k, "").casefold())]
                    if len(hits) == 1:
                        command = ("set", hits[0].casefold(), count)
            if command:
                expected = pending[1].revision if pending else revision
                if expected is None:
                    expected = displayed_revision if displayed_revision is not None else shown.revision if shown else None
                if displayed_revision is not None and expected != displayed_revision:
                    expected = None
                edited = await self._cart_action(command, expected, menu)
                saved = edited.cart or {}
                if (pending and command[0] != "view" and expected is not None
                        and saved.get("revision") == expected + 1 and saved.get("quantities")
                        and not saved.get("blocked_reason") and self._edit_saved):
                    fresh = await self._preview(saved["revision"], pending[1].limits, menu)
                    return replace(fresh, cart=fresh.cart or saved,
                                   message=edited.message + " " + fresh.message)
                return edited
            if answer == "checkout" and revision is None and not pending and displayed_revision is not None:
                cart = await _read(self._client, "view_cart", {})
                if cart.get("quantities") and not cart.get("blocked_reason"):
                    return await self._preview(cart["revision"], limits or CheckoutLimits())
                return Reply(self._turn, "Check your cart before checkout.", cart=cart)
            mode = mode_for(answer)
            if picker or shown or alternative:
                if answer in {"nothing", "nothing else", "kuch nahi", "kuchh nahi"}:
                    return Reply(self._turn, "No changes made to your cart.", needs_search=True)
                current = picker[1] if picker else shown.filters if shown else alternative[0]
                # Merge simultaneous refinements before refreshing any shortlist.
                avoid = explicit_exclusions(text)
                changes = {}
                if avoid:
                    changes["avoid"] = sorted(avoid.union(current.avoid))
                units = picker[3] if picker else shown.units if shown else alternative[2]
                bounds, cap = narrow_limits(answer, current, units)
                changes.update(bounds)
                if cap is not None:
                    self._browse_cap = cap if self._browse_cap is None else min(cap, self._browse_cap)
                if re.search(r"\b(?:spicy|teekha|tikha)\b", answer) and not re.search(
                    r"\b(?:no|not|less|avoid|without)\s+(?:very |too )?spicy\b", answer
                ):
                    changes["min_spice"] = max(3, current.min_spice)
                if re.search(r"\bveg(?:etarian)?\b", answer) and not re.search(
                    r"\bnon[ -]?veg", answer
                ) and current.diet != "jain":
                    changes["diet"] = "veg"
                corrected = dish_request(answer, current)
                if corrected and not avoid:
                    self._units = picker[3] if picker else shown.units if shown else alternative[2]
                    return await self._dish_lookup(corrected.model_copy(update=changes))
                if changes:
                    self._units = picker[3] if picker else shown.units if shown else alternative[2]
                    updated = current.model_copy(update=changes, deep=True)
                    if alternative:
                        self._named, self._missing = named, missing
                        return self._ask_alternative(updated, alternative[1])
                    if picker:
                        previous_pages = picker[2] - {row["restaurant_id"] for row in picker[0]}
                        return await self._restaurants(updated, "more", previous_pages)
                    result = await self._offer([{"restaurant_id": shown.restaurant}], updated)
                    if result.options:
                        return result
                    self._named = True
                    return self._ask_alternative(
                        updated, "No matches on this menu. Check other restaurants with these limits?"
                    )
                if alternative and missing and re.fullmatch(r"₹?[1-9][0-9]{0,4}", answer):
                    cap = int(answer.lstrip("₹")) * 100
                    self._named = True
                    self._missing = missing
                    self._units = alternative[2]
                    if current.max_unit_paise is not None and cap > current.max_unit_paise:
                        return self._ask_alternative(current, "Start a new search to raise your limit. "
                                                     "Show alternatives at the current limit?")
                    return await self._dish_lookup(current.model_copy(
                        update={"dish": missing, "max_unit_paise": cap}, deep=True
                    ))
            if picker:
                rows, filters, omit, self._units = picker
                if answer in NO:
                    return Reply(self._turn, "Cart unchanged.", needs_search=True)
                if mode == "exclude" and len(rows) == 1:
                    self.preferences.excluded.add(rows[0]["restaurant_id"])
                    mode = "more"
                if answer.startswith("i don't like ") or answer.startswith("i don’t like "):
                    answer = "skip " + answer.split(" like ", 1)[1]
                if answer.startswith("skip "):
                    rejected = selected(rows, answer[5:])
                    if rejected:
                        self.preferences.excluded.add(rejected["restaurant_id"])
                        mode = "more"
                if mode and mode != "exclude":
                    cap = min(r["min_price_paise"] for r in rows) if mode == "cheap" else None
                    result = await self._restaurants(filters, mode, omit, ceiling=cap)
                    if result.needs_search and mode in {"different", "cheap"}:
                        self._picker = picker
                        return Reply(self._turn, "No match for that change. Choose a restaurant or ask for more.",
                                     restaurants=tuple(rows), browse=True)
                    return result
                choice = selected(rows, answer)
                if choice:
                    return await self._offer([choice], filters)
                self._picker = picker
                return Reply(self._turn, "Choose a restaurant number, say skip 1 or ask for more.",
                             restaurants=tuple(rows), browse=True)
            if shown and mode:
                self._units = shown.units
                if mode == "exclude":
                    self.preferences.excluded.add(shown.restaurant)
                cap = min(price for _, price in shown.dishes) if mode == "cheap" else None
                return await self._restaurants(shown.filters, mode, set(self.preferences.seen), ceiling=cap)
            if alternative:
                self._named = named
                filters, question, self._units = alternative
                if answer in NO:
                    return Reply(
                        self._turn,
                        "Cart unchanged. What else would you like?",
                        needs_search=True,
                    )
                if answer not in YES:
                    self._missing = missing
                    self._named = named
                    return self._ask_alternative(filters, question)
                # Consent authorizes one fresh read, never selection or checkout.
                args = filters.model_dump(exclude_none=True, exclude_unset=True)
                page = await _read(
                    self._client, "search_restaurants", {**args, "limit": 100}
                )
                if named and len(page["items"]) > 1:
                    return await self._restaurants(filters, "more", set(), items=page["items"])
                eligible = [r for r in page["items"] if r["restaurant_id"] not in self.preferences.excluded]
                return await self._offer(eligible, filters, alternative=True)
            if (shown or swap) and answer in NO:
                return Reply(
                    self._turn, "No changes made to your cart.", needs_search=True
                )
            if cancellation:
                if (
                    cancellation == self._last_order
                    and " ".join(text.casefold().split()) in YES
                ):
                    return await self._order_update(cancel=True)
                return Reply(self._turn, "I did not send a cancellation request.")
            if re.fullmatch(
                r"(?:aur )?kitna (?:time|samay|waqt) lagega|(?:order )?kab (?:aayega|ayega)|"
                r"कितना (?:समय|टाइम) लगेगा|ऑर्डर कब आएगा|eta|"
                r"how (?:much time|long) (?:will it|it (?:will|wale)) take|"
                r"when will (?:it|my order) arrive", answer
            ) or answer in {
                "track order",
                "track my order",
                "where is my order",
                "order status",
                "order kahan hai",
                "order kaha hai",
                "order ka status batao",
                "mera order kahan hai",
            }:
                return await self._order_update()
            if not pending and answer in {
                "cancel order",
                "cancel my order",
                "order cancel karo",
                "mera order cancel karo",
            }:
                return await self._order_update(ask=True)
            if self.group_swap_requested(text):
                expected = pending[1].revision if pending else revision
                if displayed_revision is not None and expected != displayed_revision:
                    expected = None
                if pending:
                    self._cart_limits = self._bounded(pending[1].limits)
                return await self._group_offer(text, expected)
            if pending:
                return await self._answer(pending, text, context)
            if (
                revision is not None
                and answer in {
                    "checkout", "preview order", "place order", "show total",
                    "order kar do", "order karo", "order kr do", "ऑर्डर कर दो",
                    "order", "review order", "please placed order", "please place order",
                    "pay", "place my order", "place the order", "please place my order",
                    "total dikhao", "bill dikhao", "checkout karo",
                }
            ):
                bounds = limits if limits is not None else CheckoutLimits()
                eta = menu[1].max_eta_minutes if menu else None
                if eta is not None and (
                    bounds.max_eta_minutes is None or bounds.max_eta_minutes > eta
                ):
                    bounds = bounds.model_copy(update={"max_eta_minutes": eta})
                return await self._preview(revision, bounds, menu)
            if revision is not None and menu and not swap and answer in NO:
                self._menu, self._revision = menu, revision
                return Reply(self._turn, "Cart unchanged. Review your order when ready.",
                             cart=await _read(self._client, "view_cart", {}))
            if swap:
                result = await choose_swap(self._client, swap, text, **context)
                if result.endswith("?"):
                    if " ".join(text.casefold().split()) in {"yes", "which", "?"}:
                        self._swap = replace(swap, turn=self._turn)
                        self._menu = menu
                        return Reply(self._turn, result)
                    return Reply(self._turn, "No swap made. Please review your cart.")
                if result != "swapped":
                    return Reply(
                        self._turn, "Please review your cart before swapping again."
                    )
                expected = swap.revision + 1
                message = "Dish replaced. Quantity unchanged."
            elif shown:
                result = await select_dish(self._client, shown, text, **context)
                if result.endswith("?"):
                    self._shown = replace(shown, turn=self._turn)
                    return Reply(self._turn, result)
                if result != "added":
                    return Reply(
                        self._turn, "Please check your cart before choosing again."
                    )
                menu = (shown.restaurant, shown.filters)
                self._group_menu = None
                self._cart_limits = self._bounded(limits or CheckoutLimits())
                self._cart_limits = self._bounded(
                    CheckoutLimits(max_eta_minutes=shown.filters.max_eta_minutes, max_total_paise=self._browse_cap)
                )
                expected = shown.revision + 1
                message = "Dish added."
            elif revision is not None and menu:
                restaurant, filters = menu
                if api_key:
                    offer, rows, question, _ = await suggest_swap(
                        self._client,
                        restaurant,
                        filters,
                        text,
                        **self._context(),
                        api_key=api_key,
                        transport=transport,
                    )
                else:
                    offer, rows, question = await swap_prompt(
                        self._client, restaurant, filters, text, **self._context()
                    )
                if offer and offer.revision != revision:
                    return Reply(
                        self._turn, "Your cart changed. Please review it again."
                    )
                self._menu = menu
                self._revision = revision
                self._swap = offer
                return Reply(
                    self._turn,
                    question or "What would you like to change?",
                    _options(rows),
                )
            else:
                return Reply(self._turn, "What would you like to change?")
            cart = await _read(self._client, "view_cart", {})
            if type(cart.get("revision")) is not int or cart["revision"] != expected:
                return Reply(self._turn, "Your cart changed. Please review it again.")
            self._menu = menu
            self._revision = expected
            if swap and self._group_menu and self._group_menu[0] == swap.revision:
                self._group_menu = (expected, menu)
                fresh = await self._preview(expected, limits or CheckoutLimits(), menu)
                return replace(fresh, cart=fresh.cart or cart,
                               message=message + " " + fresh.message)
            return Reply(self._turn, message, cart=cart)
