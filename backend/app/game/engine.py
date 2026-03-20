from __future__ import annotations

import random
import uuid
from typing import Any

from .state import CardInstance, CombatState, GameRoom, PlayerState


def make_uuid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def roll_d6() -> int:
    return random.randint(1, 6)


def create_deck(card_defs: dict[str, Any]) -> list[CardInstance]:
    deck: list[CardInstance] = []
    for def_id, defn in card_defs.items():
        for _ in range(int(defn.count)):
            deck.append(
                CardInstance(
                    instance_id=make_uuid("card"),
                    def_id=def_id,
                    owner_id="deck",  # will be assigned when dealt
                )
            )
    random.shuffle(deck)
    return deck


def deal_card(room: GameRoom, player_id: str) -> CardInstance:
    if not room.deck:
        # Shouldn't happen in MVP (finite deck), but prevents hard crash.
        raise RuntimeError("Deck is empty")
    card = room.deck.pop()
    card.owner_id = player_id
    return card


def draw_to_hand_max(
    room: GameRoom, player: PlayerState, card_defs: dict[str, Any], base_hand_max: int = 5
) -> int:
    hand_max = calc_hand_max(room, player, card_defs, base_hand_max=base_hand_max)
    drawn = 0
    while len(player.hand) < hand_max and room.deck:
        player.hand.append(deal_card(room, player.player_id))
        drawn += 1
    return drawn


def calc_hand_max(
    room: GameRoom, player: PlayerState, card_defs: dict[str, Any], base_hand_max: int = 5
) -> int:
    max_bonus = 0
    for slot_key in ("attack", "defense"):
        slot = player.slots[slot_key]
        if slot.card is None:
            continue
        defn = card_defs[slot.card.def_id]
        effect_type = defn.effect.get("type")
        if effect_type == "hand_max_bonus":
            max_bonus += int(defn.effect.get("amount", 0))
    return base_hand_max + max_bonus


def get_board_strength_mod(
    room: GameRoom, player: PlayerState, card_defs: dict[str, Any]
) -> tuple[int, int]:
    # Returns (attackerBonus, defenderBonus) based on the board slots.
    attacker_bonus = 0
    defender_bonus = 0

    # Board semantics: attack slot only contributes to attacker side,
    # defense slot only contributes to defender side.
    if player.slots["attack"].card is not None:
        defn = card_defs[player.slots["attack"].card.def_id]
        if defn.effect.get("type") == "strength_bonus":
            attacker_bonus += int(defn.effect.get("amount", 0))
    if player.slots["defense"].card is not None:
        defn = card_defs[player.slots["defense"].card.def_id]
        if defn.effect.get("type") == "strength_bonus":
            defender_bonus += int(defn.effect.get("amount", 0))

    return attacker_bonus, defender_bonus


def has_card_def_on_slot(player: PlayerState, slot: str, card_def_id: str) -> bool:
    c = player.slots[slot].card
    return c is not None and c.def_id == card_def_id


def roll_with_dice_choose_one(defn: Any) -> int:
    # Implements dice_choose_one with "max" mode for MVP.
    dice_count = int(defn.effect.get("diceCount", 2))
    mode = defn.effect.get("mode", "max")
    rolls = [roll_d6() for _ in range(dice_count)]
    if mode == "max":
        return max(rolls)
    if mode == "min":
        return min(rolls)
    # fallback: max
    return max(rolls)


def apply_dice_choose_one(
    room: GameRoom, attacker: PlayerState, defender: PlayerState, card_defs: dict[str, Any]
) -> tuple[int, int, bool, bool]:
    # Returns (attackerDice, defenderDice, attackerPerereAvailable, defenderPerereAvailable)
    attacker_dice = roll_d6()
    defender_dice = roll_d6()

    # If attacker has "dice_choose_one" on attack slot -> reroll/choose at combat start.
    if attacker.slots["attack"].card is not None:
        a_def = card_defs[attacker.slots["attack"].card.def_id]
        if a_def.effect.get("type") == "dice_choose_one":
            attacker_dice = roll_with_dice_choose_one(a_def)

    if defender.slots["defense"].card is not None:
        d_def = card_defs[defender.slots["defense"].card.def_id]
        if d_def.effect.get("type") == "dice_choose_one":
            defender_dice = roll_with_dice_choose_one(d_def)

    attacker_perere = False
    defender_perere = False
    # Perere (swap on one) only becomes available if dice == 1.
    if attacker.slots["attack"].card is not None:
        a_def = card_defs[attacker.slots["attack"].card.def_id]
        if a_def.effect.get("type") == "swap_dice_on_one" and attacker_dice == int(
            a_def.effect.get("dieValue", 1)
        ):
            attacker_perere = True
    if defender.slots["defense"].card is not None:
        d_def = card_defs[defender.slots["defense"].card.def_id]
        if d_def.effect.get("type") == "swap_dice_on_one" and defender_dice == int(
            d_def.effect.get("dieValue", 1)
        ):
            defender_perere = True

    return attacker_dice, defender_dice, attacker_perere, defender_perere


def init_combat_state(
    room: GameRoom, attacker_id: str, defender_id: str, card_defs: dict[str, Any]
) -> CombatState:
    attacker = room.players[attacker_id]
    defender = room.players[defender_id]

    attacker_dice, defender_dice, attacker_perere, defender_perere = apply_dice_choose_one(
        room, attacker, defender, card_defs
    )

    attacker_bonus, _ = get_board_strength_mod(room, attacker, card_defs)
    _, defender_bonus = get_board_strength_mod(room, defender, card_defs)

    combat = CombatState(
        attacker_id=attacker_id,
        defender_id=defender_id,
        status="actions",
        attackerDice=attacker_dice,
        defenderDice=defender_dice,
        attackerStrengthMod=attacker_bonus,
        defenderStrengthMod=defender_bonus,
        currentTurnPlayerId=defender_id,  # rules: defender starts by default
        consecutivePasses=0,
        lastActionWasPass=False,
        attackerSmallerWins=False,
        defenderSmallerWins=False,
    )

    # If perere is available for one or both sides, require decisions before actions.
    if attacker_perere or defender_perere:
        combat.status = "pre_adjust"
        prompts: list[str] = []
        if attacker_perere:
            prompts.append("attacker")
        if defender_perere:
            prompts.append("defender")
        combat.preAdjustPromptSide = prompts[0]
        combat.log.append({"type": "system", "text": "Начало подготовки кубиков"})
        combat.preAdjustRemainingSides = prompts[1:]

    combat.log.append({"type": "system", "text": "Бой начался"})
    return combat


def calc_strength(attacker_dice: int, attacker_mod: int, defender_dice: int, defender_mod: int) -> tuple[int, int]:
    return attacker_dice + attacker_mod, defender_dice + defender_mod

