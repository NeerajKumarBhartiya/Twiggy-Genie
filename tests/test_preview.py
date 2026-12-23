import unittest

from pydantic import ValidationError

from backend.commerce.cart import CartViolation
from backend.commerce.models import UserProfile
from backend.commerce.preview import CheckoutItem, CheckoutLimits, build_quote


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.profile = UserProfile(
            city="Delhi",
            address="Test",
            latitude=28.0,
            longitude=77.0,
            diet="jain",
            allergens=["peanut"],
            budget=300,
        )
        self.item = CheckoutItem(
            dish_id="D0001",
            name="Rice",
            city="Delhi",
            is_open=True,
            veg_type="veg",
            jain_friendly=True,
            allergens=[],
            price_paise=15000,
            restaurant_id="R001",
            restaurant_name="Kitchen",
            lat=28.0,
            lng=77.0,
            prep_minutes=12,
        )
        self.items = {"D0001": self.item}
        self.cart = {"D0001": 2}

    def quote(self, fees=0, **limits):
        return build_quote(
            self.cart,
            self.items,
            self.profile,
            revision=7,
            limits=CheckoutLimits(**limits),
            fees_paise=fees,
        )

    def another(self, **changes):
        self.items["D0002"] = self.item.model_copy(
            update={"dish_id": "D0002", **changes}
        )
        self.cart["D0002"] = 1

    def test_breakdown(self):
        quote = self.quote()
        self.assertEqual(quote.revision, 7)
        self.assertEqual(quote.deliveries[0].items[0].line_paise, 30000)
        self.assertEqual(quote.totals.total_paise, 30000)
        self.assertFalse(quote.totals.over_budget)
        self.assertEqual(quote.eta_minutes, 12)

    def test_total_cap_includes_fees(self):
        self.assertEqual(self.quote(1, max_total_paise=30001).totals.total_paise, 30001)
        with self.assertRaisesRegex(CartViolation, "total_limit_exceeded"):
            self.quote(1, max_total_paise=30000)
        self.assertTrue(self.quote(1).totals.over_budget)

    def test_high_value(self):
        self.cart["D0001"] = 10
        self.items["D0001"] = self.item.model_copy(update={"price_paise": 20000})
        self.assertFalse(self.quote().totals.requires_extra_confirmation)
        self.assertTrue(self.quote(1).totals.requires_extra_confirmation)

    def test_kitchen(self):
        self.another(prep_minutes=16)
        quote = self.quote(max_eta_minutes=16)
        self.assertEqual(len(quote.deliveries), 1)
        self.assertEqual(quote.eta_minutes, 16)
        self.assertEqual(quote.deliveries[0].subtotal_paise, 45000)
        with self.assertRaisesRegex(CartViolation, "eta_limit_exceeded"):
            self.quote(max_eta_minutes=15)

    def test_two_restaurants(self):
        self.another(restaurant_id="R002", restaurant_name="Cafe", lat=28.01)
        quote = self.quote()
        self.assertEqual([d.eta_minutes for d in quote.deliveries], [12, 16])
        self.assertEqual(quote.eta_minutes, 16)
        self.assertEqual(sum(d.subtotal_paise for d in quote.deliveries), 45000)
        self.cart = dict(reversed(self.cart.items()))
        self.assertEqual(quote, self.quote())

    def test_inconsistent_data(self):
        self.another(lat=28.1)
        with self.assertRaisesRegex(CartViolation, "inconsistent_restaurant"):
            self.quote()

    def test_revalidation(self):
        for changes, reason in [
            ({"allergens": ["peanut"]}, "allergen_conflict"),
            ({"is_open": False}, "restaurant_closed"),
            ({"jain_friendly": False}, "diet_conflict"),
            ({"city": "Pune"}, "wrong_city"),
        ]:
            self.another(**changes)
            with self.assertRaisesRegex(CartViolation, reason):
                self.quote()

    def test_empty_or_missing(self):
        self.items.clear()
        with self.assertRaisesRegex(CartViolation, "unknown_dish"):
            self.quote()
        self.cart.clear()
        with self.assertRaisesRegex(CartViolation, "empty_cart"):
            self.quote()

    def test_invalid_limits(self):
        for data in (
            {"max_total_paise": True},
            {"max_total_paise": -1},
            {"max_eta_minutes": 1.5},
            {"fees_paise": 0},
            {"user_id": "other"},
        ):
            with self.assertRaises(ValidationError):
                CheckoutLimits(**data)
