from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CardDef:
    id: str
    name: str
    type: str  # attack | defense | ability
    count: int
    effect: dict[str, Any]


def load_card_defs(cards_json_path: str | Path) -> dict[str, CardDef]:
    path = Path(cards_json_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    card_defs: dict[str, CardDef] = {}
    for c in raw["cards"]:
        card_defs[c["id"]] = CardDef(
            id=c["id"],
            name=c["name"],
            type=c["type"],
            count=int(c["count"]),
            effect=dict(c["effect"]),
        )
    return card_defs


def default_cards_json_path() -> Path:
    # backend/app/cards/loader.py -> backend/app/cards
    return Path(__file__).resolve().parent / "cards.json"

