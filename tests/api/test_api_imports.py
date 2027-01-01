"""Files and FIX logs through the API: the same steps and the same result as on the import page of the first website."""
import json

import pytest
from conftest_api import SAMPLES

from trade_performer.domain.enums import RecordStatus, SourceFormat
from trade_performer.domain.policies.validation import RowRules

pytestmark = pytest.mark.db


def sent(name, content=None):
    return {"file": (name, content if content is not None else (SAMPLES / name).read_bytes())}


def rules(read, **more):
    return json.dumps({"profile": read["profile"], "mapping": {f["name"]: f["column"] for f in read["fields"] if f["column"]}, "timeZone": "America/New_York", **more})


@pytest.mark.parametrize("name", ["demo_executions.csv", "demo_with_errors.csv", "demo_round_trips.json"])
def test_a_file_is_read_checked_and_imported(client, app, session, name):
    here, content = f"/api/sessions/{session}/imports", (SAMPLES / name).read_bytes()
    fmt = SourceFormat.JSON if name.endswith("json") else SourceFormat.CSV
    table = app.import_trades.read(content, fmt)
    found = app.import_trades.suggest(table)
    expected = app.import_trades.preview(session, name, content, fmt, found.mapping, RowRules(found.profile, "America/New_York"))

    read = client.post(f"{here}/read", files=sent(name)).json()
    assert (read["rows"], read["columns"], read["profile"]) == (len(table.rows), table.columns, found.profile.value)
    check = client.post(f"{here}/check", files=sent(name), data={"rules": rules(read)}).json()
    assert [check[k] for k in ("accepted", "rejected", "duplicates")] == [expected.count(x) for x in (RecordStatus.ACCEPTED, RecordStatus.REJECTED, RecordStatus.DUPLICATE)]
    assert [(x["row"], x["field"], x["reason"]) for x in check["rejectedRows"]] == [(r.position, e.field, e.reason) for r in expected.rows for e in r.errors]
    assert all("_" not in x["title"].split(":")[0] + x["text"].split()[0] for x in check["rejectedRows"])      # The names of the screen, not those of the program
    first, fill = check["firstRows"][0], next(e for r in expected.rows if r.status is RecordStatus.ACCEPTED for e in r.executions)
    assert [first[k]["value"] for k in ("quantity", "price", "fees")] == [float(fill.quantity), float(fill.price), float(fill.fees)]    # Numbers, so that a table can sort them
    assert client.get(f"/api/sessions/{session}/blotter").json()["rows"] == []              # A check stores nothing

    done = client.post(here, files=sent(name), data={"rules": rules(read), "choices": json.dumps({"isDemo": True})})
    assert done.status_code == 201 and done.json()["accepted"] == check["accepted"]
    blotter = client.get(f"/api/sessions/{session}/blotter").json()
    assert len(blotter["rows"]) == len(app.blotter.rows(session)) > 0 and blotter["hasDemo"]

    again = client.post(here, files=sent(name), data={"rules": rules(read), "choices": "{}"})
    assert again.status_code == 409 and client.post(f"{here}/check", files=sent(name), data={"rules": rules(read)}).json()["isRepeat"]


def test_rows_that_could_be_separate_fills_wait_for_the_user(client, session):
    here, line = f"/api/sessions/{session}/imports", "AAPL,BUY,10,238.1,2025-03-07T10:00:05,1\n"
    file = sent("fills.csv", ("symbol,side,quantity,price,executed_at,fees\n" + line * 3).encode())
    read = client.post(f"{here}/read", files=file).json()
    check = client.post(f"{here}/check", files=file, data={"rules": rules(read)}).json()
    assert check["accepted"] == 1 and len(check["candidates"]) == 2
    done = client.post(here, files=file, data={"rules": rules(read), "choices": json.dumps({"acceptRows": check["candidates"][:1]})}).json()
    assert (done["accepted"], done["duplicates"]) == (2, 1)


def test_a_fix_log_is_checked_and_imported(client, app, session):
    here, name = f"/api/sessions/{session}/imports/fix", "demo_orders.fix"
    expected = app.import_fix.preview(session, (SAMPLES / name).read_bytes())
    check = client.post(f"{here}/check", files=sent(name)).json()
    assert check["messages"] == len(expected.messages) == len(check["lines"]) and [x["order"] for x in check["orders"]] == [o.root_cl_ord_id for o in expected.orders]
    assert check["valid"] + check["rejected"] + check["repeats"] == check["messages"] and not check["isRepeat"]
    assert check["summary"] == f"{len(expected.messages)} messages in FIX 4.4 make {len(expected.orders)} orders."
    assert [(x["title"], x["level"]) for x in check["notUsed"]] == [("1 message with a wrong checksum.", "review"), ("1 message sent again.", "info")]
    assert [(x["ordered"]["value"], x["filled"]["value"]) for x in check["orders"]] == [(float(o.order_qty), float(o.cum_qty)) for o in expected.orders]
    done = client.post(here, files=sent(name), data={"choices": "{}"}).json()
    assert (done["messages"], done["fills"]) == (len(expected.messages), sum(len(o.active) for o in expected.orders))
    assert client.post(here, files=sent(name), data={"choices": "{}"}).status_code == 409 and client.post(f"{here}/check", files=sent(name)).json()["isRepeat"]


def test_what_cannot_be_used_gets_a_reason(client, session):
    here = f"/api/sessions/{session}/imports"
    assert client.post(f"{here}/fix/check", files=sent("x.fix", b" ")).json()["message"] == "No FIX messages were found."
    assert client.post(f"{here}/read", files=sent("x.json", b"{")).status_code == 422
    read = client.post(f"{here}/read", files=sent("demo_executions.csv")).json()
    wrong = client.post(f"{here}/check", files=sent("demo_executions.csv"), data={"rules": rules(read, timeZone="Mars/Olympus")})
    assert wrong.status_code == 422 and wrong.json()["message"] == "This time zone is not known."
    assert client.post(f"{here}/check", files=sent("demo_executions.csv"), data={"rules": "not json"}).json()["code"] == "INVALID_REQUEST"
