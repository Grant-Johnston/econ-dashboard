"""
db.py - opens a connection to the MariaDB database.

The database password lives in the .env file, never in the code. This file
reads .env with a few lines of plain Python (no extra library needed).

Test it on its own:
    .venv/bin/python db.py
It prints "connected" if everything is set up correctly.
"""

import stat
import sys
from pathlib import Path

import pymysql

# The folder this file lives in (the project folder), so the scripts work
# no matter which folder you run them from (cron runs them from your home folder).
PROJECT_DIR = Path(__file__).resolve().parent
ENV_FILE = PROJECT_DIR / ".env"

# Every setting the project needs from .env
REQUIRED_KEYS = ("DB_SOCKET", "DB_USER", "DB_PASSWORD", "DB_NAME")


def load_env(path=ENV_FILE):
    """Read KEY=VALUE lines from .env and return them as a dictionary.

    Big O: O(L) where L is the number of lines in .env (a handful).
    """
    if not path.exists():
        sys.exit(f"Missing {path}. Copy .env.example to .env and fill it in.")

    # Security check: refuse to run if other users on the machine could read
    # the password. "chmod 600 .env" means only you can read and write it.
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        sys.exit(".env can be read by other users. Fix it with:  chmod 600 .env")

    settings = {}
    for line_number, line in enumerate(path.read_text().splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue  # skip blank lines and comments
        if "=" not in line:
            sys.exit(f".env line {line_number} has no '=' sign")
        # Split on the FIRST "=" only, because passwords can contain "=" too
        key, value = line.split("=", 1)
        settings[key.strip()] = value.strip()

    missing = [key for key in REQUIRED_KEYS if not settings.get(key)]
    if missing:
        sys.exit(f".env is missing a value for: {', '.join(missing)}")
    return settings


def get_connection():
    """Return an open database connection.

    We connect through the local socket file instead of a network port, so the
    database never has to listen on the network at all.
    """
    settings = load_env()
    return pymysql.connect(
        unix_socket=settings["DB_SOCKET"],
        user=settings["DB_USER"],
        password=settings["DB_PASSWORD"],
        database=settings["DB_NAME"],
        charset="utf8mb4",
        autocommit=False,  # we commit ourselves, once per batch
        connect_timeout=10,
    )


if __name__ == "__main__":
    connection = get_connection()
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    connection.close()
    print("connected")
