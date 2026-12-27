from decimal import Decimal

import pytest
from helpers import FIXTURES

from trade_performer.domain.enums import ExecutionState, FixStatus, OrderStatus
from trade_performer.domain.services.fix_lifecycle import LifecycleReconstructor
from trade_performer.infrastructure.ingestion.fix_parser import parse_log, parse_message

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
