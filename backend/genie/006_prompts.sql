-- A single current prompt per authenticated session and conversation.
CREATE TABLE commerce.genie_prompts (
    session_digest BYTEA NOT NULL REFERENCES commerce.sessions(token_digest) ON DELETE CASCADE,
    conversation_id UUID NOT NULL,
    generation BIGINT NOT NULL DEFAULT 1 CHECK (generation > 0),
    prompt_digest BYTEA CHECK (octet_length(prompt_digest) = 32),
    expires_at TIMESTAMPTZ,
    PRIMARY KEY (session_digest, conversation_id),
    CHECK ((prompt_digest IS NULL) = (expires_at IS NULL))
);
REVOKE ALL ON commerce.genie_prompts FROM PUBLIC;
ALTER TABLE commerce.genie_prompts ENABLE ROW LEVEL SECURITY;
CREATE POLICY active_genie_session ON commerce.genie_prompts FOR ALL TO commerce_api
    USING (
        session_digest = decode(NULLIF(current_setting('twiggy.session_hex', true), ''), 'hex')
        AND EXISTS (
            SELECT 1 FROM commerce.sessions s
            WHERE s.token_digest = genie_prompts.session_digest
              AND s.user_id = NULLIF(current_setting('twiggy.user_id', true), '')::uuid
              AND s.revoked_at IS NULL AND s.expires_at > clock_timestamp()
        )
    );
GRANT SELECT, INSERT, UPDATE (generation, prompt_digest, expires_at)
    ON commerce.genie_prompts TO commerce_api;
