"""The fixtures stand in `conftest_api.py`, so that the tests can read its constants under a name of its own."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from conftest_api import app, client, server, session, site_folder  # noqa: E402

__all__ = ["app", "client", "server", "session", "site_folder"]
