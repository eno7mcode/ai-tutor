import React, { Component, useEffect, useMemo, useRef, useState } from 'react'
import katex from 'katex'
import 'katex/dist/katex.min.css'
import './App.css'

const API_BASE = import.meta.env.VITE_API_BASE || ''

class AppErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error: error || new Error('Unexpected rendering error') }
  }

  componentDidCatch(error, info) {
    if (typeof this.props.onError === 'function') {
      this.props.onError(error, info)
    }
  }

  resetBoundary = () => {
    this.setState({ error: null })
    if (typeof this.props.onReset === 'function') {
      this.props.onReset()
    }
  }

  render() {
    if (this.state.error) {
      return (
        <div className="error-recovery-screen">
          <div className="recovery-card">
            <h2>Let's get your learning space back</h2>
            <p>{String(this.state.error?.message || this.state.error)}</p>
            <button type="button" className="primary-btn" onClick={this.resetBoundary}>
              Reload learning space
            </button>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

function getOrCreateStudentToken(studentId) {
  const cleanId = String(studentId || 'student-default').trim() || 'student-default'
  const storageKey = `studypilot_token_${cleanId}`
  try {
    const existing = window.localStorage.getItem(storageKey)
    if (existing) return existing
    const generated =
      typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `tok_${cleanId}_${Math.random().toString(36).slice(2, 12)}`
    window.localStorage.setItem(storageKey, generated)
    return generated
  } catch {
    return `tok_${cleanId}`
  }
}

async function request(path, options = {}, studentId = 'student-default') {
  const token = getOrCreateStudentToken(studentId)
  const mergedHeaders = {
    'X-Student-Token': token,
    ...(options.headers || {}),
  }
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: mergedHeaders,
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(data.detail || data.error || `Request failed (${res.status})`)
  }
  return data
}

function json(body) {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

function fixDanglingDollars(text = '') {
  let inBlock = false
  return String(text || '')
    .split('\n')
    .map((line) => {
      if ((line.match(/\$\$/g) || []).length % 2 === 1) {
        inBlock = !inBlock
        return line
      }
      if (inBlock) return line
      const probe = line.replace(/\\\$/g, '').replace(/\$\$/g, '')
      if ((probe.match(/\$/g) || []).length % 2 === 1) {
        return line.slice(0, line.lastIndexOf('$')).trimEnd()
      }
      return line
    })
    .join('\n')
}

export function normalizeMathSource(raw = '') {
  return fixDanglingDollars(String(raw || ''))
    .replace(/\\\$/g, '$')
    .replace(/\\_/g, '_')
    .replace(/\\\{/g, '{')
    .replace(/\\\}/g, '}')
    .replace(/\\\[([\s\S]*?)\\\]/g, (_, expr) => `\n$$\n${expr.trim()}\n$$\n`)
    .replace(/\\\(([\s\S]*?)\\\)/g, (_, expr) => `$${expr.trim()}$`)
    .replace(/\$\$\s*([^\n$]{1,24})\s*\$\$/g, '$$$1$$')
    .replace(/(^|[^\\a-zA-Z])frac\{([^{}]+)\}\{([^{}]+)\}/g, '$1\\frac{$2}{$3}')
    .replace(/(^|[^\\a-zA-Z])frac([0-9])([0-9a-zA-Z])/g, '$1\\frac{$2}{$3}')
    .replace(/~\s*(?=[a-zA-Z0-9\\])/g, ' ')
    .replace(/\$\$\s*\$\$/g, '')
}

function renderInlineMarkdown(text = '') {
  const str = normalizeMathSource(text)
  const tokenRegex = /(\$\$[\s\S]+?\$\$|\$[^$\n]+?\$|\*\*[^*\n]+?\*\*|\*[^*\n]+?\*|`[^`\n]+?`)/g
  const parts = []
  let lastIndex = 0
  let match

  while ((match = tokenRegex.exec(str)) !== null) {
    if (match.index > lastIndex) {
      parts.push(str.slice(lastIndex, match.index))
    }
    const token = match[0]
    if (token.startsWith('$$') && token.endsWith('$$')) {
      parts.push(<MathBlock key={`m-${match.index}`} expr={token.slice(2, -2).trim()} display />)
    } else if (token.startsWith('$') && token.endsWith('$')) {
      parts.push(<MathBlock key={`m-${match.index}`} expr={token.slice(1, -1).trim()} display={false} />)
    } else if (token.startsWith('**') && token.endsWith('**')) {
      parts.push(<strong key={`b-${match.index}`}>{token.slice(2, -2)}</strong>)
    } else if (token.startsWith('*') && token.endsWith('*')) {
      parts.push(<em key={`em-${match.index}`}>{token.slice(1, -1)}</em>)
    } else if (token.startsWith('`') && token.endsWith('`')) {
      parts.push(<code key={`c-${match.index}`}>{token.slice(1, -1)}</code>)
    } else {
      parts.push(token)
    }
    lastIndex = match.index + token.length
  }

  if (lastIndex < str.length) {
    parts.push(str.slice(lastIndex))
  }
  return parts
}

function MathBlock({ expr = '', display = false }) {
  const cleanExpr = String(expr || '').trim()
  const html = useMemo(() => {
    if (!cleanExpr) return null
    try {
      return katex.renderToString(cleanExpr, {
        displayMode: display,
        throwOnError: true,
      })
    } catch {
      return null
    }
  }, [cleanExpr, display])

  if (!html) {
    return display ? (
      <div className="math-fallback">{cleanExpr}</div>
    ) : (
      <span className="math-fallback">{cleanExpr}</span>
    )
  }

  return display ? (
    <div className="math-display" dangerouslySetInnerHTML={{ __html: html }} />
  ) : (
    <span className="math-inline" dangerouslySetInnerHTML={{ __html: html }} />
  )
}

function parseMarkdownTable(lines, startIndex) {
  const tableLines = []
  let i = startIndex
  while (i < lines.length && lines[i].trim().includes('|')) {
    tableLines.push(lines[i].trim())
    i += 1
  }
  if (tableLines.length < 2) return null

  const splitRow = (row) =>
    row
      .replace(/^\|/, '')
      .replace(/\|$/, '')
      .split('|')
      .map((cell) => cell.trim())

  const isSeparator = (row) => /^[\s|:-]+$/.test(row) && row.includes('-')
  if (!isSeparator(tableLines[1])) return null

  const headers = splitRow(tableLines[0])
  const rows = tableLines.slice(2).map(splitRow)
  return { headers, rows, nextIndex: i }
}

export function LessonMarkdown({ content = '' }) {
  const safeText = normalizeMathSource(content)
  const lines = safeText.split(/\r?\n/)
  const blocks = []
  let i = 0

  while (i < lines.length) {
    const line = lines[i]
    const trimmed = line.trim()

    if (!trimmed) {
      blocks.push(<div key={`sp-${i}`} className="md-spacer" />)
      i += 1
      continue
    }

    if (trimmed === '$$' || (trimmed.startsWith('$$') && !trimmed.endsWith('$$'))) {
      const mathLines = []
      if (trimmed.length > 2) mathLines.push(trimmed.slice(2))
      i += 1
      while (i < lines.length) {
        const cur = lines[i].trim()
        if (cur === '$$' || cur.endsWith('$$')) {
          if (cur.length > 2) mathLines.push(cur.slice(0, -2))
          i += 1
          break
        }
        mathLines.push(lines[i])
        i += 1
      }
      blocks.push(<MathBlock key={`mb-${i}`} expr={mathLines.join('\n').trim()} display />)
      continue
    }

    if (trimmed.includes('|')) {
      const parsed = parseMarkdownTable(lines, i)
      if (parsed) {
        blocks.push(
          <div key={`tbl-${i}`} className="table-wrap">
            <table className="lesson-table">
              <thead>
                <tr>
                  {parsed.headers.map((h, hIdx) => (
                    <th key={hIdx}>{renderInlineMarkdown(h)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {parsed.rows.map((row, rIdx) => (
                  <tr key={rIdx}>
                    {parsed.headers.map((_, cIdx) => (
                      <td key={cIdx}>{renderInlineMarkdown(row[cIdx] || '')}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
        i = parsed.nextIndex
        continue
      }
    }

    if (trimmed.startsWith('#### ')) {
      blocks.push(<h4 key={`h4-${i}`}>{renderInlineMarkdown(trimmed.slice(5))}</h4>)
    } else if (trimmed.startsWith('### ')) {
      blocks.push(<h3 key={`h3-${i}`}>{renderInlineMarkdown(trimmed.slice(4))}</h3>)
    } else if (trimmed.startsWith('## ')) {
      blocks.push(<h2 key={`h2-${i}`}>{renderInlineMarkdown(trimmed.slice(3))}</h2>)
    } else if (trimmed.startsWith('# ')) {
      blocks.push(<h1 key={`h1-${i}`}>{renderInlineMarkdown(trimmed.slice(2))}</h1>)
    } else if (trimmed.startsWith('> ')) {
      blocks.push(
        <blockquote key={`bq-${i}`} className="teacher-callout">
          {renderInlineMarkdown(trimmed.slice(2))}
        </blockquote>
      )
    } else if (trimmed.startsWith('- ') || trimmed.startsWith('* ') || trimmed.startsWith('• ')) {
      blocks.push(
        <div key={`bl-${i}`} className="md-bullet">
          <span className="bullet-dot">•</span>
          <div>{renderInlineMarkdown(trimmed.slice(2))}</div>
        </div>
      )
    } else {
      blocks.push(
        <p key={`p-${i}`} className="md-para">
          {renderInlineMarkdown(line)}
        </p>
      )
    }
    i += 1
  }

  return <div className="lesson-markdown">{blocks}</div>
}

/* Topic-Agnostic Visual Explorer */
function TopicVisualExplorer({ topicName, subjectName, onAskAboutStage }) {
  const canvasRef = useRef(null)
  const [sliderVal, setSliderVal] = useState(1.5)
  const lowerTopic = String(topicName || '').toLowerCase()
  const isNewtonRoot = /\bnewton\b/.test(lowerTopic) && !/law/.test(lowerTopic)
  const isNumericRootOrCurve =
    isNewtonRoot ||
    /\b(bisection|root|quadratic|parabola|derivative|tangent|function|graph|slope|integration|simpson)\b/.test(
      lowerTopic
    )

  useEffect(() => {
    if (!isNumericRootOrCurve) return
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    const w = canvas.width
    const h = canvas.height
    ctx.clearRect(0, 0, w, h)

    const xMin = -3
    const xMax = 4
    const yMin = -5
    const yMax = 7

    const toPxX = (x) => ((x - xMin) / (xMax - xMin)) * w
    const toPxY = (y) => h - ((y - yMin) / (yMax - yMin)) * h

    const evalFn = (x) => (isNewtonRoot ? x * x - 4 : x * x - 3)
    const evalDeriv = (x) => 2 * x

    ctx.strokeStyle = 'rgba(152, 163, 184, 0.35)'
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.moveTo(0, toPxY(0))
    ctx.lineTo(w, toPxY(0))
    ctx.moveTo(toPxX(0), 0)
    ctx.lineTo(toPxX(0), h)
    ctx.stroke()

    ctx.strokeStyle = '#7c6cff'
    ctx.lineWidth = 2.5
    ctx.beginPath()
    for (let px = 0; px <= w; px += 2) {
      const x = xMin + (px / w) * (xMax - xMin)
      const py = toPxY(evalFn(x))
      if (px === 0) ctx.moveTo(px, py)
      else ctx.lineTo(px, py)
    }
    ctx.stroke()

    const fx = evalFn(sliderVal)
    const dfx = evalDeriv(sliderVal)

    if (isNewtonRoot && Math.abs(dfx) > 0.05) {
      const x1 = sliderVal - 2.2
      const x2 = sliderVal + 2.2
      const y1 = fx + dfx * (x1 - sliderVal)
      const y2 = fx + dfx * (x2 - sliderVal)
      ctx.strokeStyle = '#18c79c'
      ctx.setLineDash([5, 4])
      ctx.lineWidth = 2
      ctx.beginPath()
      ctx.moveTo(toPxX(x1), toPxY(y1))
      ctx.lineTo(toPxX(x2), toPxY(y2))
      ctx.stroke()
      ctx.setLineDash([])

      const nextX = sliderVal - fx / dfx
      ctx.fillStyle = '#ffd166'
      ctx.beginPath()
      ctx.arc(toPxX(nextX), toPxY(0), 5, 0, Math.PI * 2)
      ctx.fill()
    } else if (!isNewtonRoot) {
      const left = Math.min(1, sliderVal)
      const right = Math.max(1, sliderVal)
      const mid = (left + right) / 2
      ctx.fillStyle = 'rgba(24, 199, 156, 0.14)'
      ctx.fillRect(toPxX(left), 0, Math.max(2, toPxX(right) - toPxX(left)), h)

      ctx.strokeStyle = '#18c79c'
      ctx.setLineDash([4, 4])
      ctx.beginPath()
      ctx.moveTo(toPxX(mid), 0)
      ctx.lineTo(toPxX(mid), h)
      ctx.stroke()
      ctx.setLineDash([])
    }

    ctx.fillStyle = '#ff6b81'
    ctx.beginPath()
    ctx.arc(toPxX(sliderVal), toPxY(fx), 6, 0, Math.PI * 2)
    ctx.fill()
  }, [sliderVal, isNumericRootOrCurve, isNewtonRoot])

  if (!isNumericRootOrCurve) {
    const stages = [
      {
        label: '1. Core Idea & Example',
        summary: `What is ${topicName} in ${subjectName}, what problem does it solve, and what does a basic example look like?`,
      },
      {
        label: '2. Step-by-Step Breakdown',
        summary: `Walk through ${topicName} step by step—showing what happens at each stage and why each step is taken.`,
      },
      {
        label: '3. Edge Cases & Pitfalls',
        summary: `Test ${topicName} on tricky or boundary examples—where do common mistakes happen and how do we catch them?`,
      },
    ]
    const activeStage = stages[Math.min(2, Math.max(0, Math.round(sliderVal) - 1))]

    return (
      <div className="example-card">
        <span className="eyebrow">CONCEPT & EXAMPLE BREAKDOWN • ANY TOPIC</span>
        <h4>Step-by-Step Learning Stages for {topicName}</h4>
        <div className="example-tabs">
          {stages.map((st, idx) => (
            <button
              key={st.label}
              type="button"
              className={Math.round(sliderVal) - 1 === idx ? 'ex-tab active' : 'ex-tab'}
              onClick={() => setSliderVal(idx + 1)}
            >
              {st.label}
            </button>
          ))}
        </div>
        <div className="step-row">
          <span className="step-pill">{activeStage.label}</span>
          <div className="step-text">{activeStage.summary}</div>
          {typeof onAskAboutStage === 'function' && (
            <button
              type="button"
              className="secondary-btn"
              style={{ height: '30px', padding: '0 10px', fontSize: '11.5px' }}
              onClick={() =>
                onAskAboutStage(
                  `Give me two concrete examples and a clear step-by-step breakdown for "${activeStage.label}" in ${topicName} (${subjectName}), ending with ONE Socratic question.`
                )
              }
            >
              Show Examples
            </button>
          )}
        </div>
      </div>
    )
  }

  const evalFn = (x) => (isNewtonRoot ? x * x - 4 : x * x - 3)
  const evalDeriv = (x) => 2 * x
  const fxVal = evalFn(sliderVal).toFixed(2)
  const slopeVal = evalDeriv(sliderVal).toFixed(2)
  const nextNewton =
    Math.abs(evalDeriv(sliderVal)) > 0.05
      ? (sliderVal - evalFn(sliderVal) / evalDeriv(sliderVal)).toFixed(3)
      : '∞ (flat tangent)'
  const midBracket = ((1 + sliderVal) / 2).toFixed(3)

  return (
    <div className="example-card">
      <span className="eyebrow">VISUAL SANDBOX • SEE IT MOVE</span>
      <h4>
        {isNewtonRoot
          ? 'Tangent Explorer: f(x) = x² − 4 (Red = current guess, Green dashed = tangent line, Yellow = next x-intercept)'
          : 'Interval & Midpoint Explorer: f(x) = x² − 3 (Green shaded = bracket [1, x], Green dashed = midpoint)'}
      </h4>

      <div className="sandbox-controls">
        <label htmlFor="sandbox-slider">
          {isNewtonRoot ? `Starting guess x₀ = ${sliderVal.toFixed(2)}` : `Right endpoint b = ${sliderVal.toFixed(2)}`}
        </label>
        <input
          id="sandbox-slider"
          type="range"
          min="0.2"
          max="3.2"
          step="0.05"
          value={sliderVal}
          onChange={(e) => setSliderVal(parseFloat(e.target.value))}
        />
      </div>

      <canvas ref={canvasRef} width={620} height={220} className="sandbox-canvas" />

      <div className="sandbox-readout">
        <span>f({sliderVal.toFixed(2)}) = <strong>{fxVal}</strong></span>
        <span>Slope f'({sliderVal.toFixed(2)}) = <strong>{slopeVal}</strong></span>
        <span>
          {isNewtonRoot ? (
            <>Next guess x₁ = <strong>{nextNewton}</strong></>
          ) : (
            <>Midpoint c = <strong>{midBracket}</strong></>
          )}
        </span>
      </div>
    </div>
  )
}

const STARTER_TOPICS = [
  { label: 'Binary Search Trees', subject: 'Computer Science' },
  { label: 'Photosynthesis', subject: 'Biology' },
  { label: 'Supply and Demand', subject: 'Economics' },
  { label: 'Quadratic Equations', subject: 'Mathematics' },
  { label: "Newton's Laws of Motion", subject: 'Physics' },
]

const CONCEPT_MAP_NODES = [
  {
    id: 'foundations',
    title: 'Core Definitions & First Principles',
    prereq: 'Subject Foundations',
    topicKey: 'First Principles and Core Definitions',
  },
  {
    id: 'mechanisms',
    title: 'Key Mechanisms & Step-by-Step Rules',
    prereq: 'Core Definitions & First Principles',
    topicKey: 'Step-by-Step Problem Solving',
  },
  {
    id: 'edge_cases',
    title: 'Boundary Conditions & Common Pitfalls',
    prereq: 'Key Mechanisms & Step-by-Step Rules',
    topicKey: 'Edge Cases and Error Analysis',
  },
  {
    id: 'transfer',
    title: 'Applied Transfer & Synthesis',
    prereq: 'Boundary Conditions & Common Pitfalls',
    topicKey: 'Applied Problem Solving',
  },
]

const CURRICULUM_COURSES = [
  {
    code: 'MTH 101',
    track: 'NUC University',
    level: '100 Level',
    subject: 'Mathematics',
    title: 'Elementary Mathematics I (Algebra & Trigonometry)',
    topics: 'Sets, real numbers, quadratic equations, sequences & series, binomial theorem, trigonometry.',
  },
  {
    code: 'MTH 102',
    track: 'NUC University',
    level: '100 Level',
    subject: 'Mathematics',
    title: 'Elementary Mathematics II (Calculus)',
    topics: 'Functions, limits, continuity, differentiation, rates of change, and definite/indefinite integration.',
  },
  {
    code: 'COS 101',
    track: 'NUC University',
    level: '100 Level',
    subject: 'Computer Science',
    title: 'Introduction to Computing Sciences',
    topics: 'Number systems, binary arithmetic, logic gates, algorithms, flowcharts, and problem solving.',
  },
  {
    code: 'PHY 101',
    track: 'NUC University',
    level: '100 Level',
    subject: 'Physics',
    title: 'General Physics I (Mechanics)',
    topics: 'Vectors, kinematics, Newton’s laws, work-energy theorem, momentum, and rotational motion.',
  },
  {
    code: 'CHM 101',
    track: 'NUC University',
    level: '100 Level',
    subject: 'Chemistry',
    title: 'General Chemistry I (Physical & Inorganic)',
    topics: 'Atomic structure, periodicity, chemical bonding, stoichiometry, gas laws, and thermochemistry.',
  },
  {
    code: 'MTH 201',
    track: 'NUC University',
    level: '200 Level',
    subject: 'Mathematics',
    title: 'Mathematical Methods I (Linear Algebra & ODEs)',
    topics: 'Matrices, determinants, eigenvalues & eigenvectors, first- and second-order differential equations.',
  },
  {
    code: 'MTH 205',
    track: 'NUC University',
    level: '200 Level',
    subject: 'Mathematics',
    title: 'Numerical Analysis I (Root-Finding & Integration)',
    topics: 'Bisection Method, Newton-Raphson Method, Numerical Integration, interpolation, and error bounds.',
  },
  {
    code: 'CSC 201',
    track: 'NUC University',
    level: '200 Level',
    subject: 'Computer Science',
    title: 'Data Structures & Algorithms',
    topics: 'Arrays, linked lists, stacks, queues, binary search trees, sorting, and Big-O complexity.',
  },
  {
    code: 'PHY 202',
    track: 'NUC University',
    level: '200 Level',
    subject: 'Physics',
    title: 'Electric Circuits & Electromagnetism',
    topics: 'Gauss’s law, electric potential, Kirchhoff’s rules, magnetic fields, and Faraday’s induction.',
  },
  {
    code: 'CSC 301',
    track: 'NUC University',
    level: '300 Level',
    subject: 'Computer Science',
    title: 'Operating Systems & Concurrency',
    topics: 'Processes, threads, CPU scheduling, deadlocks, virtual memory, and file systems.',
  },
  {
    code: 'MTH 305',
    track: 'NUC University',
    level: '300 Level',
    subject: 'Mathematics',
    title: 'Numerical Solution of Differential Equations',
    topics: 'Euler’s method, Runge-Kutta methods, finite differences, and stability analysis.',
  },
  {
    code: 'CSC 401',
    track: 'NUC University',
    level: '400 Level',
    subject: 'Computer Science',
    title: 'Artificial Intelligence & Machine Learning',
    topics: 'Search algorithms, linear regression, gradient descent, neural networks, and model evaluation.',
  },
  {
    code: 'JSS 1–3 MTH',
    track: 'JSS (Junior Secondary)',
    level: 'JSS 1–3',
    subject: 'Mathematics',
    title: 'Basic Algebra, Fractions, Geometry & Ratios',
    topics: 'Directed numbers, simple equations, percentages, area & perimeter, and basic statistics.',
  },
  {
    code: 'JSS 1–3 SCI',
    track: 'JSS (Junior Secondary)',
    level: 'JSS 1–3',
    subject: 'General',
    title: 'Basic Science & Technology Foundations',
    topics: 'Matter, energy forms, force & motion, living systems, and introductory computing.',
  },
  {
    code: 'SSS 1–3 MTH',
    track: 'SSS / WAEC / JAMB',
    level: 'SSS 1–3',
    subject: 'Mathematics',
    title: 'Further & Senior Secondary Mathematics',
    topics: 'Indices & logarithms, quadratic functions, differentiation, integration, probability, and vectors.',
  },
  {
    code: 'SSS 1–3 PHY',
    track: 'SSS / WAEC / JAMB',
    level: 'SSS 1–3',
    subject: 'Physics',
    title: 'Senior Secondary Physics (Waves, Electricity & Mechanics)',
    topics: 'Projectile motion, gas laws, optics, waves, electrostatics, and modern physics.',
  },
  {
    code: 'SSS 1–3 CHM',
    track: 'SSS / WAEC / JAMB',
    level: 'SSS 1–3',
    subject: 'Chemistry',
    title: 'Senior Secondary Chemistry (Acids, Electrolysis & Organic)',
    topics: 'Mole concept, redox reactions, chemical equilibrium, rates of reaction, and hydrocarbons.',
  },
]

const ORB_RING_SYMBOLS = ['∫', '∑', 'π', 'λ', '⚛', '⌬', '√', '∞', '∇', 'θ', 'Ω', 'Δ', 'φ', '≈']

const SUBJECT_CENTER_SYMBOLS = {
  Mathematics: ['∫', '∑', 'π', '∂', '∞', '∇'],
  'Computer Science': ['λ', '{ }', 'O(n)', '⟨⟩', '01', '⊕'],
  Physics: ['⚛', 'ℏ', 'Δp', 'Ω', 'E=mc²', 'ψ'],
  Chemistry: ['⌬', '⇌', 'pH', 'e⁻', 'ΔH', 'mol'],
  Biology: ['🧬', 'ATP', 'O₂', '⇄', '✦', '≈'],
  Economics: ['ΔQ', 'P*', 'MR', '∑', '≈', '✦'],
  General: ['✦', '∑', 'π', 'λ', '⚛', '∞'],
}

const SCHOLAR_QUOTES = [
  {
    text: 'If you cannot explain something in simple terms, you do not understand it well enough.',
    author: 'Richard Feynman',
    role: 'Theoretical Physicist',
  },
  {
    text: 'It is not that I am so smart. But I stay with the questions much longer.',
    author: 'Albert Einstein',
    role: 'Physicist',
  },
  {
    text: 'We are what we repeatedly do. Excellence, then, is not an act, but a habit.',
    author: 'Aristotle',
    role: 'Philosopher',
  },
  {
    text: 'Nothing in life is to be feared, it is only to be understood. Now is the time to understand more.',
    author: 'Marie Curie',
    role: 'Physicist & Chemist',
  },
  {
    text: 'Difficulties strengthen the mind, as labor does the body.',
    author: 'Seneca',
    role: 'Stoic Philosopher',
  },
  {
    text: 'If I have seen further, it is by standing on the shoulders of giants.',
    author: 'Isaac Newton',
    role: 'Mathematician & Physicist',
  },
  {
    text: 'My methods are really methods of working and thinking; this is why they have crept in everywhere anonymously.',
    author: 'Emmy Noether',
    role: 'Mathematician',
  },
  {
    text: 'The beginning of wisdom is the definition of terms.',
    author: 'Socrates',
    role: 'Classical Philosopher',
  },
]

function inferSubjectFromTopic(rawTopic = '', fallbackSubject = 'General') {
  const t = String(rawTopic || '').toLowerCase()
  if (!t.trim()) return fallbackSubject
  if (/\b(csc|cos|algorithm|tree|graph|sort|stack|queue|os|operating|ai|machine learning|code|python|java|binary|database|network)\b/.test(t)) {
    return 'Computer Science'
  }
  if (/\b(phy|force|newton's law|motion|velocity|circuit|electromagnet|wave|optic|energy|momentum|quantum|thermodynamic)\b/.test(t)) {
    return 'Physics'
  }
  if (/\b(chm|chem|mole|acid|base|redox|equilibrium|organic|atom|bond|stoichiometr|reaction)\b/.test(t)) {
    return 'Chemistry'
  }
  if (/\b(bio|cell|photosynthesis|dna|rna|evolution|ecology|enzyme|organ|genetics)\b/.test(t)) {
    return 'Biology'
  }
  if (/\b(econ|supply|demand|inflation|gdp|market|elasticity|trade|fiscal)\b/.test(t)) {
    return 'Economics'
  }
  if (/\b(mth|math|bisection|newton's method|newton method|integral|integrat|simpson|derivative|matrix|calculus|algebra|trigonometry|quadratic|root)\b/.test(t)) {
    return 'Mathematics'
  }
  return fallbackSubject
}

function cleanTopicTitle(rawTitle = '') {
  const t = String(rawTitle || '').trim()
  if (/newthod/i.test(t)) return "Newton's Method"
  return t
}

function buildDefaultThreeLevels(topicName) {
  const clean = cleanTopicTitle(topicName)
  return {
    analogy: `Think of ${clean} as building intuition from a concrete everyday example first, then connecting each step to the underlying rule.`,
    formal: `${clean} is defined by its core assumptions, governing relationships, and exact conditions for validity or application, illustrated by a concrete case.`,
    worked_example: `Example Walkthrough for ${clean}:\n1. Identify what is given and what must be found.\n2. Apply the core rule step by step, showing intermediate values.\n3. Check why each step works and verify the final answer against the problem conditions.`,
  }
}

function buildBlueprintPack(topicName) {
  const clean = cleanTopicTitle(topicName)
  return {
    diagnostic: [
      {
        q: `Diagnostic 1/2: Before solving a problem on ${clean}, what must you check first?`,
        options: [
          'Given values, definitions, and preconditions',
          'Skip preconditions and jump straight to memorizing an answer',
        ],
        correct: 0,
        misconceptionTag: 'Skipping preconditions',
        misconceptionDetail: 'Always verify prerequisites and assumptions before applying a concept.',
      },
      {
        q: `Diagnostic 2/2: When breaking down a solution in ${clean}, why check each step?`,
        options: [
          'To verify consistency with the rule and catch errors early',
          'Because intermediate steps never need checking',
        ],
        correct: 0,
        misconceptionTag: 'Unverified intermediate steps',
        misconceptionDetail: 'Checking consistency at each step catches mistakes early.',
      },
    ],
    hintLadder: [
      `Stage 1 (Nudge): Identify what is given and what condition ${clean} requires at each step.`,
      'Stage 2 (Stronger Hint): Test your candidate idea against the governing rule and look for edge cases.',
      `Stage 3 (Similar Worked Example): Try a smaller concrete example of ${clean} step by step first to see the pattern.`,
      `Stage 4 (Full Solution): Combine the preconditions, step-by-step breakdown, and final check cleanly.`,
    ],
    transferQuestion: {
      prompt: `Transfer Challenge: You apply ${clean} to a new problem setting. Which habit best prevents false conclusions?`,
      options: [
        'Check assumptions first, break the solution into clear steps, and verify the final result',
        'Jump straight to a shortcut without checking step validity',
      ],
      correct: 0,
      misconceptionTag: 'Incomplete verification on transfer',
      misconceptionDetail: 'Checking assumptions and step-by-step validity prevents errors in unfamiliar scenarios.',
      explain: 'Breaking the problem into clear steps and checking validity keeps your solution sound across new cases.',
    },
  }
}

function buildDefaultPractice(topicName) {
  const clean = cleanTopicTitle(topicName)
  const flip = [...clean].reduce((n, ch) => n + ch.charCodeAt(0), 0) % 2 === 1
  const good = "Check that the method's conditions hold, then solve step by step and verify"
  const bad = 'Skip condition checks and jump straight to a conclusion'
  return {
    q: `Check your approach on ${clean}: when working through a problem step by step, which choice is best?`,
    options: flip ? [bad, good] : [good, bad],
    correct: flip ? 1 : 0,
    explain: "Verifying conditions and breaking down each step keeps your solution accurate and clear.",
    misconceptionTag: 'Skipping condition checks',
    misconceptionDetail: 'Moved forward without verifying whether required conditions held.',
  }
}

function buildFlashcardsForTopic(topicName) {
  const clean = cleanTopicTitle(topicName)
  return [
    {
      front: `What is the core idea behind ${clean}?`,
      back: `Break ${clean} into clear definitions, step-by-step rules, and concrete examples.`,
    },
    {
      front: `How should you break down a solution in ${clean}?`,
      back: `State the givens, apply one step at a time with its reasoning, and check the final result.`,
    },
    {
      front: `What is a common pitfall in ${clean}?`,
      back: `Skipping preconditions or failing to verify assumptions, signs, or edge cases.`,
    },
  ]
}

function buildTopicQuiz(topicName) {
  const clean = cleanTopicTitle(topicName)
  return [
    {
      q: `What is the best first step when solving a problem on ${clean}?`,
      options: [
        'Identify the given information, assumptions, and governing rule',
        'Guess a final answer without checking conditions',
      ],
      correct: 0,
      explain: 'Clarifying givens and assumptions sets up accurate steps.',
    },
    {
      q: `Why break a solution into clear steps in ${clean}?`,
      options: [
        'To see why each step works and catch mistakes early',
        'Because skipping intermediate steps guarantees accuracy',
      ],
      correct: 0,
      explain: 'Step-by-step breakdown makes reasoning transparent and catches errors early.',
    },
  ]
}

function buildTopicWorkedExamples(topicName, subjectName) {
  const clean = cleanTopicTitle(topicName)
  return [
    {
      title: `Example 1 (Basic Walkthrough): Starting with ${clean || subjectName}`,
      steps: [
        `Identify what is given and what the question asks in ${clean}.`,
        'State the core rule or formula that applies to this situation.',
        'Carry out the first step carefully and write down the intermediate result.',
        'Complete the remaining step(s) and check that the answer makes sense.',
      ],
      takeaway: `A basic worked example shows how each step connects givens to the final answer in ${clean}.`,
    },
    {
      title: `Example 2 (Applied & Edge-Case Check): ${clean || subjectName} in Action`,
      steps: [
        'Check whether any extra condition, constraint, or edge case is present before starting.',
        'Adjust the setup so assumptions are satisfied.',
        'Solve step by step, explaining why each transition is valid.',
        'Verify the outcome against boundary conditions and common mistakes.',
      ],
      takeaway: `Testing a second example with constraints or edge cases builds reliable mastery of ${clean}.`,
    },
  ]
}

function StudyPilotWorkspace() {
  const [sid] = useState('student-default')
  const [page, setPage] = useState('Home')
  const [subject, setSubject] = useState('General')
  const [educationLevel, setEducationLevel] = useState('University / College (100L–400L)')
  const [level, setLevel] = useState(
    'Very detailed, Socratic step-by-step teacher walkthrough with multiple worked examples and full solution breakdowns'
  )
  const [teachingStyle] = useState(
    'Socratic Guide (Ask Guiding Questions + Multi-Example Step-by-Step Breakdowns)'
  )
  const [homeworkMode, setHomeworkMode] = useState(true)
  const [learnerContext] = useState('')
  const [curriculumTrack, setCurriculumTrack] = useState('All')
  const [curriculumSearch, setCurriculumSearch] = useState('')

  const [topicQuery, setTopicQuery] = useState('')
  const [topic, setTopic] = useState('')
  const [topicFact, setTopicFact] = useState('')
  const [notes, setNotes] = useState('')
  const [uploadedFilename, setUploadedFilename] = useState('')
  const [topicsList, setTopicsList] = useState([])
  const [lesson, setLesson] = useState('')
  const [topicPack, setTopicPack] = useState(null)
  const [exploreResult, setExploreResult] = useState(null)
  const [sources, setSources] = useState([])
  const [videos, setVideos] = useState([])
  const [chat, setChat] = useState([])
  const [question, setQuestion] = useState('')
  const [progress, setProgress] = useState([])
  const [xp, setXp] = useState(0)

  const [studentModel, setStudentModel] = useState({
    progress: [],
    misconceptions: [],
    calibration_score: 100,
    overconfident_misses: 0,
    due_reviews: [],
  })

  const [explainMode, setExplainMode] = useState('analogy')
  const [threeLevelsData, setThreeLevelsData] = useState(null)
  const [diagIdx, setDiagIdx] = useState(0)
  const [diagScore, setDiagScore] = useState(0)
  const [diagComplete, setDiagComplete] = useState(false)

  const [hintLevel, setHintLevel] = useState(0)
  const [confidenceRating, setConfidenceRating] = useState(3)
  const [practiceChoice, setPracticeChoice] = useState(null)
  const [practiceResult, setPracticeResult] = useState(null)

  const [teachBackInput, setTeachBackInput] = useState('')
  const [teachBackEval, setTeachBackEval] = useState(null)

  const [transferChoice, setTransferChoice] = useState(null)
  const [transferConfidence, setTransferConfidence] = useState(3)
  const [transferFeedback, setTransferFeedback] = useState(null)

  const [examDate, setExamDate] = useState('2026-12-18')
  const [dailyMinutes, setDailyMinutes] = useState(45)
  const [examModeActive, setExamModeActive] = useState(false)
  const [examAnswers, setExamAnswers] = useState({})
  const [examSubmitted, setExamSubmitted] = useState(false)

  const [cramMode, setCramMode] = useState(false)
  const [speaking, setSpeaking] = useState(false)
  const [flashcardsOpen, setFlashcardsOpen] = useState(false)
  const [cardIdx, setCardIdx] = useState(0)
  const [cardFlipped, setCardFlipped] = useState(false)
  const [masteredCards, setMasteredCards] = useState({})

  const [weakSpots, setWeakSpots] = useState([])
  const [checkPromptOpen, setCheckPromptOpen] = useState(false)
  const [quizOpen, setQuizOpen] = useState(false)
  const [quizAnswers, setQuizAnswers] = useState({})

  const [activeExampleIdx, setActiveExampleIdx] = useState(0)
  const [revealedSteps, setRevealedSteps] = useState(99)
  const [teacherPaceMode, setTeacherPaceMode] = useState(false)

  const [quoteIdx, setQuoteIdx] = useState(0)
  const [orbIdx, setOrbIdx] = useState(0)

  const [busy, setBusy] = useState(false)
  const [busyLabel, setBusyLabel] = useState('')
  const [errorMsg, setErrorMsg] = useState('')

  const inputRef = useRef(null)

  const orbSubjects = ['General', 'Mathematics', 'Computer Science', 'Physics', 'Chemistry', 'Biology', 'Economics']
  const orbSubject = orbSubjects[Math.floor(orbIdx / 2) % orbSubjects.length]
  const centerSymbols = SUBJECT_CENTER_SYMBOLS[orbSubject] || SUBJECT_CENTER_SYMBOLS.General
  const activeSymbol = centerSymbols[orbIdx % centerSymbols.length]
  const activeQuote = SCHOLAR_QUOTES[quoteIdx % SCHOLAR_QUOTES.length]

  useEffect(() => {
    const timer = setInterval(() => {
      setOrbIdx((prev) => prev + 1)
    }, 2200)
    return () => clearInterval(timer)
  }, [])

  useEffect(() => {
    return () => {
      if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel()
      }
    }
  }, [])

  function addXp(pts) {
    setXp((prev) => prev + pts)
  }

  function recordWeakSpot(label) {
    setWeakSpots((prev) => (prev.includes(label) ? prev : [...prev, label]))
  }

  function handleToggleSpeak(textToRead) {
    if (typeof window === 'undefined' || !('speechSynthesis' in window)) return
    if (speaking) {
      window.speechSynthesis.cancel()
      setSpeaking(false)
      return
    }
    const plain = String(textToRead || '')
      .replace(/\$+/g, ' ')
      .replace(/[#*_`>|]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 1400)
    if (!plain) return
    const utter = new SpeechSynthesisUtterance(plain)
    utter.rate = 0.96
    utter.onend = () => setSpeaking(false)
    utter.onerror = () => setSpeaking(false)
    setSpeaking(true)
    window.speechSynthesis.speak(utter)
  }

  function handleDownloadPdf() {
    window.print()
  }

  async function refresh() {
    try {
      const p = await request(`/api/progress/${encodeURIComponent(sid)}`, {}, sid)
      setProgress(Array.isArray(p?.progress) ? p.progress : [])
      if (p?.student_model) {
        setStudentModel(p.student_model)
      }
    } catch {
      // Quiet on initial startup
    }
  }

  useEffect(() => {
    refresh()
  }, [])

  function hydrateSolvedQuestionsFor(resolvedTopic) {
    setTopic(cleanTopicTitle(resolvedTopic))
    setActiveExampleIdx(0)
    setRevealedSteps(teacherPaceMode ? 1 : 99)
    setCheckPromptOpen(true)
    setQuizOpen(false)
    setQuizAnswers({})
    setDiagIdx(0)
    setDiagScore(0)
    setDiagComplete(false)
    setHintLevel(0)
    setPracticeChoice(null)
    setPracticeResult(null)
    setTeachBackInput('')
    setTeachBackEval(null)
    setTransferChoice(null)
    setTransferFeedback(null)
    setCardIdx(0)
    setCardFlipped(false)
    setCramMode(false)
  }

  async function primeTopicFact(targetTopic, targetSubject) {
    const clean = cleanTopicTitle(targetTopic)
    if (!clean) {
      setTopicFact('')
      return
    }
    try {
      const res = await request(
        '/api/topic-fact',
        json({
          topic: clean,
          subject: targetSubject,
          education_level: educationLevel,
        }),
        sid
      )
      setTopicFact(res?.fact || '')
    } catch {
      setTopicFact('')
    }
  }

  useEffect(() => {
    const trimmed = topicQuery.trim()
    if (trimmed.length < 3) return
    const timer = setTimeout(() => {
      primeTopicFact(trimmed, inferSubjectFromTopic(trimmed, subject))
    }, 450)
    return () => clearTimeout(timer)
  }, [topicQuery])

  async function run(fn, label = 'Working…') {
    setBusy(true)
    setBusyLabel(label)
    setErrorMsg('')
    try {
      return await fn()
    } catch (err) {
      const msg = err?.message || 'Something went wrong while contacting the server.'
      setErrorMsg(msg)
      return null
    } finally {
      setBusy(false)
      setBusyLabel('')
    }
  }

  function buildTeacherPromptContext(extraInstruction = '') {
    const base = [
      'Teach using the Socratic method: ask guiding "What do you notice?" and "Why do you think...?" check-in questions alongside clear explanations.',
      'Always include concrete examples and break down every solution step by step with intermediate results and why each step works.',
      'Start with a plain-language big-picture analogy and example, then define key terms or symbols clearly.',
      'Use clean $...$ and $$...$$ notation only where math or formulas apply.',
      learnerContext,
      extraInstruction,
    ]
    return base.filter(Boolean).join(' ')
  }

  function buildChatPromptContext(userQuestionText = '') {
    const wantsNewExample = /(another|different|new|more)\s+(example|problem|question)/i.test(
      userQuestionText
    )
    const priorAssistantText = chat
      .filter((m) => m.role === 'assistant')
      .map((m) => m.content)
      .join('\n')
      .slice(-1500)

    const avoidRepeatRule = wantsNewExample
      ? 'IMPORTANT: Provide a DIFFERENT worked example or case than any already shown in this chat, breaking down the solution step by step with clear reasoning.'
      : 'Include a concrete example and break down the solution step by step when answering.'

    return [
      'Use the Socratic method: guide the student with clear step-by-step breakdowns ("Step 1...", "Why this step...") and end with ONE gentle Socratic question to check their thinking.',
      'Keep the ENTIRE reply under 260 words so it finishes completely without cutting off.',
      avoidRepeatRule,
      priorAssistantText ? `Recent chat context to avoid repeating: ${priorAssistantText}` : '',
    ]
      .filter(Boolean)
      .join(' ')
  }

  async function startTopicDirect(
    targetTopic,
    targetSubject = subject,
    nextPage = 'Explore',
    extraInstruction = ''
  ) {
    const clean = cleanTopicTitle(targetTopic)
    if (!clean) {
      setErrorMsg('Please type a topic before pressing Enter or clicking Explore.')
      inputRef.current?.focus()
      return
    }

    const effectiveSubject = inferSubjectFromTopic(clean, targetSubject || subject)
    setSubject(effectiveSubject)
    setTopic(clean)
    setTopicQuery(clean)
    setThreeLevelsData(null)
    setTopicPack(null)

    await run(async () => {
      // Load the core lesson + web/video sources first so the student gets their lesson fast
      const d = await request(
        '/api/learn-topic',
        json({
          topic: clean,
          subject: effectiveSubject,
          education_level: educationLevel,
          level,
          teaching_style: teachingStyle,
          learner_context: buildTeacherPromptContext(extraInstruction),
          student_id: sid,
        }),
        sid
      )

      const normalized = normalizeMathSource(d?.explanation || '')
      const resolvedTopic = cleanTopicTitle(d?.topic || clean)
      const fetchedSources = Array.isArray(d?.sources) ? d.sources : []
      const fetchedVideos = Array.isArray(d?.videos) ? d.videos : []

      setExploreResult({
        ...(d || {}),
        topic: resolvedTopic,
        explanation: normalized,
        sources: fetchedSources,
        videos: fetchedVideos,
      })
      setLesson(normalized)
      setSources(fetchedSources)
      setVideos(fetchedVideos)
      setChat([])
      hydrateSolvedQuestionsFor(resolvedTopic)
      setPage(nextPage)

      // Fetch supplementary pack, 3-level view, and progress in the background without blocking navigation
      Promise.all([
        request(
          '/api/three-levels',
          json({
            topic: resolvedTopic,
            subject: effectiveSubject,
            education_level: educationLevel,
            notes,
          }),
          sid
        )
          .then((res) => {
            if (res?.levels) setThreeLevelsData(res.levels)
          })
          .catch(() => null),
        request(
          '/api/topic-pack',
          json({
            topic: resolvedTopic,
            subject: effectiveSubject,
            education_level: educationLevel,
            notes,
          }),
          sid
        )
          .then((res) => {
            if (res?.pack) setTopicPack({ ...res.pack, topic: resolvedTopic })
          })
          .catch(() => null),
        request(
          '/api/progress',
          json({
            student_id: sid,
            topic: resolvedTopic,
            status: 'started',
            preferred_style: explainMode,
          }),
          sid
        )
          .then((progRes) => {
            if (progRes?.student_model) setStudentModel(progRes.student_model)
            addXp(25)
            refresh()
          })
          .catch(() => null),
      ])
    }, `Building lesson & video sources for "${clean}"…`)
  }

  async function handleSelectExplainMode(mode) {
    setExplainMode(mode)
    if (topic) {
      const res = await request(
        '/api/progress',
        json({
          student_id: sid,
          topic: cleanTopicTitle(topic),
          status: 'in_progress',
          preferred_style: mode,
        }),
        sid
      ).catch(() => null)
      if (res?.student_model) setStudentModel(res.student_model)
    }
  }

  async function handleRequestHint() {
    const nextHint = Math.min(4, hintLevel + 1)
    setHintLevel(nextHint)
    if (topic) {
      const res = await request(
        '/api/progress',
        json({
          student_id: sid,
          topic: cleanTopicTitle(topic),
          status: 'in_progress',
          hints_used: 1,
        }),
        sid
      ).catch(() => null)
      if (res?.student_model) setStudentModel(res.student_model)
    }
  }

  async function handleCheckPracticeWithConfidence() {
    if (practiceChoice === null) return
    const isCorrect = practiceChoice === practiceItem.correct
    setPracticeResult({
      isCorrect,
      message: isCorrect
        ? `Correct! Confidence ${confidenceRating}/5 matched your answer—solid calibration. ${practiceItem.explain || ''}`
        : `Misconception detected (Confidence ${confidenceRating}/5): ${practiceItem.misconceptionDetail} ${practiceItem.explain || ''}`,
    })
    if (isCorrect) addXp(15)
    else recordWeakSpot(`${currentTopicTitle}: ${practiceItem.misconceptionTag}`)

    const res = await request(
      '/api/confidence-check',
      json({
        student_id: sid,
        topic: currentTopicTitle,
        confidence: confidenceRating,
        is_correct: isCorrect,
        misconception_tag: isCorrect ? null : practiceItem.misconceptionTag,
        misconception_detail: isCorrect ? '' : practiceItem.misconceptionDetail,
      }),
      sid
    ).catch(() => null)
    if (res?.student_model) setStudentModel(res.student_model)
  }

  async function handleSubmitTeachBack(e) {
    e.preventDefault()
    if (!teachBackInput.trim()) return
    await run(async () => {
      const res = await request(
        '/api/evaluate-teachback',
        json({
          student_id: sid,
          topic: currentTopicTitle,
          explanation: teachBackInput,
          notes,
        }),
        sid
      )
      if (res?.evaluation) setTeachBackEval(res.evaluation)
      if (res?.student_model) setStudentModel(res.student_model)
      addXp(25)
    }, 'Grading your teach-back explanation…')
  }

  async function handleSubmitTransfer(idx) {
    setTransferChoice(idx)
    const isCorrect = idx === blueprintPack.transferQuestion.correct
    setTransferFeedback({
      isCorrect,
      text: isCorrect
        ? `Transfer Verified! ${blueprintPack.transferQuestion.explain}`
        : `Misconception Flagged: ${blueprintPack.transferQuestion.misconceptionDetail}`,
    })
    if (isCorrect) addXp(20)
    else recordWeakSpot(`${currentTopicTitle} (Transfer Application)`)

    const res = await request(
      '/api/confidence-check',
      json({
        student_id: sid,
        topic: currentTopicTitle,
        confidence: transferConfidence,
        is_correct: isCorrect,
        misconception_tag: isCorrect ? null : blueprintPack.transferQuestion.misconceptionTag,
        misconception_detail: isCorrect ? '' : blueprintPack.transferQuestion.misconceptionDetail,
      }),
      sid
    ).catch(() => null)
    if (res?.student_model) setStudentModel(res.student_model)
  }

  function handleFirstPageTopicSubmit(e) {
    if (e && typeof e.preventDefault === 'function') {
      e.preventDefault()
    }
    const candidate = topicQuery.trim() || topic.trim()
    if (!candidate) {
      setErrorMsg('Type a topic and press Enter.')
      inputRef.current?.focus()
      return
    }
    startTopicDirect(candidate, subject, 'Explore')
  }

  function handleTopicInputKeyDown(e) {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent?.isComposing) {
      e.preventDefault()
      handleFirstPageTopicSubmit(e)
    }
  }

  async function handleExtractTopics() {
    await run(async () => {
      const d = await request(
        '/api/topics',
        json({
          notes,
          subject,
          education_level: educationLevel,
        }),
        sid
      )
      setTopicsList(Array.isArray(d?.topics) ? d.topics : [])
      setPage('Topics')
    }, 'Extracting cited study topics…')
  }

  async function handleFileUpload(e) {
    const file = e.target.files?.[0]
    if (!file) return
    await run(async () => {
      const form = new FormData()
      form.append('file', file)
      form.append('subject', subject)
      form.append('education_level', educationLevel)
      const d = await request('/api/analyze', { method: 'POST', body: form }, sid)
      setNotes(d?.notes || '')
      setUploadedFilename(d?.filename || file.name)
      setTopicsList(Array.isArray(d?.topics) ? d.topics : [])
      setPage('Topics')
    }, `Analyzing ${file.name}…`)
  }

  async function handleSendChat(e, customQuestion = null) {
    if (e && typeof e.preventDefault === 'function') e.preventDefault()
    const q = String(customQuestion ?? question).trim()
    if (!q || busy) return
    const nextHistory = [...chat, { role: 'user', content: q }]
    setChat(nextHistory)
    if (!customQuestion) setQuestion('')
    setPage('Tutor')
    await run(async () => {
      const d = await request(
        '/api/chat',
        json({
          topic: cleanTopicTitle(topic || topicQuery),
          notes,
          history: nextHistory,
          question: q,
          subject,
          education_level: educationLevel,
          teaching_style: teachingStyle,
          learner_context: buildChatPromptContext(q),
          homework_mode: homeworkMode,
          student_id: sid,
        }),
        sid
      )
      setChat([...nextHistory, { role: 'assistant', content: normalizeMathSource(d?.reply || '') }])
      addXp(10)
    }, 'Socratic teacher is guiding you through this step…')
  }

  async function handleResetPrivacyData() {
    await run(async () => {
      const res = await request(
        `/api/student-model/${encodeURIComponent(sid)}`,
        { method: 'DELETE' },
        sid
      )
      if (res?.student_model) setStudentModel(res.student_model)
      setProgress([])
      setWeakSpots([])
      setXp(0)
    }, 'Clearing personal student records…')
  }

  const currentLessonText = lesson || exploreResult?.explanation || ''
  const currentTopicTitle = cleanTopicTitle(exploreResult?.topic || topic || 'Topic Lesson')
  const activeSources = sources.length > 0 ? sources : exploreResult?.sources || []
  const activeVideos = videos.length > 0 ? videos : exploreResult?.videos || []

  const threeLevels = useMemo(
    () => threeLevelsData || buildDefaultThreeLevels(currentTopicTitle),
    [threeLevelsData, currentTopicTitle]
  )
  const packFor = topicPack && topicPack.topic === currentTopicTitle ? topicPack : null
  const blueprintPack = useMemo(
    () => ({ ...buildBlueprintPack(currentTopicTitle), ...(packFor?.blueprint || {}) }),
    [currentTopicTitle, packFor]
  )
  const practiceItem = useMemo(
    () => blueprintPack.practice || buildDefaultPractice(currentTopicTitle),
    [blueprintPack, currentTopicTitle]
  )

  const currentTopicRecord = (studentModel.progress || []).find(
    (p) => String(p.topic || '').toLowerCase() === currentTopicTitle.toLowerCase()
  )
  const masteryScore = Math.round(Number(currentTopicRecord?.score ?? 20))
  const masteryUnlocked = masteryScore >= 75

  const flashcards = useMemo(
    () => (packFor?.flashcards?.length ? packFor.flashcards : buildFlashcardsForTopic(currentTopicTitle)),
    [currentTopicTitle, packFor]
  )
  const currentCard = flashcards[cardIdx % flashcards.length]

  const quizQuestions = useMemo(
    () => (packFor?.quiz?.length ? packFor.quiz : buildTopicQuiz(currentTopicTitle)),
    [currentTopicTitle, packFor]
  )
  const quizScore = quizQuestions.reduce(
    (acc, item, idx) => acc + (quizAnswers[idx] === item.correct ? 1 : 0),
    0
  )

  const workedExamples = useMemo(
    () =>
      packFor?.workedExamples?.length
        ? packFor.workedExamples
        : buildTopicWorkedExamples(currentTopicTitle, subject),
    [currentTopicTitle, subject, packFor]
  )
  const cramPoints = useMemo(
    () =>
      packFor?.cram?.length
        ? packFor.cram
        : workedExamples.map((ex) => ({ title: ex.title, takeaway: ex.takeaway })),
    [packFor, workedExamples]
  )
  const selectedExample = workedExamples[activeExampleIdx % workedExamples.length]
  const visibleSteps = teacherPaceMode
    ? selectedExample.steps.slice(0, revealedSteps)
    : selectedExample.steps

  const filteredCourses = CURRICULUM_COURSES.filter((c) => {
    const matchesTrack =
      curriculumTrack === 'All' ||
      c.track.toLowerCase().includes(curriculumTrack.toLowerCase()) ||
      c.level.toLowerCase().includes(curriculumTrack.toLowerCase())
    const q = curriculumSearch.trim().toLowerCase()
    const matchesQuery =
      !q ||
      c.code.toLowerCase().includes(q) ||
      c.title.toLowerCase().includes(q) ||
      c.topics.toLowerCase().includes(q) ||
      c.subject.toLowerCase().includes(q)
    return matchesTrack && matchesQuery
  })

  return (
    <div className={`app-shell ${busy ? 'is-pulsing' : ''}`}>
      <div className="ambient-glow glow-a" aria-hidden="true" />
      <div className="ambient-glow glow-b" aria-hidden="true" />

      <header className="top-bar no-print">
        <div className="brand-block" onClick={() => setPage('Home')}>
          <div className="brand-mark">{activeSymbol}</div>
          <div>
            <div className="brand-title">StudyPilot AI v2</div>
            <div className="brand-sub">All-Subject • Socratic • Video-Backed</div>
          </div>
        </div>

        <nav className="nav-tabs" aria-label="Primary navigation">
          {['Home', 'Curriculum', 'Explore', 'Concept Map', 'Exam & Planner', 'Topics', 'Tutor', 'Progress'].map((tab) => (
            <button
              key={tab}
              type="button"
              className={page === tab ? 'nav-btn active' : 'nav-btn'}
              onClick={() => setPage(tab)}
            >
              {tab}
              {tab === 'Topics' && topicsList.length > 0 && (
                <span className="nav-badge">{topicsList.length}</span>
              )}
              {tab === 'Progress' && (studentModel.due_reviews?.length || 0) > 0 && (
                <span className="nav-badge">{studentModel.due_reviews.length}</span>
              )}
            </button>
          ))}
        </nav>

        <div className="top-meta">
          <span className="level-pill">Calibration {studentModel.calibration_score ?? 100}%</span>
          <div className="xp-pill">XP {xp}</div>
        </div>
      </header>

      {errorMsg && (
        <div className="banner-error no-print" role="alert">
          <span>{errorMsg}</span>
          <button type="button" className="banner-action" onClick={() => setErrorMsg('')}>
            Dismiss
          </button>
        </div>
      )}

      {busy && (
        <div className="banner-status no-print" aria-live="polite">
          <span className="spinner-dot" />
          <span>{busyLabel || 'Working…'}</span>
        </div>
      )}

      <main className="main-content">
        {page === 'Home' && (
          <section className="home-panel">
            <div className="hero-card">
              <div className="hero-layout">
                <div className="hero-copy">
                  <span className="eyebrow">ANY TOPIC • RICH EXAMPLES • STEP-BY-STEP SOLUTIONS</span>
                  <h1>What do you want to master today?</h1>
                  <p>
                    Enter any topic across science, math, computing, humanities, or exams to get
                    concrete examples, step-by-step solution breakdowns, topic videos, and Socratic
                    coaching.
                  </p>
                </div>

                <div
                  className="alive-orb-stage"
                  onClick={() => setOrbIdx((prev) => prev + 1)}
                  title="Click to cycle subject symbol"
                >
                  <div className="orbit-track track-outer">
                    {ORB_RING_SYMBOLS.slice(0, 8).map((sym, idx) => (
                      <span
                        key={`o-${sym}`}
                        className="orbit-satellite"
                        style={{ '--i': idx, '--total': 8 }}
                      >
                        {sym}
                      </span>
                    ))}
                  </div>
                  <div className="orbit-track track-inner">
                    {ORB_RING_SYMBOLS.slice(8, 14).map((sym, idx) => (
                      <span
                        key={`i-${sym}`}
                        className="orbit-satellite inner-sat"
                        style={{ '--i': idx, '--total': 6 }}
                      >
                        {sym}
                      </span>
                    ))}
                  </div>
                  <div className="alive-orb">
                    <span className="orb-symbol" key={`${orbSubject}-${activeSymbol}`}>
                      {activeSymbol}
                    </span>
                    <span className="orb-caption">{orbSubject}</span>
                  </div>
                </div>
              </div>

              <form className="search-form" onSubmit={handleFirstPageTopicSubmit}>
                <input
                  ref={inputRef}
                  type="text"
                  className="topic-input"
                  placeholder="Type any topic and press Enter (e.g., Binary Search Trees, Photosynthesis, Supply and Demand)..."
                  value={topicQuery}
                  onChange={(e) => {
                    const val = e.target.value
                    setTopicQuery(val)
                    setSubject((prev) => inferSubjectFromTopic(val, prev))
                    if (errorMsg) setErrorMsg('')
                  }}
                  onKeyDown={handleTopicInputKeyDown}
                  autoFocus
                />
                <select
                  className="subject-select"
                  value={subject}
                  onChange={(e) => setSubject(e.target.value)}
                  aria-label="Subject"
                >
                  <option value="General">General</option>
                  <option value="Mathematics">Mathematics</option>
                  <option value="Computer Science">Computer Science</option>
                  <option value="Physics">Physics</option>
                  <option value="Chemistry">Chemistry</option>
                  <option value="Biology">Biology</option>
                  <option value="Economics">Economics</option>
                </select>
                <button type="submit" className="primary-btn" disabled={busy}>
                  Explore Topic
                </button>
              </form>

              <div className="quick-chips">
                <span className="chips-label">Try:</span>
                {STARTER_TOPICS.map((item) => (
                  <button
                    key={item.label}
                    type="button"
                    className="chip-btn"
                    onClick={() => startTopicDirect(item.label, item.subject, 'Explore')}
                    disabled={busy}
                  >
                    {item.label}
                  </button>
                ))}
                <button
                  type="button"
                  className="chip-btn"
                  onClick={() => setPage('Curriculum')}
                >
                  Browse All Courses (NUC / 100L–400L / JSS–SSS) →
                </button>
              </div>

              <div className="quote-strip">
                <div>
                  <span className="quote-label">Voices of Science & Philosophy</span>
                  <p className="quote-copy">“{activeQuote.text}”</p>
                  <span className="quote-author">
                    — {activeQuote.author}, <em>{activeQuote.role}</em>
                  </span>
                </div>
                <button
                  type="button"
                  className="secondary-btn quote-next-btn"
                  onClick={() => setQuoteIdx((prev) => prev + 1)}
                >
                  Next Quote
                </button>
              </div>

              {topicFact && (
                <div className="topic-fact">
                  <strong>Context & Background ({cleanTopicTitle(topicQuery || topic)}):</strong>{' '}
                  {renderInlineMarkdown(topicFact)}
                </div>
              )}

              {(weakSpots.length > 0 || (studentModel.misconceptions || []).length > 0) && (
                <div className="weak-spot-strip">
                  <div>
                    <strong>Active Misconceptions & Weak Spots:</strong>{' '}
                    {[
                      ...(studentModel.misconceptions || []).map((m) => `${m.topic}: ${m.tag}`),
                      ...weakSpots,
                    ].join(' • ')}
                  </div>
                  <button
                    type="button"
                    className="secondary-btn quote-next-btn"
                    onClick={() =>
                      handleSendChat(
                        null,
                        `Help me resolve my logged misconceptions (${[
                          ...(studentModel.misconceptions || []).map((m) => m.tag),
                          ...weakSpots,
                        ].join(', ')}) with concrete examples and step-by-step Socratic hints.`
                      )
                    }
                  >
                    Repair Weak Spots
                  </button>
                </div>
              )}
            </div>

            <div className="two-col-grid">
              <div className="surface-card notes-box">
                <div className="card-head">
                  <h2>Source-Grounded Study Pack (Upload Anything)</h2>
                  <p>
                    Upload slides, PDFs, or lecture notes to extract cited topics and build a
                    source-checked study pack.
                  </p>
                </div>
                <textarea
                  className="notes-textarea"
                  rows={6}
                  placeholder="Paste lecture notes, definitions, or problem sets here..."
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                />
                <div className="notes-actions">
                  <button
                    type="button"
                    className="primary-btn"
                    onClick={handleExtractTopics}
                    disabled={!notes.trim() || busy}
                  >
                    Extract Topics
                  </button>
                  <label className="secondary-btn upload-btn">
                    Upload File
                    <input type="file" hidden onChange={handleFileUpload} />
                  </label>
                </div>
              </div>

              <div className="surface-card prefs-box">
                <div className="card-head">
                  <h2>Teacher, Pacing & Anti-Cheating Guardrails</h2>
                  <p>Calibrate depth, explanation style, and homework defaults.</p>
                </div>

                <div className="field-group">
                  <label htmlFor="edu-level">Education Level</label>
                  <select
                    id="edu-level"
                    value={educationLevel}
                    onChange={(e) => setEducationLevel(e.target.value)}
                  >
                    <option value="JSS 1–3 (Junior Secondary)">JSS 1–3 (Junior Secondary)</option>
                    <option value="SSS 1–3 / WAEC / JAMB">SSS 1–3 / WAEC / JAMB</option>
                    <option value="University / College (100L–400L)">University / College (100L–400L)</option>
                    <option value="Graduate / Advanced">Graduate / Advanced</option>
                  </select>
                </div>

                <div className="field-group">
                  <label htmlFor="detail-level">Explanation Depth</label>
                  <select
                    id="detail-level"
                    value={level}
                    onChange={(e) => setLevel(e.target.value)}
                  >
                    <option value="Very detailed, Socratic step-by-step teacher walkthrough with multiple worked examples and full solution breakdowns">
                      Socratic step-by-step + multiple worked examples
                    </option>
                    <option value="Foundational teacher walkthrough starting from everyday intuition and examples">
                      Foundational intuition & examples first
                    </option>
                    <option value="Exam-focused step-by-step mastery with edge-case examples">
                      Exam & edge-case mastery
                    </option>
                  </select>
                </div>

                <div className="field-group">
                  <label>Anti-Cheating Homework Default</label>
                  <button
                    type="button"
                    className={homeworkMode ? 'primary-btn' : 'secondary-btn'}
                    onClick={() => setHomeworkMode((p) => !p)}
                  >
                    {homeworkMode
                      ? 'ON: Graduated Hints First (No Answer Dumping)'
                      : 'OFF: Full Walkthroughs Allowed'}
                  </button>
                </div>
              </div>
            </div>
          </section>
        )}

        {page === 'Curriculum' && (
          <section className="curriculum-panel surface-card">
            <div className="panel-top">
              <div>
                <span className="eyebrow">COMPLETE COURSE CATALOG • NUC 100L–400L • JSS • SSS</span>
                <h2>Browse All Courses & Start Learning</h2>
              </div>
              <button type="button" className="secondary-btn" onClick={() => setPage('Home')}>
                ← Back to Home
              </button>
            </div>

            <div className="search-form" style={{ marginBottom: '14px' }}>
              <input
                type="text"
                className="topic-input"
                placeholder="Filter by course code or topic (e.g., CSC 201, MTH 205, Calculus, JSS)..."
                value={curriculumSearch}
                onChange={(e) => setCurriculumSearch(e.target.value)}
              />
              <button
                type="button"
                className="secondary-btn"
                onClick={() => {
                  setCurriculumSearch('')
                  setCurriculumTrack('All')
                }}
              >
                Reset Filter
              </button>
            </div>

            <div className="example-tabs">
              {['All', '100 Level', '200 Level', '300 Level', '400 Level', 'JSS', 'SSS'].map((tag) => (
                <button
                  key={tag}
                  type="button"
                  className={curriculumTrack === tag ? 'ex-tab active' : 'ex-tab'}
                  onClick={() => setCurriculumTrack(tag)}
                >
                  {tag}
                </button>
              ))}
            </div>

            <div className="topic-cards">
              {filteredCourses.map((course) => (
                <div key={course.code} className="topic-card">
                  <span className="card-index">
                    {course.code} • {course.track} ({course.level})
                  </span>
                  <h3>{course.title}</h3>
                  <p>{course.topics}</p>
                  <button
                    type="button"
                    className="primary-btn"
                    onClick={() => {
                      setEducationLevel(`${course.track} (${course.level})`)
                      startTopicDirect(
                        `${course.code}: ${course.title}`,
                        course.subject,
                        'Explore',
                        `Cover the syllabus topics for ${course.code} (${course.topics}) with concrete examples and step-by-step breakdowns.`
                      )
                    }}
                    disabled={busy}
                  >
                    Teach This Course
                  </button>
                </div>
              ))}
            </div>
          </section>
        )}

        {page === 'Explore' && (
          <section className="explore-panel surface-card printable-lesson">
            <div className="explore-header no-print">
              <button type="button" className="secondary-btn" onClick={() => setPage('Home')}>
                ← Back to Home
              </button>
              <div className="explore-title-group">
                <span className="eyebrow">
                  {subject} • MASTERY {masteryScore}% ({masteryUnlocked ? 'GATE PASSED ✓' : 'TARGET 75%'})
                </span>
                <h2>{currentTopicTitle}</h2>
              </div>
              <div className="lesson-toolbar-actions">
                <button
                  type="button"
                  className="secondary-btn"
                  onClick={() => handleToggleSpeak(`${currentTopicTitle}. ${currentLessonText}`)}
                  disabled={!currentLessonText}
                >
                  {speaking ? 'Stop Audio' : 'Listen Aloud'}
                </button>
                <button
                  type="button"
                  className="secondary-btn"
                  onClick={() => setCramMode((prev) => !prev)}
                  disabled={!currentLessonText}
                >
                  {cramMode ? 'Full Lesson' : '5-Min Cram'}
                </button>
                <button
                  type="button"
                  className="secondary-btn"
                  onClick={() => setFlashcardsOpen((prev) => !prev)}
                  disabled={!currentLessonText}
                >
                  {flashcardsOpen ? 'Hide Cards' : 'Flashcards'}
                </button>
                <button
                  type="button"
                  className="secondary-btn"
                  onClick={handleDownloadPdf}
                  disabled={!currentLessonText}
                >
                  Download PDF
                </button>
                <button type="button" className="primary-btn" onClick={() => setPage('Tutor')}>
                  Ask Teacher
                </button>
              </div>
            </div>

            <div className="print-header">
              <h1>{currentTopicTitle}</h1>
              <p>
                StudyPilot AI Lesson Sheet • {subject} ({educationLevel})
              </p>
            </div>

            {topicFact && (
              <div className="topic-fact no-print" style={{ marginBottom: '16px' }}>
                <strong>Context & Background ({currentTopicTitle}):</strong>{' '}
                {renderInlineMarkdown(topicFact)}
              </div>
            )}

            {currentLessonText ? (
              <>
                {cramMode ? (
                  <div className="example-card">
                    <span className="eyebrow">5-MINUTE EXAM CRAM SUMMARY</span>
                    <h4>Key Rules, Examples & Traps for {currentTopicTitle}</h4>
                    <div className="steps-stack">
                      {cramPoints.map((ex, idx) => (
                        <div key={idx} className="step-row">
                          <span className="step-pill">Rule {idx + 1}</span>
                          <div className="step-text">
                            <strong>{renderInlineMarkdown(ex.title)}:</strong>{' '}
                            {renderInlineMarkdown(ex.takeaway)}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : (
                  <LessonMarkdown content={currentLessonText} />
                )}

                <div className="worked-examples-box no-print">
                  <div className="worked-head">
                    <div>
                      <span className="eyebrow">TOPIC VIDEO LESSONS • WATCH & LEARN</span>
                      <h3>Videos on {currentTopicTitle}</h3>
                    </div>
                  </div>

                  {activeVideos.length > 0 ? (
                    <div className="topic-cards">
                      {activeVideos.map((vid, idx) => {
                        const vidUrl = vid.url || vid.link || ''
                        const ytMatch = vidUrl.match(/(?:v=|youtu\.be\/)([A-Za-z0-9_-]{6,})/)
                        const embedId = vid.external_video_id || vid.video_id || (ytMatch ? ytMatch[1] : '')
                        return (
                          <div key={`vid-${idx}`} className="topic-card">
                            <span className="card-index">
                              Video Lesson • {vid.channel || vid.channel_name || 'YouTube'}
                            </span>
                            <h3>{vid.title || `${currentTopicTitle} Walkthrough`}</h3>
                            {embedId && (
                              <div
                                style={{
                                  position: 'relative',
                                  paddingBottom: '56.25%',
                                  height: 0,
                                  overflow: 'hidden',
                                  borderRadius: '10px',
                                  marginBottom: '8px',
                                }}
                              >
                                <iframe
                                  src={`https://www.youtube.com/embed/${embedId}`}
                                  title={vid.title || currentTopicTitle}
                                  allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                                  allowFullScreen
                                  style={{
                                    position: 'absolute',
                                    top: 0,
                                    left: 0,
                                    width: '100%',
                                    height: '100%',
                                    border: 0,
                                  }}
                                />
                              </div>
                            )}
                            <p>
                              {vid.description ||
                                `Visual step-by-step video explanation for ${currentTopicTitle}.`}
                            </p>
                            {vidUrl && (
                              <a
                                href={vidUrl}
                                target="_blank"
                                rel="noreferrer"
                                className="chip-btn"
                                style={{ alignSelf: 'flex-start', textDecoration: 'none' }}
                              >
                                Open on YouTube ↗
                              </a>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  ) : (
                    <p className="muted-copy">
                      No video results were returned for this search yet. Try clicking "Ask Teacher" to
                      walk through examples step by step.
                    </p>
                  )}
                </div>

                <div className="worked-examples-box">
                  <div className="worked-head">
                    <div>
                      <span className="eyebrow">STEP-BY-STEP TEACHER WALKTHROUGH</span>
                      <h3>Guided Worked Examples ({workedExamples.length} Examples)</h3>
                    </div>
                    <button
                      type="button"
                      className="secondary-btn no-print"
                      onClick={() => {
                        const nextMode = !teacherPaceMode
                        setTeacherPaceMode(nextMode)
                        setRevealedSteps(nextMode ? 1 : 99)
                      }}
                    >
                      {teacherPaceMode ? 'Show All Steps' : 'Teacher Pacing (1 Step at a Time)'}
                    </button>
                  </div>

                  <div className="example-tabs no-print">
                    {workedExamples.map((ex, idx) => (
                      <button
                        key={idx}
                        type="button"
                        className={idx === activeExampleIdx ? 'ex-tab active' : 'ex-tab'}
                        onClick={() => {
                          setActiveExampleIdx(idx)
                          setRevealedSteps(teacherPaceMode ? 1 : 99)
                        }}
                      >
                        Example {idx + 1}
                      </button>
                    ))}
                  </div>

                  <div className="example-card">
                    <h4>{renderInlineMarkdown(selectedExample.title)}</h4>
                    <div className="steps-stack">
                      {visibleSteps.map((st, sIdx) => (
                        <div key={sIdx} className="step-row">
                          <span className="step-pill">Step {sIdx + 1}</span>
                          <div className="step-text">{renderInlineMarkdown(st)}</div>
                          <button
                            type="button"
                            className="secondary-btn no-print"
                            style={{ height: '30px', padding: '0 10px', fontSize: '11.5px' }}
                            onClick={() =>
                              handleSendChat(
                                null,
                                `Break down Step ${sIdx + 1} of "${selectedExample.title}" in more detail with a concrete example and ask me a Socratic question to check my understanding.`
                              )
                            }
                          >
                            Break Down Step {sIdx + 1}
                          </button>
                        </div>
                      ))}
                    </div>

                    {teacherPaceMode && revealedSteps < selectedExample.steps.length ? (
                      <button
                        type="button"
                        className="primary-btn no-print"
                        onClick={() => setRevealedSteps((prev) => prev + 1)}
                      >
                        Reveal Next Step ({revealedSteps}/{selectedExample.steps.length})
                      </button>
                    ) : (
                      <div className="takeaway-box">
                        <strong>Final Takeaway:</strong> {renderInlineMarkdown(selectedExample.takeaway)}
                      </div>
                    )}
                  </div>
                </div>

                <div className="worked-examples-box no-print">
                  <TopicVisualExplorer
                    topicName={currentTopicTitle}
                    subjectName={subject}
                    onAskAboutStage={(prompt) => handleSendChat(null, prompt)}
                  />
                </div>

                <div className="worked-examples-box no-print">
                  <div className="example-card">
                    <span className="eyebrow">DIAGNOSTIC CHECK</span>
                    {!diagComplete ? (
                      <>
                        <h4>
                          {renderInlineMarkdown(
                            blueprintPack.diagnostic[diagIdx % blueprintPack.diagnostic.length].q
                          )}
                        </h4>
                        <div className="lesson-toolbar-actions">
                          {blueprintPack.diagnostic[diagIdx % blueprintPack.diagnostic.length].options.map(
                            (opt, oIdx) => (
                              <button
                                key={oIdx}
                                type="button"
                                className="ex-tab"
                                onClick={async () => {
                                  const curQ =
                                    blueprintPack.diagnostic[diagIdx % blueprintPack.diagnostic.length]
                                  const ok = oIdx === curQ.correct
                                  if (ok) {
                                    setDiagScore((s) => s + 1)
                                    addXp(10)
                                  } else {
                                    recordWeakSpot(`${currentTopicTitle}: ${curQ.misconceptionTag}`)
                                  }
                                  if (diagIdx + 1 >= blueprintPack.diagnostic.length) {
                                    setDiagComplete(true)
                                  } else {
                                    setDiagIdx((i) => i + 1)
                                  }
                                }}
                              >
                                {renderInlineMarkdown(opt)}
                              </button>
                            )
                          )}
                        </div>
                      </>
                    ) : (
                      <div className="takeaway-box">
                        <strong>Diagnostic Complete:</strong> {diagScore} / {blueprintPack.diagnostic.length}{' '}
                        baseline checks passed.
                      </div>
                    )}
                  </div>
                </div>

                <div className="worked-examples-box no-print">
                  <div className="example-card">
                    <span className="eyebrow">THREE EXPLANATION LENSES</span>
                    <div className="worked-head">
                      <h4>Switch Explanation Lens for {currentTopicTitle}</h4>
                      <div className="example-tabs">
                        {[
                          { id: 'analogy', label: 'Everyday Analogy' },
                          { id: 'formal', label: 'Formal Definition' },
                          { id: 'worked_example', label: 'Step-by-Step Example' },
                        ].map((m) => (
                          <button
                            key={m.id}
                            type="button"
                            className={explainMode === m.id ? 'ex-tab active' : 'ex-tab'}
                            onClick={() => handleSelectExplainMode(m.id)}
                          >
                            {m.label}
                          </button>
                        ))}
                      </div>
                    </div>
                    <LessonMarkdown content={threeLevels[explainMode]} />
                  </div>
                </div>

                {flashcardsOpen && (
                  <div className="worked-examples-box no-print">
                    <div className="example-card">
                      <span className="eyebrow">
                        ACTIVE RECALL FLASHCARD ({(cardIdx % flashcards.length) + 1} / {flashcards.length})
                      </span>
                      <h4>
                        {renderInlineMarkdown(cardFlipped ? currentCard.back : currentCard.front)}
                      </h4>
                      <div className="lesson-toolbar-actions">
                        <button
                          type="button"
                          className="primary-btn"
                          onClick={() => setCardFlipped((prev) => !prev)}
                        >
                          {cardFlipped ? 'Show Question' : 'Flip Card'}
                        </button>
                        <button
                          type="button"
                          className="secondary-btn"
                          onClick={() => {
                            setMasteredCards((prev) => ({ ...prev, [cardIdx]: true }))
                            addXp(5)
                            setCardFlipped(false)
                            setCardIdx((prev) => prev + 1)
                          }}
                        >
                          Mastered ✓ ({Object.keys(masteredCards).length})
                        </button>
                      </div>
                    </div>
                  </div>
                )}

                <div className="worked-examples-box no-print">
                  <div className="example-card">
                    <span className="eyebrow">PRACTICE & CONFIDENCE CHECK</span>
                    <h4>{renderInlineMarkdown(practiceItem.q)}</h4>

                    <div className="sandbox-controls">
                      <label htmlFor="conf-slider">
                        How sure are you before grading? <strong>{confidenceRating} / 5</strong>
                      </label>
                      <input
                        id="conf-slider"
                        type="range"
                        min="1"
                        max="5"
                        step="1"
                        value={confidenceRating}
                        onChange={(e) => setConfidenceRating(Number(e.target.value))}
                      />
                    </div>

                    <div className="lesson-toolbar-actions" style={{ marginBottom: '12px' }}>
                      {practiceItem.options.map((opt, idx) => (
                        <button
                          key={idx}
                          type="button"
                          className={practiceChoice === idx ? 'ex-tab active' : 'ex-tab'}
                          onClick={() => setPracticeChoice(idx)}
                        >
                          {renderInlineMarkdown(opt)}
                        </button>
                      ))}
                      <button
                        type="button"
                        className="primary-btn"
                        disabled={practiceChoice === null}
                        onClick={handleCheckPracticeWithConfidence}
                      >
                        Check Answer
                      </button>
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={handleRequestHint}
                        disabled={hintLevel >= 4}
                      >
                        {hintLevel === 0
                          ? 'Need a Hint? (Stage 1)'
                          : hintLevel < 4
                          ? `Next Hint (${hintLevel}/4)`
                          : 'All Hints Shown'}
                      </button>
                    </div>

                    {hintLevel > 0 && (
                      <div className="steps-stack" style={{ marginBottom: '12px' }}>
                        {blueprintPack.hintLadder.slice(0, hintLevel).map((hText, hIdx) => (
                          <div key={hIdx} className="step-row">
                            <span className="step-pill">Hint {hIdx + 1}</span>
                            <div className="step-text">{renderInlineMarkdown(hText)}</div>
                          </div>
                        ))}
                      </div>
                    )}

                    {practiceResult && (
                      <div className="takeaway-box">{renderInlineMarkdown(practiceResult.message)}</div>
                    )}
                  </div>
                </div>

                <div className="worked-examples-box no-print">
                  <div className="example-card">
                    <span className="eyebrow">TEACH-BACK MODE</span>
                    <h4>Teach {currentTopicTitle} back in your own words</h4>
                    <form onSubmit={handleSubmitTeachBack}>
                      <textarea
                        className="notes-textarea"
                        rows={3}
                        placeholder={`Explain how ${currentTopicTitle} works, give a concrete example, and note one edge case...`}
                        value={teachBackInput}
                        onChange={(e) => setTeachBackInput(e.target.value)}
                      />
                      <div className="notes-actions">
                        <button type="submit" className="primary-btn" disabled={!teachBackInput.trim() || busy}>
                          Grade My Teach-Back
                        </button>
                      </div>
                    </form>

                    {teachBackEval && (
                      <div className="takeaway-box" style={{ marginTop: '12px' }}>
                        <strong>
                          Accuracy: {teachBackEval.accuracy}% • Completeness: {teachBackEval.completeness}% •
                          Misconception: {teachBackEval.misconception_tag}
                        </strong>
                        <p style={{ margin: '6px 0' }}>{renderInlineMarkdown(teachBackEval.feedback)}</p>
                        <em>Follow-up check: {renderInlineMarkdown(teachBackEval.follow_up_question)}</em>
                      </div>
                    )}
                  </div>
                </div>

                <div className="worked-examples-box no-print">
                  <div className="example-card">
                    <span className="eyebrow">TRANSFER CHALLENGE</span>
                    <h4>{renderInlineMarkdown(blueprintPack.transferQuestion.prompt)}</h4>
                    <div className="sandbox-controls">
                      <label>Transfer Confidence (1–5): <strong>{transferConfidence}/5</strong></label>
                      <input
                        type="range"
                        min="1"
                        max="5"
                        value={transferConfidence}
                        onChange={(e) => setTransferConfidence(Number(e.target.value))}
                      />
                    </div>
                    <div className="lesson-toolbar-actions">
                      {blueprintPack.transferQuestion.options.map((opt, idx) => (
                        <button
                          key={idx}
                          type="button"
                          className={transferChoice === idx ? 'ex-tab active' : 'ex-tab'}
                          onClick={() => handleSubmitTransfer(idx)}
                        >
                          {renderInlineMarkdown(opt)}
                        </button>
                      ))}
                    </div>
                    {transferFeedback && (
                      <div className="takeaway-box" style={{ marginTop: '10px' }}>
                        {renderInlineMarkdown(transferFeedback.text)}
                      </div>
                    )}
                    <div style={{ marginTop: '14px' }}>
                      <button
                        type="button"
                        className="primary-btn"
                        disabled={!masteryUnlocked}
                        onClick={() =>
                          handleSendChat(
                            null,
                            `Give me another concrete example on ${currentTopicTitle} and break down the solution step by step, ending with a Socratic question.`
                          )
                        }
                      >
                        {masteryUnlocked
                          ? 'Mastery Gate Passed (≥75%) → Next Socratic Challenge'
                          : `Locked: Reach 75% Mastery to Advance (Current: ${masteryScore}%)`}
                      </button>
                    </div>
                  </div>
                </div>

                {checkPromptOpen && (
                  <div className="worked-examples-box no-print">
                    <div className="example-card">
                      <span className="eyebrow">TEACHER CHECK-IN</span>
                      <h4>How is {currentTopicTitle} feeling so far?</h4>
                      <div className="lesson-toolbar-actions">
                        <button
                          type="button"
                          className="secondary-btn"
                          onClick={() =>
                            handleSendChat(
                              null,
                              `Ask me ONE Socratic question on ${currentTopicTitle} before walking through a new example step by step.`
                            )
                          }
                        >
                          Ask Me a Socratic Question First
                        </button>
                        <button
                          type="button"
                          className="primary-btn"
                          onClick={() => setQuizOpen((prev) => !prev)}
                        >
                          {quizOpen ? 'Hide Practice Quiz' : 'Yes, Quiz Me!'}
                        </button>
                      </div>

                      {quizOpen && (
                        <div className="steps-stack" style={{ marginTop: '16px' }}>
                          {quizQuestions.map((item, qIdx) => {
                            const chosen = quizAnswers[qIdx]
                            const isAnswered = chosen !== undefined
                            const isRight = chosen === item.correct
                            return (
                              <div
                                key={qIdx}
                                className="step-row"
                                style={{ flexDirection: 'column', gap: '8px' }}
                              >
                                <div className="step-text">
                                  <strong>Q{qIdx + 1}:</strong> {renderInlineMarkdown(item.q)}
                                </div>
                                <div className="lesson-toolbar-actions">
                                  {item.options.map((opt, oIdx) => (
                                    <button
                                      key={oIdx}
                                      type="button"
                                      className={chosen === oIdx ? 'ex-tab active' : 'ex-tab'}
                                      onClick={() => {
                                        setQuizAnswers((prev) => ({ ...prev, [qIdx]: oIdx }))
                                        if (oIdx === item.correct && prev[qIdx] !== item.correct) {
                                          addXp(10)
                                        } else if (oIdx !== item.correct) {
                                          recordWeakSpot(`${currentTopicTitle} (Quiz Q${qIdx + 1})`)
                                        }
                                      }}
                                    >
                                      {renderInlineMarkdown(opt)}
                                    </button>
                                  ))}
                                </div>
                                {isAnswered && (
                                  <div
                                    className="step-text"
                                    style={{ color: isRight ? '#8ce9cf' : '#ffb3be' }}
                                  >
                                    {isRight ? 'Nice work! ' : 'Step-by-step check: '}
                                    {renderInlineMarkdown(item.explain)}
                                  </div>
                                )}
                              </div>
                            )
                          })}
                          <div className="takeaway-box">
                            <strong>Score so far:</strong> {quizScore} / {quizQuestions.length}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {activeSources.length > 0 && (
                  <div className="worked-examples-box no-print">
                    <div className="worked-head">
                      <div>
                        <span className="eyebrow">WEB SOURCES</span>
                        <h3>Reference Pages for {currentTopicTitle}</h3>
                      </div>
                    </div>

                    <div className="topic-cards">
                      {activeSources.map((src, idx) => (
                        <a
                          key={`src-${idx}`}
                          href={src.url || src.link}
                          target="_blank"
                          rel="noreferrer"
                          className="topic-card"
                          style={{ textDecoration: 'none', color: 'inherit' }}
                        >
                          <span className="card-index">{src.source || 'Web Source'}</span>
                          <h3>{src.title || currentTopicTitle}</h3>
                          <p>{src.snippet || src.summary || 'Open full reference material in a new tab.'}</p>
                          <span className="chip-btn" style={{ alignSelf: 'flex-start' }}>
                            Read Page ↗
                          </span>
                        </a>
                      ))}
                    </div>
                  </div>
                )}
              </>
            ) : (
              <div className="empty-state">
                <p>No lesson loaded yet. Search a topic on Home or pick a course in Curriculum.</p>
              </div>
            )}
          </section>
        )}

        {page === 'Concept Map' && (
          <section className="surface-card">
            <div className="panel-top">
              <div>
                <span className="eyebrow">KNOWLEDGE GRAPH • PREREQUISITES & MASTERY</span>
                <h2>Visual Concept Map</h2>
              </div>
              <button type="button" className="secondary-btn" onClick={() => setPage('Explore')}>
                ← Back to Lesson
              </button>
            </div>
            <div className="topic-cards">
              {CONCEPT_MAP_NODES.map((node, idx) => {
                const match = (studentModel.progress || []).find((p) =>
                  String(p.topic || '').toLowerCase().includes(node.topicKey.toLowerCase())
                )
                const score = Math.round(Number(match?.score ?? 0))
                const borderColor = score >= 75 ? '#18c79c' : score > 0 ? '#ffd166' : '#ff6b81'
                return (
                  <div key={node.id} className="topic-card" style={{ borderColor }}>
                    <span className="card-index">
                      Node 0{idx + 1} • Prerequisite: {node.prereq}
                    </span>
                    <h3>{node.title}</h3>
                    <p>
                      Mastery: <strong>{score}%</strong> (
                      {score >= 75 ? 'Mastered ✓' : score > 0 ? 'In Progress' : 'Foundation Needed'})
                    </p>
                    <button
                      type="button"
                      className="primary-btn"
                      onClick={() => startTopicDirect(node.topicKey, subject, 'Explore')}
                    >
                      Study / Repair Node
                    </button>
                  </div>
                )
              })}
            </div>
          </section>
        )}

        {page === 'Exam & Planner' && (
          <section className="surface-card">
            <div className="panel-top">
              <div>
                <span className="eyebrow">ADAPTIVE STUDY PLANNER & EXAM MODE</span>
                <h2>Exam Readiness Studio</h2>
              </div>
              <button type="button" className="secondary-btn" onClick={() => setPage('Home')}>
                ← Back to Home
              </button>
            </div>

            <div className="two-col-grid">
              <div className="example-card">
                <span className="eyebrow">ADAPTIVE STUDY PLANNER</span>
                <h4>Schedule Backwards From Your Exam Date</h4>
                <div className="field-group">
                  <label>Target Exam Date</label>
                  <input type="date" value={examDate} onChange={(e) => setExamDate(e.target.value)} />
                </div>
                <div className="field-group">
                  <label>Daily Study Budget: {dailyMinutes} mins/day</label>
                  <input
                    type="range"
                    min="20"
                    max="180"
                    step="15"
                    value={dailyMinutes}
                    onChange={(e) => setDailyMinutes(Number(e.target.value))}
                  />
                </div>
                <div className="takeaway-box">
                  <strong>Adaptive Priority Plan:</strong> Dedicate 60% of your {dailyMinutes}{' '}
                  mins/day before <strong>{examDate}</strong> to{' '}
                  {(studentModel.misconceptions || []).length > 0
                    ? `resolving active misconceptions (${studentModel.misconceptions
                        .map((m) => m.tag)
                        .join(', ')})`
                    : 'worked examples, step-by-step practice, and spaced recall reviews'}
                  .
                </div>
              </div>

              <div className="example-card">
                <span className="eyebrow">TIMED EXAM SIMULATION & ERROR REVIEW</span>
                <h4>Practice Self-Check</h4>
                {!examModeActive ? (
                  <button
                    type="button"
                    className="primary-btn"
                    onClick={() => {
                      setExamModeActive(true)
                      setExamSubmitted(false)
                      setExamAnswers({})
                    }}
                  >
                    Start Exam Simulation
                  </button>
                ) : (
                  <div className="steps-stack">
                    {[
                      {
                        q: 'Q1: When tackling an unfamiliar exam problem, what helps prevent mistakes most?',
                        opts: [
                          'Identify given conditions, core rules, and edge cases before solving step by step',
                          'Pick the first familiar term without checking conditions',
                        ],
                        correct: 0,
                        tag: 'Condition & assumption check',
                      },
                      {
                        q: 'Q2: After breaking down a solution step by step, what is the best verification habit?',
                        opts: [
                          'Check each step and final answer against definitions and constraints',
                          'Skip checking once a final statement is written',
                        ],
                        correct: 0,
                        tag: 'Post-step verification',
                      },
                    ].map((eq, idx) => (
                      <div key={idx} className="step-row" style={{ flexDirection: 'column' }}>
                        <div>{renderInlineMarkdown(eq.q)}</div>
                        <div className="lesson-toolbar-actions">
                          {eq.opts.map((o, oIdx) => (
                            <button
                              key={oIdx}
                              type="button"
                              className={examAnswers[idx] === oIdx ? 'ex-tab active' : 'ex-tab'}
                              onClick={() => setExamAnswers((p) => ({ ...p, [idx]: oIdx }))}
                            >
                              {renderInlineMarkdown(o)}
                            </button>
                          ))}
                        </div>
                        {examSubmitted && examAnswers[idx] !== eq.correct && (
                          <div style={{ color: '#ffb3be' }}>Error Review Tag: {eq.tag}</div>
                        )}
                      </div>
                    ))}
                    <button
                      type="button"
                      className="primary-btn"
                      onClick={() => setExamSubmitted(true)}
                    >
                      Submit Exam & Diagnose Errors
                    </button>
                  </div>
                )}
              </div>
            </div>
          </section>
        )}

        {page === 'Topics' && (
          <section className="topics-panel surface-card">
            <div className="panel-top">
              <div>
                <span className="eyebrow">
                  SOURCE-GROUNDED TOPICS {uploadedFilename ? `• CITED FROM ${uploadedFilename}` : ''}
                </span>
                <h2>Extracted Topics</h2>
              </div>
              <button type="button" className="secondary-btn" onClick={() => setPage('Home')}>
                ← Back
              </button>
            </div>
            {topicsList.length === 0 ? (
              <p className="muted-copy">No topics extracted yet. Paste notes or upload a file on Home.</p>
            ) : (
              <div className="topic-cards">
                {topicsList.map((item, idx) => (
                  <div key={idx} className="topic-card">
                    <span className="card-index">0{idx + 1}</span>
                    <h3>{item.title}</h3>
                    <p>{item.description}</p>
                    <button
                      type="button"
                      className="primary-btn"
                      onClick={() => startTopicDirect(item.title, subject, 'Explore')}
                      disabled={busy}
                    >
                      Learn Topic
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>
        )}

        {page === 'Tutor' && (
          <section className="tutor-panel surface-card">
            <div className="panel-top">
              <div>
                <span className="eyebrow">
                  SOCRATIC TEACHER CHAT • {homeworkMode ? 'ANTI-CHEATING HINTS ON' : 'OPEN MODE'}
                </span>
                <h2>{topic || subject}</h2>
              </div>
              <div className="lesson-toolbar-actions">
                <button
                  type="button"
                  className="secondary-btn"
                  onClick={() =>
                    handleSendChat(
                      null,
                      'Give me a DIFFERENT concrete example on this topic and break down the solution step by step, explaining why each step works and ending with ONE Socratic check-in question.'
                    )
                  }
                  disabled={busy}
                >
                  Different Example
                </button>
                <button type="button" className="secondary-btn" onClick={() => setPage('Explore')}>
                  View Lesson
                </button>
              </div>
            </div>

            <div className="chat-log">
              {chat.length === 0 ? (
                <div className="empty-state">
                  <p>
                    I'm right here to give concrete examples, break down solutions step by step,
                    and guide you with Socratic questions. Ask a question or ask for another example.
                  </p>
                </div>
              ) : (
                chat.map((m, i) => (
                  <div key={i} className={`chat-msg ${m.role}`}>
                    <div className="msg-role">
                      {m.role === 'user' ? 'You' : 'StudyPilot Socratic Teacher'}
                    </div>
                    <LessonMarkdown content={m.content} />
                  </div>
                ))
              )}
            </div>

            <form className="chat-form" onSubmit={handleSendChat}>
              <input
                type="text"
                className="chat-input"
                placeholder="Ask for an example, break down a step, or share your thinking..."
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    handleSendChat(e)
                  }
                }}
              />
              <button type="submit" className="primary-btn" disabled={!question.trim() || busy}>
                Send
              </button>
            </form>
          </section>
        )}

        {page === 'Progress' && (
          <section className="progress-panel surface-card">
            <div className="panel-top">
              <div>
                <span className="eyebrow">PERSISTENT STUDENT MODEL • SPACED REPETITION • PRIVACY</span>
                <h2>Mastery & Calibration Dashboard</h2>
              </div>
              <div className="lesson-toolbar-actions">
                <span className="xp-pill">Total XP: {xp}</span>
                <button type="button" className="secondary-btn" onClick={handleResetPrivacyData}>
                  Delete My Student Data
                </button>
              </div>
            </div>

            <div className="two-col-grid" style={{ marginBottom: '16px' }}>
              <div className="example-card">
                <span className="eyebrow">CONFIDENCE CALIBRATION</span>
                <h4>Calibration Accuracy: {studentModel.calibration_score ?? 100}%</h4>
                <p>
                  Overconfident Blind Spots (Confidence ≥ 4 but Wrong):{' '}
                  <strong>{studentModel.overconfident_misses ?? 0}</strong>
                </p>
              </div>
              <div className="example-card">
                <span className="eyebrow">ACTIVE MISCONCEPTION LOG</span>
                {(studentModel.misconceptions || []).length === 0 ? (
                  <p>No unresolved misconceptions logged yet.</p>
                ) : (
                  studentModel.misconceptions.map((m) => (
                    <div
                      key={m.id}
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        marginBottom: '6px',
                      }}
                    >
                      <span>
                        <strong>{m.topic}:</strong> {m.tag}
                      </span>
                      <button
                        type="button"
                        className="secondary-btn"
                        style={{ height: '28px', padding: '0 8px', fontSize: '11px' }}
                        onClick={async () => {
                          const res = await request(
                            `/api/resolve-misconception/${encodeURIComponent(sid)}/${m.id}`,
                            { method: 'POST' },
                            sid
                          ).catch(() => null)
                          if (res?.student_model) setStudentModel(res.student_model)
                        }}
                      >
                        Mark Resolved ✓
                      </button>
                    </div>
                  ))
                )}
              </div>
            </div>

            {progress.length === 0 ? (
              <p className="muted-copy">No recorded topic sessions yet. Start a topic to track progress.</p>
            ) : (
              <ul className="progress-list">
                {progress.map((row, idx) => (
                  <li key={idx} className="progress-item">
                    <div>
                      <span className="progress-topic">{row.topic}</span>
                      <div style={{ fontSize: '12px', opacity: 0.85 }}>
                        Mastery: {Math.round(Number(row.score ?? 20))}% • Hints Used:{' '}
                        {row.hint_count ?? 0} • Preferred Style:{' '}
                        {row.preferred_style || 'worked_example'}
                      </div>
                    </div>
                    <div className="lesson-toolbar-actions">
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={async () => {
                          const res = await request(
                            '/api/revisions/review',
                            json({ student_id: sid, topic: row.topic, score: 5 }),
                            sid
                          ).catch(() => null)
                          if (res?.student_model) setStudentModel(res.student_model)
                        }}
                      >
                        SM-2 Review Passed ✓
                      </button>
                      <span className="progress-status">{row.status}</span>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}
      </main>
    </div>
  )
}

export default function App() {
  const [resetKey, setResetKey] = useState(0)
  return (
    <AppErrorBoundary
      key={resetKey}
      onReset={() => setResetKey((k) => k + 1)}
    >
      <StudyPilotWorkspace />
    </AppErrorBoundary>
  )
}