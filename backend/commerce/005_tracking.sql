-- Normal progress is computed from placed_at. Cancellation is permanent.
ALTER TABLE commerce.orders ADD COLUMN cancelled_at TIMESTAMPTZ,
    ADD CONSTRAINT order_cancelled_consistent CHECK (
        (status = 'CANCELLED') = (cancelled_at IS NOT NULL)
        AND (cancelled_at IS NULL OR
            (cancelled_at >= placed_at AND cancelled_at < placed_at + interval '60 seconds'))
    );

CREATE FUNCTION commerce.cancel_before_preparation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.status <> 'PLACED' OR NEW.status <> 'CANCELLED' THEN
        RETURN NULL;
    END IF;
    NEW.cancelled_at := clock_timestamp();
    IF NEW.cancelled_at >= OLD.placed_at + interval '60 seconds' THEN
        RETURN NULL;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION commerce.cancel_before_preparation() FROM PUBLIC;
CREATE TRIGGER order_cancellation BEFORE UPDATE OF status ON commerce.orders
    FOR EACH ROW EXECUTE FUNCTION commerce.cancel_before_preparation();
GRANT UPDATE (status) ON commerce.orders TO commerce_api;
