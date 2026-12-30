"""Read the files of the order cost model. Without them, or when one is faulty, the app works without expected costs: slippage is then scored with a fixed limit."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from trade_performer.domain.services.order_cost import OrderCostModel

log = logging.getLogger(__name__)
FILES = ("model.json", "day_pattern.json")


def load_order_cost_model(folder: Path) -> OrderCostModel | None:
    missing = [name for name in FILES if not (folder / name).is_file()]
    if missing:
        log.warning("The order cost model is not used, because %s has no %s.", folder, " and no ".join(missing))
        return None
    try:
        return OrderCostModel(*(_json(folder / name) for name in FILES))
    except (OSError, ValueError) as exc:
        log.warning("The order cost model in %s is not used: %s", folder, exc)
        return None


def _json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path.name} is not a JSON file ({exc})") from exc
