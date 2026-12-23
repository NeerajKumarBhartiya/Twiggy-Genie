-- A new preview replaces the previous digest, invalidating its second step.
ALTER TABLE commerce.order_previews
    ADD COLUMN challenge_for BYTEA CHECK (octet_length(challenge_for) = 32),
    ADD COLUMN challenge_digest BYTEA CHECK (octet_length(challenge_digest) = 32);
GRANT UPDATE (challenge_for, challenge_digest) ON commerce.order_previews TO commerce_api;

CREATE TABLE commerce.orders (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES commerce.users(id),
    cart_revision BIGINT NOT NULL CHECK (cart_revision >= 0),
    confirmation_digest BYTEA NOT NULL UNIQUE CHECK (octet_length(confirmation_digest) = 32),
    quote JSONB NOT NULL CHECK (jsonb_typeof(quote) = 'object'),
    delivery_address JSONB NOT NULL CHECK (jsonb_typeof(delivery_address) = 'object'),
    placed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    status TEXT NOT NULL DEFAULT 'PLACED' CHECK (
        status IN ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED','CANCELLED')
    ),
    UNIQUE (user_id, cart_revision)
);
ALTER TABLE commerce.orders ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON commerce.orders FROM PUBLIC;
GRANT SELECT ON commerce.orders TO commerce_api;
GRANT INSERT (id,user_id,cart_revision,confirmation_digest,quote,delivery_address)
    ON commerce.orders TO commerce_api;
CREATE POLICY own_orders ON commerce.orders TO commerce_api
    USING (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid);
