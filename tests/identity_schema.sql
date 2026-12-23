-- All tests run in a disposable database; transaction rolled back.
BEGIN;
INSERT INTO commerce.users(id,is_evaluation) VALUES ('00000000-0000-0000-0000-000000000001',true), ('00000000-0000-0000-0000-000000000002',true);
INSERT INTO commerce.profiles(user_id,city,address,latitude,longitude,diet,budget_paise,location_is_simulated) VALUES
('00000000-0000-0000-0000-000000000001','Bengaluru','Synthetic test address',12.97,77.59,'jain',50000,true),
('00000000-0000-0000-0000-000000000002','Delhi','Synthetic test address',28.61,77.20,'veg',10000,true);
INSERT INTO commerce.profile_allergens VALUES ('00000000-0000-0000-0000-000000000001','peanut');
INSERT INTO commerce.sessions(token_digest,user_id,expires_at) VALUES (decode(repeat('11',32),'hex'),'00000000-0000-0000-0000-000000000001',now()+interval '1 hour');
DO $$
BEGIN
    IF (SELECT count(*) FROM commerce.profiles) <> 2 THEN RAISE EXCEPTION 'Incorrect profile count'; END IF;
    IF EXISTS (SELECT 1 FROM commerce.profile_allergens WHERE user_id='00000000-0000-0000-0000-000000000002') THEN RAISE EXCEPTION 'Allergen ownership mismatch'; END IF;
    BEGIN
        UPDATE commerce.profiles SET budget_paise=-1;
        RAISE EXCEPTION 'Negative budget accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        UPDATE commerce.profiles SET diet='unknown';
        RAISE EXCEPTION 'Invalid diet accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO commerce.profile_allergens VALUES ('00000000-0000-0000-0000-000000000001','peanut');
        RAISE EXCEPTION 'Duplicate allergen accepted';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    BEGIN
        INSERT INTO commerce.profile_allergens VALUES ('00000000-0000-0000-0000-000000000001','unknown');
        RAISE EXCEPTION 'Unknown allergen accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO commerce.sessions(token_digest,user_id,expires_at) VALUES (decode('11','hex'),'00000000-0000-0000-0000-000000000001',now()+interval '1 hour');
        RAISE EXCEPTION 'Invalid token digest accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO commerce.sessions(token_digest,user_id,expires_at) VALUES (decode(repeat('22',32),'hex'),'00000000-0000-0000-0000-000000000001',now()-interval '1 hour');
        RAISE EXCEPTION 'Invalid session times accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO commerce.users(id,email,password_hash) VALUES ('00000000-0000-0000-0000-000000000003','test@example.invalid','plain-password');
        RAISE EXCEPTION 'Plain password accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO commerce.users(id,email,is_evaluation) VALUES ('00000000-0000-0000-0000-000000000003','test@example.invalid',true);
        RAISE EXCEPTION 'Evaluation credential accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
    DELETE FROM commerce.users WHERE id='00000000-0000-0000-0000-000000000001';
    IF EXISTS(SELECT 1 FROM commerce.sessions) OR EXISTS(SELECT 1 FROM commerce.profile_allergens) OR (SELECT count(*) FROM commerce.profiles)<>1 THEN RAISE EXCEPTION 'Cascade mismatch'; END IF;
END $$;
CREATE ROLE tg_profile_probe NOLOGIN;
DO $$ BEGIN
    IF has_schema_privilege('tg_profile_probe','commerce','USAGE') THEN RAISE EXCEPTION 'PUBLIC schema access'; END IF;
END $$;
-- Test maintenance inside the same rolled-back fixture transaction.
DO $$
DECLARE
    old_eval uuid := gen_random_uuid();
    active_eval uuid := gen_random_uuid();
    regular uuid := gen_random_uuid();
    recent_eval uuid := gen_random_uuid();
    result record;
BEGIN
    IF has_function_privilege('tg_profile_probe','commerce.cleanup_identity()','EXECUTE')
    THEN RAISE EXCEPTION 'Public maintenance permission'; END IF;
    INSERT INTO commerce.users(id,is_evaluation,created_at) VALUES
        (old_eval,true,now()-interval '4 days'),
        (active_eval,true,now()-interval '4 days'),
        (recent_eval,true,now()-interval '4 days');
    INSERT INTO commerce.users(id,email,password_hash,created_at)
    VALUES (regular,'fixture@example.invalid','$argon2id$fixture',now()-interval '4 days');
    INSERT INTO commerce.profiles(user_id,city,address,latitude,longitude,diet,budget_paise,location_is_simulated)
    VALUES (old_eval,'Delhi','Test',28.6,77.2,'veg',50000,true);
    INSERT INTO commerce.profile_allergens VALUES (old_eval,'soy');
    INSERT INTO commerce.sessions(token_digest,user_id,created_at,expires_at,revoked_at) VALUES
        (decode(repeat('31',32),'hex'),old_eval,now()-interval '3 days',now()-interval '2 days',NULL),
        (decode(repeat('32',32),'hex'),active_eval,now()-interval '1 minute',now()+interval '1 hour',NULL),
        (decode(repeat('33',32),'hex'),regular,now()-interval '3 days',now()+interval '1 hour',now()-interval '2 days'),
        (decode(repeat('34',32),'hex'),recent_eval,now()-interval '2 hours',now()-interval '1 hour',NULL);
    INSERT INTO commerce.auth_limits VALUES
        ('evaluation',decode(repeat('41',32),'hex'),0,1),
        ('password',decode(repeat('42',32),'hex'),floor(extract(epoch FROM now())/60)::bigint,1);
    SELECT * INTO STRICT result FROM commerce.cleanup_identity();
    IF (result.sessions_removed,result.evaluators_removed,result.counters_removed) <> (2,1,1)
    THEN RAISE EXCEPTION 'Cleanup counts mismatch'; END IF;
    IF EXISTS (SELECT FROM commerce.users WHERE id=old_eval)
       OR EXISTS (SELECT FROM commerce.profile_allergens WHERE user_id=old_eval)
       OR (SELECT count(*) FROM commerce.users WHERE id IN (regular,active_eval,recent_eval)) <> 3
       OR (SELECT count(*) FROM commerce.sessions WHERE user_id IN (active_eval,recent_eval)) <> 2
       OR NOT EXISTS (SELECT FROM commerce.auth_limits WHERE scope='password')
    THEN RAISE EXCEPTION 'Cleanup retention mismatch'; END IF;
    SELECT * INTO STRICT result FROM commerce.cleanup_identity();
    IF (result.sessions_removed,result.evaluators_removed,result.counters_removed) <> (0,0,0)
    THEN RAISE EXCEPTION 'Cleanup not idempotent'; END IF;
    CREATE TABLE commerce.future_orders(user_id uuid REFERENCES commerce.users(id) ON DELETE CASCADE);
    INSERT INTO commerce.users(id,is_evaluation,created_at) VALUES (old_eval,true,now()-interval '3 days');
    INSERT INTO commerce.future_orders VALUES (old_eval);
    PERFORM * FROM commerce.cleanup_identity();
    IF NOT EXISTS (SELECT FROM commerce.future_orders WHERE user_id=old_eval)
    THEN RAISE EXCEPTION 'Future order retention failed'; END IF;
END $$;
ROLLBACK;
SELECT 'TG0501_SQL_OK';
