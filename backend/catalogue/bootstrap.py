"""One-shot migration and reader provisioning for the dedicated local database."""
from pathlib import Path

import psycopg
from psycopg import sql

from .store import seed


def main():
    admin = Path("/run/secrets/admin").read_text().strip()
    reader = Path("/run/secrets/reader").read_text().strip()
    schema = Path(__file__).with_name("001_catalogue.sql").read_text(encoding="utf8")
    with psycopg.connect(host="db", dbname="twiggy", user="postgres",
                         password=admin, connect_timeout=6) as db:
        counts = seed(db, schema, Path("/dataset.zip").read_bytes())
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='catalogue_reader'").fetchone():
            db.execute(sql.SQL("CREATE ROLE catalogue_reader LOGIN PASSWORD {}").format(sql.Literal(reader)))
        db.execute("REVOKE ALL ON DATABASE twiggy FROM PUBLIC")
        db.execute("GRANT CONNECT ON DATABASE twiggy TO catalogue_reader")
        db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        db.execute("GRANT USAGE ON SCHEMA catalogue TO catalogue_reader")
        db.execute("GRANT SELECT ON catalogue.catalogue_versions, catalogue.restaurants, catalogue.dishes, catalogue.dish_allergens, catalogue.allergens TO catalogue_reader")
        db.execute("ALTER ROLE catalogue_reader SET default_transaction_read_only TO on")
    with psycopg.connect(host="db", dbname="twiggy", user="catalogue_reader",
                         password=reader, connect_timeout=6) as db:
        if db.execute("""SELECT rolsuper OR rolcreaterole OR rolcreatedb OR
            has_schema_privilege('catalogue','CREATE') OR
            has_database_privilege('twiggy','CREATE') OR
            EXISTS (SELECT 1 FROM pg_tables WHERE schemaname='catalogue'
            AND has_table_privilege(format('%I.%I',schemaname,tablename),'INSERT,UPDATE,DELETE,TRUNCATE'))
            FROM pg_roles WHERE rolname=current_user""").fetchone() != (False,):
            raise RuntimeError("Reader has excessive privileges")
        if db.execute("SELECT count(*) FROM catalogue.dishes").fetchone() != (3000,):
            raise RuntimeError("Unexpected catalogue size")
    print("PASS: catalogue verified and reader privileges checked", counts)


if __name__ == "__main__":
    main()
