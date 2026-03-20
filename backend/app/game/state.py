from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any


def new_id(prefix: str = "id") -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


@dataclass
class CardInstance:
    instance_id: str
    def_id: str
    owner_id: str  # player who currently has the card (or who had it originally)

    def to_public(self) -> dict[str, Any]:
        return {
            "instanceId": self.instance_id,
            "defId": self.def_id
        }


@dataclass
class BoardSlot:
    # One card per slot (attack/defense)
    card: CardInstance | None = None
    faceUp: bool = False


@dataclass
class PlayerState:
    player_id: str
    name: str
    tokens: int = 0
    hand: list[CardInstance] = field(default_factory=list)
    slots: dict[str, BoardSlot] = field(default_factory=lambda: {"attack": BoardSlot(), "defense": BoardSlot()})

    # Raid phase
    attacksRemaining: int = 0
    extraAttacksGranted: int = 0  # for logging/debug; affects attacksRemaining

    # Build phase
    buildCommitted: bool = False

    # Combat phase
    interventionUsedThisCombat: bool = False
    pendingTieDecision: bool = False


@dataclass
class CombatState:
    attacker_id: str
    defender_id: str

    # pre-adjust step for swap-dice mechanics
    status: str = "actions"  # pre_adjust | actions | tie_resolution | resolving
    preAdjustPromptSide: str | None = None  # "attacker" | "defender"
    preAdjustRemainingSides: list[str] = field(default_factory=list)

    attackerDice: int = 0
    defenderDice: int = 0
    attackerStrengthMod: int = 0
    defenderStrengthMod: int = 0

    attackerSmallerWins: bool = False
    defenderSmallerWins: bool = False

    # turn order for main combat actions
    currentTurnPlayerId: str | None = None
    consecutivePasses: int = 0
    lastActionWasPass: bool = False
    lastAbilityApplied: dict[str, Any] | None = None

    # ability/pending outcomes
    loserLoseCardsPenalty: dict[str, Any] | None = None  # {amount:int}

    # intervention can happen anytime while combat is active
    interventionActive: bool = True

    # tie resolution choices
    tieDecisionAttackerRemoveDefenderDefense: bool | None = None
    tieDecisionDefenderRemoveAttackerAttack: bool | None = None

    log: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class GameRoom:
    room_id: str
    host_player_id: str
    players: dict[str, PlayerState] = field(default_factory=dict)  # player_id -> state

    phase: str = "lobby"  # draw | build | raid | combat | end_round | game_over
    roundNumber: int = 1
    startingPlayerOrder: list[str] = field(default_factory=list)  # order for raid selection
    raidIndex: int = 0

    # card resources
    deck: list[CardInstance] = field(default_factory=list)
    discard: list[CardInstance] = field(default_factory=list)

    # combat sub-state
    combat: CombatState | None = None

    # convenience
    buildPlacementsExpected: int = 0

    gameWinnerId: str | None = None

