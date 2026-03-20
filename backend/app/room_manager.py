from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from typing import Any

from .cards.loader import default_cards_json_path, load_card_defs
from .game.engine import (
    calc_hand_max,
    create_deck,
    deal_card,
    draw_to_hand_max,
    init_combat_state,
    roll_d6,
)
from .game.state import CardInstance, GameRoom, PlayerState
from .serialize import public_state_for_player


class RoomManager:
    def __init__(self, cards_json_path: str | None = None):
        from .cards.loader import load_card_defs

        cards_path = cards_json_path or default_cards_json_path()
        self.card_defs = load_card_defs(cards_path)
        self.rooms: dict[str, GameRoom] = {}
        self.room_locks: dict[str, asyncio.Lock] = {}
        self.room_sockets: dict[str, dict[str, Any]] = {}  # room_id -> player_id -> websocket
        self.connection_index: dict[Any, tuple[str, str]] = {}  # websocket -> (room_id, player_id)

    def _get_lock(self, room_id: str) -> asyncio.Lock:
        if room_id not in self.room_locks:
            self.room_locks[room_id] = asyncio.Lock()
        return self.room_locks[room_id]

    def _new_room_id(self) -> str:
        return f"room_{uuid.uuid4().hex[:8]}"

    def _new_player_id(self) -> str:
        return f"p_{uuid.uuid4().hex[:8]}"

    async def register_socket(self, ws: Any) -> None:
        # No-op: we only associate ws after create/join.
        return

    async def unregister_socket(self, ws: Any) -> None:
        if ws in self.connection_index:
            room_id, player_id = self.connection_index.pop(ws)
            if room_id in self.room_sockets and player_id in self.room_sockets[room_id]:
                del self.room_sockets[room_id][player_id]

    def _broadcast_room(self, room: GameRoom) -> list[asyncio.Task]:
        tasks: list[asyncio.Task] = []
        sockets = self.room_sockets.get(room.room_id, {})
        for pid, socket in sockets.items():
            payload = {"type": "stateUpdate", "state": public_state_for_player(room, pid, self.card_defs)}
            tasks.append(asyncio.create_task(socket.send_json(payload)))
        return tasks

    def _broadcast_system_log(self, room: GameRoom, text: str) -> None:
        if room.combat is not None:
            room.combat.log.append({"type": "system", "text": text})

    def _eligible_active_raider(self, room: GameRoom) -> str | None:
        if not room.startingPlayerOrder:
            return None
        for offset in range(len(room.startingPlayerOrder)):
            idx = (room.raidIndex + offset) % len(room.startingPlayerOrder)
            pid = room.startingPlayerOrder[idx]
            if room.players[pid].attacksRemaining > 0:
                return pid
        return None

    def _next_raid_index_after(self, room: GameRoom, player_id: str) -> int:
        order = room.startingPlayerOrder
        if not order:
            return 0
        try:
            pos = order.index(player_id)
        except ValueError:
            return 0
        return (pos + 1) % len(order)

    async def handle_message(self, ws: Any, msg: dict[str, Any]) -> None:
        mtype = msg.get("type")
        if mtype == "createRoom":
            try:
                name = msg.get("name") or "Игрок"
                await self._handle_create_room(ws, name)
            except Exception as e:
                await ws.send_json({"type": "error", "message": str(e)})
            return
        if mtype == "joinRoom":
            try:
                room_id = msg.get("roomId")
                name = msg.get("name") or "Игрок"
                await self._handle_join_room(ws, room_id, name)
            except Exception as e:
                await ws.send_json({"type": "error", "message": str(e)})
            return
        if mtype == "startGame":
            try:
                room_id, player_id = self.connection_index.get(ws, (None, None))
                if room_id is None:
                    await ws.send_json({"type": "error", "message": "Not joined"})
                    return
                async with self._get_lock(room_id):
                    await self._start_game(self.rooms[room_id], player_id)
                    room = self.rooms[room_id]
                    tasks = self._broadcast_room(room)
                    if tasks:
                        await asyncio.gather(*tasks)
            except Exception as e:
                await ws.send_json({"type": "error", "message": str(e)})
            return

        if mtype == "playerAction":
            try:
                room_id, player_id = self.connection_index.get(ws, (None, None))
                if room_id is None:
                    await ws.send_json({"type": "error", "message": "Not joined"})
                    return
                action = msg.get("action") or {}
                kind = action.get("kind")
                if not kind:
                    await ws.send_json({"type": "error", "message": "Missing action.kind"})
                    return
                async with self._get_lock(room_id):
                    await self._process_player_action(self.rooms[room_id], player_id, kind, action)
                    room = self.rooms[room_id]
                    tasks = self._broadcast_room(room)
                    if tasks:
                        await asyncio.gather(*tasks)
            except Exception as e:
                await ws.send_json({"type": "error", "message": str(e)})
            return

        await ws.send_json({"type": "error", "message": f"Unknown message type: {mtype}"})

    async def _handle_create_room(self, ws: Any, name: str) -> None:
        room_id = self._new_room_id()
        player_id = self._new_player_id()
        room = GameRoom(room_id=room_id, host_player_id=player_id)
        room.players[player_id] = PlayerState(player_id=player_id, name=name, tokens=0)
        self.rooms[room_id] = room
        self.room_sockets[room_id] = {player_id: ws}
        self.connection_index[ws] = (room_id, player_id)
        await ws.send_json({"type": "welcome", "roomId": room_id, "playerId": player_id, "playerName": name})

        # Ensure client switches out of the lobby screen by sending initial state.
        tasks = self._broadcast_room(room)
        if tasks:
            await asyncio.gather(*tasks)

    async def _handle_join_room(self, ws: Any, room_id: str, name: str) -> None:
        if not room_id or room_id not in self.rooms:
            await ws.send_json({"type": "error", "message": "Room not found"})
            return
        room = self.rooms[room_id]
        if room.phase != "lobby":
            await ws.send_json({"type": "error", "message": "Game already started"})
            return
        if len(room.players) >= 4:
            await ws.send_json({"type": "error", "message": "Room is full"})
            return
        player_id = self._new_player_id()
        room.players[player_id] = PlayerState(player_id=player_id, name=name, tokens=0)
        self.room_sockets.setdefault(room_id, {})[player_id] = ws
        self.connection_index[ws] = (room_id, player_id)
        await ws.send_json({"type": "welcome", "roomId": room_id, "playerId": player_id, "playerName": name})

        # Let everyone see the update.
        tasks = self._broadcast_room(room)
        if tasks:
            await asyncio.gather(*tasks)

    async def _start_game(self, room: GameRoom, player_id: str) -> None:
        if room.host_player_id != player_id:
            raise PermissionError("Only host can start game")
        if not (2 <= len(room.players) <= 4):
            raise ValueError("Need 2-4 players")

        # Tokens
        pcount = len(room.players)
        if pcount == 2:
            token_count = 5
        elif pcount == 3:
            token_count = 3
        else:
            token_count = 3
        for p in room.players.values():
            p.tokens = token_count
            p.hand.clear()
            p.slots["attack"].card = None
            p.slots["attack"].faceUp = False
            p.slots["defense"].card = None
            p.slots["defense"].faceUp = False
            p.attacksRemaining = 0
            p.extraAttacksGranted = 0
            p.buildCommitted = False
            p.interventionUsedThisCombat = False

        room.roundNumber = 1
        room.phase = "draw"
        room.deck = create_deck(self.card_defs)
        room.discard = []
        room.combat = None

        # Initial deal to 5 cards each.
        for p in room.players.values():
            for _ in range(5):
                c = deal_card(room, p.player_id)
                p.hand.append(c)

        # Immediately go to build phase (draw is an automatic deal in MVP).
        room.phase = "build"
        room.startingPlayerOrder = list(room.players.keys())
        room.raidIndex = 0
        room.buildPlacementsExpected = len(room.players)

    async def _process_player_action(
        self, room: GameRoom, player_id: str, kind: str, action: dict[str, Any]
    ) -> None:
        if kind == "buildCommit":
            await self._action_build_commit(room, player_id, action)
            # after build commits completed, advance to raid.
            if room.phase == "build" and all(p.buildCommitted for p in room.players.values()):
                await self._enter_raid(room)
            return

        if kind == "raidAttack":
            await self._action_raid_attack(room, player_id, action)
            return

        if room.phase == "combat" and room.combat is not None:
            combat = room.combat
            if combat.status == "pre_adjust" and kind == "preAdjustSwapDice":
                await self._action_pre_adjust_swap(room, player_id, action)
                return
            if combat.status == "actions":
                if kind == "combatPass":
                    await self._action_combat_pass(room, player_id, action)
                    return
                if kind == "combatPlayAbility":
                    await self._action_combat_play_ability(room, player_id, action)
                    return
                if kind == "combatStrengthCard":
                    await self._action_combat_play_strength_card(room, player_id, action)
                    return
                if kind == "combatIntervention":
                    await self._action_combat_intervention(room, player_id, action)
                    return
            if combat.status == "tie_resolution" and kind == "tieChooseRemoval":
                await self._action_tie_choose_removal(room, player_id, action)
                return

        raise ValueError(f"Invalid action {kind} for phase={room.phase}")

    async def _action_build_commit(self, room: GameRoom, player_id: str, action: dict[str, Any]) -> None:
        if room.phase != "build":
            raise ValueError("Not in build phase")
        player = room.players[player_id]
        if player.buildCommitted:
            raise ValueError("Already committed build")

        placements = action.get("placements") or []
        if not isinstance(placements, list):
            raise ValueError("placements must be a list")
        if len(placements) > 2:
            raise ValueError("You can place up to 2 cards")

        # slot -> card instance to place
        planned: dict[str, CardInstance] = {}

        hand_index = {c.instance_id: c for c in player.hand}
        for pl in placements:
            slot = pl.get("slot")
            card_instance_id = pl.get("cardInstanceId")
            if slot not in ("attack", "defense"):
                raise ValueError("slot must be attack/defense")
            if slot in planned:
                raise ValueError("Duplicate slot placement")
            if card_instance_id not in hand_index:
                raise ValueError("Card not in hand")
            card_inst = hand_index[card_instance_id]
            defn = self.card_defs[card_inst.def_id]
            if slot == "attack" and defn.type != "attack":
                raise ValueError("Only attack cards can go to attack slot")
            if slot == "defense" and defn.type != "defense":
                raise ValueError("Only defense cards can go to defense slot")
            planned[slot] = card_inst

        # Apply placements.
        for slot_key in ("attack", "defense"):
            if slot_key not in planned:
                continue
            new_card = planned[slot_key]
            # remove from hand
            player.hand = [c for c in player.hand if c.instance_id != new_card.instance_id]
            # discard old slot card if any
            old = player.slots[slot_key].card
            if old is not None:
                old.owner_id = "discard"
                room.discard.append(old)
            player.slots[slot_key].card = new_card
            player.slots[slot_key].faceUp = False

        player.buildCommitted = True

    async def _enter_raid(self, room: GameRoom) -> None:
        room.phase = "raid"
        room.combat = None
        for p in room.players.values():
            p.attacksRemaining = 1
            p.extraAttacksGranted = 0
            p.buildCommitted = False
            p.interventionUsedThisCombat = False
            p.slots["attack"].faceUp = True
            p.slots["defense"].faceUp = True
        room.raidIndex = 0

    async def _action_raid_attack(
        self, room: GameRoom, player_id: str, action: dict[str, Any]
    ) -> None:
        if room.phase != "raid":
            raise ValueError("Not in raid phase")
        active_raider = self._eligible_active_raider(room)
        if active_raider is None:
            raise ValueError("No active raider")
        if player_id != active_raider:
            raise ValueError("Not your raid turn")
        target_id = action.get("targetPlayerId")
        if target_id is None or target_id not in room.players:
            raise ValueError("Invalid target")
        if target_id == player_id:
            raise ValueError("Cannot attack yourself")

        attacker = room.players[player_id]
        if attacker.attacksRemaining <= 0:
            raise ValueError("No attacks remaining")
        attacker.attacksRemaining -= 1

        room.phase = "combat"
        room.combat = init_combat_state(room, attacker_id=player_id, defender_id=target_id, card_defs=self.card_defs)
        # Reset intervention for all players before each combat.
        for p in room.players.values():
            p.interventionUsedThisCombat = False

    async def _action_pre_adjust_swap(self, room: GameRoom, player_id: str, action: dict[str, Any]) -> None:
        combat = room.combat
        if combat is None or combat.status != "pre_adjust":
            raise ValueError("Not in pre_adjust")

        expected_prompt_side = combat.preAdjustPromptSide
        if expected_prompt_side is None:
            raise ValueError("No pre-adjust prompt")
        if expected_prompt_side == "attacker" and player_id != combat.attacker_id:
            raise ValueError("Not your pre-adjust turn")
        if expected_prompt_side == "defender" and player_id != combat.defender_id:
            raise ValueError("Not your pre-adjust turn")

        swap = bool(action.get("swap", True))
        if swap:
            combat.attackerDice, combat.defenderDice = combat.defenderDice, combat.attackerDice
            combat.log.append({"type": "system", "text": "Кубики перекинуты"})
        else:
            combat.log.append({"type": "system", "text": "Кубики оставлены без изменений"})

        # Advance pre-adjust prompt
        if combat.preAdjustRemainingSides:
            combat.preAdjustPromptSide = combat.preAdjustRemainingSides.pop(0)
            return

        # Proceed to main combat actions.
        combat.status = "actions"
        combat.preAdjustPromptSide = None
        combat.consecutivePasses = 0
        combat.lastActionWasPass = False
        combat.currentTurnPlayerId = combat.defender_id  # defender starts main actions
        combat.log.append({"type": "system", "text": "Переход к действиям"})

    def _calc_combat_strengths(self, room: GameRoom, combat: Any) -> tuple[int, int]:
        attacker_strength = combat.attackerDice + combat.attackerStrengthMod
        defender_strength = combat.defenderDice + combat.defenderStrengthMod
        return attacker_strength, defender_strength

    def _determine_outcome(self, room: GameRoom, combat: Any) -> str:
        # Returns: "attacker_win" | "defender_win" | "tie"
        attacker_strength, defender_strength = self._calc_combat_strengths(room, combat)

        # Tie-breaker card: defender "leader" wins on tie.
        defender = room.players[combat.defender_id]
        defender_def = None
        if defender.slots["defense"].card is not None:
            defender_def = self.card_defs[defender.slots["defense"].card.def_id]

        tie_break_defender_wins = defender_def is not None and defender_def.effect.get("type") == "defender_wins_on_tie"

        if attacker_strength == defender_strength:
            return "defender_win" if tie_break_defender_wins else "tie"

        # Smaller-wins flags decide winner.
        if combat.attackerSmallerWins and not combat.defenderSmallerWins:
            return "attacker_win" if attacker_strength < defender_strength else "defender_win"
        if combat.defenderSmallerWins and not combat.attackerSmallerWins:
            return "defender_win" if defender_strength < attacker_strength else "attacker_win"
        if combat.attackerSmallerWins and combat.defenderSmallerWins:
            return "attacker_win" if attacker_strength < defender_strength else "defender_win"

        # Default: greater wins.
        return "attacker_win" if attacker_strength > defender_strength else "defender_win"

    def _discard_cards_from_hand(self, room: GameRoom, player: PlayerState, amount: int) -> None:
        amount = min(amount, len(player.hand))
        for _ in range(amount):
            card = player.hand.pop(0)
            card.owner_id = "discard"
            room.discard.append(card)

    async def _finish_combat_and_return_to_raid(self, room: GameRoom) -> None:
        combat = room.combat
        assert combat is not None
        outcome = self._determine_outcome(room, combat)
        attacker = room.players[combat.attacker_id]
        defender = room.players[combat.defender_id]

        attacker_board_card = attacker.slots["attack"].card
        defender_board_card = defender.slots["defense"].card
        attacker_defn = self.card_defs[attacker_board_card.def_id] if attacker_board_card else None
        defender_defn = self.card_defs[defender_board_card.def_id] if defender_board_card else None

        # Apply post-combat effects that depend on outcome.
        if combat.loserLoseCardsPenalty is not None and isinstance(combat.loserLoseCardsPenalty, dict):
            amount = int(combat.loserLoseCardsPenalty.get("amount", 0))
        else:
            amount = 0

        if outcome == "attacker_win":
            # Token transfer: base 1 + attacker bonus, reduced by defender cache.
            steal = 1
            if attacker_defn is not None and attacker_defn.effect.get("type") == "token_steal_bonus_on_win":
                steal += int(attacker_defn.effect.get("bonus", 0))
            if defender_defn is not None and defender_defn.effect.get("type") == "token_steal_reduce_on_attacker_win":
                steal = max(1, steal - int(defender_defn.effect.get("reduce", 0)))

            steal = min(steal, defender.tokens)
            attacker.tokens += steal
            defender.tokens -= steal
            combat.log.append({"type": "system", "text": f"Атакующий забирает {steal} трофея(ов)"})

            # Remove defender defense slot card.
            if defender.slots["defense"].card is not None:
                removed = defender.slots["defense"].card
                defender.slots["defense"].card = None
                removed.owner_id = "discard"
                room.discard.append(removed)
        elif outcome == "defender_win":
            # Defender gives itself a token (defense card).
            if defender_defn is not None and defender_defn.effect.get("type") == "token_on_defender_win":
                defender.tokens += int(defender_defn.effect.get("amount", 1))
            # Extra attack if attacker has commander and lost.
            if attacker_defn is not None and attacker_defn.effect.get("type") == "extra_attack_on_attacker_lose":
                attacker.attacksRemaining += int(attacker_defn.effect.get("count", 1))

            # Remove attacker attack slot card.
            if attacker.slots["attack"].card is not None:
                removed = attacker.slots["attack"].card
                attacker.slots["attack"].card = None
                removed.owner_id = "discard"
                room.discard.append(removed)
        else:
            combat.log.append({"type": "system", "text": "Ничья: выбор карт на снятие"})
            # In tie, card removal is handled in tie_resolution.

        # loser penalty for disgrace
        if amount > 0 and outcome in ("attacker_win", "defender_win"):
            loser = defender if outcome == "attacker_win" else attacker
            self._discard_cards_from_hand(room, loser, amount)
            combat.log.append({"type": "system", "text": f"Проигравший теряет {amount} карты"})

        # If tie resolution already processed decisions, remove cards accordingly:
        if outcome == "tie" and combat.tieDecisionAttackerRemoveDefenderDefense is not None and combat.tieDecisionDefenderRemoveAttackerAttack is not None:
            if combat.tieDecisionAttackerRemoveDefenderDefense:
                if defender.slots["defense"].card is not None:
                    removed = defender.slots["defense"].card
                    defender.slots["defense"].card = None
                    removed.owner_id = "discard"
                    room.discard.append(removed)
            if combat.tieDecisionDefenderRemoveAttackerAttack:
                if attacker.slots["attack"].card is not None:
                    removed = attacker.slots["attack"].card
                    attacker.slots["attack"].card = None
                    removed.owner_id = "discard"
                    room.discard.append(removed)

        # Combat ends.
        room.combat = None
        room.phase = "raid"

        # Advance raid index: next after attacker.
        room.raidIndex = self._next_raid_index_after(room, attacker.player_id)

        # Check if raid phase is complete.
        if not any(p.attacksRemaining > 0 for p in room.players.values()):
            await self._enter_end_round(room)

    async def _action_combat_pass(self, room: GameRoom, player_id: str, action: dict[str, Any]) -> None:
        combat = room.combat
        assert combat is not None
        if combat.status != "actions":
            raise ValueError("Combat not ready for pass")
        if combat.currentTurnPlayerId != player_id:
            raise ValueError("Not your turn")

        combat.log.append({"type": "player", "text": f"{room.players[player_id].name} пасует"})

        if combat.lastActionWasPass:
            combat.consecutivePasses += 1
        else:
            combat.consecutivePasses = 1
        combat.lastActionWasPass = True

        if combat.consecutivePasses >= 2:
            # Resolve based on current strengths.
            # If tie: switch to tie_resolution, else finish immediately.
            outcome = self._determine_outcome(room, combat)
            if outcome == "tie":
                combat.status = "tie_resolution"
                combat.tieDecisionAttackerRemoveDefenderDefense = None
                combat.tieDecisionDefenderRemoveAttackerAttack = None
                combat.log.append({"type": "system", "text": "Ничья: нужны решения по снятию карт"})
            else:
                await self._finish_combat_and_return_to_raid(room)
            return

        # Switch turn between combatants.
        combat.currentTurnPlayerId = combat.defender_id if player_id == combat.attacker_id else combat.attacker_id

    async def _action_combat_play_strength_card(
        self, room: GameRoom, player_id: str, action: dict[str, Any]
    ) -> None:
        combat = room.combat
        assert combat is not None
        if combat.status != "actions":
            raise ValueError("Combat not ready for action")
        if combat.currentTurnPlayerId != player_id:
            raise ValueError("Not your turn")

        player = room.players[player_id]
        card_instance_id = action.get("cardInstanceId")
        if not card_instance_id:
            raise ValueError("Missing cardInstanceId")
        card = next((c for c in player.hand if c.instance_id == card_instance_id), None)
        if card is None:
            raise ValueError("Card not in hand")
        defn = self.card_defs[card.def_id]
        if defn.type not in ("attack", "defense"):
            raise ValueError("Not a strength card")

        # Discard card to discard pile.
        player.hand = [c for c in player.hand if c.instance_id != card.instance_id]
        card.owner_id = "discard"
        room.discard.append(card)

        if defn.type == "attack":
            combat.attackerStrengthMod += 1
            side_text = "атакующей стороне"
        else:
            combat.defenderStrengthMod += 1
            side_text = "защитной стороне"
        combat.log.append({"type": "player", "text": f"{player.name} усиливает {side_text} (+1)"})

        # Non-pass resets consecutive passes.
        combat.lastActionWasPass = False
        combat.consecutivePasses = 0

        # Switch turn.
        combat.currentTurnPlayerId = combat.defender_id if player_id == combat.attacker_id else combat.attacker_id

    async def _action_combat_intervention(
        self, room: GameRoom, player_id: str, action: dict[str, Any]
    ) -> None:
        combat = room.combat
        assert combat is not None
        if combat.status != "actions":
            raise ValueError("Intervention only during actions")
        if player_id == combat.attacker_id or player_id == combat.defender_id:
            raise ValueError("Only non-combatants can intervene")
        player = room.players[player_id]
        if player.interventionUsedThisCombat:
            raise ValueError("Intervention already used")
        discard_ids = action.get("discardCardInstanceIds") or []
        buff_side = action.get("buffSide")
        if buff_side not in ("attacker", "defender"):
            raise ValueError("buffSide must be attacker/defender")
        if not isinstance(discard_ids, list) or not discard_ids:
            raise ValueError("Need 1-3 cards to discard")
        if len(discard_ids) > 3:
            raise ValueError("Can discard up to 3 cards")
        hand_ids = {c.instance_id for c in player.hand}
        if any(cid not in hand_ids for cid in discard_ids):
            raise ValueError("Some cards are not in hand")

        # Remove selected cards from hand.
        to_discard = [c for c in player.hand if c.instance_id in set(discard_ids)]
        player.hand = [c for c in player.hand if c.instance_id not in set(discard_ids)]
        for c in to_discard:
            c.owner_id = "discard"
            room.discard.append(c)

        if buff_side == "attacker":
            combat.attackerStrengthMod += len(to_discard)
            text_side = "атакующей стороне"
        else:
            combat.defenderStrengthMod += len(to_discard)
            text_side = "защитной стороне"
        combat.log.append({"type": "player", "text": f"{player.name} вмешивается: +{len(to_discard)} к силе {text_side}"})
        player.interventionUsedThisCombat = True

    async def _action_combat_play_ability(
        self, room: GameRoom, player_id: str, action: dict[str, Any]
    ) -> None:
        combat = room.combat
        assert combat is not None
        if combat.status != "actions":
            raise ValueError("Combat not ready for action")
        if combat.currentTurnPlayerId != player_id:
            raise ValueError("Not your turn")

        player = room.players[player_id]
        card_instance_id = action.get("cardInstanceId")
        if not card_instance_id:
            raise ValueError("Missing cardInstanceId")
        card = next((c for c in player.hand if c.instance_id == card_instance_id), None)
        if card is None:
            raise ValueError("Card not in hand")
        defn = self.card_defs[card.def_id]
        if defn.type != "ability":
            raise ValueError("Not an ability card")

        # Move ability to discard before resolving (common for card games).
        player.hand = [c for c in player.hand if c.instance_id != card_instance_id]
        card.owner_id = "discard"
        room.discard.append(card)

        # Apply effect by effect type (data-driven via cards.json).
        effect_type = defn.effect.get("type")
        combat.lastActionWasPass = False
        combat.consecutivePasses = 0
        applied_for_adaptation: dict[str, Any] = {}

        # MVP: resolve by effect_type.
        if effect_type == "reroll_die":
            side = action.get("rerollSide")
            if side not in ("attacker", "defender"):
                raise ValueError("rerollSide must be attacker/defender")
            prev = combat.attackerDice if side == "attacker" else combat.defenderDice
            new_val = roll_d6()
            if side == "attacker":
                combat.attackerDice = new_val
            else:
                combat.defenderDice = new_val
            combat.log.append({"type": "player", "text": f"{player.name} перекидывает кубик на {side} ({prev}->{new_val})"})
            applied_for_adaptation = {"kind": "reroll_die", "side": side, "prevDice": prev}
        elif effect_type == "victory_smaller_wins":
            # Attach to the side of the player in this combat.
            if player_id == combat.attacker_id:
                combat.attackerSmallerWins = True
                combat.log.append({"type": "player", "text": f"{player.name} активирует правило 'меньшая сила побеждает' для атакующей стороны"})
                applied_for_adaptation = {"kind": "victory_rule_smaller", "side": "attacker"}
            else:
                combat.defenderSmallerWins = True
                combat.log.append({"type": "player", "text": f"{player.name} активирует правило 'меньшая сила побеждает' для защитной стороны"})
                applied_for_adaptation = {"kind": "victory_rule_smaller", "side": "defender"}
        elif effect_type == "strength_delta":
            delta = int(defn.effect.get("delta", -1))
            side = action.get("deltaSide")
            if side not in ("attacker", "defender"):
                raise ValueError("deltaSide must be attacker/defender")
            if side == "attacker":
                combat.attackerStrengthMod += delta
            else:
                combat.defenderStrengthMod += delta
            combat.log.append({"type": "player", "text": f"{player.name} применяет истощение: {delta} к силе {side}"})
            applied_for_adaptation = {"kind": "strength_delta", "side": side, "delta": delta}
        elif effect_type == "adaptation_remove_last":
            if combat.lastAbilityApplied is None:
                combat.log.append({"type": "system", "text": f"{player.name} адаптация, но отменять нечего"})
                applied_for_adaptation = {"kind": "adaptation_noop"}
            else:
                prev = combat.lastAbilityApplied
                kind2 = prev.get("kind")
                if kind2 == "strength_delta":
                    side = prev["side"]
                    delta = int(prev["delta"])
                    # revert by subtracting delta
                    if side == "attacker":
                        combat.attackerStrengthMod -= delta
                    else:
                        combat.defenderStrengthMod -= delta
                    combat.log.append({"type": "system", "text": f"Адаптация отменяет предыдущий модификатор силы"})
                elif kind2 == "reroll_die":
                    side = prev["side"]
                    prev_dice = int(prev["prevDice"])
                    if side == "attacker":
                        combat.attackerDice = prev_dice
                    else:
                        combat.defenderDice = prev_dice
                    combat.log.append({"type": "system", "text": f"Адаптация отменяет перекидывание кубика"})
                elif kind2 == "victory_rule_smaller":
                    side = prev["side"]
                    if side == "attacker":
                        combat.attackerSmallerWins = False
                    else:
                        combat.defenderSmallerWins = False
                    combat.log.append({"type": "system", "text": f"Адаптация отменяет правило меньшей силы"})
                elif kind2 == "pending_lose_cards_penalty":
                    combat.loserLoseCardsPenalty = None
                    combat.log.append({"type": "system", "text": "Адаптация отменяет эффект Разгром"})
                else:
                    combat.log.append({"type": "system", "text": "Адаптация: отмена для этого типа не реализована в MVP"})
                applied_for_adaptation = {"kind": "adaptation_applied"}
        elif effect_type == "lose_cards_penalty":
            amount = int(defn.effect.get("amount", 2))
            combat.loserLoseCardsPenalty = {"amount": amount}
            combat.log.append({"type": "player", "text": f"{player.name} применяет Разгром (проигравший теряет {amount} карт)"})
            applied_for_adaptation = {"kind": "pending_lose_cards_penalty", "amount": amount}
        elif effect_type == "draw_cards":
            amount_total = int(defn.effect.get("amount", 2))
            hand_max = calc_hand_max(room, player, self.card_defs, base_hand_max=5)
            drawn = 0
            while drawn < amount_total and len(player.hand) < hand_max and room.deck:
                player.hand.append(deal_card(room, player.player_id))
                drawn += 1
            combat.log.append({"type": "player", "text": f"{player.name} берет {drawn} карт(ы) (Подкрепление)"})
            applied_for_adaptation = {"kind": "draw_cards", "amount": drawn}
        elif effect_type == "hope_from_discard":
            # Take the first ability card from discard and resolve it immediately.
            # We resolve at most one chained ability for MVP safety.
            ability_index = None
            for i, c in enumerate(room.discard):
                defn2 = self.card_defs[c.def_id]
                if defn2.type == "ability":
                    ability_index = i
                    break
            if ability_index is None:
                combat.log.append({"type": "system", "text": "В сбросе нет карт способностей для Надежды на чудо"})
                applied_for_adaptation = {"kind": "hope_noop"}
            else:
                taken = room.discard.pop(ability_index)
                defn2 = self.card_defs[taken.def_id]
                room.discard.append(taken)  # put back before resolving (keeps discard consistent)
                # Resolve the taken ability immediately (MVP: no further recursion).
                effect_type2 = defn2.effect.get("type")
                if effect_type2 == "reroll_die":
                    side = action.get("rerollSide") or "attacker"
                    if side not in ("attacker", "defender"):
                        side = "attacker"
                    prev = combat.attackerDice if side == "attacker" else combat.defenderDice
                    new_val = roll_d6()
                    if side == "attacker":
                        combat.attackerDice = new_val
                    else:
                        combat.defenderDice = new_val
                    combat.log.append({"type": "system", "text": f"Надежда на чудо: перекидывание кубика {side} ({prev}->{new_val})"})
                    applied_for_adaptation = {"kind": "reroll_die", "side": side, "prevDice": prev}
                elif effect_type2 == "victory_smaller_wins":
                    # Attach to the side of the player (the same as if the player played it now).
                    if player_id == combat.attacker_id:
                        combat.attackerSmallerWins = True
                        combat.log.append({"type": "system", "text": "Надежда на чудо: меньшая сила побеждает (атакующая сторона)"})
                        applied_for_adaptation = {"kind": "victory_rule_smaller", "side": "attacker"}
                    else:
                        combat.defenderSmallerWins = True
                        combat.log.append({"type": "system", "text": "Надежда на чудо: меньшая сила побеждает (защитная сторона)"})
                        applied_for_adaptation = {"kind": "victory_rule_smaller", "side": "defender"}
                elif effect_type2 == "strength_delta":
                    delta = int(defn2.effect.get("delta", -1))
                    side = action.get("deltaSide") or "attacker"
                    if side not in ("attacker", "defender"):
                        side = "attacker"
                    if side == "attacker":
                        combat.attackerStrengthMod += delta
                    else:
                        combat.defenderStrengthMod += delta
                    combat.log.append({"type": "system", "text": f"Надежда на чудо: истощение {delta} к силе {side}"})
                    applied_for_adaptation = {"kind": "strength_delta", "side": side, "delta": delta}
                elif effect_type2 == "adaptation_remove_last":
                    # Run the same adaptation logic as normal.
                    if combat.lastAbilityApplied is None:
                        combat.log.append({"type": "system", "text": "Надежда на чудо: Адаптация, но отменять нечего"})
                        applied_for_adaptation = {"kind": "adaptation_noop"}
                    else:
                        prev = combat.lastAbilityApplied
                        kind2 = prev.get("kind")
                        if kind2 == "strength_delta":
                            side = prev["side"]
                            delta = int(prev["delta"])
                            if side == "attacker":
                                combat.attackerStrengthMod -= delta
                            else:
                                combat.defenderStrengthMod -= delta
                        elif kind2 == "reroll_die":
                            side = prev["side"]
                            prev_dice = int(prev["prevDice"])
                            if side == "attacker":
                                combat.attackerDice = prev_dice
                            else:
                                combat.defenderDice = prev_dice
                        elif kind2 == "victory_rule_smaller":
                            side = prev["side"]
                            if side == "attacker":
                                combat.attackerSmallerWins = False
                            else:
                                combat.defenderSmallerWins = False
                        elif kind2 == "pending_lose_cards_penalty":
                            combat.loserLoseCardsPenalty = None
                        combat.log.append({"type": "system", "text": "Надежда на чудо: Адаптация отменяет последнее свойство"})
                        applied_for_adaptation = {"kind": "adaptation_applied"}
                elif effect_type2 == "lose_cards_penalty":
                    amount = int(defn2.effect.get("amount", 2))
                    combat.loserLoseCardsPenalty = {"amount": amount}
                    combat.log.append({"type": "system", "text": f"Надежда на чудо: Разгром ({amount} карт проигравшему)"})
                    applied_for_adaptation = {"kind": "pending_lose_cards_penalty", "amount": amount}
                elif effect_type2 == "draw_cards":
                    amount_total = int(defn2.effect.get("amount", 2))
                    hand_max = calc_hand_max(room, player, self.card_defs, base_hand_max=5)
                    drawn = 0
                    while drawn < amount_total and len(player.hand) < hand_max and room.deck:
                        player.hand.append(deal_card(room, player.player_id))
                        drawn += 1
                    combat.log.append({"type": "system", "text": f"Надежда на чудо: Подкрепление (+{drawn} карт)"})
                    applied_for_adaptation = {"kind": "draw_cards", "amount": drawn}
                else:
                    combat.log.append({"type": "system", "text": f"Надежда на чудо: эффект {defn2.name} не реализован в MVP"})
                    applied_for_adaptation = {"kind": "hope_unhandled"}
        else:
            combat.log.append({"type": "system", "text": f"Эффект {effect_type} для {defn.name} пока не реализован полностью в MVP"})
            applied_for_adaptation = {"kind": "unhandled"}

        combat.lastAbilityApplied = applied_for_adaptation
        combat.log.append({"type": "system", "text": f"Завершено: {player.name} сыграл(а) {defn.name}"})

        # Switch turn to other combatant.
        combat.currentTurnPlayerId = combat.defender_id if player_id == combat.attacker_id else combat.attacker_id

    async def _action_tie_choose_removal(self, room: GameRoom, player_id: str, action: dict[str, Any]) -> None:
        combat = room.combat
        assert combat is not None
        if combat.status != "tie_resolution":
            raise ValueError("Not in tie resolution")
        remove = bool(action.get("remove", True))
        if player_id == combat.attacker_id:
            combat.tieDecisionAttackerRemoveDefenderDefense = remove
        elif player_id == combat.defender_id:
            combat.tieDecisionDefenderRemoveAttackerAttack = remove
        else:
            raise ValueError("Only combatants can decide tie removal")

        # If both are decided -> finish combat.
        if (
            combat.tieDecisionAttackerRemoveDefenderDefense is not None
            and combat.tieDecisionDefenderRemoveAttackerAttack is not None
        ):
            await self._finish_combat_and_return_to_raid(room)

    async def _enter_end_round(self, room: GameRoom) -> None:
        room.phase = "end_round"
        # Victory check based on token thresholds.
        pcount = len(room.players)
        required = 7 if pcount == 4 else 5
        best = sorted(room.players.values(), key=lambda p: p.tokens, reverse=True)[0]
        if best.tokens >= required:
            room.phase = "game_over"
            room.gameWinnerId = best.player_id  # type: ignore[attr-defined]
            # no further phase transitions
            return

        # Otherwise start draw phase.
        room.phase = "draw"
        room.roundNumber += 1

        # Draw for each player automatically (respecting hand max bonuses).
        for p in room.players.values():
            # Draw to max.
            draw_to_hand_max(room, p, self.card_defs, base_hand_max=5)

        # Enter build: hide board cards and reset commitments.
        room.phase = "build"
        for p in room.players.values():
            p.buildCommitted = False
            p.slots["attack"].faceUp = False
            p.slots["defense"].faceUp = False

