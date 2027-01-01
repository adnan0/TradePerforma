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
