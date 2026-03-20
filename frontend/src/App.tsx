import { useEffect, useMemo, useRef, useState } from 'react'
import './App.css'

type CardUI = { instanceId: string; defId: string; name: string; type: 'attack' | 'defense' | 'ability' }
type SlotUI = { instanceId: string; defId: string; name: string; faceUp: boolean; type: string } | null
type PlayerUI = {
  id: string
  name: string
  tokens: number
  handCount?: number
  hand?: CardUI[]
  slots: { attack: SlotUI; defense: SlotUI }
  attacksRemaining?: number
  buildCommitted?: boolean
  interventionUsedThisCombat?: boolean
}
type CombatUI = {
  attackerId: string
  defenderId: string
  status: string
  preAdjustPromptSide: 'attacker' | 'defender' | null
  attackerDice: number
  defenderDice: number
  attackerStrengthMod: number
  defenderStrengthMod: number
  attackerSmallerWins: boolean
  defenderSmallerWins: boolean
  currentTurnPlayerId: string | null
  consecutivePasses: number
  tieDecisionAttackerRemoveDefenderDefense: boolean | null
  tieDecisionDefenderRemoveAttackerAttack: boolean | null
  log: { type: string; text: string }[]
}

type GameStateUI = {
  roomId: string
  hostPlayerId: string
  phase: string
  roundNumber: number
  currentPrompt: string | null
  players: PlayerUI[]
  combat: CombatUI | null
  raidActivePlayerId: string | null
  winnerId?: string | null
}

function CardChip({ card }: { card: CardUI }) {
  return (
    <div
      style={{
        border: '1px solid var(--border)',
        borderRadius: 8,
        padding: 8,
        minWidth: 150,
        background: 'var(--code-bg)'
      }}
    >
      <div style={{ fontWeight: 700 }}>{card.name}</div>
      <div style={{ opacity: 0.8, fontSize: 13 }}>{card.type}</div>
    </div>
  )
}

function App() {
  const wsRef = useRef<WebSocket | null>(null)
  const [name, setName] = useState<string>('Игрок')
  const [roomIdInput, setRoomIdInput] = useState<string>('')
  const [joined, setJoined] = useState<boolean>(false)
  const [playerId, setPlayerId] = useState<string | null>(null)
  const [roomId, setRoomId] = useState<string | null>(null)
  const [state, setState] = useState<GameStateUI | null>(null)
  const [lastError, setLastError] = useState<string | null>(null)

  const [buildSelection, setBuildSelection] = useState<{ attack?: string; defense?: string }>({})

  const myPlayer = useMemo(() => {
    if (!state || !playerId) return null
    return state.players.find((p) => p.id === playerId) ?? null
  }, [state, playerId])

  const isHost = useMemo(() => {
    if (!state || !playerId) return false
    return state.hostPlayerId === playerId
  }, [state, playerId])

  const wsUrl = useMemo(() => {
    const fromEnv = (import.meta as any).env?.VITE_WS_URL as string | undefined
    if (fromEnv) return fromEnv
    return `ws://${window.location.hostname}:8000/ws`
  }, [])

  useEffect(() => {
    const ws = new WebSocket(wsUrl)
    wsRef.current = ws

    ws.onopen = () => setLastError(null)
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data)
      if (msg.type === 'welcome') {
        setJoined(true)
        setPlayerId(msg.playerId)
        setRoomId(msg.roomId)
        setLastError(null)
      }
      if (msg.type === 'error') {
        setLastError(msg.message ?? 'Ошибка')
      }
      if (msg.type === 'stateUpdate') {
        setState(msg.state)
        setLastError(null)
      }
    }
    ws.onerror = () => setLastError('WebSocket error')

    return () => ws.close()
  }, [wsUrl])

  const send = (payload: any) => {
    wsRef.current?.send(JSON.stringify(payload))
  }

  const commitBuild = () => {
    if (!state || !playerId) return
    const placements: { slot: 'attack' | 'defense'; cardInstanceId: string }[] = []
    if (buildSelection.attack) placements.push({ slot: 'attack', cardInstanceId: buildSelection.attack })
    if (buildSelection.defense) placements.push({ slot: 'defense', cardInstanceId: buildSelection.defense })
    send({ type: 'playerAction', action: { kind: 'buildCommit', placements } })
  }

  const startGame = () => send({ type: 'startGame' })

  const [combatAbilityParam, setCombatAbilityParam] = useState<{ rerollSide: 'attacker' | 'defender'; deltaSide: 'attacker' | 'defender' }>({
    rerollSide: 'attacker',
    deltaSide: 'attacker'
  })

  // Intervention UI local selection
  const [interventionDiscard, setInterventionDiscard] = useState<string[]>([])
  const [interventionBuffSide, setInterventionBuffSide] = useState<'attacker' | 'defender'>('attacker')

  const ownHand = myPlayer?.hand ?? []
  const handAttack = ownHand.filter((c) => c.type === 'attack')
  const handDefense = ownHand.filter((c) => c.type === 'defense')
  const handAbility = ownHand.filter((c) => c.type === 'ability')

  const combat = state?.combat ?? null
  const myInCombat = combat ? combat.attackerId === playerId || combat.defenderId === playerId : false
  const myIsTurn = combat ? combat.currentTurnPlayerId === playerId : false
  const nonCombatTurnInterventionAllowed =
    combat &&
    !myInCombat &&
    combat.status === 'actions' &&
    myPlayer?.interventionUsedThisCombat !== true

  const canBuildCommit = state?.phase === 'build' && myPlayer?.buildCommitted !== true
  const canRaidAttack = state?.phase === 'raid' && state.raidActivePlayerId === playerId

  const combatDiceSummary = useMemo(() => {
    if (!combat) return null
    const attackerStrength = combat.attackerDice + combat.attackerStrengthMod
    const defenderStrength = combat.defenderDice + combat.defenderStrengthMod
    return { attackerStrength, defenderStrength }
  }, [combat])

  return (
    <div style={{ padding: 16 }}>
      <h1 style={{ marginTop: 12 }}>Набеги</h1>

      {lastError && (
        <div style={{ border: '1px solid #e11d48', color: '#e11d48', padding: 12, borderRadius: 8, marginBottom: 12 }}>
          {lastError}
        </div>
      )}

      {!joined || !state || !playerId ? (
        <div style={{ display: 'grid', gap: 12, maxWidth: 700, margin: '0 auto' }}>
          <div style={{ display: 'flex', gap: 10, justifyContent: 'center' }}>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Имя" style={{ padding: 10, width: 220 }} />
          </div>

          <div style={{ display: 'flex', gap: 10, justifyContent: 'center', alignItems: 'center' }}>
            <button onClick={() => send({ type: 'createRoom', name })} style={{ padding: '10px 14px', cursor: 'pointer' }}>
              Создать комнату
            </button>
            <input value={roomIdInput} onChange={(e) => setRoomIdInput(e.target.value)} placeholder="RoomId" style={{ padding: 10, width: 180 }} />
            <button onClick={() => send({ type: 'joinRoom', roomId: roomIdInput, name })} style={{ padding: '10px 14px', cursor: 'pointer' }}>
              Присоединиться
            </button>
          </div>
        </div>
      ) : (
        <div style={{ display: 'grid', gap: 16, maxWidth: 1100, margin: '0 auto' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
            <div>
              <div style={{ fontSize: 14, opacity: 0.8 }}>Комната: {roomId}</div>
              <div style={{ fontSize: 14, opacity: 0.8 }}>Вы: {state.players.find((p) => p.id === playerId)?.name}</div>
            </div>
            <div style={{ textAlign: 'right' }}>
              <div style={{ fontSize: 14, opacity: 0.8 }}>Фаза: {state.phase}</div>
              {state.phase === 'game_over' && <div style={{ fontWeight: 800 }}>Победа: {state.winnerId}</div>}
              {isHost && state.phase === 'lobby' && (
                <button onClick={startGame} style={{ padding: '10px 14px', cursor: 'pointer', marginTop: 8 }}>
                  Старт игры
                </button>
              )}
            </div>
          </div>

          <div style={{ border: '1px solid var(--border)', borderRadius: 12, padding: 12 }}>
            <div style={{ fontWeight: 800, marginBottom: 8 }}>Игроки</div>
            <div style={{ display: 'grid', gap: 10 }}>
              {state.players.map((p) => (
                <div key={p.id} style={{ display: 'grid', gridTemplateColumns: '1fr auto', gap: 10 }}>
                  <div style={{ textAlign: 'left' }}>
                    <div style={{ fontWeight: 700 }}>
                      {p.name} {p.id === playerId ? '(вы)' : ''}
                    </div>
                    <div style={{ opacity: 0.8, fontSize: 13 }}>Трофеи: {p.tokens} | атаки: {p.attacksRemaining ?? 0}</div>
                    <div style={{ display: 'flex', gap: 12, justifyContent: 'center', flexWrap: 'wrap', marginTop: 6 }}>
                      <div style={{ minWidth: 180 }}>
                        <div style={{ opacity: 0.8, fontSize: 12 }}>Атака</div>
                        {p.slots.attack ? <div style={{ opacity: p.slots.attack.faceUp ? 1 : 0.35 }}>{p.slots.attack.faceUp ? p.slots.attack.name : 'Скрыто'}</div> : <div style={{ opacity: 0.5 }}>Пусто</div>}
                      </div>
                      <div style={{ minWidth: 180 }}>
                        <div style={{ opacity: 0.8, fontSize: 12 }}>Защита</div>
                        {p.slots.defense ? <div style={{ opacity: p.slots.defense.faceUp ? 1 : 0.35 }}>{p.slots.defense.faceUp ? p.slots.defense.name : 'Скрыто'}</div> : <div style={{ opacity: 0.5 }}>Пусто</div>}
                      </div>
                    </div>
                  </div>
                  <div style={{ textAlign: 'right', fontSize: 13, opacity: 0.8, paddingTop: 4 }}>
                    {p.id === playerId && state.phase === 'build' && p.buildCommitted ? 'Коммит сделан' : ''}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {state.phase === 'build' && (
            <div style={{ border: '1px solid var(--border)', borderRadius: 12, padding: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
                <div>
                  <div style={{ fontWeight: 900 }}>Фаза строительства</div>
                  <div style={{ opacity: 0.8, fontSize: 13 }}>Перетащите до 2 карт в слоты.</div>
                </div>
                {canBuildCommit ? (
                  <button
                    onClick={() => {
                      commitBuild()
                      setBuildSelection({})
                    }}
                    style={{ padding: '10px 14px', cursor: 'pointer' }}
                  >
                    Коммит билда
                  </button>
                ) : (
                  <div style={{ opacity: 0.8 }}>Ожидание...</div>
                )}
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14, marginTop: 12 }}>
                <div>
                  <div style={{ fontWeight: 800, marginBottom: 8 }}>Рука</div>
                  <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                    {ownHand.map((c) => {
                      const draggable = c.type === 'attack' || c.type === 'defense'
                      return (
                        <div
                          key={c.instanceId}
                          draggable={draggable}
                          onDragStart={(e) => {
                            if (!draggable) return
                            const payload = JSON.stringify({ cardInstanceId: c.instanceId, slot: c.type === 'attack' ? 'attack' : 'defense' })
                            e.dataTransfer.setData('text/plain', payload)
                          }}
                          style={{ cursor: draggable ? 'grab' : 'default' }}
                        >
                          <CardChip card={c} />
                        </div>
                      )
                    })}
                  </div>
                </div>

                <div style={{ display: 'grid', gap: 12 }}>
                  <div
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={(e) => {
                      e.preventDefault()
                      const data = e.dataTransfer.getData('text/plain')
                      if (!data) return
                      const payload = JSON.parse(data) as { cardInstanceId: string; slot: 'attack' }
                      setBuildSelection((prev) => ({ ...prev, attack: payload.cardInstanceId }))
                    }}
                    style={{ border: '2px dashed var(--border)', borderRadius: 12, padding: 12, minHeight: 110 }}
                  >
                    <div style={{ fontWeight: 800, marginBottom: 8 }}>Слот атаки</div>
                    {buildSelection.attack ? <div style={{ fontWeight: 700 }}>{ownHand.find((c) => c.instanceId === buildSelection.attack)?.name}</div> : <div style={{ opacity: 0.6 }}>Перетащите сюда</div>}
                  </div>

                  <div
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={(e) => {
                      e.preventDefault()
                      const data = e.dataTransfer.getData('text/plain')
                      if (!data) return
                      const payload = JSON.parse(data) as { cardInstanceId: string; slot: 'defense' }
                      setBuildSelection((prev) => ({ ...prev, defense: payload.cardInstanceId }))
                    }}
                    style={{ border: '2px dashed var(--border)', borderRadius: 12, padding: 12, minHeight: 110 }}
                  >
                    <div style={{ fontWeight: 800, marginBottom: 8 }}>Слот защиты</div>
                    {buildSelection.defense ? <div style={{ fontWeight: 700 }}>{ownHand.find((c) => c.instanceId === buildSelection.defense)?.name}</div> : <div style={{ opacity: 0.6 }}>Перетащите сюда</div>}
                  </div>
                </div>
              </div>
            </div>
          )}

          {state.phase === 'raid' && (
            <div style={{ border: '1px solid var(--border)', borderRadius: 12, padding: 12 }}>
              <div style={{ fontWeight: 900, marginBottom: 6 }}>Фаза набегов</div>
              {canRaidAttack ? (
                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', justifyContent: 'center' }}>
                  {state.players
                    .filter((p) => p.id !== playerId)
                    .map((p) => (
                      <button
                        key={p.id}
                        onClick={() => send({ type: 'playerAction', action: { kind: 'raidAttack', targetPlayerId: p.id } })}
                        style={{ padding: '10px 14px', cursor: 'pointer' }}
                      >
                        Атаковать {p.name}
                      </button>
                    ))}
                </div>
              ) : (
                <div style={{ opacity: 0.8 }}>Ожидание хода...</div>
              )}
            </div>
          )}

          {state.phase === 'combat' && combat && (
            <div style={{ border: '1px solid var(--border)', borderRadius: 12, padding: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
                <div>
                  <div style={{ fontWeight: 900 }}>
                    Бой: {state.players.find((p) => p.id === combat.attackerId)?.name} vs {state.players.find((p) => p.id === combat.defenderId)?.name}
                  </div>
                  <div style={{ opacity: 0.8, fontSize: 13 }}>
                    Кубики: {combat.attackerDice} / {combat.defenderDice}. Сила модов: {combat.attackerStrengthMod} / {combat.defenderStrengthMod}
                  </div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  <div style={{ opacity: 0.8, fontSize: 13 }}>Статус: {combat.status}</div>
                  {combat.status === 'pre_adjust' && <div style={{ fontWeight: 800 }}>Подготовка: {combat.preAdjustPromptSide}</div>}
                  {combat.status === 'actions' && <div style={{ fontWeight: 800 }}>Ход: {combat.currentTurnPlayerId === playerId ? 'Вы' : state.players.find((p) => p.id === combat.currentTurnPlayerId)?.name}</div>}
                </div>
              </div>

              {combatDiceSummary && (
                <div style={{ opacity: 0.9, fontSize: 13, marginTop: 8 }}>
                  Сила: атакующий {combatDiceSummary.attackerStrength} / защитник {combatDiceSummary.defenderStrength}
                </div>
              )}

              {combat.status === 'pre_adjust' && (
                <div style={{ marginTop: 12, display: 'flex', gap: 10, justifyContent: 'center', flexWrap: 'wrap' }}>
                  {(combat.preAdjustPromptSide === 'attacker' && combat.attackerId === playerId) || (combat.preAdjustPromptSide === 'defender' && combat.defenderId === playerId) ? (
                    <>
                      <button onClick={() => send({ type: 'playerAction', action: { kind: 'preAdjustSwapDice', swap: true } })} style={{ padding: '10px 14px', cursor: 'pointer' }}>
                        Перекинуть
                      </button>
                      <button onClick={() => send({ type: 'playerAction', action: { kind: 'preAdjustSwapDice', swap: false } })} style={{ padding: '10px 14px', cursor: 'pointer' }}>
                        Оставить
                      </button>
                    </>
                  ) : (
                    <div style={{ opacity: 0.8 }}>Ожидание...</div>
                  )}
                </div>
              )}

              {combat.status === 'actions' && (
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14, marginTop: 12 }}>
                  <div style={{ textAlign: 'left' }}>
                    <div style={{ fontWeight: 900, marginBottom: 8 }}>Действия бойца</div>
                    {myIsTurn ? (
                      <div style={{ display: 'grid', gap: 12 }}>
                        <button onClick={() => send({ type: 'playerAction', action: { kind: 'combatPass' } })} style={{ padding: '10px 14px', cursor: 'pointer' }}>
                          Пас
                        </button>

                        <div>
                          <div style={{ opacity: 0.85, fontSize: 13, marginBottom: 6 }}>Усиление (+1)</div>
                          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                            {[...handAttack, ...handDefense].map((c) => (
                              <button
                                key={c.instanceId}
                                onClick={() => send({ type: 'playerAction', action: { kind: 'combatStrengthCard', cardInstanceId: c.instanceId } })}
                                style={{ padding: '10px 12px', cursor: 'pointer' }}
                              >
                                {c.name}
                              </button>
                            ))}
                          </div>
                        </div>

                        <div>
                          <div style={{ opacity: 0.85, fontSize: 13, marginBottom: 6 }}>Способности</div>
                          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                            {handAbility.map((c) => (
                              <button
                                key={c.instanceId}
                                onClick={() => {
                                  const defId = c.defId
                                  if (defId === 'plan_b') {
                                    send({ type: 'playerAction', action: { kind: 'combatPlayAbility', cardInstanceId: c.instanceId, rerollSide: combatAbilityParam.rerollSide } })
                                  } else if (defId === 'exhaustion') {
                                    send({ type: 'playerAction', action: { kind: 'combatPlayAbility', cardInstanceId: c.instanceId, deltaSide: combatAbilityParam.deltaSide } })
                                  } else if (defId === 'hope_miracle') {
                                    send({ type: 'playerAction', action: { kind: 'combatPlayAbility', cardInstanceId: c.instanceId, rerollSide: combatAbilityParam.rerollSide, deltaSide: combatAbilityParam.deltaSide } })
                                  } else {
                                    send({ type: 'playerAction', action: { kind: 'combatPlayAbility', cardInstanceId: c.instanceId } })
                                  }
                                }}
                                style={{ padding: '10px 12px', cursor: 'pointer' }}
                              >
                                {c.name}
                              </button>
                            ))}
                          </div>
                          <div style={{ marginTop: 10, display: 'flex', gap: 10, justifyContent: 'center', flexWrap: 'wrap' }}>
                            <div>
                              <div style={{ fontSize: 12, opacity: 0.8 }}>Перекинуть кубик (План Б)</div>
                              <select value={combatAbilityParam.rerollSide} onChange={(e) => setCombatAbilityParam((p) => ({ ...p, rerollSide: e.target.value as any }))}>
                                <option value="attacker">атакующей стороне</option>
                                <option value="defender">защитной стороне</option>
                              </select>
                            </div>
                            <div>
                              <div style={{ fontSize: 12, opacity: 0.8 }}>-1 (Истощение)</div>
                              <select value={combatAbilityParam.deltaSide} onChange={(e) => setCombatAbilityParam((p) => ({ ...p, deltaSide: e.target.value as any }))}>
                                <option value="attacker">атакующей стороне</option>
                                <option value="defender">защитной стороне</option>
                              </select>
                            </div>
                          </div>
                        </div>
                      </div>
                    ) : (
                      <div style={{ opacity: 0.8 }}>Ожидание вашего хода...</div>
                    )}
                  </div>

                  <div style={{ textAlign: 'left' }}>
                    <div style={{ fontWeight: 900, marginBottom: 8 }}>Вмешательство</div>
                    {nonCombatTurnInterventionAllowed ? (
                      <div style={{ display: 'grid', gap: 12 }}>
                        <div>
                          <div style={{ opacity: 0.85, fontSize: 13, marginBottom: 6 }}>Куда усилить</div>
                          <select value={interventionBuffSide} onChange={(e) => setInterventionBuffSide(e.target.value as any)}>
                            <option value="attacker">атакующей стороне</option>
                            <option value="defender">защитной стороне</option>
                          </select>
                        </div>

                        <div>
                          <div style={{ opacity: 0.85, fontSize: 13, marginBottom: 6 }}>Сбросить до 3 карт руки</div>
                          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                            {ownHand.map((c) => {
                              const active = interventionDiscard.includes(c.instanceId)
                              return (
                                <button
                                  key={c.instanceId}
                                  onClick={() => {
                                    setInterventionDiscard((prev) => {
                                      if (active) return prev.filter((x) => x !== c.instanceId)
                                      if (prev.length >= 3) return prev
                                      return [...prev, c.instanceId]
                                    })
                                  }}
                                  style={{ padding: '10px 12px', cursor: 'pointer', opacity: active ? 1 : 0.7 }}
                                >
                                  {c.name}
                                </button>
                              )
                            })}
                          </div>
                          <div style={{ opacity: 0.8, fontSize: 13, marginTop: 6 }}>Выбрано: {interventionDiscard.length}</div>
                        </div>

                        <button
                          onClick={() => {
                            if (interventionDiscard.length < 1) return
                            send({
                              type: 'playerAction',
                              action: {
                                kind: 'combatIntervention',
                                discardCardInstanceIds: interventionDiscard,
                                buffSide: interventionBuffSide
                              }
                            })
                            setInterventionDiscard([])
                          }}
                          style={{ padding: '10px 14px', cursor: 'pointer' }}
                        >
                          Вмешаться
                        </button>
                      </div>
                    ) : (
                      <div style={{ opacity: 0.8 }}>Нет права вмешиваться</div>
                    )}
                  </div>
                </div>
              )}

              {combat.status === 'tie_resolution' && (
                <div style={{ marginTop: 12, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                  <div>
                    <div style={{ fontWeight: 900, marginBottom: 6 }}>Атакующий (ничья)</div>
                    {playerId === combat.attackerId ? (
                      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                        <button onClick={() => send({ type: 'playerAction', action: { kind: 'tieChooseRemoval', remove: true } })} style={{ padding: '10px 14px', cursor: 'pointer' }}>
                          Удалить защиту
                        </button>
                        <button onClick={() => send({ type: 'playerAction', action: { kind: 'tieChooseRemoval', remove: false } })} style={{ padding: '10px 14px', cursor: 'pointer' }}>
                          Не удалять
                        </button>
                      </div>
                    ) : (
                      <div style={{ opacity: 0.8 }}>Ожидание решения</div>
                    )}
                  </div>
                  <div>
                    <div style={{ fontWeight: 900, marginBottom: 6 }}>Защищающийся (ничья)</div>
                    {playerId === combat.defenderId ? (
                      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                        <button onClick={() => send({ type: 'playerAction', action: { kind: 'tieChooseRemoval', remove: true } })} style={{ padding: '10px 14px', cursor: 'pointer' }}>
                          Удалить атаку
                        </button>
                        <button onClick={() => send({ type: 'playerAction', action: { kind: 'tieChooseRemoval', remove: false } })} style={{ padding: '10px 14px', cursor: 'pointer' }}>
                          Не удалять
                        </button>
                      </div>
                    ) : (
                      <div style={{ opacity: 0.8 }}>Ожидание решения</div>
                    )}
                  </div>
                </div>
              )}

              <div style={{ marginTop: 14 }}>
                <div style={{ fontWeight: 900, marginBottom: 8 }}>Лог боя</div>
                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 10, maxHeight: 220, overflow: 'auto', textAlign: 'left' }}>
                  {combat.log.length === 0 ? <div style={{ opacity: 0.7 }}>Пока пусто</div> : combat.log.map((l, i) => <div key={i} style={{ opacity: l.type === 'system' ? 0.75 : 1 }}>{l.text}</div>)}
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export default App
