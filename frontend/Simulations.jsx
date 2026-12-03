import React, { useEffect, useMemo, useRef, useState } from 'react'

/*
 * Hands-on simulations for popular topics. pickSimulation(topic) returns a component or null.
 * Everything is computed in the browser (no AI, no cost) and pauses when the tab is hidden.
 */

export function pickSimulation(topic = '', subject = '') {
  const t = `${topic} ${subject}`.toLowerCase()
  if (/photosynth|plants? (make|making|produce) food|chlorophyll|light reaction|calvin cycle/.test(t)) {
    return { id: 'photosynthesis', title: 'Grow a plant: photosynthesis lab', Component: PhotosynthesisSim }
  }
  if (/taylor|maclaurin|power series/.test(t)) {
    return { id: 'taylor', title: 'Taylor series: watch the polynomial hug the curve', Component: TaylorSim }
  }
  if (/supply|demand|equilibrium price|market equilibrium|price ceiling|price floor/.test(t)) {
    return { id: 'supply-demand', title: 'Supply & demand market lab', Component: SupplyDemandSim }
  }
  if (/projectile|trajectory|kinematics|motion in two dimensions|range of a projectile/.test(t)) {
    return { id: 'projectile', title: 'Projectile launcher', Component: ProjectileSim }
  }
  return null
}

function useVisibleTicker(ms, fn) {
  const fnRef = useRef(fn)
  fnRef.current = fn
  useEffect(() => {
    const t = setInterval(() => {
      if (!document.hidden) fnRef.current()
    }, ms)
    return () => clearInterval(t)
  }, [ms])
}

function Slider({ label, value, min, max, step = 1, onChange, unit = '', hint }) {
  return (
    <label className="sim-slider">
      <span className="sim-slider-top">
        <span>{label}</span>
        <strong>
          {value}
          {unit}
        </strong>
      </span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} />
      {hint && <span className="sim-hint">{hint}</span>}
    </label>
  )
}

/* ====================================================================== */
/* 🌱 Photosynthesis                                                       */
/* ====================================================================== */
function PhotosynthesisSim() {
  const [light, setLight] = useState(70)
  const [water, setWater] = useState(60)
  const [co2, setCo2] = useState(50)
  const [temp, setTemp] = useState(28)
  const [growth, setGrowth] = useState(20)
  const [glucose, setGlucose] = useState(0)

  const tempFactor = Math.exp(-(((temp - 30) / 11) ** 2))
  const limits = { light, water, 'carbon dioxide': co2 }
  const [limitName, limitVal] = Object.entries(limits).sort((a, b) => a[1] - b[1])[0]
  const rate = (limitVal / 100) * tempFactor // 0..1
  const wilting = water < 12 || light < 6 || temp > 45 || temp < 5
  const health = wilting ? 0.25 : 0.45 + rate * 0.55

  useVisibleTicker(120, () => {
    setGrowth((g) => Math.max(10, Math.min(100, g + (wilting ? -0.25 : rate * 0.35))))
    setGlucose((g) => Math.min(100, Math.max(0, g + rate * 0.6 - 0.12)))
  })

  const stemH = 40 + growth * 1.5
  const leafColor = `hsl(${wilting ? 45 : 110 + rate * 20}, ${45 + health * 40}%, ${28 + health * 18}%)`
  const bubbles = Math.round(rate * 9)
  const limitingText =
    tempFactor < 0.5
      ? temp > 30
        ? 'Too hot: enzymes in the leaf are slowing down (and can be damaged).'
        : 'Too cold: enzymes in the leaf work slowly.'
      : `${limitName[0].toUpperCase()}${limitName.slice(1)} is the limiting factor: the process can only go as fast as the scarcest ingredient.`

  return (
    <div className="sim">
      <div className="sim-grid">
        <svg viewBox="0 0 360 300" className="sim-canvas plant-scene" role="img" aria-label="Plant photosynthesis simulation">
          <defs>
            <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor={`hsl(205, 80%, ${55 + light * 0.3}%)`} />
              <stop offset="1" stopColor="hsl(195, 70%, 92%)" />
            </linearGradient>
          </defs>
          <rect x="0" y="0" width="360" height="300" fill="url(#sky)" />
          {/* sun */}
          <g opacity={0.25 + light / 130}>
            <circle cx="300" cy="50" r={18 + light / 8} fill="#ffd166" />
            {Array.from({ length: 8 }).map((_, i) => (
              <line
                key={i}
                x1="300"
                y1="50"
                x2={300 + Math.cos((i * Math.PI) / 4) * (40 + light / 4)}
                y2={50 + Math.sin((i * Math.PI) / 4) * (40 + light / 4)}
                stroke="#ffd166"
                strokeWidth="3"
                className="sun-ray"
              />
            ))}
          </g>
          {/* light beams to the leaves */}
          {light > 10 && (
            <g className="light-beams" opacity={light / 160}>
              <line x1="290" y1="70" x2="200" y2={260 - stemH + 30} stroke="#ffe08a" strokeWidth="4" strokeDasharray="6 8" />
              <line x1="285" y1="75" x2="160" y2={260 - stemH + 50} stroke="#ffe08a" strokeWidth="4" strokeDasharray="6 8" />
            </g>
          )}
          {/* rain */}
          {Array.from({ length: Math.round(water / 12) }).map((_, i) => (
            <line key={i} x1={20 + i * 14} y1="10" x2={16 + i * 14} y2="22" stroke="#4aa3ff" strokeWidth="2" className="rain-drop" style={{ animationDelay: `${i * 0.13}s` }} />
          ))}
          {/* CO2 molecules drifting in */}
          {Array.from({ length: Math.round(co2 / 14) }).map((_, i) => (
            <g key={i} className="co2-molecule" style={{ animationDelay: `${i * 0.4}s` }} transform={`translate(${20 + (i % 4) * 22}, ${110 + i * 16})`}>
              <circle r="5" fill="#6b7280" />
              <circle cx="-8" r="4" fill="#ef4444" />
              <circle cx="8" r="4" fill="#ef4444" />
            </g>
          ))}
          {/* ground */}
          <rect x="0" y="260" width="360" height="40" fill="#8b5a2b" />
          <rect x="0" y="260" width="360" height="6" fill={`hsl(30, 40%, ${25 + water / 4}%)`} />
          {/* plant */}
          <g transform={`translate(180, 260) rotate(${wilting ? 8 : 0})`} className="plant">
            <path d={`M0 0 Q ${wilting ? 14 : 4} ${-stemH / 2} 0 ${-stemH}`} stroke="#3f7d20" strokeWidth="6" fill="none" />
            {[0.35, 0.6, 0.85].map((f, i) => (
              <g key={i} transform={`translate(0, ${-stemH * f}) rotate(${(i % 2 ? 1 : -1) * (wilting ? 70 : 35)})`}>
                <ellipse cx={(i % 2 ? -1 : 1) * 26} cy="0" rx={18 + growth / 7} ry={8 + growth / 18} fill={leafColor} />
              </g>
            ))}
            <circle cy={-stemH} r={7 + growth / 14} fill={wilting ? '#b08968' : '#f4a261'} />
          </g>
          {/* oxygen bubbles */}
          {Array.from({ length: bubbles }).map((_, i) => (
            <g key={i} className="o2-bubble" style={{ animationDelay: `${i * 0.35}s` }} transform={`translate(${150 + (i % 3) * 30}, ${260 - stemH})`}>
              <circle r="9" fill="rgba(56, 189, 248, 0.35)" stroke="#38bdf8" />
              <text textAnchor="middle" y="4" fontSize="9" fill="#075985" fontWeight="700">
                O₂
              </text>
            </g>
          ))}
          {wilting && (
            <text x="180" y="288" textAnchor="middle" fill="#fff" fontSize="13" fontWeight="700">
              The plant is wilting!
            </text>
          )}
        </svg>

        <div className="sim-controls">
          <Slider label="☀️ Sunlight" value={light} min={0} max={100} unit="%" onChange={setLight} hint="Light gives the energy" />
          <Slider label="💧 Water" value={water} min={0} max={100} unit="%" onChange={setWater} hint="Water is split to release oxygen" />
          <Slider label="🫧 Carbon dioxide" value={co2} min={0} max={100} unit="%" onChange={setCo2} hint="CO₂ is built into sugar" />
          <Slider label="🌡️ Temperature" value={temp} min={0} max={50} unit="°C" onChange={setTemp} hint="Enzymes like 25–35 °C" />
          <div className="sim-meters">
            <div className="meter">
              <span>Photosynthesis rate</span>
              <div className="meter-bar">
                <div style={{ width: `${rate * 100}%`, background: '#22c55e' }} />
              </div>
            </div>
            <div className="meter">
              <span>Glucose stored 🍬</span>
              <div className="meter-bar">
                <div style={{ width: `${glucose}%`, background: '#f59e0b' }} />
              </div>
            </div>
          </div>
        </div>
      </div>
      <div className="sim-explain">
        <p className="sim-equation">
          6CO₂ + 6H₂O <span className="arrow">—light, chlorophyll→</span> C₆H₁₂O₆ + 6O₂
        </p>
        <p>
          <strong>What is happening:</strong> {wilting ? 'Without enough water or light, the plant cannot make food, so it uses up its stores and droops. ' : ''}
          {limitingText}
        </p>
        <p className="sim-try">🧪 Try it: set water to 100% but sunlight to 10%. Does more water help? Why not?</p>
      </div>
    </div>
  )
}

/* ====================================================================== */
/* 📈 Taylor series                                                        */
/* ====================================================================== */
const FUNCS = {
  sin: { label: 'sin x', f: Math.sin, d: (k, a) => Math.sin(a + (k * Math.PI) / 2), aMin: -3, aMax: 3, x: [-7, 7], y: [-2.5, 2.5] },
  cos: { label: 'cos x', f: Math.cos, d: (k, a) => Math.cos(a + (k * Math.PI) / 2), aMin: -3, aMax: 3, x: [-7, 7], y: [-2.5, 2.5] },
  exp: { label: 'eˣ', f: Math.exp, d: (k, a) => Math.exp(a), aMin: -2, aMax: 2, x: [-4, 3], y: [-2, 12] },
  ln: {
    label: 'ln(1 + x)',
    f: (x) => (x > -1 ? Math.log(1 + x) : NaN),
    d: (k, a) => (k === 0 ? Math.log(1 + a) : ((k % 2 ? 1 : -1) * fact(k - 1)) / (1 + a) ** k),
    aMin: -0.5,
    aMax: 2,
    x: [-0.99, 4],
    y: [-3, 2.5],
  },
  geo: {
    label: '1 / (1 − x)',
    f: (x) => (x !== 1 ? 1 / (1 - x) : NaN),
    d: (k, a) => fact(k) / (1 - a) ** (k + 1),
    aMin: -0.8,
    aMax: 0.5,
    x: [-3, 0.98],
    y: [-1, 8],
  },
}
function fact(n) {
  let r = 1
  for (let i = 2; i <= n; i += 1) r *= i
  return r
}
function fmtCoef(c) {
  if (Math.abs(c) < 1e-10) return null
  const r = Math.round(c * 10000) / 10000
  return r
}

function TaylorSim() {
  const [fn, setFn] = useState('sin')
  const [n, setN] = useState(1)
  const [a, setA] = useState(0)
  const [probe, setProbe] = useState(1.5)
  const [playing, setPlaying] = useState(false)
  const canvasRef = useRef(null)
  const F = FUNCS[fn]

  const coefs = useMemo(() => Array.from({ length: n + 1 }, (_, k) => F.d(k, a) / fact(k)), [fn, n, a])
  const P = (x) => coefs.reduce((s, c, k) => s + c * (x - a) ** k, 0)

  useVisibleTicker(800, () => {
    if (playing) setN((v) => (v >= 14 ? 0 : v + 1))
  })

  useEffect(() => {
    const cv = canvasRef.current
    if (!cv) return
    const ctx = cv.getContext('2d')
    const W = cv.width
    const H = cv.height
    const [x0, x1] = F.x
    const [y0, y1] = F.y
    const X = (x) => ((x - x0) / (x1 - x0)) * W
    const Y = (y) => H - ((y - y0) / (y1 - y0)) * H
    const styles = getComputedStyle(cv)
    ctx.clearRect(0, 0, W, H)
    ctx.fillStyle = styles.getPropertyValue('--sim-bg') || '#0b1020'
    ctx.fillRect(0, 0, W, H)
    ctx.strokeStyle = 'rgba(148,163,184,0.35)'
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.moveTo(0, Y(0))
    ctx.lineTo(W, Y(0))
    ctx.moveTo(X(0), 0)
    ctx.lineTo(X(0), H)
    ctx.stroke()
    const plot = (g, color, width, dash = []) => {
      ctx.strokeStyle = color
      ctx.lineWidth = width
      ctx.setLineDash(dash)
      ctx.beginPath()
      let started = false
      for (let px = 0; px <= W; px += 2) {
        const x = x0 + (px / W) * (x1 - x0)
        const y = g(x)
        if (!Number.isFinite(y) || y < y0 - 50 || y > y1 + 50) {
          started = false
          continue
        }
        if (!started) {
          ctx.moveTo(px, Y(y))
          started = true
        } else ctx.lineTo(px, Y(y))
      }
      ctx.stroke()
      ctx.setLineDash([])
    }
    plot(F.f, '#8b7bff', 3.5)
    plot(P, '#10b981', 3, [8, 5])
    ctx.fillStyle = '#f59e0b'
    ctx.beginPath()
    ctx.arc(X(a), Y(F.f(a)), 6, 0, Math.PI * 2)
    ctx.fill()
    ctx.strokeStyle = 'rgba(244,63,94,0.8)'
    ctx.setLineDash([4, 4])
    ctx.beginPath()
    ctx.moveTo(X(probe), 0)
    ctx.lineTo(X(probe), H)
    ctx.stroke()
    ctx.setLineDash([])
  }, [fn, n, a, probe, coefs])

  const terms = coefs
    .map((c, k) => {
      const v = fmtCoef(c)
      if (v === null) return null
      const xa = a === 0 ? 'x' : `(x ${a > 0 ? '−' : '+'} ${Math.abs(a)})`
      const pow = k === 0 ? '' : k === 1 ? xa : `${xa}${'⁰¹²³⁴⁵⁶⁷⁸⁹'[k] || `^${k}`}`
      return `${v}${pow ? ' · ' + pow : ''}`
    })
    .filter(Boolean)
  const fx = F.f(probe)
  const px = P(probe)

  return (
    <div className="sim">
      <div className="sim-grid">
        <div>
          <canvas ref={canvasRef} width={640} height={340} className="sim-canvas" />
          <div className="sim-legend">
            <span className="lg f">━ f(x) = {F.label}</span>
            <span className="lg p">┅ Taylor polynomial P{String(n).replace(/\d/g, (d) => '₀₁₂₃₄₅₆₇₈₉'[d])}(x)</span>
            <span className="lg a">● centre a = {a}</span>
          </div>
        </div>
        <div className="sim-controls">
          <div className="sim-fn-picker">
            {Object.entries(FUNCS).map(([k, v]) => (
              <button
                key={k}
                type="button"
                className={`ex-tab ${fn === k ? 'active' : ''}`}
                onClick={() => {
                  setFn(k)
                  setA(0)
                  setN(1)
                  setProbe(Math.min(v.x[1] * 0.4, 1.5))
                }}
              >
                {v.label}
              </button>
            ))}
          </div>
          <Slider label="Number of terms (degree n)" value={n} min={0} max={14} onChange={setN} hint="More terms → better fit near the centre" />
          <Slider label="Centre a" value={a} min={F.aMin} max={F.aMax} step={0.5} onChange={setA} />
          <Slider label="Check at x =" value={probe} min={F.x[0]} max={F.x[1]} step={0.05} onChange={setProbe} />
          <button type="button" className="primary-btn" onClick={() => setPlaying((p) => !p)}>
            {playing ? '⏸ Pause' : '▶ Auto-add terms'}
          </button>
          <div className="sim-readout">
            <div>
              f({probe}) = <strong>{Number.isFinite(fx) ? fx.toFixed(5) : 'undefined'}</strong>
            </div>
            <div>
              P{n}({probe}) = <strong>{Number.isFinite(px) ? px.toFixed(5) : '—'}</strong>
            </div>
            <div>
              Error = <strong className={Math.abs(fx - px) < 0.01 ? 'good' : 'bad'}>{Number.isFinite(fx - px) ? Math.abs(fx - px).toExponential(2) : '—'}</strong>
            </div>
          </div>
        </div>
      </div>
      <div className="sim-explain">
        <p className="sim-equation small">P{n}(x) = {terms.slice(0, 8).join('  +  ') || '0'}{terms.length > 8 ? '  + …' : ''}</p>
        <p>
          <strong>What is happening:</strong> each new term matches one more derivative of f at the centre, so the green
          curve bends to follow the purple one further away from the orange dot. Far from the centre (or past a
          singularity, like x = 1 for 1/(1−x)) the polynomial can still miss badly.
        </p>
        <p className="sim-try">🧪 Try it: pick 1/(1 − x), raise n to 14 and move "Check at x" towards 0.98. Why does the error explode?</p>
      </div>
    </div>
  )
}

/* ====================================================================== */
/* 📊 Supply & demand                                                      */
/* ====================================================================== */
function SupplyDemandSim() {
  const [demandShift, setDemandShift] = useState(0)
  const [supplyShift, setSupplyShift] = useState(0)
  const [ceilingOn, setCeilingOn] = useState(false)
  const [ceiling, setCeiling] = useState(30)

  // Qd = 100 + shift - 2P ; Qs = -20 + shift + 2P  (P in naira hundreds, Q in units)
  const Ad = 100 + demandShift
  const As = -20 + supplyShift
  const P = (Ad - As) / 4
  const Q = Ad - 2 * P
  const W = 520
  const H = 320
  const X = (q) => 40 + (q / 140) * (W - 60)
  const Y = (p) => H - 30 - (p / 70) * (H - 50)
  const dLine = [0, 70].map((p) => [Ad - 2 * p, p])
  const sLine = [0, 70].map((p) => [As + 2 * p, p])
  const ceilingBinding = ceilingOn && ceiling < P
  const shortage = ceilingBinding ? Ad - 2 * ceiling - (As + 2 * ceiling) : 0

  let story = 'Move the sliders to shift demand or supply.'
  if (demandShift > 0 && supplyShift === 0) story = 'Demand rose (e.g. more buyers at Christmas): price AND quantity go up.'
  else if (demandShift < 0 && supplyShift === 0) story = 'Demand fell: price and quantity both go down.'
  else if (supplyShift > 0 && demandShift === 0) story = 'Supply rose (e.g. a good harvest): price falls, quantity rises.'
  else if (supplyShift < 0 && demandShift === 0) story = 'Supply fell (e.g. fuel scarcity raises transport cost): price rises, quantity falls.'
  else if (demandShift !== 0 && supplyShift !== 0) story = 'Both curves moved: the final change depends on which shift is bigger.'

  return (
    <div className="sim">
      <div className="sim-grid">
        <svg viewBox={`0 0 ${W} ${H}`} className="sim-canvas" role="img" aria-label="Supply and demand chart">
          <rect x="0" y="0" width={W} height={H} className="sim-bg-rect" />
          <line x1="40" y1={H - 30} x2={W - 10} y2={H - 30} stroke="#94a3b8" />
          <line x1="40" y1="10" x2="40" y2={H - 30} stroke="#94a3b8" />
          <text x={W - 70} y={H - 10} className="sim-axis">Quantity →</text>
          <text x="46" y="22" className="sim-axis">Price (₦) ↑</text>
          <line x1={X(dLine[0][0])} y1={Y(dLine[0][1])} x2={X(dLine[1][0])} y2={Y(dLine[1][1])} stroke="#3b82f6" strokeWidth="3.5" className="sd-line" />
          <line x1={X(sLine[0][0])} y1={Y(sLine[0][1])} x2={X(sLine[1][0])} y2={Y(sLine[1][1])} stroke="#f97316" strokeWidth="3.5" className="sd-line" />
          <text x={X(Ad - 2 * 62)} y={Y(62)} fill="#3b82f6" fontWeight="800" fontSize="14">D</text>
          <text x={X(As + 2 * 62) + 6} y={Y(62)} fill="#f97316" fontWeight="800" fontSize="14">S</text>
          <line x1="40" y1={Y(P)} x2={X(Q)} y2={Y(P)} stroke="#10b981" strokeDasharray="5 5" />
          <line x1={X(Q)} y1={Y(P)} x2={X(Q)} y2={H - 30} stroke="#10b981" strokeDasharray="5 5" />
          <circle cx={X(Q)} cy={Y(P)} r="7" fill="#10b981" className="eq-dot" />
          {ceilingOn && (
            <>
              <line x1="40" y1={Y(ceiling)} x2={W - 10} y2={Y(ceiling)} stroke="#ef4444" strokeWidth="2.5" />
              <text x={W - 120} y={Y(ceiling) - 6} fill="#ef4444" fontSize="12" fontWeight="700">Price ceiling</text>
            </>
          )}
        </svg>
        <div className="sim-controls">
          <Slider label="Demand shift" value={demandShift} min={-40} max={40} onChange={setDemandShift} hint="Income, tastes, population" />
          <Slider label="Supply shift" value={supplyShift} min={-40} max={40} onChange={setSupplyShift} hint="Costs, technology, weather" />
          <label className="sim-check">
            <input type="checkbox" checked={ceilingOn} onChange={(e) => setCeilingOn(e.target.checked)} /> Government price ceiling
          </label>
          {ceilingOn && <Slider label="Ceiling price" value={ceiling} min={5} max={60} unit="" onChange={setCeiling} />}
          <div className="sim-readout">
            <div>
              Equilibrium price P* = <strong>₦{(P * 100).toFixed(0)}</strong>
            </div>
            <div>
              Equilibrium quantity Q* = <strong>{Q.toFixed(0)} units</strong>
            </div>
            {ceilingBinding && (
              <div className="bad">
                Shortage of <strong>{shortage.toFixed(0)} units</strong> (queues, black market)
              </div>
            )}
          </div>
        </div>
      </div>
      <div className="sim-explain">
        <p className="sim-equation small">
          Demand: Qd = {Ad} − 2P &nbsp;·&nbsp; Supply: Qs = {As} + 2P &nbsp;·&nbsp; Equilibrium where Qd = Qs → P* = ({Ad} − ({As})) ÷ 4 = {P.toFixed(1)}
        </p>
        <p>
          <strong>What is happening:</strong> {story}
        </p>
        <p className="sim-try">🧪 Try it: switch on a price ceiling below the equilibrium price. Why do shortages appear?</p>
      </div>
    </div>
  )
}

/* ====================================================================== */
/* 🏀 Projectile motion                                                    */
/* ====================================================================== */
function ProjectileSim() {
  const [angle, setAngle] = useState(45)
  const [speed, setSpeed] = useState(20)
  const [gName, setGName] = useState('Earth')
  const [t, setT] = useState(null)
  const g = gName === 'Earth' ? 9.8 : gName === 'Moon' ? 1.6 : 3.7
  const rad = (angle * Math.PI) / 180
  const vx = speed * Math.cos(rad)
  const vy = speed * Math.sin(rad)
  const T = (2 * vy) / g
  const R = vx * T
  const Hmax = (vy * vy) / (2 * g)
  const scale = Math.min(560 / Math.max(R, 1), 260 / Math.max(Hmax, 1), gName === 'Earth' ? 9 : 2.2)

  useVisibleTicker(30, () => {
    if (t !== null) setT((v) => (v === null ? null : v + 0.03 * Math.max(1, T / 4) >= T ? null : v + 0.03 * Math.max(1, T / 4)))
  })

  const pts = Array.from({ length: 61 }, (_, i) => {
    const ti = (T * i) / 60
    return [20 + vx * ti * scale, 300 - (vy * ti - 0.5 * g * ti * ti) * scale]
  })
  const ball = t === null ? null : [20 + vx * t * scale, 300 - (vy * t - 0.5 * g * t * t) * scale]

  return (
    <div className="sim">
      <div className="sim-grid">
        <svg viewBox="0 0 620 320" className="sim-canvas" role="img" aria-label="Projectile motion">
          <rect x="0" y="0" width="620" height="320" className="sim-bg-rect" />
          <rect x="0" y="300" width="620" height="20" fill="#65a30d" />
          <polyline points={pts.map((p) => p.join(',')).join(' ')} fill="none" stroke="#8b7bff" strokeWidth="2.5" strokeDasharray="6 6" />
          <line x1="20" y1="300" x2={20 + Math.cos(rad) * 40} y2={300 - Math.sin(rad) * 40} stroke="#f43f5e" strokeWidth="6" strokeLinecap="round" />
          <line x1={20 + (R / 2) * scale} y1={300 - Hmax * scale} x2={20 + (R / 2) * scale} y2="300" stroke="#10b981" strokeDasharray="4 4" />
          <text x={24 + (R / 2) * scale} y={295 - Hmax * scale} className="sim-axis">H = {Hmax.toFixed(1)} m</text>
          <text x={Math.min(560, 20 + R * scale - 30)} y="292" className="sim-axis">R = {R.toFixed(1)} m</text>
          {ball && <circle cx={ball[0]} cy={ball[1]} r="9" fill="#f59e0b" stroke="#b45309" strokeWidth="2" />}
        </svg>
        <div className="sim-controls">
          <Slider label="Launch angle θ" value={angle} min={5} max={85} unit="°" onChange={setAngle} />
          <Slider label="Launch speed u" value={speed} min={5} max={40} unit=" m/s" onChange={setSpeed} />
          <div className="sim-fn-picker">
            {['Earth', 'Mars', 'Moon'].map((p) => (
              <button key={p} type="button" className={`ex-tab ${gName === p ? 'active' : ''}`} onClick={() => setGName(p)}>
                {p}
              </button>
            ))}
          </div>
          <button type="button" className="primary-btn" onClick={() => setT(0)}>
            🚀 Launch
          </button>
          <div className="sim-readout">
            <div>
              Time of flight = <strong>{T.toFixed(2)} s</strong>
            </div>
            <div>
              Max height = <strong>{Hmax.toFixed(2)} m</strong>
            </div>
            <div>
              Range = <strong>{R.toFixed(2)} m</strong>
            </div>
          </div>
        </div>
      </div>
      <div className="sim-explain">
        <p className="sim-equation small">
          T = 2u sinθ / g = 2 × {speed} × sin {angle}° / {g} = {T.toFixed(2)} s &nbsp;·&nbsp; H = u² sin²θ / 2g = {Hmax.toFixed(2)} m &nbsp;·&nbsp; R = u² sin 2θ / g = {R.toFixed(2)} m
        </p>
        <p>
          <strong>What is happening:</strong> the horizontal speed u cos θ never changes, while gravity steadily slows the
          vertical speed u sin θ, stops it at the top, and pulls it back down. That is why the path is a parabola.
        </p>
        <p className="sim-try">🧪 Try it: compare 30° and 60° at the same speed. What do you notice about the range?</p>
      </div>
    </div>
  )
}