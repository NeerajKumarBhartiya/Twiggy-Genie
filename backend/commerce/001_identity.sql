-- Apply once in a transaction as migration owner; catalogue is unchanged.
CREATE SCHEMA commerce;
REVOKE ALL ON SCHEMA commerce FROM PUBLIC;
CREATE TABLE commerce.users (
    id UUID PRIMARY KEY,
    email TEXT UNIQUE,
    password_hash TEXT,
    is_evaluation BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((is_evaluation AND email IS NULL AND password_hash IS NULL)
        OR (NOT is_evaluation AND email IS NOT NULL AND password_hash IS NOT NULL
            AND email = lower(trim(email)) AND length(email) BETWEEN 3 AND 254
            AND password_hash LIKE '$argon2id$%'))
);
CREATE TABLE commerce.profiles (
    user_id UUID PRIMARY KEY REFERENCES commerce.users(id) ON DELETE CASCADE,
    city TEXT NOT NULL CHECK (city IN ('Bengaluru','Mumbai','Delhi','Hyderabad','Chennai','Pune')),
    address TEXT NOT NULL CHECK (length(trim(address)) BETWEEN 1 AND 500),
    latitude DOUBLE PRECISION NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude DOUBLE PRECISION NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    diet TEXT NOT NULL CHECK (diet IN ('veg','jain','eggetarian','nonveg')),
    budget_paise INTEGER NOT NULL CHECK (budget_paise BETWEEN 100 AND 100000000),
    location_is_simulated BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE commerce.profile_allergens (
    user_id UUID NOT NULL REFERENCES commerce.profiles(user_id) ON DELETE CASCADE,
    allergen TEXT NOT NULL CHECK (allergen IN ('dairy','egg','gluten','peanut','shellfish','soy','tree_nut')),
    PRIMARY KEY (user_id, allergen)
);
CREATE TABLE commerce.sessions (
    token_digest BYTEA PRIMARY KEY CHECK (octet_length(token_digest) = 32),
    user_id UUID NOT NULL REFERENCES commerce.users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at > created_at),
    revoked_at TIMESTAMPTZ CHECK (revoked_at >= created_at)
);
CREATE INDEX sessions_user_id ON commerce.sessions(user_id);
CREATE INDEX sessions_expiry ON commerce.sessions(expires_at);
REVOKE ALL ON ALL TABLES IN SCHEMA commerce FROM PUBLIC;

-- One reusable counter per scope and client, with a separate global counter.
CREATE TABLE commerce.auth_limits (
    scope TEXT NOT NULL CHECK (scope IN ('global','password','evaluation')),
    client_key BYTEA NOT NULL CHECK (octet_length(client_key)=32),
    minute_id BIGINT NOT NULL,
    hits INTEGER NOT NULL CHECK (hits BETWEEN 1 AND 240),
    PRIMARY KEY (scope,client_key)
);
CREATE INDEX auth_limits_age ON commerce.auth_limits(minute_id);
REVOKE ALL ON commerce.auth_limits FROM PUBLIC;

-- Run SELECT * FROM commerce.cleanup_identity() from a maintenance job.
-- Each invocation processes at most 500 rows per category. No API grant.
CREATE FUNCTION commerce.cleanup_identity()
RETURNS TABLE (sessions_removed integer, evaluators_removed integer, counters_removed integer)
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $$
DECLARE
    cutoff timestamptz := statement_timestamp() - interval '24 hours';
BEGIN
    WITH expired AS (
        SELECT token_digest FROM commerce.sessions
        WHERE expires_at <= cutoff OR revoked_at <= cutoff
        ORDER BY expires_at, token_digest LIMIT 500 FOR UPDATE SKIP LOCKED
    )
    DELETE FROM commerce.sessions s USING expired e
    WHERE s.token_digest = e.token_digest;
    GET DIAGNOSTICS sessions_removed = ROW_COUNT;

    evaluators_removed := 0;
    -- Fail closed on new user relationships until commerce retention is reviewed.
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE contype = 'f' AND confrelid = 'commerce.users'::regclass
          AND conrelid NOT IN ('commerce.profiles'::regclass, 'commerce.sessions'::regclass)
    ) THEN
        WITH inactive AS (
            SELECT u.id FROM commerce.users u
            WHERE u.is_evaluation AND u.created_at <= cutoff
              AND NOT EXISTS (SELECT 1 FROM commerce.sessions s WHERE s.user_id = u.id)
            ORDER BY u.created_at, u.id LIMIT 500 FOR UPDATE OF u SKIP LOCKED
        )
        DELETE FROM commerce.users u USING inactive i WHERE u.id = i.id;
        GET DIAGNOSTICS evaluators_removed = ROW_COUNT;
    END IF;

    WITH stale AS (
        SELECT scope, client_key FROM commerce.auth_limits
        WHERE minute_id < floor(extract(epoch FROM cutoff)/60)::bigint
        ORDER BY minute_id, scope, client_key LIMIT 500 FOR UPDATE SKIP LOCKED
    )
    DELETE FROM commerce.auth_limits a USING stale s
    WHERE a.scope = s.scope AND a.client_key = s.client_key;
    GET DIAGNOSTICS counters_removed = ROW_COUNT;
    RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION commerce.cleanup_identity() FROM PUBLIC;

-- Profile access defaults to denial until role policies are installed.
-- Migration owner retains access for maintenance and schema verification.
ALTER TABLE commerce.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE commerce.profile_allergens ENABLE ROW LEVEL SECURITY;
