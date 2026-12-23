-- Synthetic rows in the disposable database only.
INSERT INTO catalogue.restaurants VALUES
    ('R001','Test','Delhi','Test','',28,77,4,'test',true,1);
INSERT INTO catalogue.dishes VALUES
    ('D0001','R001','Test','veg',true,0,10000,10,4);
INSERT INTO commerce.users(id,is_evaluation) VALUES
    ('00000000-0000-0000-0000-000000000001',true),
    ('00000000-0000-0000-0000-000000000002',true);

SET LOCAL ROLE commerce_api;
SET LOCAL twiggy.user_id = '00000000-0000-0000-0000-000000000001';
DO $$
DECLARE
    owner_id UUID := current_setting('twiggy.user_id')::uuid;
    amount INTEGER;
BEGIN
    INSERT INTO commerce.carts(user_id) VALUES (owner_id);
    INSERT INTO commerce.cart_items VALUES (owner_id,'D0001',1);
    UPDATE commerce.cart_items SET quantity = 2;
    UPDATE commerce.carts SET revision = revision + 1;
    IF (SELECT quantity FROM commerce.cart_items) IS DISTINCT FROM 2
       OR (SELECT revision FROM commerce.carts) IS DISTINCT FROM 1 THEN
        RAISE EXCEPTION 'Owner update failed';
    END IF;
    FOREACH amount IN ARRAY ARRAY[-1,0,100] LOOP
        BEGIN
            UPDATE commerce.cart_items SET quantity = amount;
            RAISE EXCEPTION 'Invalid quantity accepted';
        EXCEPTION WHEN check_violation THEN NULL;
        END;
    END LOOP;
    BEGIN
        INSERT INTO commerce.cart_items VALUES (owner_id,'D0001',1);
        RAISE EXCEPTION 'Duplicate item accepted';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO commerce.cart_items VALUES (owner_id,'D9999',1);
        RAISE EXCEPTION 'Unknown dish accepted';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
END;
$$;

SET LOCAL twiggy.user_id = '';
DO $$
BEGIN
    IF EXISTS (SELECT FROM commerce.carts) OR EXISTS (SELECT FROM commerce.cart_items) THEN
        RAISE EXCEPTION 'Missing identity exposed cart data';
    END IF;
END;
$$;

SET LOCAL twiggy.user_id = '00000000-0000-0000-0000-000000000002';
DO $$
DECLARE
    other_id UUID := '00000000-0000-0000-0000-000000000001';
BEGIN
    IF EXISTS (SELECT FROM commerce.carts) OR EXISTS (SELECT FROM commerce.cart_items) THEN
        RAISE EXCEPTION 'Other cart visible';
    END IF;
    UPDATE commerce.cart_items SET quantity = 8;
    IF FOUND THEN RAISE EXCEPTION 'Cross-user update'; END IF;
    DELETE FROM commerce.cart_items;
    IF FOUND THEN RAISE EXCEPTION 'Cross-user deletion'; END IF;
    BEGIN
        INSERT INTO commerce.cart_items VALUES (other_id,'D0001',1);
        RAISE EXCEPTION 'Cross-user insertion';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    INSERT INTO commerce.carts(user_id) VALUES (current_setting('twiggy.user_id')::uuid);
    INSERT INTO commerce.cart_items VALUES (current_setting('twiggy.user_id')::uuid,'D0001',3);
END;
$$;
RESET ROLE;
DELETE FROM commerce.users WHERE id = '00000000-0000-0000-0000-000000000001';
DO $$
BEGIN
    IF (SELECT count(*) FROM commerce.carts) <> 1
       OR (SELECT quantity FROM commerce.cart_items) IS DISTINCT FROM 3 THEN
        RAISE EXCEPTION 'Cascade affected wrong account';
    END IF;
END;
$$;
SELECT 'TG0701_SQL_OK';
