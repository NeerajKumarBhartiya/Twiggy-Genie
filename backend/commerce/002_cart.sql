-- One active cart per account. Lock its row before changing items.
CREATE TABLE commerce.carts (
    user_id UUID PRIMARY KEY REFERENCES commerce.users(id) ON DELETE CASCADE,
    revision BIGINT NOT NULL DEFAULT 0 CHECK (revision >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Resolve prices and eligibility from the current catalogue.
CREATE TABLE commerce.cart_items (
    user_id UUID NOT NULL REFERENCES commerce.carts(user_id) ON DELETE CASCADE,
    dish_id TEXT NOT NULL REFERENCES catalogue.dishes(id),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 99),
    PRIMARY KEY (user_id, dish_id)
);

REVOKE ALL ON commerce.carts, commerce.cart_items FROM PUBLIC;
ALTER TABLE commerce.carts ENABLE ROW LEVEL SECURITY;
ALTER TABLE commerce.cart_items ENABLE ROW LEVEL SECURITY;

GRANT SELECT, INSERT ON commerce.carts TO commerce_api;
GRANT UPDATE (revision, updated_at) ON commerce.carts TO commerce_api;
GRANT SELECT, INSERT, DELETE ON commerce.cart_items TO commerce_api;
GRANT UPDATE (quantity) ON commerce.cart_items TO commerce_api;

CREATE POLICY own_cart ON commerce.carts TO commerce_api
    USING (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid);
CREATE POLICY own_items ON commerce.cart_items TO commerce_api
    USING (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid);
