"""Offline UI regression. Run from repo root with Playwright and Chromium."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, expect, sync_playwright

ASSETS = {
    "/": ("index.html", "text/html"),
    "/ui/app.js": ("app.js", "text/javascript"),
    "/ui/style.css": ("style.css", "text/css"),
    "/ui/bowl.svg": ("bowl.svg", "image/svg+xml"),
}


def check(browser, width, height):
    context = browser.new_context(viewport={"width": width, "height": height},
                                  service_workers="block")
    calls, errors, profiles = [], [], []

    basket = {"items": [{"name": "Kheer", "restaurant_name": "Sample Cafe", "price_paise": 12000,
                          "allergens": ["dairy"], "veg_type": "veg", "spice_level": 0}],
              "counts": [0], "version": 0}

    conflict = [True]
    outage = [True]

    def respond(route):
        req = route.request
        url = urlsplit(req.url)
        path = url.path
        if url.netloc != "localhost":
            errors.append("Unexpected external request")
            return route.abort()
        if path in ASSETS:
            name, mime = ASSETS[path]
            return route.fulfill(path=Path("frontend") / name, content_type=mime)
        calls.append(path)
        if path == "/api/genie/group/host":
            body = req.post_data_json
            if body["action"] == "create":
                return route.fulfill(json={"code": "G"*32})
            if body["action"] == "import" and body["version"] == 2:
                return route.fulfill(json={"added": 2, "requested": 2})
            errors.append("Unexpected host action")
            return route.abort()
        if path == "/api/genie/group/pick":
            body = req.post_data_json
            if body.get("code") != "G"*32:
                errors.append("Missing invitation")
            if body["index"] == 0:
                if conflict and conflict.pop():
                    basket["version"] = basket["counts"][0] = 1
                    return route.fulfill(status=409)
                if body["version"] != basket["version"]:
                    errors.append("Stale group retry")
                    return route.fulfill(status=409)
                basket["counts"][0] += 1
                basket["version"] += 1
            return route.fulfill(json=basket)
        if path == "/api/eval/token":
            profiles.append(req.post_data_json)
            return route.fulfill(json={"token": f"offline-{len(profiles)}"})
        if path == "/api/auth/logout":
            return route.fulfill(status=204)
        if path == "/api/profile" and req.headers.get("authorization") == "Bearer offline-member":
            return route.fulfill(json={"city": "Bengaluru", "diet": "veg", "allergens": [], "budget": 500})
        if path == "/api/cart" and req.headers.get("authorization") == "Bearer offline-member":
            if outage and outage.pop():
                return route.fulfill(status=502)
            return route.fulfill(json={"revision": 7, "quantities": {"D0001": 2},
                                       "names": {"D0001": "Paneer Butter Masala"},
                                       "totals": {"subtotal_paise": 57200}})
        if path == "/api/cart":
            return route.fulfill(json={"quantities": {}})
        if path == "/api/genie/chat":
            data = req.post_data_json
            if data.get("text") in ("Show my cart", "Order from Sweet Corner 85, whatever they recommend"):
                venue = data["text"].startswith("Order from")
                if venue and (data["action"] != "search" or "turn" in data or not data.get("fresh")):
                    errors.append("Venue request stuck in cart editing")
                reply = {"turn": "z"*27, "message": "Menu loaded" if venue else "Cart loaded"}
                return route.fulfill(content_type="text/event-stream",
                                     body="event: reply\ndata: " + json.dumps(reply) + "\n\n")
            if data.get("text") in ("Find a meal", "No"):
                asking = data["text"] == "Find a meal"
                if not asking and data.get("fresh"):
                    errors.append("Allergy reply lost its conversation")
                reply = {"message": "Any allergies?" if asking else "Continuing your search",
                         "needs_search": True, "allergy_question": asking}
                return route.fulfill(content_type="text/event-stream",
                                     body="event: reply\ndata: " + json.dumps(reply) + "\n\n")
            if data.get("text") == "Picks for me":
                if not data.get("stream_text") or data.get("weather_city") != profiles[-1]["city"]:
                    errors.append("Missing weather city or stream request")
                frames = [("weather", {"city": data.get("weather_city"), "hint": "heat", "celsius": 34}),
                          ("delta", {"text": "Choose a"}), ("delta", {"text": " restaurant."}),
                          ("reply", {"message": "Choose a restaurant.", "needs_search": True})]
                return route.fulfill(content_type="text/event-stream", body="".join(
                    f"event: {event}\ndata: {json.dumps(payload)}\n\n" for event, payload in frames))
            if data.get("text","").startswith("mujhe kuch teekha"):
                if "moongfali aur doodh mat daalna" not in data["text"] or data["limits"].get("max_total_paise") != 29999:
                    errors.append("Budget reply lost allergy context or price cap")
                reply = {"message": "Restrictions received", "needs_search": True}
                return route.fulfill(content_type="text/event-stream",
                                     body="event: reply\ndata: " + json.dumps(reply) + "\n\n")
            if data.get("text") == "Quick bite":
                if len(profiles) == 2:
                    return route.fulfill(status=401, json={})
                reply = {"message": "Fresh guest search", "needs_search": True}
                return route.fulfill(content_type="text/event-stream",
                                     body="event: reply\ndata: " + json.dumps(reply) + "\n\n")
            if data.get("text") in {"show restaurants", "1"}:
                if data["text"] == "show restaurants":
                    reply = {"turn": "a"*27, "message": "Which restaurant would you like to explore?",
                             "restaurants": [{"restaurant_id": "R001", "matching_dishes": 3,
                                              "reasons": ["quick"], "restaurant_name": "Sample Cafe", "cuisine": "Desserts",
                                              "restaurant_rating": 4.5, "fastest_eta_minutes": 22,
                                              "min_price_paise": 12000}], "browse": True}
                else:
                    if data.get("votes") != {"R001": 1}:
                        errors.append("Missing ranking feedback")
                    if data.get("turn") != "a"*27 or data.get("action") != "reply":
                        errors.append("Restaurant selection lost its turn")
                    reply = {"turn": "b"*27, "message": "Choose a dish",
                             "options": [{"id": "D0001", "name": "Kheer", "price_paise": 12000,
                                          "eta_minutes": 22, "restaurant_name": "Sample Cafe",
                                          "spice_level": 0}], "browse": True}
                return route.fulfill(content_type="text/event-stream",
                                     body="event: reply\ndata: " + json.dumps(reply) + "\n\n")
            if data.get("language") != "en" or data.get("fresh") is not True:
                errors.append("Expected fresh English search after language switch")
            if data.get("text") != "Something spicy under ₹300.":
                errors.append("Unexpected chat request")
            if data.get("filters", {}).get("max_unit_paise") != 29999:
                errors.append("Strict search boundary lost")
            if data.get("limits", {}).get("max_total_paise") != 29999:
                errors.append("Budget changed")
            reply = {"message": "Offline reply received", "needs_search": True}
            return route.fulfill(content_type="text/event-stream",
                                 body="event: reply\ndata: " + json.dumps(reply) + "\n\n")
        errors.append("Unexpected request " + path)
        return route.abort()

    context.route("**/*", respond)
    page = context.new_page()
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(5000)
    # Simulate speech callbacks without using a microphone or external provider.
    page.add_init_script("""
      window.SpeechRecognition=class {
        start(){this.onresult({results:[[{transcript:'yes'}]]})}
        abort(){}
      };
      window.SpeechSynthesisUtterance=class {constructor(text){this.text=text}};
      Object.defineProperty(window,'speechSynthesis',{value:{
        speak(s){window.spoken=s.text},cancel(){}
      }});
    """)
    page.goto("http://localhost/")
    city = page.get_by_role("button", name="Change delivery city, currently Bengaluru")
    expect(city).to_be_in_viewport()
    city.click()
    expect(page.locator("#cities")).to_be_focused()
    page.keyboard.press("Escape")
    page.locator("#demoInfo").click()
    expect(page.locator("#demoDetails")).to_contain_text("No payment")
    page.locator("#closeDemo").click()
    expect(page.locator("#demoInfo")).to_be_focused()
    box = page.get_by_role("textbox", name="Message Genie")
    send = page.get_by_role("button", name="Send message")
    for text, expected in [
        ("Who made you?", "Neeraj Kumar built Twiggy Genie."),
        ("Who's your developer?", "Neeraj Kumar built Twiggy Genie."),
        ("Bhai tumhe kisne banaya hai?", "Neeraj Kumar ne banaya hai"),
        ("Aapka creator kaun hai?", "Neeraj Kumar ne banaya hai"),
        ("आपको किसने बनाया?", "Neeraj Kumar ने बनाया है"),
        ("Hi", "Hi! What are you craving today?"),
        ("Hi, kaise ho?", "Aap kaise ho?"),
        ("aap kaise ho", "Aap kaise ho?"),
        ("nahi yaar", "jab mann ho bata dena"),
        ("Kuchh nahi", "jab mann ho bata dena"),
        ("Hey, kya kar rahe ho?", "Aaj kya scene hai?"),
        ("I am hungry", "What sounds good right now"),
        ("Mujhe bhook lagi hai", "Kuch teekha, halka ya meetha"),
        ("नमस्ते", "नमस्ते! आज आपका क्या खाने का मन है?"),
        ("मुझे भूख लगी है", "कुछ तीखा, हल्का या मीठा खाना चाहेंगे?"),
        ("मुझे कुछ अच्छा खाने का मन है।", "कुछ तीखा, हल्का या मीठा खाना चाहेंगे?"),
        ("Namaste", "Namaste! Aaj kya khane ka mann hai?"),
    ]:
        box.fill(text)
        send.click()
        expect(page.get_by_role("log")).to_contain_text(expected)
    page.locator("#voice").click()
    page.locator("#readBack").click()
    if not page.evaluate("Boolean(window.spoken)"):
        errors.append("No speech output")
    page.locator("#record").click()
    expect(box).to_have_value("yes")
    expect(page.locator("#audioBox")).to_be_hidden()
    box.fill("")
    if calls:
        raise AssertionError("Local messages triggered API calls")
    box.fill("Something spicy under ₹300.")
    send.click()
    expect(page.get_by_role("log")).to_contain_text("Offline reply received")
    expect(send).to_be_enabled()
    if calls != ["/api/eval/token", "/api/genie/chat", "/api/cart"]:
        raise AssertionError(calls)
    if width <= 950:
        page.get_by_role("button", name="Show cart").click()
        expect(page.locator("#close")).to_be_focused()
        page.keyboard.press("Escape")
        expect(page.locator("#bag")).to_be_focused()
        expect(page.locator("#panel")).to_be_hidden()
        page.locator("#bag").click()
        expect(page.get_by_text("Your cart is empty")).to_be_visible()
        page.get_by_role("button", name="Close cart").click()
    page.get_by_role("button", name="New search").click()
    expect(page.locator("#welcome")).to_be_visible()
    expect(page.locator("#usual")).to_be_hidden()
    expect(send).to_be_in_viewport()
    box.fill("show restaurants")
    send.click()
    pick = page.get_by_role("button", name="1. Sample Cafe", exact=False)
    expect(pick).to_contain_text("₹120")
    expect(send).to_be_enabled()
    if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
        errors.append("Restaurant card overflow")
    expect(pick).to_contain_text("3 matching dishes")
    like = page.get_by_role("button", name="Like · Sample Cafe")
    like.click()
    expect(like).to_have_attribute("aria-pressed", "true")
    if calls.count("/api/genie/chat") != 2:
        errors.append("Feedback sent an unexpected chat request")
    pick.click()
    expect(page.get_by_role("log")).to_contain_text("Kheer")
    expect(page.locator(".dish-pick").last).to_contain_text("₹120")
    expect(send).to_be_enabled()
    before = len(calls)
    box.fill("Who developed Twiggy Genie?")
    send.click()
    expect(page.locator("#log .bubble").last).to_have_text("Neeraj Kumar built Twiggy Genie.")
    if before != len(calls):
        errors.append("Creator question made an API request")
    page.get_by_role("button", name="Group basket", exact=True).click()
    expect(page.locator("#shareUrl")).to_have_value("http://localhost/#group=" + "G"*32)
    guest = context.new_page()
    guest.set_default_timeout(5000)
    guest.goto(page.locator("#shareUrl").input_value())
    expect(guest.locator("#merge")).to_be_hidden()
    expect(guest.locator("#picks")).to_contain_text("dairy")
    guest.locator("#picks button").click()
    expect(guest.locator("#groupStatus")).to_contain_text("Synced and added once. 2 / 12")
    guest.close()
    page.locator("#refreshGroup").click()
    expect(page.locator("#merge")).to_be_enabled()
    page.locator("#merge").click()
    expect(page.get_by_role("log")).to_contain_text("2 of 2 servings added")
    expect(send).to_be_enabled()
    if calls.count("/api/genie/chat") != 3:
        errors.append("Unexpected chat call count")
    page.get_by_role("button", name="New search").click()
    if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
        errors.append("Horizontal overflow")
    clear = page.get_by_role("button", name="Clear restaurant feedback")
    clear.click()
    expect(clear).to_be_hidden()
    page.locator("#prefs").click()
    page.locator("#diets").select_option("nonveg")
    page.get_by_role("checkbox", name="peanut", exact=True).check()
    page.locator("#budget").fill("350")
    page.locator("#save").click()
    quick = page.get_by_role("button", name="Quick bite", exact=True)
    quick.click()
    expect(page.get_by_role("log")).to_contain_text("Guest session ended")
    expect(send).to_be_enabled()
    if len(profiles) != 2 or calls.count("/api/genie/chat") != 4:
        errors.append("Unexpected automatic replay")
    quick.click()
    expect(page.get_by_role("log")).to_contain_text("Fresh guest search")
    if len(profiles) != 3 or profiles[-1] != profiles[-2] or profiles[-1]["allergens"] != ["peanut"]:
        errors.append("Guest preferences lost after expiry")
    page.get_by_role("button", name="New search").click()
    before = calls.count("/api/genie/chat")
    for message in ("mujhe kuch teekha", "moongfali aur doodh mat daalna", "300"):
        box.fill(message)
        send.click()
    expect(page.get_by_role("log")).to_contain_text("Restrictions received")
    expect(send).to_be_enabled()
    if calls.count("/api/genie/chat") != before + 1:
        errors.append("Unexpected model requests while waiting for budget")
    page.get_by_role("button", name="New search").click()
    for message, expected in (("Find a meal", "Any allergies?"), ("No", "Continuing your search")):
        box.fill(message)
        send.click()
        expect(page.get_by_role("log")).to_contain_text(expected)
        expect(send).to_be_enabled()
    page.get_by_role("button", name="New search").click()
    page.locator('[data-idea="Picks for me"]').click()
    expect(page.locator(".weather-note")).to_contain_text("34 °C")
    expect(send).to_be_enabled()
    expect(page.locator("#log .bubble:not(.mine)")).to_have_count(1)
    for message, expected in (("Switch to Hindi.", "हिंदी में जवाब"),
                              ("Hinglish mein bolo.", "Hinglish mein jawab"),
                              ("Please reply in English.", "reply in English")):
        box.fill(message)
        send.click()
        expect(page.get_by_role("log")).to_contain_text(expected)
    page.evaluate("sessionStorage.setItem('twiggy.member', 'offline-member')")
    page.reload()
    expect(page.locator("#user")).to_have_text("Account")
    expect(page.locator("#contents")).to_contain_text("2 × Paneer Butter Masala")
    expect(page.locator("#budgetWarning")).to_contain_text("₹72 over your saved budget")
    expect(page.locator("#contents")).not_to_contain_text("D0001")
    expect(page.locator("#contents .cart-actions button")).to_have_count(4)
    expect(page.locator("#checkout")).to_be_enabled()
    for text, expected in (("Show my cart", "Cart loaded"),
                           ("Order from Sweet Corner 85, whatever they recommend", "Menu loaded")):
        box.fill(text)
        send.click()
        expect(page.get_by_role("log")).to_contain_text(expected)
        expect(send).to_be_enabled()
    expect(page.locator("#contents")).to_contain_text("Paneer Butter Masala")
    if errors:
        raise AssertionError(errors)
    context.close()
    print(f"PASS {width}x{height} chat, search, reset and layout")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Error as exc:
            if "Executable doesn't exist" not in str(exc):
                raise
            browser = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            for size in [(320, 568), (360, 640), (390, 844), (1366, 768)]:
                check(browser, *size)
        finally:
            browser.close()
