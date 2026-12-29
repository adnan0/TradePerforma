"""The database without Docker: a private PostgreSQL instance, kept in .local/ and separate from any other server. With Docker, use compose.yaml instead.

Usage: python scripts/dev_db.py start | stop | status
Uses the PostgreSQL programs already installed (set PG_BIN if they are somewhere else, and PG_PORT if port 5433 is taken). On first start it creates the
instance, the app and test databases, and a .env file if there is none.

The app and the tests each have their own login, which can reach only their own database. Neither is an administrator. The administrator's password is
kept in .local/admin_password.txt and is used by this script only.
"""
import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL, DATA = ROOT / ".local", ROOT / ".local" / "pgdata"
BIN = Path(os.environ.get("PG_BIN", r"C:\Program Files\PostgreSQL\18\bin"))
PORT, APP, TEST, ADMIN = os.environ.get("PG_PORT", "5433"), "trade_performer", "trade_performer_test", "trade_performer_admin"


def tool(name: str) -> str:
    found = next((p for p in (BIN / f"{name}.exe", BIN / name) if p.exists()), None)
    return str(found or name)


def pg_ctl(*args: str) -> int:
    # Output goes to a file: the server would otherwise keep this script's pipe open.
    with open(LOCAL / "pg_ctl.log", "a") as log:
        return subprocess.run([tool("pg_ctl"), "-D", str(DATA), *args], stdout=log, stderr=log).returncode


def create_server() -> None:
    LOCAL.mkdir(exist_ok=True)
    pw_file = LOCAL / "admin_password.txt"
    pw_file.write_text(secrets.token_urlsafe(18))
    subprocess.run([tool("initdb"), "-D", str(DATA), "-U", ADMIN, "-A", "scram-sha-256", f"--pwfile={pw_file}", "-E", "UTF8",
                    "--locale=C"], check=True, stdout=subprocess.DEVNULL)


def create_databases() -> dict[str, str]:
    """One login and one database each for the app and the tests. Returns their addresses. The test login may also create databases, for the benchmark."""
    import psycopg
    from psycopg import sql

    urls = {}
    with psycopg.connect(host="localhost", port=PORT, user=ADMIN, password=(LOCAL / "admin_password.txt").read_text(), dbname="postgres",
                         autocommit=True) as c:
        for name, right in ((APP, "NOCREATEDB"), (TEST, "CREATEDB")):
            password, who = secrets.token_urlsafe(18), sql.Identifier(name)
            c.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE {} PASSWORD {}").format(who, sql.SQL(right), sql.Literal(password)))
            c.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(who, who))
            c.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(who))
            urls[name] = f"postgresql+psycopg://{name}:{password}@localhost:{PORT}/{name}"
    return urls


def main(action: str) -> int:
    if action == "stop":
        return pg_ctl("stop", "-m", "fast")
    if action == "status":
        code = pg_ctl("status")
        print("running" if code == 0 else "not running")
        return code
    first = not DATA.exists()
    if first:
        create_server()
    if pg_ctl("status") != 0 and pg_ctl("start", "-w", "-l", str(LOCAL / "postgres.log"), "-o", f"-p {PORT} -c listen_addresses=localhost"):
        print("Could not start; see .local/postgres.log")
        return 1
    if first:
        urls = create_databases()
        env_file = ROOT / ".env"
        target = env_file if not env_file.exists() else LOCAL / "database_url.txt"
        settings = {"DATABASE_URL": urls[APP], "TEST_DATABASE_URL": urls[TEST]}
        lines = [f"{name}={settings[name]}" if (name := ln.partition("=")[0]) in settings else ln for ln in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Created. Connection settings written to {target.name}")
    print(f"PostgreSQL is running on localhost:{PORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "start"))
