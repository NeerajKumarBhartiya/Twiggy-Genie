-- Cart validation reads only the catalogue fields required for eligibility and pricing.
GRANT USAGE ON SCHEMA catalogue TO commerce_api;
GRANT SELECT (id, city, is_open) ON catalogue.restaurants TO commerce_api;
GRANT SELECT (id, restaurant_id, veg_type, jain_friendly, price_paise)
    ON catalogue.dishes TO commerce_api;
GRANT SELECT (dish_id, allergen) ON catalogue.dish_allergens TO commerce_api;
