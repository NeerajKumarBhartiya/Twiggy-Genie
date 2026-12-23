"""Integration probe; executed only in the disposable test container."""

import asyncio
import json
import os
import secrets
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx

from backend.commerce import auth
from backend.commerce import identity_store as store
from backend.commerce.identity_api import create_app


class IdentityAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()),
            base_url="http://testserver",
            timeout=10.0,
            trust_env=False,
        )
        self.base = {
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanut"],
            "budget": 500,
        }
        self.profile = dict(
            self.base, address="Synthetic test address", latitude=12.97, longitude=77.59
        )
        self.password = secrets.token_urlsafe(24)

    async def asyncTearDown(self):
        await self.client.aclose()

    def expect(self, response, status):
        self.assertEqual(response.status_code, status, "Unexpected HTTP status")
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        return response

    async def signup(self, email):
        result = self.expect(
            await self.client.post(
                "/api/auth/signup",
                json={
                    "email": email,
                    "password": self.password,
                    "profile": self.profile,
                },
            ),
            201,
        )
        self.assertEqual(set(result.json()), {"token"})
        return result.json()["token"]

    def headers(self, token):
        return {"Authorization": "Bearer " + token}

    async def read(self, token):
        return self.expect(
            await self.client.get("/api/profile", headers=self.headers(token)), 200
        ).json()

    def _verify_credentials(self, email, a):
        with store.db_connection() as conn:
            row = conn.execute(
                "SELECT password_hash FROM commerce.users WHERE email=%s", (email,)
            ).fetchone()
            self.assertTrue(row["password_hash"].startswith("$argon2id$"))
            self.assertTrue(auth.password_valid(self.password, row["password_hash"]))
            row = conn.execute(
                "SELECT token_digest FROM commerce.sessions WHERE token_digest=%s",
                (auth.digest_token(a),),
            ).fetchone()
            self.assertTrue(bytes(row["token_digest"]) == auth.digest_token(a))

    def _verify_database_role(self):
        with store.db_connection() as conn:
            r = conn.execute("""SELECT current_user AS name,
                 has_schema_privilege(current_user,'commerce','CREATE') AS ddl,
                 has_table_privilege(current_user,'commerce.users','DELETE') AS del,
                 has_column_privilege(current_user,'commerce.sessions','expires_at','UPDATE') AS expiry,
                 has_function_privilege(current_user,'commerce.cleanup_identity()','EXECUTE') AS maintenance,
                 has_schema_privilege('catalogue_reader','commerce','USAGE') AS reader
                 """).fetchone()
            self.assertEqual(r["name"], "commerce_api")
            self.assertFalse(
                any(r[k] for k in ("ddl", "del", "expiry", "maintenance", "reader"))
            )

    async def test_signup_login_isolation_logout(self):
        email = secrets.token_hex(8) + "@example.com"
        a = await self.signup(email)
        b = await self.signup(secrets.token_hex(8) + "@example.com")
        self.assertNotEqual(
            (await self.read(a))["user_id"], (await self.read(b))["user_id"]
        )
        self.expect(
            await self.client.post(
                "/api/auth/signup",
                json={
                    "email": email,
                    "password": self.password,
                    "profile": self.profile,
                },
            ),
            409,
        )
        correct = self.expect(
            await self.client.post(
                "/api/auth/login",
                json={"email": email.upper(), "password": self.password},
            ),
            200,
        ).json()["token"]
        self.assertEqual(
            (await self.read(a))["user_id"], (await self.read(correct))["user_id"]
        )
        wrong = self.expect(
            await self.client.post(
                "/api/auth/login", json={"email": email, "password": "wrong"}
            ),
            401,
        )
        unknown = self.expect(
            await self.client.post(
                "/api/auth/login",
                json={"email": "missing@example.com", "password": "wrong"},
            ),
            401,
        )
        self.assertEqual(wrong.json(), unknown.json())
        new = dict(self.profile, diet="jain", allergens=["gluten"], budget=700)
        self.expect(
            await self.client.put("/api/profile", headers=self.headers(a), json=new),
            200,
        )
        self.assertEqual((await self.read(a))["diet"], "jain")
        self.assertEqual((await self.read(b))["diet"], "veg")
        self.assertEqual((await self.read(a))["allergens"], ["gluten"])
        self.assertEqual((await self.read(b))["allergens"], ["peanut"])
        self.expect(
            await self.client.put(
                "/api/profile",
                headers=self.headers(a),
                json=dict(new, user_id=(await self.read(b))["user_id"]),
            ),
            422,
        )
        await asyncio.to_thread(self._verify_credentials, email, a)
        self.expect(
            await self.client.post("/api/auth/logout", headers=self.headers(a)), 204
        )
        self.expect(await self.client.get("/api/profile", headers=self.headers(a)), 401)
        (await self.read(correct))
        (await self.read(b))

    async def test_evaluator_contract(self):
        with zipfile.ZipFile("/app/dataset.zip") as z:
            intents = json.loads(z.read("twiggy_genie_v1/intents.json"))
        self.assertEqual(len(intents), 40)
        ids = set()
        tokens = set()
        for intent in intents:
            p = intent["profile"]
            r = self.expect(await self.client.post("/api/eval/token", json=p), 200)
            self.assertEqual(set(r.json()), {"token"})
            token = r.json()["token"]
            actual = await self.read(token)
            for k, v in p.items():
                self.assertEqual(actual[k], sorted(v) if k == "allergens" else v)
            self.assertTrue(actual["location_is_simulated"])
            self.assertEqual(
                (actual["latitude"], actual["longitude"]),
                store.EVAL_LOCATIONS[actual["city"]],
            )
            ids.add(actual["user_id"])
            tokens.add(token)
        self.assertEqual(len(ids), 40)
        self.assertEqual(len(tokens), 40)
        self.expect(
            await self.client.put(
                "/api/profile", headers=self.headers(token), json=self.profile
            ),
            403,
        )
        t = self.expect(
            await self.client.post("/api/eval/token", json=self.base), 200
        ).json()["token"]
        u = self.expect(
            await self.client.post("/api/eval/token", json=self.base), 200
        ).json()["token"]
        self.assertNotEqual(
            (await self.read(t))["user_id"], (await self.read(u))["user_id"]
        )

    async def test_invalid_and_expired(self):
        for headers in (
            {},
            self.headers("invalid"),
            self.headers("A" * 43),
            self.headers("B" * 43),
        ):
            self.expect(await self.client.get("/api/profile", headers=headers), 401)
        for changed in (
            {"diet": "unknown"},
            {"allergens": ["unknown"]},
            {"budget": True},
            {"user_id": "other"},
        ):
            self.expect(
                await self.client.post(
                    "/api/eval/token", json=dict(self.base, **changed)
                ),
                422,
            )
        r = self.expect(
            await self.client.post(
                "/api/auth/signup",
                json={
                    "email": "test@example.com",
                    "password": "short",
                    "profile": self.profile,
                },
            ),
            422,
        )
        self.assertNotIn("short", r.text)

    async def test_database_role(self):
        self.assertNotEqual(os.getuid(), 0)
        status = Path("/proc/self/status").read_text()
        self.assertIn("CapEff:\t0000000000000000", status)
        self.assertIn("NoNewPrivs:\t1", status)
        self.assertFalse(Path("/run/secrets/admin").exists())
        self.assertTrue(os.statvfs("/").f_flag & os.ST_RDONLY)
        await asyncio.to_thread(self._verify_database_role)

    def _check_row_security(self, first, second):
        from uuid import UUID

        import psycopg

        def visible(conn, table):
            query = {
                "profiles": "SELECT user_id FROM commerce.profiles",
                "allergens": "SELECT user_id FROM commerce.profile_allergens",
            }[table]
            return {row["user_id"] for row in conn.execute(query)}

        a, b = UUID(first), UUID(second)
        with store.db_connection() as conn:
            for table in ("profiles", "profile_allergens"):
                active = conn.execute(
                    "SELECT row_security_active(%s::regclass) AS active",
                    ("commerce." + table,),
                ).fetchone()
                self.assertTrue(active["active"])
            for table in ("profiles", "allergens"):
                self.assertEqual(visible(conn, table), set())
            store.bind_identity(conn, a)
            for table in ("profiles", "allergens"):
                self.assertEqual(visible(conn, table), {a})
            self.assertEqual(
                conn.execute(
                    "UPDATE commerce.profiles SET budget_paise=100 WHERE user_id=%s",
                    (b,),
                ).rowcount,
                0,
            )
            self.assertEqual(
                conn.execute(
                    "DELETE FROM commerce.profile_allergens WHERE user_id=%s", (b,)
                ).rowcount,
                0,
            )
            with (
                self.assertRaises(psycopg.errors.InsufficientPrivilege),
                conn.transaction(),
            ):
                conn.execute(
                    "INSERT INTO commerce.profile_allergens VALUES (%s,'soy')", (b,)
                )
            conn.commit()
            for table in ("profiles", "allergens"):
                self.assertEqual(visible(conn, table), set())
            store.bind_identity(conn, b)
            for table in ("profiles", "allergens"):
                self.assertEqual(visible(conn, table), {b})
            conn.rollback()
            for table in ("profiles", "allergens"):
                self.assertEqual(visible(conn, table), set())

    async def test_profile_row_security(self):
        first = await self.signup(secrets.token_hex(8) + "@example.com")
        second = await self.signup(secrets.token_hex(8) + "@example.com")
        a, b = await self.read(first), await self.read(second)
        await asyncio.to_thread(self._check_row_security, a["user_id"], b["user_id"])
        self.assertEqual(await self.read(first), a)
        self.assertEqual(await self.read(second), b)

    async def test_password_boundaries(self):
        for size in (14, 15, 128, 129):
            with self.subTest(size=size):
                secret = secrets.token_urlsafe(110)[:size]
                body = {
                    "email": secrets.token_hex(8) + "@example.com",
                    "password": secret,
                    "profile": self.profile,
                }
                response = await self.client.post("/api/auth/signup", json=body)
                self.expect(response, 201 if size in (15, 128) else 422)
                self.assertFalse(secret in response.text)
                if response.status_code == 201:
                    self.assertEqual(
                        (await self.read(response.json()["token"]))["budget"], 500
                    )

    async def test_duplicate_signup_race(self):
        email = secrets.token_hex(8) + "@example.com"

        async def register(address):
            body = {
                "email": address,
                "password": self.password,
                "profile": self.profile,
            }
            return await self.client.post("/api/auth/signup", json=body)

        responses = await asyncio.gather(register(email), register(email.upper()))
        self.assertEqual(sorted(r.status_code for r in responses), [201, 409])
        winner = next(r for r in responses if r.status_code == 201)
        self.assertTrue((await self.read(winner.json()["token"]))["user_id"])

    async def test_session_replay_and_invalid_update(self):
        token = await self.signup(secrets.token_hex(8) + "@example.com")
        headers = self.headers(token)
        before = await self.read(token)
        bad = {**self.profile, "budget": 0, "allergens": []}
        self.expect(
            await self.client.put("/api/profile", headers=headers, json=bad), 422
        )
        self.assertEqual(await self.read(token), before)
        for value in ("Basic " + token, "Bearer " + token + "x"):
            self.expect(
                await self.client.get("/api/profile", headers={"Authorization": value}),
                401,
            )
        self.expect(await self.client.post("/api/auth/logout", headers=headers), 204)
        self.expect(await self.client.post("/api/auth/logout", headers=headers), 401)
        self.expect(
            await self.client.put("/api/profile", headers=headers, json=self.profile),
            401,
        )

    async def test_failed_logins_share_signup_limit(self):
        transport = httpx.ASGITransport(app=create_app(), client=("192.0.2.55", 1234))
        from backend.commerce.identity_api import RateLimit

        def minute():
            with store.db_connection() as conn:
                return RateLimit.minute(conn)

        frozen = await asyncio.to_thread(minute)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", trust_env=False
        ) as client:
            with patch.object(RateLimit, "minute", return_value=frozen):
                body = {
                    "email": "never-registered@example.com",
                    "password": self.password,
                }
                for _ in range(15):
                    self.expect(await client.post("/api/auth/login", json=body), 401)
                response = await client.post(
                    "/api/auth/signup", json={**body, "profile": self.profile}
                )
                self.expect(response, 429)
                self.assertEqual(response.headers["retry-after"], "60")

    async def test_rate_limit(self):
        # Advance the clock only for a dedicated test IP. Use the real database
        # minute as the starting point so other tests can use the global row.
        def current_minute():
            from backend.commerce.identity_api import RateLimit

            with store.db_connection() as conn:
                return RateLimit.minute(conn)

        minute = await asyncio.to_thread(current_minute)

        def client():
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(
                    app=create_app(), client=("192.0.2.9", 1234)
                ),
                base_url="http://testserver",
                trust_env=False,
            )

        async with client() as first, client() as second:
            with patch(
                "backend.commerce.identity_api.RateLimit.minute", return_value=minute
            ):
                clients = (first, second)
                for i in range(85):
                    self.expect(
                        await clients[i % 2].post("/api/eval/token", json=self.base),
                        200,
                    )
                results = await asyncio.gather(
                    *(
                        clients[i % 2].post("/api/eval/token", json=self.base)
                        for i in range(10)
                    )
                )
                self.assertEqual(
                    sorted(r.status_code for r in results), [200] * 5 + [429] * 5
                )
                for app_client in clients:
                    result = await app_client.post("/api/eval/token", json=self.base)
                    self.expect(result, 429)
                    self.assertEqual(result.headers["retry-after"], "60")
                # A different client still has its own quota.
                self.expect(
                    await self.client.post("/api/eval/token", json=self.base), 200
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
