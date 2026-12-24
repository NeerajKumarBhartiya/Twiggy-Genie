import unittest

from pydantic import ValidationError

from backend.commerce.cart import (
    CartEdit,
    CartViolation,
    CatalogueItem,
    apply_edit,
    quote_cart,
)
from backend.commerce.models import ALLERGENS, UserProfile


class CartRules(unittest.TestCase):
    def setUp(self):
        self.profile = UserProfile(
            city="Delhi",
            diet="jain",
            allergens=["peanut"],
            budget=500,
            address="Test",
            latitude=28.6,
            longitude=77.2,
        )
        self.item = CatalogueItem(
            dish_id="D0001",
            city="Delhi",
            is_open=True,
            veg_type="veg",
            jain_friendly=True,
            allergens=[],
            price_paise=25000,
        )
        self.cart = {"D0001": 2}

    def quote(self, fees=0, **changes):
        item = CatalogueItem.model_validate(self.item.model_dump() | changes)
        return quote_cart(self.cart, {"D0001": item}, self.profile, fees_paise=fees)

    def test_swap_preserves_quantity(self):
        edit = CartEdit(action="swap", dish_id="D0001", replacement_id="D0002")
        before = {"D0001": 3, "D0003": 2}
        self.assertEqual(apply_edit(before, edit), {"D0002": 3, "D0003": 2})
        self.assertEqual(before, {"D0001": 3, "D0003": 2})
        with self.assertRaisesRegex(CartViolation, "item_not_in_cart"):
            apply_edit({}, edit)
        with self.assertRaisesRegex(CartViolation, "replacement_already_in_cart"):
            apply_edit({"D0001": 3, "D0002": 1}, edit)

    def test_swap_contract(self):
        valid = {"action": "swap", "dish_id": "D0001", "replacement_id": "D0002"}
        for change in (
            {"quantity": 1},
            {"dish_id": None},
            {"replacement_id": None},
            {"replacement_id": "D0001"},
            {"replacement_id": "bad"},
            {"action": "remove"},
            {"action": "add", "quantity": 1},
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                CartEdit.model_validate(valid | change)

    def test_edits(self):
        for action, expected in (("add", 5), ("set", 3)):
            edit = CartEdit(action=action, dish_id="D0001", quantity=3)
            self.assertEqual(apply_edit(self.cart, edit), {"D0001": expected})
        self.assertEqual(
            apply_edit(self.cart, CartEdit(action="remove", dish_id="D0001")), {}
        )
        self.assertEqual(apply_edit(self.cart, CartEdit(action="clear")), {})
        self.assertEqual(self.cart, {"D0001": 2})

    def test_edit_contract(self):
        valid = {"action": "add", "dish_id": "D0001", "quantity": 1}
        for field in ("user_id", "price_paise", "fees_paise", "diet", "is_open"):
            with self.assertRaises(ValidationError):
                CartEdit.model_validate(valid | {field: 1})
        for value in (False, True, 0, -1, 100, "2", 1.5, None):
            with self.assertRaises(ValidationError):
                CartEdit.model_validate(valid | {"quantity": value})
        for change in (
            {"dish_id": "D1"},
            {"action": "clear"},
            {"action": "remove"},
            {"dish_id": None},
        ):
            with self.assertRaises(ValidationError):
                CartEdit.model_validate(valid | change)

    def test_rejected_edits(self):
        with self.assertRaisesRegex(CartViolation, "quantity_limit"):
            apply_edit(self.cart, CartEdit(action="add", dish_id="D0001", quantity=98))
        with self.assertRaisesRegex(CartViolation, "item_not_in_cart"):
            apply_edit(self.cart, CartEdit(action="remove", dish_id="D0002"))
        self.assertEqual(self.cart, {"D0001": 2})

    def test_allergens(self):
        for allergen in ALLERGENS:
            self.profile.allergens = [allergen]
            with self.assertRaisesRegex(CartViolation, "allergen_conflict"):
                self.quote(allergens=[allergen])

    def test_diets(self):
        for diet, allowed in {
            "jain": set(),
            "veg": {"veg"},
            "eggetarian": {"veg", "egg"},
            "nonveg": {"veg", "egg", "nonveg"},
        }.items():
            self.profile.diet = diet
            for kind in ("veg", "egg", "nonveg"):
                if kind in allowed:
                    self.quote(veg_type=kind, jain_friendly=False)
                else:
                    with self.assertRaisesRegex(CartViolation, "diet_conflict"):
                        self.quote(veg_type=kind, jain_friendly=False)

    def test_availability(self):
        for change, reason in (
            ({"city": "Pune"}, "wrong_city"),
            ({"is_open": False}, "restaurant_closed"),
            ({"dish_id": "D0002"}, "unknown_dish"),
        ):
            with self.assertRaisesRegex(CartViolation, reason):
                self.quote(**change)

    def test_recheck_existing_lines(self):
        self.cart["D0002"] = 1
        other = self.item.model_copy(
            update={"dish_id": "D0002", "allergens": ["peanut"]}
        )
        with self.assertRaisesRegex(CartViolation, "allergen_conflict"):
            quote_cart(
                self.cart,
                {"D0001": self.item, "D0002": other},
                self.profile,
                fees_paise=0,
            )

    def test_money(self):
        self.assertEqual(self.quote().total_paise, 50000)
        self.assertFalse(self.quote().over_budget)
        self.assertTrue(self.quote(1).over_budget)
        self.cart["D0001"] = 8
        self.assertFalse(self.quote().requires_extra_confirmation)
        self.assertTrue(self.quote(1).requires_extra_confirmation)
        for fees in (-1, True, 0.1):
            with self.assertRaisesRegex(CartViolation, "invalid_fees"):
                self.quote(fees)

    def test_empty(self):
        self.cart.clear()
        self.assertEqual(self.quote().total_paise, 0)
        with self.assertRaises(CartViolation):
            self.quote(1)
