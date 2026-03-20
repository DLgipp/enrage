import pytest

from app.game.state import CardInstance, CombatState, GameRoom, PlayerState
from app.room_manager import RoomManager


def make_player(player_id: str, name: str) -> PlayerState:
    return PlayerState(player_id=player_id, name=name, tokens=5)


def test_leader_breaks_tie_defender_wins():
    rm = RoomManager()
    room = GameRoom(room_id="r1", host_player_id="p1", players={})

    p1 = make_player("p1", "A")
    p2 = make_player("p2", "B")

    # Defender has leader on defense slot.
    p2.slots["defense"].card = CardInstance(instance_id="c1", def_id="leader", owner_id="p2")

    room.players = {"p1": p1, "p2": p2}
    combat = CombatState(attacker_id="p1", defender_id="p2", attackerDice=3, defenderDice=3)
    combat.attackerStrengthMod = 0
    combat.defenderStrengthMod = 0
    room.combat = combat

    outcome = rm._determine_outcome(room, combat)
    assert outcome == "defender_win"


@pytest.mark.asyncio
async def test_attacker_win_token_steal_reduced_by_cache():
    rm = RoomManager()
    room = GameRoom(room_id="r1", host_player_id="p1", players={})
    room.startingPlayerOrder = ["p1", "p2"]

    attacker = make_player("p1", "A")
    defender = make_player("p2", "B")
    defender.tokens = 5
    attacker.tokens = 0

    # Attack board: Разорители (+1 steal bonus on win)
    attacker.slots["attack"].card = CardInstance(instance_id="atk1", def_id="raiders", owner_id="p1")
    # Defender board: Схрон (-1 steal, not below 1)
    defender.slots["defense"].card = CardInstance(instance_id="def1", def_id="cache", owner_id="p2")

    room.players = {"p1": attacker, "p2": defender}
    combat = CombatState(attacker_id="p1", defender_id="p2", attackerDice=5, defenderDice=1)
    combat.attackerStrengthMod = 0
    combat.defenderStrengthMod = 0
    combat.status = "actions"
    combat.consecutivePasses = 0
    room.combat = combat

    # Keep raid from ending automatically.
    attacker.attacksRemaining = 1
    defender.attacksRemaining = 1
    await rm._finish_combat_and_return_to_raid(room)

    # Base steal = 1 + bonus(1) = 2, reduced by cache(1) => max(1, 2-1)=1
    assert attacker.tokens == 1
    assert defender.tokens == 4


@pytest.mark.asyncio
async def test_tie_resolution_removes_chosen_cards():
    rm = RoomManager()
    room = GameRoom(room_id="r1", host_player_id="p1", players={})
    room.startingPlayerOrder = ["p1", "p2"]

    attacker = make_player("p1", "A")
    defender = make_player("p2", "B")

    attacker.slots["attack"].card = CardInstance(instance_id="atk1", def_id="siege_tower", owner_id="p1")
    defender.slots["defense"].card = CardInstance(instance_id="def1", def_id="militia", owner_id="p2")

    room.players = {"p1": attacker, "p2": defender}
    combat = CombatState(attacker_id="p1", defender_id="p2", attackerDice=3, defenderDice=3)
    combat.attackerStrengthMod = 0
    combat.defenderStrengthMod = 0
    combat.status = "tie_resolution"
    combat.tieDecisionAttackerRemoveDefenderDefense = True
    combat.tieDecisionDefenderRemoveAttackerAttack = True
    room.combat = combat

    attacker.attacksRemaining = 1
    defender.attacksRemaining = 1
    await rm._finish_combat_and_return_to_raid(room)

    assert defender.slots["defense"].card is None
    assert attacker.slots["attack"].card is None


@pytest.mark.asyncio
async def test_intervention_adds_strength_without_turn_change():
    rm = RoomManager()
    room = GameRoom(room_id="r1", host_player_id="p1", players={})
    room.startingPlayerOrder = ["p1", "p2", "p3"]

    attacker = make_player("p1", "A")
    defender = make_player("p2", "B")
    intervener = make_player("p3", "C")

    intervener.hand = [
        CardInstance(instance_id="i1", def_id="plan_b", owner_id="p3"),  # ability card can be discarded
        CardInstance(instance_id="i2", def_id="plan_b", owner_id="p3"),
    ]

    room.players = {"p1": attacker, "p2": defender, "p3": intervener}
    combat = CombatState(attacker_id="p1", defender_id="p2", attackerDice=1, defenderDice=1)
    combat.status = "actions"
    combat.currentTurnPlayerId = defender.player_id
    combat.attackerStrengthMod = 0
    combat.defenderStrengthMod = 0
    room.combat = combat
    room.phase = "combat"

    room.discard = []
    intervener.interventionUsedThisCombat = False

    await rm._action_combat_intervention(
        room,
        "p3",
        {"discardCardInstanceIds": ["i1", "i2"], "buffSide": "defender"},
    )

    assert combat.defenderStrengthMod == 2
    assert intervener.hand == []
    assert len(room.discard) == 2
    assert combat.currentTurnPlayerId == defender.player_id
    assert intervener.interventionUsedThisCombat is True


@pytest.mark.asyncio
async def test_two_consecutive_passes_trigger_combat_resolution():
    rm = RoomManager()
    room = GameRoom(room_id="r1", host_player_id="p1", players={})
    room.startingPlayerOrder = ["p1", "p2"]

    attacker = make_player("p1", "A")
    defender = make_player("p2", "B")
    room.players = {"p1": attacker, "p2": defender}

    # No leader, strengths tie => should enter tie_resolution on second pass.
    combat = CombatState(attacker_id="p1", defender_id="p2", attackerDice=3, defenderDice=3)
    combat.status = "actions"
    combat.currentTurnPlayerId = defender.player_id
    combat.attackerStrengthMod = 0
    combat.defenderStrengthMod = 0
    room.combat = combat
    room.phase = "combat"
    room.discard = []

    # Defender pass (first)
    await rm._action_combat_pass(room, "p2", {})
    assert room.combat is not None
    assert room.combat.status == "actions"
    assert room.combat.consecutivePasses == 1

    # Attacker pass (second) => tie_resolution
    await rm._action_combat_pass(room, "p1", {})
    assert room.combat.status == "tie_resolution"

