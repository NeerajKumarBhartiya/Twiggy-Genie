-- One replaceable preview per account. Raw confirmation IDs never enter the table.
CREATE TABLE commerce.order_previews (
    user_id UUID PRIMARY KEY REFERENCES commerce.carts(user_id) ON DELETE CASCADE,
    confirmation_digest BYTEA NOT NULL UNIQUE CHECK (octet_length(confirmation_digest) = 32),
    session_digest BYTEA NOT NULL CHECK (octet_length(session_digest) = 32),
    snapshot_digest BYTEA NOT NULL CHECK (octet_length(snapshot_digest) = 32),
    limits JSONB NOT NULL CHECK (jsonb_typeof(limits) = 'object'),
    expires_at TIMESTAMPTZ NOT NULL
);
ALTER TABLE commerce.order_previews ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON commerce.order_previews FROM PUBLIC;
GRANT SELECT, INSERT, DELETE ON commerce.order_previews TO commerce_api;
GRANT UPDATE (confirmation_digest, session_digest, snapshot_digest, limits, expires_at)
    ON commerce.order_previews TO commerce_api;
CREATE POLICY own_preview ON commerce.order_previews TO commerce_api
    USING (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid);

GRANT SELECT (name, prep_minutes) ON catalogue.dishes TO commerce_api;
GRANT SELECT (name, lat, lng) ON catalogue.restaurants TO commerce_api;
