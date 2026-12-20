"""Translate ECS-injected credentials to Jarvis's existing database contract."""

import os
import sys
from urllib.parse import quote

username = quote(os.environ.pop("JARVIS_DB_USER"), safe="")
password = quote(os.environ.pop("JARVIS_DB_PASSWORD"), safe="")
host = os.environ.pop("JARVIS_DB_HOST")
os.environ["DATABASE_URL"] = f"postgresql://{username}:{password}@{host}:5432/jarvis"
os.execvp(sys.argv[1], sys.argv[1:])
