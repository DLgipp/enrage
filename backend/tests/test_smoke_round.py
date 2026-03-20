import itertools

import pytest

from app.game.state import GameRoom, PlayerState
from app.room_manager import RoomManager


def make_player(player_id: str, name: str) -> PlayerState:
    return PlayerState(player_id=player_id, name=name, tokens=0)


@pytest.mark.asyncio
async def test_smoke_round_build_raid_combat_pass(monkeypatch):
    rm = RoomManager()

    room = GameRoom(room_id="r_smoke", host_player_id="host", players={})
    room.players = {"host": make_player("host", "Host"), "p2": make_player("p2", "P2")}
    rm.rooms[room.room_id] = room

    # Make combat deterministic: attackerDice=6, defenderDice=1.
    dice_cycle = itertools.cycle([6, 1])
    monkeypatch.setattr("app.room_manager.roll_d6", lambda: next(dice_cycle))

    await rm._start_game(room, "host")
    assert room.phase == "build"

    # Choose first available attack/defense for each player.
    for pid in list(room.players.keys()):
        p = room.players[pid]
        attack = next(
            (
                c
                for c in p.hand
                if rm.card_defs[c.def_id].type == "attack"
                and rm.card_defs[c.def_id].effect.get("type") == "strength_bonus"
            ),
            None,
        )
        defense = next(
            (
                c
                for c in p.hand
                if rm.card_defs[c.def_id].type == "defense"
                and rm.card_defs[c.def_id].effect.get("type") == "strength_bonus"
            ),
            None,
        )
        placements = []
        if attack is not None:
            placements.append({"slot": "attack", "cardInstanceId": attack.instance_id})
        if defense is not None:
            placements.append({"slot": "defense", "cardInstanceId": defense.instance_id})
        await rm._process_player_action(
            room,
            pid,
            "buildCommit",
            {"placements": placements},
        )

    assert room.phase == "raid"

    # Active raider attacks the other player.
    active_raider = room.startingPlayerOrder[room.raidIndex]
    target = "p2" if active_raider == "host" else "host"
    await rm._process_player_action(room, active_raider, "raidAttack", {"targetPlayerId": target})
    assert room.phase == "combat"
    assert room.combat is not None

    # Defender starts actions; end combat quickly with two passes.
    defender_id = room.combat.defender_id
    attacker_id = room.combat.attacker_id

    await rm._process_player_action(room, defender_id, "combatPass", {})
    assert room.combat is not None
    await rm._process_player_action(room, attacker_id, "combatPass", {})

    # Combat should have been resolved and cleared.
    assert room.combat is None
    assert room.phase in ("raid", "draw", "build", "game_over")

