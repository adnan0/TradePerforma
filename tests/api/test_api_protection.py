"""Only the website itself may use the API, and an answer never says more than a user should know."""
import logging

import pytest
from conftest_api import ADDRESS, OWN, make_settings
from starlette.testclient import TestClient

from trade_performer.api.protection import HEADER
from trade_performer.api.server import create_api
from trade_performer.bootstrap import build

pytestmark = pytest.mark.db


def without(*names):
    return {k: v for k, v in OWN.items() if k not in names}


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8600", "localhost.evil.example", "192.168.1.5:8600", "0.0.0.0", "", "localhost@evil.example"])
def test_another_name_in_the_address_is_refused(client, host):
    for path in ("/", "/api/app"):
        answer = client.get(path, headers={"host": host})
        assert answer.status_code == 403 and answer.json()["code"] == "REFUSED"


@pytest.mark.parametrize("host", ["localhost:8600", "127.0.0.1:8600", "localhost"])
def test_this_computer_is_accepted(server, host):
    with TestClient(server, base_url=f"http://{host}", headers=OWN | {"origin": f"http://{host}"}) as c:
        assert c.get("/api/app").status_code == 200


@pytest.mark.parametrize("headers", [
    without(HEADER), OWN | {HEADER: "0"}, OWN | {"sec-fetch-site": "cross-site"}, OWN | {"sec-fetch-site": "same-site"}, OWN | {"origin": "http://evil.example"},
    OWN | {"origin": "http://localhost:4200"}, OWN | {"origin": "null"}], ids=["no header", "wrong header", "cross-site", "same-site", "other origin", "other port", "no origin"])
def test_another_page_can_neither_read_nor_change_anything(server, app, headers):
    with TestClient(server, base_url=ADDRESS, headers=headers) as c:
        assert [c.get("/api/sessions").status_code, c.post("/api/sessions", json={"name": "x"}).status_code] == [403, 403]
    assert app.sessions.list() == []


def test_a_change_needs_to_say_where_it_comes_from(server):
    with TestClient(server, base_url=ADDRESS, headers=without("origin")) as c:
        assert c.post("/api/sessions", json={"name": "x"}).status_code == 403
        assert c.get("/api/sessions").status_code == 200                # A browser sends no origin when a page reads from its own address


def test_no_other_website_is_ever_allowed(client):
    answer = client.options("/api/sessions", headers={"origin": "http://evil.example", "access-control-request-method": "POST", "access-control-request-headers": HEADER})
    assert answer.status_code == 403
    for a in (answer, client.get("/api/app"), client.get("/")):
        assert not [k for k in a.headers if k.startswith("access-control-")]


def test_every_answer_limits_what_the_browser_may_do(client):
    page, answer, refused = client.get("/"), client.get("/api/app"), client.get("/", headers={"host": "evil.example"})
    for a in (page, answer, refused):
        assert a.headers["x-content-type-options"] == "nosniff" and a.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in a.headers["content-security-policy"]
    assert answer.headers["cache-control"] == "no-store"
    rules = dict(x.strip().split(" ", 1) for x in page.headers["content-security-policy"].split(";"))
    assert rules["default-src"] == "'none'" and rules["connect-src"] == "'self'" and rules["font-src"] == "'self'"
    assert "unsafe" not in page.headers["content-security-policy"] and "http" not in page.headers["content-security-policy"]


def test_the_page_has_a_new_random_value_every_time(client):
    first, second = client.get("/"), client.get("/blotter?session=1")
    values = [a.text.split('ngCspNonce="')[1].split('"')[0] for a in (first, second)]
    assert values[0] != values[1] and "CSP_NONCE" not in first.text + second.text
    assert all(f"'nonce-{v}'" in a.headers["content-security-policy"] for v, a in zip(values, (first, second)))


def test_the_website_serves_its_own_files_only(client):
    assert client.get("/main-ABC123.js").text == "1" and "immutable" in client.get("/main-ABC123.js").headers["cache-control"]
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/%2e%2e%5csecret.txt", "/missing.js", "/C:/Windows/win.ini", "/api", "/api/unknown"):
        answer = client.get(path)
        assert answer.status_code == 404 and "private" not in answer.text, path


def test_an_entry_that_is_too_large_is_not_read(app, site_folder):
    app.settings.upload_max_mb = 1
    with TestClient(create_api(app, site_folder), base_url=ADDRESS, headers=OWN) as c:
        answer = c.post("/api/sessions", content=b"x" * (2 * 1024 ** 2 + 1))
        assert answer.status_code == 413 and answer.json()["message"] == "The file is larger than 2 MB."


def test_a_stopped_database_gets_a_plain_message(tmp_path, site_folder, caplog):
    app = build(make_settings("postgresql+psycopg://someone:hidden-word@127.0.0.1:1/private_name", tmp_path))
    with TestClient(create_api(app, site_folder), base_url=ADDRESS, headers=OWN, raise_server_exceptions=False) as c:
        assert c.get("/").status_code == 200                            # The page opens, so that it can show the message
        for answer in (c.get("/api/app"), c.get("/api/sessions")):
            assert answer.status_code == 503 and answer.json()["code"] == "DATABASE_UNAVAILABLE" and "Start Docker Desktop" in answer.json()["message"]
            assert not [x for x in ("hidden-word", "private_name", "127.0.0.1", "psycopg", "Traceback") if x in answer.text]
    assert "does not answer" in caplog.text and "hidden-word" not in caplog.text


def test_an_unexpected_error_says_nothing_about_the_program(app, server, monkeypatch, caplog):
    def broken():
        raise RuntimeError("key sk-secret at C:/private/path")
    monkeypatch.setattr(type(app.sessions), "list", lambda self: broken())
    with TestClient(server, base_url=ADDRESS, headers=OWN, raise_server_exceptions=False) as c, caplog.at_level(logging.ERROR):
        answer = c.get("/api/sessions")
    assert answer.status_code == 500 and answer.json()["code"] == "UNEXPECTED" and "sk-secret" not in answer.text and "private" not in answer.text
    assert "x-content-type-options" in answer.headers and "RuntimeError" in caplog.text


def test_a_wrong_entry_is_refused_without_repeating_it(client, caplog):
    answer = client.post("/api/sessions", json={"name": ["private text"], "extra": 1})
    assert answer.status_code == 422 and answer.json()["code"] == "INVALID_REQUEST" and "private text" not in answer.text + caplog.text
