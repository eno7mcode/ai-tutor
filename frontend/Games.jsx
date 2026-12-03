import React, { useEffect, useMemo, useRef, useState } from 'react'

/*
 * StudyPilot learning games. Content comes from /api/games (works for any topic);
 * every game is tap-based so it works well on phones.
 *
 *   <GameHub topic subject educationLevel apiPost onXp />
 *   apiPost(path, body) -> Promise<json>
 *   onXp(points, reason)
 */

function shuffle(list, seed = Math.random()) {
  const arr = [...list]
  let s = Math.floor(seed * 2147483647) || 1
  for (let i = arr.length - 1; i > 0; i -= 1) {
    s = (s * 16807) % 2147483647
    const j = s % (i + 1)
    ;[arr[i], arr[j]] = [arr[j], arr[i]]
  }
  return arr
}

const GAME_LIST = [
  { id: 'order', icon: '🧩', name: 'Put it in order', blurb: 'Tap the steps in the right order' },
  { id: 'pairs', icon: '🃏', name: 'Memory match', blurb: 'Flip cards to match each term to its meaning' },
  { id: 'truefalse', icon: '⚡', name: 'Speed round', blurb: '60 seconds of true or false — build a combo!' },
  { id: 'ladder', icon: '🏆', name: 'Who Wants to Be a Scholar', blurb: '10 questions to ₦1,000,000' },
  { id: 'build', icon: '🔤', name: 'Build the key idea', blurb: 'Assemble the formula or definition' },
]

export default function GameHub({ topic, subject, educationLevel, apiPost, onXp }) {
  const [state, setState] = useState({ loading: false, error: '', games: null, seed: 1 })
  const [active, setActive] = useState(null)
  const loadedFor = useRef('')

  async function load(force = false) {
    setState((s) => ({ ...s, loading: true, error: '' }))
    try {
      const res = await apiPost('/api/games', { topic, subject, education_level: educationLevel, force })
      const games = res?.games || {}
      setState({ loading: false, error: '', games, seed: (res?.seed || 7) / 10000 })
      setActive((prev) => (prev && games[prev] ? prev : GAME_LIST.find((g) => games[g.id])?.id || null))
    } catch (err) {
      setState((s) => ({ ...s, loading: false, error: err?.message || 'Could not load games.' }))
    }
  }

  useEffect(() => {
    if (topic && loadedFor.current !== topic) {
      loadedFor.current = topic
      setActive(null)
      load(false)
    }
  }, [topic])

  const available = GAME_LIST.filter((g) => state.games?.[g.id])

  return (
    <div className="game-hub">
      <div className="game-hub-head">
        <div>
          <span className="eyebrow">LEARN BY PLAYING</span>
          <h3>Games on {topic}</h3>
        </div>
        <button type="button" className="secondary-btn" onClick={() => load(true)} disabled={state.loading}>
          🎲 New questions
        </button>
      </div>

      {state.loading && (
        <div className="game-loading">
          <span className="game-loading-dice">🎲</span>
          Creating games about {topic}…
        </div>
      )}
      {state.error && !state.loading && (
        <div className="game-error">
          {state.error}{' '}
          <button type="button" className="banner-action" onClick={() => load(false)}>
            Try again
          </button>
        </div>
      )}

      {!state.loading && available.length > 0 && (
        <>
          <div className="game-picker">
            {available.map((g) => (
              <button
                key={g.id}
                type="button"
                className={`game-tile ${active === g.id ? 'active' : ''}`}
                onClick={() => setActive(g.id)}
              >
                <span className="game-tile-icon">{g.icon}</span>
                <span className="game-tile-name">{g.name}</span>
                <span className="game-tile-blurb">{g.blurb}</span>
              </button>
            ))}
          </div>

          <div className="game-stage" key={`${active}-${state.seed}`}>
            {active === 'order' && <OrderGame data={state.games.order} seed={state.seed} onXp={onXp} />}
            {active === 'pairs' && <MatchGame pairs={state.games.pairs} seed={state.seed} onXp={onXp} />}
            {active === 'truefalse' && <SpeedRound items={state.games.truefalse} seed={state.seed} onXp={onXp} />}
            {active === 'ladder' && <ScholarLadder questions={state.games.ladder} onXp={onXp} />}
            {active === 'build' && <BuildGame data={state.games.build} seed={state.seed} onXp={onXp} />}
          </div>
        </>
      )}
    </div>
  )
}

/* ---------------- 🧩 Put it in order ---------------- */
function OrderGame({ data, seed, onXp }) {
  const items = useMemo(() => data.steps.map((text, idx) => ({ text, idx })), [data])
  const [pool, setPool] = useState(() => shuffle(items, seed))
  const [answer, setAnswer] = useState([])
  const [checked, setChecked] = useState(false)
  const [tries, setTries] = useState(0)
  const allRight = checked && answer.length === items.length && answer.every((it, i) => it.idx === i)

  function pick(it) {
    if (allRight) return
    setChecked(false)
    setPool((p) => p.filter((x) => x !== it))
    setAnswer((a) => [...a, it])
  }
  function unpick(it) {
    if (allRight) return
    setChecked(false)
    setAnswer((a) => a.filter((x) => x !== it))
    setPool((p) => [...p, it])
  }
  function check() {
    setChecked(true)
    setTries((t) => t + 1)
    if (answer.every((it, i) => it.idx === i)) onXp?.(tries === 0 ? 30 : 15, 'Ordered the steps')
  }

  return (
    <div className="game-card">
      <h4>🧩 {data.title}</h4>
      <p className="game-help">Tap the steps in the order they happen. Tap a placed step to send it back.</p>
      <ol className="order-answer">
        {answer.map((it, i) => (
          <li
            key={it.idx}
            className={`order-chip placed ${checked ? (it.idx === i ? 'right' : 'wrong') : ''}`}
            onClick={() => unpick(it)}
          >
            <span className="order-num">{i + 1}</span>
            {it.text}
          </li>
        ))}
        {answer.length < items.length &&
          Array.from({ length: items.length - answer.length }).map((_, k) => (
            <li key={`e${k}`} className="order-slot">
              <span className="order-num">{answer.length + k + 1}</span>…
            </li>
          ))}
      </ol>
      <div className="order-pool">
        {pool.map((it) => (
          <button key={it.idx} type="button" className="order-chip" onClick={() => pick(it)}>
            {it.text}
          </button>
        ))}
      </div>
      <div className="game-actions">
        <button type="button" className="primary-btn" disabled={answer.length !== items.length || allRight} onClick={check}>
          Check order
        </button>
        <button
          type="button"
          className="secondary-btn"
          onClick={() => {
            setPool(shuffle(items, Math.random()))
            setAnswer([])
            setChecked(false)
          }}
        >
          Reset
        </button>
      </div>
      {checked && (
        <div className={`game-result ${allRight ? 'win' : 'lose'}`}>
          {allRight
            ? `🎉 Perfect order${tries === 1 ? ' on the first try' : ''}! +${tries === 1 ? 30 : 15} XP`
            : `${answer.filter((it, i) => it.idx === i).length} of ${items.length} are in the right place. Red ones need moving.`}
        </div>
      )}
    </div>
  )
}

/* ---------------- 🃏 Memory match ---------------- */
function MatchGame({ pairs, seed, onXp }) {
  const cards = useMemo(
    () =>
      shuffle(
        pairs.flatMap((p, i) => [
          { id: `${i}a`, pair: i, text: p.a, side: 'term' },
          { id: `${i}b`, pair: i, text: p.b, side: 'meaning' },
        ]),
        seed
      ),
    [pairs, seed]
  )
  const [open, setOpen] = useState([])
  const [matched, setMatched] = useState([])
  const [moves, setMoves] = useState(0)
  const done = matched.length === pairs.length
  const rewarded = useRef(false)

  useEffect(() => {
    if (done && !rewarded.current) {
      rewarded.current = true
      onXp?.(moves <= pairs.length + 3 ? 40 : 20, 'Matched all pairs')
    }
  }, [done])

  function flip(card) {
    if (open.length === 2 || open.includes(card) || matched.includes(card.pair)) return
    const next = [...open, card]
    setOpen(next)
    if (next.length === 2) {
      setMoves((m) => m + 1)
      if (next[0].pair === next[1].pair && next[0].side !== next[1].side) {
        setTimeout(() => {
          setMatched((m) => [...m, card.pair])
          setOpen([])
        }, 450)
      } else {
        setTimeout(() => setOpen([]), 1000)
      }
    }
  }

  return (
    <div className="game-card">
      <h4>🃏 Memory match</h4>
      <p className="game-help">
        Flip two cards: a term and its meaning. Moves: <strong>{moves}</strong> · Pairs: <strong>{matched.length}</strong>/
        {pairs.length}
      </p>
      <div className="match-grid">
        {cards.map((c) => {
          const isOpen = open.includes(c) || matched.includes(c.pair)
          return (
            <button
              key={c.id}
              type="button"
              className={`match-card ${isOpen ? 'open' : ''} ${matched.includes(c.pair) ? 'matched' : ''}`}
              onClick={() => flip(c)}
              aria-label={isOpen ? c.text : 'Hidden card'}
            >
              <span className="match-inner">
                <span className="match-front">?</span>
                <span className={`match-back ${c.side}`}>{c.text}</span>
              </span>
            </button>
          )
        })}
      </div>
      {done && <div className="game-result win">🎉 All matched in {moves} moves! XP earned.</div>}
    </div>
  )
}

/* ---------------- ⚡ Speed round ---------------- */
function SpeedRound({ items, seed, onXp }) {
  const deck = useMemo(() => shuffle(items, seed), [items, seed])
  const [phase, setPhase] = useState('ready') // ready | play | over
  const [time, setTime] = useState(60)
  const [idx, setIdx] = useState(0)
  const [score, setScore] = useState(0)
  const [combo, setCombo] = useState(0)
  const [best, setBest] = useState(0)
  const [flash, setFlash] = useState(null)
  const [misses, setMisses] = useState([])

  useEffect(() => {
    if (phase !== 'play') return undefined
    const t = setInterval(() => setTime((s) => (s <= 1 ? 0 : s - 1)), 1000)
    return () => clearInterval(t)
  }, [phase])

  useEffect(() => {
    if (phase === 'play' && (time === 0 || idx >= deck.length)) {
      setPhase('over')
      onXp?.(Math.max(5, score * 5), 'Speed round')
    }
  }, [time, idx, phase])

  function answer(val) {
    if (flash) return
    const item = deck[idx]
    const right = item.t === val
    setFlash({ right, why: item.why })
    if (right) {
      const c = combo + 1
      setCombo(c)
      setBest((b) => Math.max(b, c))
      setScore((s) => s + 1 + (c >= 3 ? 1 : 0))
    } else {
      setCombo(0)
      setMisses((m) => [...m, item])
    }
    setTimeout(() => {
      setFlash(null)
      setIdx((i) => i + 1)
    }, right ? 600 : 1500)
  }

  if (phase === 'ready') {
    return (
      <div className="game-card center">
        <h4>⚡ Speed round</h4>
        <p className="game-help">
          {deck.length} statements · 60 seconds. Three right in a row starts a 🔥 combo worth double points.
        </p>
        <button type="button" className="primary-btn big" onClick={() => setPhase('play')}>
          Start!
        </button>
      </div>
    )
  }
  if (phase === 'over') {
    return (
      <div className="game-card">
        <h4>⚡ Time! Score: {score}</h4>
        <p className="game-help">
          Best combo: 🔥 {best} · Answered {Math.min(idx, deck.length)} of {deck.length}
        </p>
        {misses.length > 0 && (
          <div className="review-list">
            <strong>Review these:</strong>
            {misses.map((m, i) => (
              <div key={i} className="review-item">
                <span>{m.s}</span>
                <em>
                  It is {m.t ? 'TRUE' : 'FALSE'}. {m.why}
                </em>
              </div>
            ))}
          </div>
        )}
        <button
          type="button"
          className="primary-btn"
          onClick={() => {
            setPhase('ready')
            setTime(60)
            setIdx(0)
            setScore(0)
            setCombo(0)
            setMisses([])
          }}
        >
          Play again
        </button>
      </div>
    )
  }
  const item = deck[Math.min(idx, deck.length - 1)]
  return (
    <div className={`game-card speed ${flash ? (flash.right ? 'flash-right' : 'flash-wrong') : ''}`}>
      <div className="speed-top">
        <span className={`speed-timer ${time <= 10 ? 'low' : ''}`}>⏱ {time}s</span>
        <span>Score {score}</span>
        <span className={`speed-combo ${combo >= 3 ? 'hot' : ''}`}>🔥 {combo}</span>
      </div>
      <div className="speed-bar">
        <div style={{ width: `${(time / 60) * 100}%` }} />
      </div>
      <p className="speed-statement" key={idx}>
        {item.s}
      </p>
      {flash && !flash.right && <p className="speed-why">✗ {flash.why}</p>}
      <div className="speed-buttons">
        <button type="button" className="tf-btn true" onClick={() => answer(true)}>
          ✓ True
        </button>
        <button type="button" className="tf-btn false" onClick={() => answer(false)}>
          ✗ False
        </button>
      </div>
    </div>
  )
}

/* ---------------- 🏆 Who Wants to Be a Scholar ---------------- */
const PRIZES = ['₦1,000', '₦2,000', '₦5,000', '₦10,000', '₦25,000', '₦50,000', '₦100,000', '₦250,000', '₦500,000', '₦1,000,000']

function ScholarLadder({ questions, onXp }) {
  const qs = questions.slice(0, 10)
  const [level, setLevel] = useState(0)
  const [chosen, setChosen] = useState(null)
  const [hidden, setHidden] = useState([])
  const [used, setUsed] = useState({ fifty: false, audience: false })
  const [poll, setPoll] = useState(null)
  const [status, setStatus] = useState('play') // play | wrong | won
  const q = qs[level]

  function choose(i) {
    if (chosen !== null || status !== 'play') return
    setChosen(i)
    setTimeout(() => {
      if (i === q.correct) {
        if (level === qs.length - 1) {
          setStatus('won')
          onXp?.(100, 'Scholar champion')
        } else {
          onXp?.(5 + level * 2, 'Scholar ladder')
          setLevel((l) => l + 1)
          setChosen(null)
          setHidden([])
          setPoll(null)
        }
      } else {
        setStatus('wrong')
      }
    }, 900)
  }
  function fifty() {
    const wrong = q.options.map((_, i) => i).filter((i) => i !== q.correct)
    setHidden(shuffle(wrong, Math.random()).slice(0, Math.max(0, q.options.length - 2)))
    setUsed((u) => ({ ...u, fifty: true }))
  }
  function audience() {
    const votes = q.options.map((_, i) => (i === q.correct ? 45 + Math.random() * 25 : Math.random() * 20))
    const total = votes.reduce((a, b) => a + b, 0)
    setPoll(votes.map((v) => Math.round((v / total) * 100)))
    setUsed((u) => ({ ...u, audience: true }))
  }
  function restart() {
    setLevel(0)
    setChosen(null)
    setHidden([])
    setPoll(null)
    setUsed({ fifty: false, audience: false })
    setStatus('play')
  }

  return (
    <div className="game-card ladder-wrap">
      <div className="ladder-main">
        <h4>🏆 Who Wants to Be a Scholar</h4>
        {status === 'won' ? (
          <div className="game-result win big">🎉 ₦1,000,000! You are a {`Scholar`} champion. +100 XP</div>
        ) : (
          <>
            <p className="ladder-q" key={level}>
              <span className="ladder-for">For {PRIZES[level]}:</span> {q.q}
            </p>
            <div className="ladder-options">
              {q.options.map((opt, i) => {
                const cls =
                  chosen === null
                    ? ''
                    : i === q.correct && (chosen === i || status === 'wrong')
                    ? 'right'
                    : chosen === i
                    ? 'wrong'
                    : ''
                return (
                  <button
                    key={i}
                    type="button"
                    className={`ladder-opt ${cls} ${chosen === i ? 'chosen' : ''}`}
                    disabled={hidden.includes(i) || chosen !== null}
                    style={{ visibility: hidden.includes(i) ? 'hidden' : 'visible' }}
                    onClick={() => choose(i)}
                  >
                    <span className="opt-letter">{'ABCD'[i]}</span> {opt}
                    {poll && <span className="poll-bar" style={{ width: `${poll[i]}%` }} />}
                    {poll && <span className="poll-num">{poll[i]}%</span>}
                  </button>
                )
              })}
            </div>
            {status === 'wrong' && (
              <div className="game-result lose">
                Not quite. {q.explain} You leave with {level > 0 ? PRIZES[level - 1] : '₦0'}.
                <button type="button" className="banner-action" onClick={restart}>
                  Play again
                </button>
              </div>
            )}
            <div className="lifelines">
              <button type="button" className="lifeline" disabled={used.fifty || chosen !== null} onClick={fifty}>
                50:50
              </button>
              <button type="button" className="lifeline" disabled={used.audience || chosen !== null} onClick={audience}>
                📊 Ask the class
              </button>
            </div>
          </>
        )}
      </div>
      <ol className="ladder-prizes" reversed>
        {[...PRIZES.slice(0, qs.length)].reverse().map((p, ri) => {
          const i = qs.length - 1 - ri
          return (
            <li key={p} className={i === level && status === 'play' ? 'now' : i < level || status === 'won' ? 'won' : ''}>
              {p}
            </li>
          )
        })}
      </ol>
    </div>
  )
}

/* ---------------- 🔤 Build the key idea ---------------- */
function BuildGame({ data, seed, onXp }) {
  const all = useMemo(
    () =>
      shuffle(
        [...data.tokens.map((t, i) => ({ t, key: `t${i}`, real: i })), ...data.extras.map((t, i) => ({ t, key: `x${i}`, real: -1 }))],
        seed
      ),
    [data, seed]
  )
  const [built, setBuilt] = useState([])
  const [result, setResult] = useState(null)
  const [hints, setHints] = useState(0)
  const pool = all.filter((p) => !built.includes(p))

  function check() {
    const ok = built.length === data.tokens.length && built.every((p, i) => p.t === data.tokens[i])
    setResult(ok ? 'win' : 'lose')
    if (ok) onXp?.(Math.max(10, 30 - hints * 5), 'Built the key idea')
  }
  function hint() {
    const correctPrefix = []
    for (let i = 0; i < built.length; i += 1) {
      if (built[i].t === data.tokens[i]) correctPrefix.push(built[i])
      else break
    }
    const nextToken = data.tokens[correctPrefix.length]
    const piece = all.find((p) => p.t === nextToken && !correctPrefix.includes(p))
    if (piece) {
      setBuilt([...correctPrefix, piece])
      setHints((h) => h + 1)
      setResult(null)
    }
  }

  return (
    <div className="game-card">
      <h4>🔤 {data.prompt}</h4>
      <p className="game-help">Tap the pieces in order. Careful — some pieces are traps!</p>
      <div className={`build-line ${result || ''}`}>
        {built.length === 0 && <span className="build-placeholder">Your answer appears here…</span>}
        {built.map((p) => (
          <button
            key={p.key}
            type="button"
            className="build-piece placed"
            onClick={() => {
              setBuilt((b) => b.filter((x) => x !== p))
              setResult(null)
            }}
          >
            {p.t}
          </button>
        ))}
      </div>
      <div className="build-pool">
        {pool.map((p) => (
          <button
            key={p.key}
            type="button"
            className="build-piece"
            onClick={() => {
              setBuilt((b) => [...b, p])
              setResult(null)
            }}
          >
            {p.t}
          </button>
        ))}
      </div>
      <div className="game-actions">
        <button type="button" className="primary-btn" disabled={!built.length || result === 'win'} onClick={check}>
          Check
        </button>
        <button type="button" className="secondary-btn" disabled={result === 'win'} onClick={hint}>
          💡 Hint
        </button>
        <button
          type="button"
          className="secondary-btn"
          onClick={() => {
            setBuilt([])
            setResult(null)
          }}
        >
          Clear
        </button>
      </div>
      {result === 'win' && <div className="game-result win">🎉 Correct! {data.tokens.join(' ')}</div>}
      {result === 'lose' && <div className="game-result lose">Not yet — check the order, or tap 💡 Hint.</div>}
    </div>
  )
}