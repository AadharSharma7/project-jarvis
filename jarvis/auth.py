"""Verify the ALB-signed browser identity before serving protected routes."""

import asyncio
import os
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from urllib.request import urlopen

import jwt
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse


@dataclass(frozen=True)
class OwnerAuth:
    signer: str
    region: str
    issuer: str
    client: str
    owner: str
    login_domain: str

    @classmethod
    def from_env(cls, public_origin):
        names = (
            "JARVIS_ALB_ARN",
            "JARVIS_COGNITO_ISSUER",
            "JARVIS_COGNITO_CLIENT_ID",
            "JARVIS_OWNER_SUB",
            "JARVIS_COGNITO_DOMAIN",
        )
        values = [os.getenv(name, "").strip() for name in names]
        on_fargate = os.getenv("AWS_EXECUTION_ENV") == "AWS_ECS_FARGATE"
        if not public_origin and not any(values) and not on_fargate:
            return None
        if not public_origin or not all(values):
            raise ValueError(
                "Hosted browser auth requires JARVIS_PUBLIC_ORIGIN and "
                + ", ".join(names)
            )
        signer, issuer, client, owner, domain = values
        arn = re.fullmatch(
            r"arn:aws:elasticloadbalancing:([a-z0-9-]+):[0-9]{12}:loadbalancer/app/[A-Za-z0-9-]+/[0-9a-f]{16}",
            signer,
        )
        if not arn or not issuer.startswith("https://"):
            raise ValueError("Invalid JARVIS_ALB_ARN or JARVIS_COGNITO_ISSUER")
        if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", domain):
            raise ValueError("JARVIS_COGNITO_DOMAIN must be the managed login hostname")
        return cls(signer, arn[1], issuer, client, owner, domain)

    async def authorize(self, token):
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if (
            header.get("alg") != "ES256"
            or header.get("signer") != self.signer
            or header.get("iss") != self.issuer
            or header.get("client") != self.client
            or not isinstance(kid, str)
            or not re.fullmatch(r"[A-Za-z0-9-]{1,100}", kid)
        ):
            raise jwt.InvalidTokenError()
        # The key endpoint is selected by trusted configuration. Cache by rotation ID.
        key = await asyncio.to_thread(
            public_key, self.region, kid, int(time.time() // 3600)
        )
        claims = jwt.decode(
            token, key, algorithms=["ES256"], options={"require": ["sub"]}
        )
        # ALB puts its expiration in the signed header, outside PyJWT's claim checks.
        expiry = header.get("exp")
        if not re.fullmatch(r"[0-9]{1,12}", str(expiry)) or int(expiry) <= time.time():
            raise jwt.InvalidTokenError()
        if claims["sub"] != self.owner:
            raise PermissionError()
        return int(expiry)


@lru_cache(maxsize=16)
def public_key(region, kid, cache_hour):
    url = f"https://public-keys.auth.elb.{region}.amazonaws.com/{kid}"
    with urlopen(url, timeout=3) as response:
        return response.read(8192)


class OwnerOnly:
    def __init__(self, app, auth):
        self.app = app
        self.auth = auth

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket") or (
            kind == "http" and scope["method"] == "GET" and scope["path"] == "/healthz"
        ):
            return await self.app(scope, receive, send)

        tokens = Headers(scope=scope).getlist("x-amzn-oidc-data")
        try:
            if len(tokens) != 1:
                raise jwt.InvalidTokenError()
            expiry = await self.auth.authorize(tokens[0])
        except PermissionError:
            status = 403
        except (jwt.PyJWTError, ValueError, TypeError, OSError):
            status = 401
        else:
            if kind == "websocket":
                scope["jarvis.auth_deadline"] = asyncio.get_running_loop().time() + min(
                    3600, expiry - time.time()
                )
                return await self.app(scope, receive, send)

            async def private_response(message):
                if message["type"] == "http.response.start":
                    MutableHeaders(scope=message)["Cache-Control"] = "private, no-store"
                await send(message)

            return await self.app(scope, receive, private_response)

        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await PlainTextResponse(
                "Access denied",
                status_code=status,
                headers={"Cache-Control": "no-store"},
            )(scope, receive, send)
