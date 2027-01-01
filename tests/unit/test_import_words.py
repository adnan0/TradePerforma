"""The words of the import pages."""
from types import SimpleNamespace as Made

import pytest

from trade_performer.application.use_cases.import_fix import FixImportResult
from trade_performer.domain.enums import FixStatus
from trade_performer.domain.models import FieldError
from trade_performer.domain.policies.validation import CANONICAL_FIELDS
from trade_performer.presenters import imports


def log(*statuses, version="FIX44"):
    return FixImportResult([Made(status=x, version=version) for x in statuses], [], [])


@pytest.mark.parametrize("error,title,text", [
    (FieldError("MISSING_FIELD", "price", "", "price is required"), "Price: empty", "Price is required."),
    (FieldError("INVALID_VALUE", "quantity", "-5", "quantity must be greater than 0"), "Quantity: −5", "Quantity must be greater than 0."),
    (FieldError("INVALID_VALUE", "executed_at", "2026-08-03", "executed_at has a date but no time"), "Time of the fill: 2026-08-03", "Time of the fill has a date but no time."),
    (FieldError("NON_EQUITY", "symbol", "SPX", "This is an option symbol; only US-listed equities are supported"), "Symbol: SPX",
     "This is an option symbol; only US-listed equities are supported.")], ids=lambda x: x if isinstance(x, str) else x.field)
def test_a_rejected_row_says_what_is_wrong_with_it(error, title, text):
    assert (imports.rejected_title(error), imports.rejected_text(error)) == (title, text)


def test_no_field_has_the_name_of_the_program():
    assert all("_" not in imports.field_text(x) and imports.field_text(x)[0].isupper() for x in CANONICAL_FIELDS)


def test_every_result_of_a_message_is_counted_and_explained():
    assert set(imports.NOT_USED) == set(FixStatus) - {FixStatus.VALID}
    every = log(*FixStatus, FixStatus.VALID)
    assert imports.rejected_messages(every) == 5 and len(imports.not_used(every)) == len(FixStatus) - 1
    assert imports.not_used(log(FixStatus.BAD_CHECKSUM, FixStatus.BAD_CHECKSUM, FixStatus.REPLAY)) == [
        (FixStatus.BAD_CHECKSUM, "2 messages with a wrong checksum.", "Changed or cut off on the way."), (FixStatus.REPLAY, "1 message sent again.", "Counted once.")]


def test_a_log_is_described_in_one_sentence():
    assert imports.log_summary(log(FixStatus.VALID)) == "1 message in FIX 4.4 makes 0 orders."
    assert imports.log_summary(log(FixStatus.BAD_FRAMING, FixStatus.BAD_FRAMING, version=None)) == "2 messages make 0 orders."
