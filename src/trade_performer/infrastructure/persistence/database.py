from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from trade_performer.application.errors import DatabaseUnavailable

NO_ANSWER = ("The app cannot reach its database. Start Docker Desktop, wait until it is running, and reload this page. If this does not help, or if you work without Docker, "
             "see \"Set up\" in README.md. The exact reason is in the terminal.")


def _is_gone(exc: OperationalError) -> bool:
    """Did the connection fail? A deadlock, for example, is an OperationalError as well, but then the database does answer."""
    state = getattr(exc.orig, "sqlstate", None) or ""
    return exc.connection_invalidated or not state or state.startswith(("08", "57P"))


class Database:
    def __init__(self, url: str):
        self.engine = create_engine(url, pool_pre_ping=True)
        self._factory = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """One transaction: commits when the block ends normally and rolls back on any error."""
        try:
            with self._factory() as s, s.begin():
                yield s
        except OperationalError as exc:
            if _is_gone(exc):
                raise DatabaseUnavailable(NO_ANSWER) from exc
            raise
