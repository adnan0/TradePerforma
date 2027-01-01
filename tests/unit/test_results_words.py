"""The words of the overview."""
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as Made

import pytest

from trade_performer.application.use_cases.read_run import RunView
from trade_performer.presenters import results


def view(*pnls, basis="NET"):
    trades = [Made(trade_id=i, status="CLOSED", exit_at=i, exit_trade_date=date(2026, 10, 1) + timedelta(days=i), net_pnl=D(x), gross_pnl=D(x)) for i, x in enumerate(pnls)]
    fall = D(0)
    total = peak = D(0)
    for x in pnls:
        total += D(x)
        peak = max(peak, total)
        fall = max(fall, peak - total)
    drawdown = Made(metric_name="max_drawdown", group_by=None, value=fall if pnls else None)
    return RunView(Made(parameters={"basis": basis}), [drawdown], {}, trades, {}, [], [], False)


@pytest.mark.parametrize("pnls,note", [
    ((5, 10, -3, 2, -8, 20), "After the peak on 2 Oct"),            # The fall of 9 from the peak of 15, not the one of 3
    ((-5, -1, 20), "From the start"), ((5, -5, 5, -6), "After the peak on 1 Oct"), ((1, 2, 3), ""), ((), "")], ids=str)
def test_the_drawdown_says_where_it_began(pnls, note):
    assert results.drawdown_note(view(*pnls)) == note


@pytest.mark.parametrize("days,text", [
    ([date(2026, 12, 28), date(2026, 8, 3)], "3 Aug to 28 Dec 2026"), ([date(2026, 12, 28)], "28 Dec 2026"), ([date(2025, 12, 30), date(2026, 1, 2)], "30 Dec 2025 to 2 Jan 2026")], ids=str)
def test_the_period_has_the_year_once(days, text):
    assert results.period_text(days) == text


@pytest.mark.parametrize("value,text", [
    ("0.05", "These differences are larger than chance explains: random groups differ this much in fewer than 1 of 100 cases."),
    ("4.9", "These differences are larger than chance explains: random groups differ this much in 5 of 100 cases."),
    ("5", "These differences may be only chance: random groups differ this much in 5 of 100 cases."), (None, "")])
def test_chance_is_explained(value, text):
    assert results.chance_note(Made(value=value and D(value))) == text and results.chance_note(None) == ""


def test_the_chart_is_told_in_words():
    assert results.curve_words("Net P&L", 402, "$5,530.12 on 16 Oct", D("-12.5")) == "Cumulative net P&L of 402 closed trades. Highest point $5,530.12 on 16 Oct. End −$12.50."
    assert results.curve_words("Gross P&L", 1, "", D(-3)) == "Cumulative gross P&L of 1 closed trade. End −$3.00."


# ---- the page of one analysis
@pytest.mark.parametrize("value,title,text", [
    ("34.2", "The difference in average P&L per trade may be only chance.", "the averages would differ at least this much in 34 of 100 cases."),
    ("0.4", "The averages of these groups differ more than chance explains.", "a difference this large would appear in fewer than 1 of 100 cases.")])
def test_chance_is_explained_in_full(value, title, text):
    words = results.chance_text(Made(value=D(value), sample_size=57))
    assert words[0] == title and "If the same 57 trades were dealt out to these groups at random" in words[1] and text in words[1]
    assert results.chance_text(None) is None and results.chance_text(Made(value=None, sample_size=0)) is None


def test_the_drawdown_is_told_in_words():
    assert results.drawdown_words(402, "−$4,351.70 on 24 Dec") == "Drawdown of 402 closed trades. Lowest point −$4,351.70 on 24 Dec."
    assert results.drawdown_words(1, "") == "Drawdown of 1 closed trade. The total never fell below an earlier highest point."


@pytest.mark.parametrize("trades,still_open,text", [
    (410, 8, "410 trades match, 8 of them are still open"), (1200, 1, "1,200 trades match, 1 of them is still open"), (1, 0, "1 trade matches"), (0, 0, "No trades match"),
    (1, 1, "1 trade matches, but it is still open"), (3, 3, "3 trades match, but all of them are still open")])
def test_a_selection_is_counted(trades, still_open, text):
    assert results.matching_text(trades, still_open) == text


def test_settings_have_names_and_no_long_lists():
    lines = results.settings_lines({"basis": "NET", "starting_equity": None, "config": {"sample": {"min_group": 10}, "rules": {"allowed_sessions": []}}, "market_data": ["a", "b"],
                                    "filters": {"symbols": ["AAPL", "MSFT"], "trades": ["x"] * 3}, "one_price": True})
    assert lines == [("Basis", "NET"), ("Starting equity", "Not set"), ("Sample, min group", "10"), ("Rules, allowed sessions", "Not set"), ("Market data", "2 series of prices"),
                     ("Filters, symbols", "AAPL, MSFT"), ("Filters, trades", "3 trades chosen in the blotter"), ("One price", "Yes")]


def test_notices_have_no_codes():
    run = Made(warnings=["NOT_EVALUATED: These rules have no limit set: max_position_value, allowed_sessions.", "OPEN_TRADES: 8 open trades are listed."],
               parameters={"not_evaluated": ["rules.max_loss_per_trade", "rules.max_position_value"]})
    assert results.notices(Made(run=run)) == ["These rules have no limit set: limit for the value of a position, allowed trading hours.", "8 open trades are listed."]
    assert results.not_evaluated(Made(run=run)) == "loss limit per trade, limit for the value of a position"
