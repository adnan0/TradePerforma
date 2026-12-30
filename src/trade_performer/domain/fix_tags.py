"""The FIX tags that the application reads or writes, in words. Names and values follow the FIX 4.2, 4.4, and 5.0 SP2 dictionaries."""
from __future__ import annotations

# The application's own name in tags 49 and 56, and the name that stands there for a broker when none was given.
APP_ID, NO_BROKER = "TRADEPERFORMER", "UNKNOWN"
# FIX has no tag for these values. Tags 20000 to 39999 are free for agreements between two parties, so these three are
# read only in messages that the application wrote itself. In another firm's log they could mean anything.
STRATEGY, PLANNED_STOP, PLANNED_TARGET = 20001, 20002, 20003
# TargetStrategy (847) has three standard values. Those from 1000 upwards are free as well. Stored tickets contain these codes, so they never change.
VWAP, POV, MINIMISE_IMPACT = "1", "2", "3"
OTHER, TWAP, SHORTFALL, TARGET_CLOSE, ICEBERG, LIQUIDITY = "1000", "1001", "1002", "1003", "1004", "1005"
# OrdType (40) of orders that wait before they can be filled: stop, stop limit, market on close, on close, limit on close, market if touched, pegged
WAITING_TYPES = ("3", "4", "5", "A", "B", "J", "P")

NAMES = {
    "8": "BeginString", "9": "BodyLength", "35": "MsgType", "34": "MsgSeqNum", "49": "SenderCompID", "56": "TargetCompID", "52": "SendingTime",
    "43": "PossDupFlag", "122": "OrigSendingTime", "1128": "ApplVerID", "10": "CheckSum",
    "11": "ClOrdID", "41": "OrigClOrdID", "37": "OrderID", "17": "ExecID", "19": "ExecRefID", "20": "ExecTransType", "150": "ExecType", "39": "OrdStatus",
    "55": "Symbol", "167": "SecurityType", "460": "Product", "15": "Currency", "54": "Side", "38": "OrderQty", "40": "OrdType", "44": "Price", "99": "StopPx",
    "60": "TransactTime", "32": "LastQty", "31": "LastPx", "14": "CumQty", "151": "LeavesQty", "6": "AvgPx",
    "12": "Commission", "13": "CommType", "479": "CommCurrency", "136": "NoMiscFees", "58": "Text",
    "21": "HandlInst", "529": "OrderRestrictions", "847": "TargetStrategy", "848": "TargetStrategyParameters", "849": "ParticipationRate",
    "168": "EffectiveTime", "126": "ExpireTime", "110": "MinQty", "111": "MaxFloor",
}
OWN_NAMES = {str(STRATEGY): "Strategy (own tag)", str(PLANNED_STOP): "Planned stop (own tag)", str(PLANNED_TARGET): "Planned target (own tag)"}
VALUES = {
    "35": {"D": "New order", "G": "Replace request", "F": "Cancel request", "8": "Execution report"},
    "43": {"Y": "Possible repeat", "N": "Not a repeat"},
    "20": {"0": "New", "1": "Cancel", "2": "Correct", "3": "Status"},
    "150": {"0": "New", "1": "Partial fill", "2": "Fill", "3": "Done for day", "4": "Cancelled", "5": "Replaced", "6": "Pending cancel", "7": "Stopped",
            "8": "Rejected", "9": "Suspended", "A": "Pending new", "B": "Calculated", "C": "Expired", "D": "Restated", "E": "Pending replace",
            "F": "Full or partial fill", "G": "Trade corrected", "H": "Trade cancelled", "I": "Order status"},
    "39": {"0": "New", "1": "Partially filled", "2": "Filled", "3": "Done for day", "4": "Cancelled", "5": "Replaced", "6": "Pending cancel", "7": "Stopped",
           "8": "Rejected", "9": "Suspended", "A": "Pending new", "B": "Calculated", "C": "Expired", "D": "Accepted for bidding", "E": "Pending replace"},
    "460": {"5": "Equity"},
    "54": {"1": "Buy", "2": "Sell", "5": "Sell short", "6": "Sell short exempt"},
    "40": {"1": "Market", "2": "Limit", "3": "Stop", "4": "Stop limit"},
    "13": {"1": "Per share", "2": "Share of the value", "3": "Total amount"},
    "21": {"1": "Automated, without the broker's intervention", "2": "Automated, the broker may intervene", "3": "Manual order"},
    "529": {"D": "Not algorithmic", "E": "Algorithmic"},
    "847": {VWAP: "VWAP", POV: "POV", MINIMISE_IMPACT: "Minimise market impact"},
}
OWN_VALUES = {"847": {OTHER: "Other algorithm", TWAP: "TWAP", SHORTFALL: "Implementation shortfall", TARGET_CLOSE: "Target close", ICEBERG: "Iceberg",
                      LIQUIDITY: "Liquidity seeking"}}


def is_own(sender: str | None, target: str | None) -> bool:
    """Was this message written by the application? Only then is the meaning of its own tags certain."""
    return APP_ID in (sender, target)


def tag_name(tag: str, own: bool = False) -> str:
    return NAMES.get(tag) or (OWN_NAMES.get(tag, "") if own else "")


def meaning(tag: str, value: str, own: bool = False, algorithm: str | None = None) -> str:
    """The value in words, or nothing when it speaks for itself or is not known. `algorithm` is tag 847 of the same message."""
    if tag == "849":
        try:
            return f"{'At most ' if algorithm not in (None, POV) else ''}{float(value) * 100:g}% of the market volume"
        except ValueError:
            return ""
    return VALUES.get(tag, {}).get(value) or (OWN_VALUES.get(tag, {}).get(value, "") if own else "")
