from __future__ import annotations

from typing import Any

from .game.state import GameRoom


def card_instance_to_ui(card_inst) -> dict[str, Any]:
    return {
        "instanceId": card_inst.instance_id,
        "defId": card_inst.def_id
    }


def slot_to_ui(slot, card_defs: dict[str, Any]) -> dict[str, Any] | None:
    if slot.card is None:
        return None
    return {
        "instanceId": slot.card.instance_id,
        "defId": slot.card.def_id,
        "name": card_defs[slot.card.def_id].name,
        "faceUp": slot.faceUp,
        "type": card_defs[slot.card.def_id].type
    }


def public_state_for_player(room: GameRoom, player_id: str, card_defs: dict[str, Any]) -> dict[str, Any]:
    player = room.players[player_id]

    # Own hand: full.
    own_hand = [
        {
            "instanceId": c.instance_id,
            "defId": c.def_id,
            "name": card_defs[c.def_id].name,
            "type": card_defs[c.def_id].type
        }
        for c in player.hand
    ]

    # Others: hide hand content.
    players_ui: list[dict[str, Any]] = []
    for pid, p in room.players.items():
        p_ui: dict[str, Any] = {
            "id": pid,
            "name": p.name,
            "tokens": p.tokens,
            "attacksRemaining": p.attacksRemaining
        }
        if pid == player_id:
            p_ui["hand"] = own_hand
            p_ui["buildCommitted"] = p.buildCommitted
            p_ui["interventionUsedThisCombat"] = p.interventionUsedThisCombat
        else:
            p_ui["handCount"] = len(p.hand)
        p_ui["slots"] = {
            "attack": slot_to_ui(p.slots["attack"], card_defs),
            "defense": slot_to_ui(p.slots["defense"], card_defs)
        }
        players_ui.append(p_ui)

    combat_ui: dict[str, Any] | None = None
    if room.combat is not None:
        c = room.combat
        combat_ui = {
            "attackerId": c.attacker_id,
            "defenderId": c.defender_id,
            "status": c.status,
            "preAdjustPromptSide": c.preAdjustPromptSide,
            "attackerDice": c.attackerDice,
            "defenderDice": c.defenderDice,
            "attackerStrengthMod": c.attackerStrengthMod,
            "defenderStrengthMod": c.defenderStrengthMod,
            "attackerSmallerWins": c.attackerSmallerWins,
            "defenderSmallerWins": c.defenderSmallerWins,
            "currentTurnPlayerId": c.currentTurnPlayerId,
            "consecutivePasses": c.consecutivePasses,
            "lastActionWasPass": c.lastActionWasPass,
            "tieDecisionAttackerRemoveDefenderDefense": c.tieDecisionAttackerRemoveDefenderDefense,
            "tieDecisionDefenderRemoveAttackerAttack": c.tieDecisionDefenderRemoveAttackerAttack,
            "log": c.log[-60:]
        }

    # The client needs to know who may act.
    current_prompt = None
    if room.phase == "build":
        current_prompt = "build"
    elif room.phase == "raid":
        current_prompt = "raid"
    elif room.phase == "combat":
        current_prompt = "combat"
    elif room.phase == "draw":
        current_prompt = "draw"
    elif room.phase == "end_round":
        current_prompt = "end_round"
    elif room.phase == "game_over":
        current_prompt = "game_over"

    # Raid: compute active raider for UI.
    raid_active_player_id = None
    if room.phase == "raid" and room.startingPlayerOrder:
        eligible: list[str] = []
        for pid in room.startingPlayerOrder:
            p = room.players[pid]
            if p.attacksRemaining > 0:
                eligible.append(pid)
        if eligible:
            # pick first eligible after raidIndex
            for offset in range(len(room.startingPlayerOrder)):
                idx = (room.raidIndex + offset) % len(room.startingPlayerOrder)
                pid = room.startingPlayerOrder[idx]
                if room.players[pid].attacksRemaining > 0:
                    raid_active_player_id = pid
                    break

    return {
        "roomId": room.room_id,
        "hostPlayerId": room.host_player_id,
        "phase": room.phase,
        "roundNumber": room.roundNumber,
        "currentPrompt": current_prompt,
        "players": players_ui,
        "combat": combat_ui,
        "raidActivePlayerId": raid_active_player_id,
        "winnerId": room.gameWinnerId
    }

