"""Database settings shared by web workers and the migration command."""

import os
import ssl
from urllib.parse import parse_qs, unquote, urlsplit


def connection_options():
    dsn = os.environ["DATABASE_URL"]
    ca_file = os.getenv("JARVIS_DB_CA_FILE")
    hosted = os.getenv("AWS_EXECUTION_ENV") == "AWS_ECS_FARGATE" or os.getenv(
        "JARVIS_PUBLIC_ORIGIN"
    )
    if not ca_file and not hosted:
        return {"dsn": dsn}
    if not ca_file:
        raise ValueError("Hosted Postgres requires JARVIS_DB_CA_FILE")
    url = urlsplit(dsn)
    params = parse_qs(url.query, keep_blank_values=True)
    if (
        not url.hostname
        or "/" in unquote(url.hostname)
        or "host" in params
        or params.get("sslmode", ["verify-full"]) != ["verify-full"]
    ):
        raise ValueError(
            "Verified TLS requires a TCP database hostname and verify-full mode"
        )
    return {"dsn": dsn, "ssl": ssl.create_default_context(cafile=ca_file)}
