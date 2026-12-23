-- Role commerce_api must be provisioned separately by the database administrator.
GRANT CONNECT ON DATABASE twiggy TO commerce_api;
GRANT USAGE ON SCHEMA commerce TO commerce_api;
GRANT SELECT, INSERT ON commerce.users TO commerce_api;
GRANT SELECT, INSERT, UPDATE ON commerce.profiles TO commerce_api;
GRANT SELECT, INSERT, DELETE ON commerce.profile_allergens TO commerce_api;
GRANT SELECT, INSERT ON commerce.sessions TO commerce_api;
GRANT UPDATE (revoked_at) ON commerce.sessions TO commerce_api;
GRANT SELECT, INSERT, UPDATE (minute_id,hits) ON commerce.auth_limits TO commerce_api;

-- Context comes from the server, never from a caller-supplied profile ID.
CREATE POLICY own_profile ON commerce.profiles FOR ALL TO commerce_api
    USING (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid);
CREATE POLICY own_allergens ON commerce.profile_allergens FOR ALL TO commerce_api
    USING (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid);
