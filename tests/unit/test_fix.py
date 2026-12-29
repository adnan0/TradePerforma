from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from helpers import FIXTURES

from trade_performer.application.use_cases.blotter import read_algorithm
from trade_performer.domain.algorithms import ALGORITHMS
from trade_performer.domain.enums import ExecutionState, ExecutionType, FixStatus, OrderStatus
from trade_performer.domain.fix_tags import APP_ID, NO_BROKER, meaning, tag_name
from trade_performer.domain.services.fix_lifecycle import LifecycleReconstructor
from trade_performer.infrastructure.ingestion.fix_parser import parse_log, parse_message
from trade_performer.infrastructure.ingestion.fix_writer import fix_message, fix_value, is_safe

GF02 = (FIXTURES / "gf02.fix").read_text().split()


def make(body: str, version: str = "FIX.4.4") -> str:
    b = body.replace("|", "\x01") + "\x01"
    m = f"8={version}\x019={len(b.encode())}\x01{b}"
    return f"{m}10={sum(m.encode()) % 256:03d}\x01"


def report(seq, exec_id, second, extra, qty=100, px="50.00", exec_type="F", version="FIX.4.4"):
    return make(f"35=8|49=TPBROKER|56=TPCLIENT|34={seq}|52=20261214-14:35:{second:02d}|37=B-1|11=ORD-1|17={exec_id}|150={exec_type}|55=TESTA|54=1"
                f"|38=200|32={qty}|31={px}|60=20261214-14:35:{second:02d}{extra}", version)


def run(lines, clock):
    messages = parse_log("\n".join(lines))
    return messages, LifecycleReconstructor(clock).run(messages)


def test_gf02(clock):
    messages, r = run(GF02, clock)
    assert [m.status for m in messages] == [FixStatus.VALID] * 3 + [FixStatus.REPLAY]
    [order] = r.orders
    assert (order.status, order.cum_qty, order.avg_price, len(order.executions)) == (OrderStatus.FILLED, 200, Decimal("50.03"), 2)
    assert not order.warnings and not r.warnings


def test_gf02_replay_without_original(clock):
    messages, r = run([GF02[0], GF02[2], GF02[3]], clock)
    assert len(r.executions) == 2 and [w[1] for w in r.warnings] == ["REPLAY_WITHOUT_ORIGINAL"]


def test_identical_message_is_duplicate(clock):
    messages, r = run([GF02[0], GF02[1], GF02[1]], clock)
    assert messages[2].status is FixStatus.DUPLICATE and len(r.executions) == 1


def test_soh_and_pipe_give_the_same_result():
    soh = GF02[1].replace("|", "\x01")
    a, b = parse_message(GF02[1], 1), parse_message(soh, 1)
    assert a.status is b.status is FixStatus.VALID and a.message_hash == b.message_hash and a.raw == GF02[1]


@pytest.mark.parametrize("raw,status", [
    (GF02[1].replace("10=097", "10=098"), FixStatus.BAD_CHECKSUM),
    (GF02[1].replace("9=179", "9=178"), FixStatus.BAD_LENGTH),
    (GF02[1].replace("|37=B-1|", "|oops|"), FixStatus.BAD_FRAMING),
    ("hello world", FixStatus.BAD_FRAMING),
    (make("35=8|49=B", "FIX.4.0"), FixStatus.UNSUPPORTED_VERSION),
    (make("35=0|49=B"), FixStatus.UNSUPPORTED_TYPE),
])
def test_bad_messages_are_kept_with_a_reason(raw, status):
    m = parse_message(raw, 1)
    assert m.status is status and m.reason and m.raw == raw


def test_logger_prefix_and_two_messages_on_one_line():
    line = "2026-12-14 14:35:01,000 INFO " + GF02[0] + GF02[1]
    assert [m.status for m in parse_log(line)] == [FixStatus.VALID] * 2


def test_cancelled_fill_is_removed_from_totals(clock):
    _, r = run([GF02[0], report(3, "E1", 1, ""), report(4, "E2", 2, "|19=E1", exec_type="H")], clock)
    [o] = r.orders
    assert o.executions[0].state is ExecutionState.CANCELLED and o.cum_qty == 0


def test_corrected_fill_replaces_the_old_one(clock):
    _, r = run([GF02[0], report(3, "E1", 1, ""), report(4, "E2", 2, "|19=E1", px="50.10", exec_type="G")], clock)
    [o] = r.orders
    assert [e.state for e in o.executions] == [ExecutionState.SUPERSEDED, ExecutionState.ACTIVE] and str(o.avg_price) == "50.10"


def test_fix42_cancel_uses_exec_trans_type(clock):
    _, r = run([report(3, "E1", 1, "|20=0", exec_type="1", version="FIX.4.2"),
                report(4, "E2", 2, "|20=1|19=E1", exec_type="1", version="FIX.4.2")], clock)
    assert len(r.executions) == 1 and r.executions[0].state is ExecutionState.CANCELLED


def test_option_is_not_accepted(clock):
    messages, r = run([make("35=D|49=C|56=B|34=1|52=20261214-14:35:00|11=X|55=TESTA|54=1|167=OPT|60=20261214-14:35:00")], clock)
    assert messages[0].status is FixStatus.INCOMPLETE and not r.orders


def test_cum_qty_mismatch_is_reported_not_adopted(clock):
    _, r = run([GF02[0], report(3, "E1", 1, "|14=150|6=50.00")], clock)
    assert r.orders[0].cum_qty == 100 and "CumQty" in r.orders[0].warnings[0]


# ---- fees, and who made the decision
@pytest.mark.parametrize("tags,fees", [
    ("|12=0.01|13=1", "1.00"),                  # Per share, 100 shares
    ("|12=.0005|13=2", "2.5"),                  # Part of the value, 100 × 50.00
    ("|12=1.25|13=3", "1.25"),
    ("|12=0|13=3", "0"),
    ("", None),
])
def test_the_commission_of_a_fill_becomes_its_fees(clock, tags, fees):
    _, r = run([GF02[0], report(3, "E1", 1, tags)], clock)
    assert r.executions[0].fees == (None if fees is None else Decimal(fees)) and not r.orders[0].warnings


@pytest.mark.parametrize("tags,reason", [("|12=1.25", "tag 13"), ("|12=1.25|13=9", "tag 13"), ("|12=1.25|13=3|479=EUR", "US dollars"), ("|12=1.25|13=3|136=2", "tag 136")])
def test_an_unclear_commission_is_unknown_and_reported(clock, tags, reason):
    _, r = run([GF02[0], report(3, "E1", 1, tags)], clock)
    assert r.executions[0].fees is None and reason in r.orders[0].warnings[0]


@pytest.mark.parametrize("tags,kind", [
    ("|847=1", "ALGO"), ("|529=1 E", "ALGO"), ("|21=3", "MANUAL"), ("|529=D", "MANUAL"),
    ("", "UNKNOWN"), ("|21=1", "UNKNOWN"), ("|847=0", "UNKNOWN"),
    ("|21=3|847=1", "UNKNOWN"),                 # The tags contradict each other
])
def test_manual_or_algorithmic_is_read_only_where_a_tag_says_it(clock, tags, kind):
    _, r = run([GF02[0], report(3, "E1", 1, tags)], clock)
    assert r.executions[0].execution_type is ExecutionType(kind)


def test_own_tags_count_only_in_own_messages(clock):
    """Tags 20000 to 39999 mean whatever two parties agreed, so in the log of a broker they are not a strategy."""
    own = "|20001=ORB-1|20002=49.5|20003=52"
    _, theirs = run([GF02[0], report(3, "E1", 1, own)], clock)
    assert (theirs.executions[0].strategy_id, theirs.executions[0].planned_stop_price) == (None, None)
    line = make(f"35=8|49={NO_BROKER}|56={APP_ID}|34=1|52=20261214-14:35:01|37=B-1|11=ORD-1|17=E1|150=F|55=TESTA|54=1|38=100|32=100|31=50|60=20261214-14:35:01{own}")
    _, ours = run([line], clock)
    e = ours.executions[0]
    assert (e.strategy_id, e.planned_stop_price, e.planned_target_price, e.broker) == ("ORB-1", Decimal("49.5"), 52, None)
    assert tag_name("20001") == "" and tag_name("20001", own=True).startswith("Strategy")


# ---- writing
def test_written_messages_are_valid():
    """BodyLength and CheckSum count bytes, so letters outside ASCII are the case that goes wrong."""
    m = parse_message(fix_message((35, 8), (49, "Börse Zürich"), (56, APP_ID), (58, None), (1, ""), (38, Decimal("1E+2"))), 1)
    assert m.status is FixStatus.VALID and (m.get(49), m.get(38)) == ("Börse Zürich", "100") and not {"58", "1"} & set(m.tags)


def test_values_are_written_as_fix_expects_them():
    new_york = datetime(2025, 3, 7, 9, 45, 1, 250000, tzinfo=timezone(timedelta(hours=-5)))
    assert [fix_value(x) for x in (Decimal("187.500"), Decimal("0.05"), Decimal("100"), 2, new_york)] == ["187.5", "0.05", "100", "2", "20250307-14:45:01.250"]
    assert datetime.strptime(fix_value(new_york)[:17], "%Y%m%d-%H:%M:%S").replace(tzinfo=UTC) == new_york.replace(microsecond=0)


@pytest.mark.parametrize("text", ["A|847=1", "A\x01847=1", "A\n8=FIX.4.4"])
def test_a_value_cannot_add_tags(text):
    assert not is_safe(text)
    with pytest.raises(ValueError):
        fix_message((35, 8), (20001, text))


def test_tags_are_explained_in_words():
    assert (meaning("54", "5"), meaning("849", ".05"), meaning("847", "1")) == ("Sell short", "5% of the market volume", "VWAP")
    assert meaning("847", "1001") == "" and meaning("847", "1001", own=True) == "TWAP" and meaning("31", "50.00") == ""
    assert (meaning("849", ".05", algorithm="2"), meaning("849", ".05", algorithm="1")) == ("5% of the market volume", "At most 5% of the market volume")


def test_settings_without_names_are_shown_as_they_are():
    """The first tickets had one free text for all settings."""
    found = read_algorithm({"49": APP_ID, "847": "1001", "848": "Start 10:00; end=11:00"})
    assert (found.name, found.settings) == ("TWAP", (("Settings", "Start 10:00; end=11:00"),))


def test_the_codes_of_the_algorithms_stay_the_same():
    """Stored tickets contain them."""
    assert {code: x.name for code, x in ALGORITHMS.items()} == {
        "1": "VWAP", "2": "POV", "3": "Minimise market impact", "1000": "Other algorithm", "1001": "TWAP", "1002": "Implementation shortfall", "1003": "Target close",
        "1004": "Iceberg", "1005": "Liquidity seeking"}
