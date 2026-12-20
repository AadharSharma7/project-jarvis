"""Exercise the hosted app locally with an ephemeral ALB signing key."""

import asyncio
import base64
import importlib.util
import io
import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import aiohttp
import asyncpg
import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedError, InvalidStatus

from jarvis.auth import OwnerAuth, public_key

ORIGIN = "https://jarvis.example.test"
HOST = "jarvis.example.test"
OWNER = "10000000-0000-4000-9000-000000000001"
ENV = {
    "JARVIS_PUBLIC_ORIGIN": ORIGIN,
    "JARVIS_OWNER_SUB": OWNER,
    "JARVIS_ALB_ARN": "arn:aws:elasticloadbalancing:us-west-2:123456789012:loadbalancer/app/jarvis/0123456789abcdef",
    "JARVIS_COGNITO_ISSUER": "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_Test",
    "JARVIS_COGNITO_CLIENT_ID": "testclient",
    "JARVIS_COGNITO_DOMAIN": "jarvis.auth.us-west-2.amazoncognito.com",
}


class OwnerAccess(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Load a second app with the hosted configuration. The normal local app
        # and its connection settings remain available to the rest of the suite.
        spec = importlib.util.spec_from_file_location(
            "jarvis.hosted_test", Path("jarvis/app.py")
        )
        hosted = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ENV):
            spec.loader.exec_module(hosted)
        self.key = ec.generate_private_key(ec.SECP256R1())
        public_key.cache_clear()
        self.addCleanup(public_key.cache_clear)
        pem = self.key.public_key().public_bytes(
            Encoding.PEM, PublicFormat.SubjectPublicKeyInfo
        )
        self.keys = self.enterContext(
            patch("jarvis.auth.urlopen", side_effect=lambda *a, **kw: io.BytesIO(pem))
        )
        db = await asyncpg.create_pool(
            os.environ["DATABASE_URL"], min_size=1, max_size=2
        )
        self.addAsyncCleanup(db.close)
        hosted.app.state.pool = db
        server = uvicorn.Server(
            uvicorn.Config(
                hosted.app, host="127.0.0.1", port=0, lifespan="off", log_level="error"
            )
        )
        task = asyncio.create_task(server.serve())

        async def stop():
            server.should_exit = True
            await task

        self.addAsyncCleanup(stop)
        async with asyncio.timeout(10):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)
        self.port = server.servers[0].sockets[0].getsockname()[1]
        self.http = await self.enterAsyncContext(
            aiohttp.ClientSession(
                base_url=f"http://127.0.0.1:{self.port}", headers={"Host": HOST}
            )
        )

    def token(self, sub=OWNER, key=None, **overrides):
        header = {
            "signer": ENV["JARVIS_ALB_ARN"],
            "iss": ENV["JARVIS_COGNITO_ISSUER"],
            "client": ENV["JARVIS_COGNITO_CLIENT_ID"],
            "kid": "local-test-key",
            "exp": str(int(time.time()) + 300),
            **overrides,
        }
        # ALB retains base64url padding in its signed JWT segments.
        with patch("jwt.api_jws.base64url_encode", base64.urlsafe_b64encode):
            return jwt.encode(
                {"sub": sub}, key or self.key, algorithm="ES256", headers=header
            )

    def voice(self, token=None, profile="simulator"):
        headers = {"x-amzn-oidc-data": token} if token else {}
        return connect(
            f"ws://{HOST}/ws/{profile}",
            origin=ORIGIN,
            additional_headers=headers,
            proxy=None,
            host="127.0.0.1",
            port=self.port,
        )

    async def test_access(self):
        owner = {"x-amzn-oidc-data": self.token()}
        other = {"x-amzn-oidc-data": self.token(str(uuid4()))}
        async with self.voice(owner["x-amzn-oidc-data"]) as ws:
            ready = json.loads(await ws.recv())
            self.assertEqual(ready["type"], "ready")
            await ws.send('{"type":"end"}')
            await ws.wait_closed()
        detail = "/api/analytics/sessions/" + ready["session"]
        with patch.dict(os.environ, OPENAI_API_KEY="local-test-only"):
            async with self.voice(owner["x-amzn-oidc-data"], "openai") as ws:
                self.assertEqual(json.loads(await ws.recv())["type"], "ready")
                await ws.send('{"type":"end"}')
                await ws.wait_closed()
        for path in (
            "/",
            "/app.js",
            "/api/profiles",
            "/api/analytics/sessions",
            detail,
        ):
            for headers, expected in (({}, 401), (other, 403), (owner, 200)):
                with self.subTest(path=path, expected=expected):
                    async with self.http.get(path, headers=headers) as r:
                        self.assertEqual(r.status, expected)
        self.keys.assert_called_with(
            "https://public-keys.auth.elb.us-west-2.amazonaws.com/local-test-key",
            timeout=3,
        )
        for token in (None, self.token(str(uuid4()))):
            async with asyncio.timeout(3):
                with self.assertRaises(InvalidStatus):
                    async with self.voice(token, "openai"):
                        self.fail("unauthorized socket accepted")
        async with self.http.get("/", headers={"Host": "localhost"}) as r:
            self.assertEqual(r.status, 401)
        probe_headers = {"Host": "10.0.0.10:8000", "User-Agent": "ELB-HealthChecker/2.0"}
        async with self.http.get("/healthz", headers=probe_headers) as r:
            self.assertEqual(r.status, 200)
        async with self.http.get("/api/analytics/sessions", headers=probe_headers) as r:
            self.assertEqual(r.status, 400)
        async with self.http.post(
            "/logout",
            headers={
                **owner,
                "Origin": ORIGIN,
                "Cookie": "AWSELBAuthSessionCookie-0=mock",
            },
            allow_redirects=False,
        ) as r:
            self.assertEqual(r.status, 303)
            self.assertIn(
                ENV["JARVIS_COGNITO_DOMAIN"] + "/logout?", r.headers["Location"]
            )
            self.assertEqual(r.cookies["AWSELBAuthSessionCookie-0"]["max-age"], "0")

    async def test_invalid_identity(self):
        for token in (
            self.token(exp=int(time.time()) - 1),
            self.token(iss="other"),
            self.token(client="other"),
            self.token(signer="other"),
            self.token(key=ec.generate_private_key(ec.SECP256R1())),
        ):
            async with self.http.get("/", headers={"x-amzn-oidc-data": token}) as r:
                self.assertEqual(r.status, 401)
        async with self.http.get("/", headers={"x-amzn-oidc-identity": OWNER}) as r:
            self.assertEqual(r.status, 401)

    async def test_socket_expiry(self):
        async with (
            asyncio.timeout(5),
            self.voice(self.token(exp=int(time.time()) + 2)) as ws,
        ):
            self.assertEqual(json.loads(await ws.recv())["type"], "ready")
            with self.assertRaises(ConnectionClosedError):
                await ws.recv()
            self.assertEqual(ws.close_code, 1008)

    def test_incomplete_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(OwnerAuth.from_env(None))
            with self.assertRaises(ValueError):
                OwnerAuth.from_env(ORIGIN)
        with patch.dict(os.environ, ENV), self.assertRaises(ValueError):
            OwnerAuth.from_env(None)
        with (
            patch.dict(
                os.environ, {"AWS_EXECUTION_ENV": "AWS_ECS_FARGATE"}, clear=True
            ),
            self.assertRaises(ValueError),
        ):
            OwnerAuth.from_env(None)
