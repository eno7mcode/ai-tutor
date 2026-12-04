import React, { Component, createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import confetti from 'canvas-confetti'
import GameHub from './Games'
import { pickSimulation } from './Simulations'
import { SnapButton, VoiceButton } from './Snap'
import { NotifyMeButton, notifyLessonReady } from './notify'
import { ChallengeMaker, ChallengePlay, ClassPanel, ReminderCard } from './Motivation'
import { InstallAppButton, OfflineBanner, SavedLessons, findOfflineLesson, isDataSaver, saveOfflineLesson, useDataSaver } from './offline'
import { ConceptMapView, ExamCountdown, ExamStudio, FeedbackButton, MyNotesView, TrialGate, ProgressDashboard, loadJSON, saveJSON } from './Studio'
import katex from 'katex'
import 'katex/dist/katex.min.css'
import './App.css'

const API_BASE = import.meta.env.VITE_API_BASE || ''

// Lets lesson text ask the tutor to re-explain a section or a formula ("Explain simpler" buttons).
const TutorActions = createContext(null)

// Every browser gets its own student id, so students on the live site never share progress.
function getOrCreateStudentId() {
  try {
    let id = window.localStorage.getItem('studypilot_student_id')
    if (!id) {
      const rand =
        typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? crypto.randomUUID()
          : Math.random().toString(36).slice(2) + Date.now().toString(36)
      id = `stu_${rand}`
      window.localStorage.setItem('studypilot_student_id', id)
    }
    return id
  } catch {
    return 'student-default'
  }
}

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
            <h2>Something broke on this page</h2>
            <p>{String(this.state.error?.message || this.state.error)}</p>
            <button type="button" className="primary-btn" onClick={this.resetBoundary}>
              Try again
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
    'X-Student-Id': studentId,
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

/**
 * POST a JSON body and read a newline-delimited JSON stream, calling onEvent for each event.
 * Used by the lesson builder so sections, facts and sources appear while the lesson is written.
 */
async function streamRequest(path, body, studentId, onEvent, signal) {
  const token = getOrCreateStudentToken(studentId)
  const res = await fetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Student-Token': token, 'X-Student-Id': studentId },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) {
    const data = await res.json().catch(() => ({}))
    throw new Error(data.detail || data.error || `Request failed (${res.status})`)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  const flush = (line) => {
    const trimmed = line.trim()
    if (!trimmed) return
    try {
      onEvent(JSON.parse(trimmed))
    } catch {
      /* ignore a malformed line */
    }
  }
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let nl
    while ((nl = buffer.indexOf('\n')) >= 0) {
      flush(buffer.slice(0, nl))
      buffer = buffer.slice(nl + 1)
    }
  }
  flush(buffer + decoder.decode())
}

/* ---- Lessons written in the background on the server ----
   The phone asks the server to start a lesson (gets a ticket), then collects the parts with the ticket.
   If the phone pauses the page (student opens WhatsApp) or loses signal, it simply asks again when it can:
   the server never stopped writing. The ticket is kept on the phone, so even if the browser closes the tab,
   the lesson is picked up again next time the app opens. */
const PENDING_LESSON_KEY = 'studypilot_pending_lesson'

function readPendingLesson() {
  try {
    const p = JSON.parse(localStorage.getItem(PENDING_LESSON_KEY) || 'null')
    if (p && p.jobId && Date.now() - (p.startedAt || 0) < 3 * 3600 * 1000) return p
    if (p) localStorage.removeItem(PENDING_LESSON_KEY)
  } catch {
    /* ignore */
  }
  return null
}

function savePendingLesson(p) {
  try {
    localStorage.setItem(PENDING_LESSON_KEY, JSON.stringify(p))
  } catch {
    /* ignore */
  }
}

function clearPendingLesson(jobId) {
  try {
    const p = JSON.parse(localStorage.getItem(PENDING_LESSON_KEY) || 'null')
    if (!jobId || !p || p.jobId === jobId) localStorage.removeItem(PENDING_LESSON_KEY)
  } catch {
    /* ignore */
  }
}

/* wait a little, but wake up at once when the student comes back to the app or the signal returns */
function waitUntilBack(ms) {
  return new Promise((resolve) => {
    let timer = null
    const finish = () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('online', finish)
      resolve()
    }
    const onVisible = () => {
      if (document.visibilityState === 'visible') finish()
    }
    timer = setTimeout(finish, ms)
    document.addEventListener('visibilitychange', onVisible)
    window.addEventListener('online', finish)
  })
}

async function lessonJobRequest(body, studentId, onEvent, signal, resumeJobId = '') {
  const headers = { 'Content-Type': 'application/json', 'X-Student-Token': getOrCreateStudentToken(studentId), 'X-Student-Id': studentId }
  const fatal = (message) => Object.assign(new Error(message), { fatal: true })
  let jobId = resumeJobId

  if (!jobId) {
    for (let attempt = 0; ; attempt += 1) {
      try {
        const res = await fetch(`${API_BASE}/api/lesson-jobs`, { method: 'POST', headers, body: JSON.stringify(body), signal })
        const data = await res.json().catch(() => ({}))
        if (!res.ok) throw fatal(data.detail || data.error || `Request failed (${res.status})`)
        jobId = data.job_id
        break
      } catch (err) {
        if (err?.name === 'AbortError' || err?.fatal || attempt >= 3) throw err
        await waitUntilBack(1500 * (attempt + 1))
      }
    }
  }
  savePendingLesson({ jobId, topic: body.topic, subject: body.subject, startedAt: Date.now() })

  const cancel = () =>
    fetch(`${API_BASE}/api/lesson-jobs/${jobId}/cancel`, { method: 'POST', headers, keepalive: true }).catch(() => null)
  let after = 0
  let misses = 0
  for (;;) {
    if (signal?.aborted) {
      cancel()
      clearPendingLesson(jobId)
      throw new DOMException('Aborted', 'AbortError')
    }
    let data
    try {
      const res = await fetch(`${API_BASE}/api/lesson-jobs/${jobId}?after=${after}&wait=20`, { headers, signal, cache: 'no-store' })
      if (res.status === 404) {
        clearPendingLesson(jobId)
        const d = await res.json().catch(() => ({}))
        throw fatal(d.detail || 'This lesson is no longer on the server. Please tap Teach me again.')
      }
      if (!res.ok) throw new Error(`Request failed (${res.status})`)
      data = await res.json()
    } catch (err) {
      if (err?.name === 'AbortError') {
        cancel()
        clearPendingLesson(jobId)
        throw err
      }
      if (err?.fatal) throw err
      // the phone paused us or the signal dropped: the server is still writing, so just ask again
      misses += 1
      if (misses > 60) {
        throw new Error(
          "We couldn't reach StudyPilot for a while. Check your data, then tap Teach me again: your lesson kept being written, so it will open quickly."
        )
      }
      await waitUntilBack(Math.min(1000 * misses, 8000))
      continue
    }
    misses = 0
    const events = Array.isArray(data.events) ? data.events : []
    for (const ev of events) onEvent(ev)
    after = typeof data.next === 'number' ? data.next : after + events.length
    if (data.done) {
      clearPendingLesson(jobId)
      return
    }
  }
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
    // \[ ... \] -> $$ ... $$, but NEVER across a section heading: a formula cut off in one section must not
    // swallow the next section. A \[ left without its partner is simply dropped.
    .replace(/\\\[((?:(?!\n\s*#{1,6}\s)[\s\S])*?)\\\]/g, (_, expr) => `\n$$\n${expr.trim()}\n$$\n`)
    .replace(/\\\[/g, '')
    .replace(/\\\]/g, '')
    .replace(/\\\(([\s\S]*?)\\\)/g, (_, expr) => `$${expr.trim()}$`)
    // Put every $$ on its own line, so text glued to a formula
    // ("... \right). $$**Answer:**") can never keep a display block open.
    .replace(/[ \t]*\$\$[ \t]*/g, '\n$$$$\n')
    .replace(/\n{3,}/g, '\n\n')
    .replace(/(^|[^\\a-zA-Z])frac\{([^{}]+)\}\{([^{}]+)\}/g, '$1\\frac{$2}{$3}')
    .replace(/(^|[^\\a-zA-Z])frac([0-9])([0-9a-zA-Z])/g, '$1\\frac{$2}{$3}')
    .replace(/~\s*(?=[a-zA-Z0-9\\])/g, ' ')
    .replace(/\$\$\s*\$\$/g, '')
}

function renderInlineMarkdown(text = '') {
  const str = normalizeMathSource(text)
  const tokenRegex =
    /(\[[^\]\n]+\]\(https?:\/\/(?:[^()\s]|\([^()\s]*\))+\)|\$\$[\s\S]+?\$\$|\$[^$\n]+?\$|\*\*[^*\n]+?\*\*|\*[^*\n]+?\*|`[^`\n]+?`|\[V?\d{1,2}\])/g
  const parts = []
  let lastIndex = 0
  let match

  while ((match = tokenRegex.exec(str)) !== null) {
    if (match.index > lastIndex) {
      parts.push(str.slice(lastIndex, match.index))
    }
    const token = match[0]
    const link = token.match(/^\[([^\]]+)\]\((https?:\/\/\S+)\)$/)
    if (link) {
      parts.push(
        <a key={`a-${match.index}`} href={link[2]} target="_blank" rel="noreferrer" className="md-link">
          {link[1]}
        </a>
      )
    } else if (/^\[V?\d{1,2}\]$/.test(token)) {
      parts.push(
        <sup key={`cite-${match.index}`} className={token.startsWith('[V') ? 'cite cite-video' : 'cite'}>
          {token}
        </sup>
      )
    } else if (token.startsWith('$$') && token.endsWith('$$')) {
      parts.push(<MathBlock key={`m-${match.index}`} expr={token.slice(2, -2).trim()} display />)
    } else if (token.startsWith('$') && token.endsWith('$')) {
      parts.push(<MathBlock key={`m-${match.index}`} expr={token.slice(1, -1).trim()} display={false} />)
    } else if (token.startsWith('**') && token.endsWith('**')) {
      // Render the inside too, so math in **bold $x$ text** becomes KaTeX instead of raw "$x$"
      parts.push(<strong key={`b-${match.index}`}>{renderInlineMarkdown(token.slice(2, -2))}</strong>)
    } else if (token.startsWith('*') && token.endsWith('*')) {
      parts.push(<em key={`em-${match.index}`}>{renderInlineMarkdown(token.slice(1, -1))}</em>)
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

// Formulas are rendered once and remembered, so re-drawing a long lesson stays fast.
const KATEX_CACHE = new Map()
function renderKatexCached(expr, display) {
  if (!expr) return null
  const key = `${display ? 'D' : 'I'}|${expr}`
  if (KATEX_CACHE.has(key)) return KATEX_CACHE.get(key)
  let html = null
  try {
    html = katex.renderToString(expr, { displayMode: display, throwOnError: true })
  } catch {
    html = null
  }
  if (KATEX_CACHE.size > 3000) KATEX_CACHE.clear()
  KATEX_CACHE.set(key, html)
  return html
}

export function slugify(text = '') {
  return (
    'sec-' +
    String(text)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-|-$/g, '')
      .slice(0, 60)
  )
}

function MathBlock({ expr = '', display = false }) {
  const actions = useContext(TutorActions)
  const cleanExpr = String(expr || '').trim()
  const html = useMemo(() => renderKatexCached(cleanExpr, display), [cleanExpr, display])

  if (!html) {
    return display ? (
      <div className="math-fallback">{cleanExpr}</div>
    ) : (
      <span className="math-fallback">{cleanExpr}</span>
    )
  }

  if (display) {
    return (
      <div className="math-display-wrap">
        <div className="math-display" dangerouslySetInnerHTML={{ __html: html }} />
        {actions?.explainFormula && (
          <button
            type="button"
            className="formula-explain no-print"
            onClick={() => actions.explainFormula(cleanExpr)}
            title="Ask the tutor to explain this formula symbol by symbol"
          >
            🔍 Explain this formula
          </button>
        )}
      </div>
    )
  }
  return (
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

export const LessonMarkdown = React.memo(function LessonMarkdown({ content = '' }) {
  const actions = useContext(TutorActions)
  // Parse once per (content, actions); a stable actions object keeps this cached between renders.
  return useMemo(() => buildLessonBlocks(content, actions), [content, actions])
})

function buildLessonBlocks(content, actions) {
  // Pull fenced code blocks out first, so math clean-up never touches code.
  const codeBlocks = []
  const withoutCode = String(content || '').replace(/```([\w+-]*)[^\n]*\n([\s\S]*?)```/g, (_, lang, code) => {
    codeBlocks.push({ lang: lang || 'code', code: code.replace(/\n$/, '') })
    return `\n@@CODE${codeBlocks.length - 1}@@\n`
  })
  const safeText = normalizeMathSource(withoutCode)
  const lines = safeText.split(/\r?\n/)
  const blocks = []
  let i = 0

  while (i < lines.length) {
    const line = lines[i]
    const trimmed = line.trim()

    const codeRef = trimmed.match(/^@@CODE(\d+)@@$/)
    if (codeRef) {
      const cb = codeBlocks[Number(codeRef[1])]
      blocks.push(
        <div key={`code-${i}`} className="code-block">
          <span className="code-lang">{cb.lang}</span>
          <pre>
            <code>{cb.code}</code>
          </pre>
        </div>
      )
      i += 1
      continue
    }

    if (!trimmed) {
      blocks.push(<div key={`sp-${i}`} className="md-spacer" />)
      i += 1
      continue
    }

    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push(<hr key={`hr-${i}`} className="md-hr" />)
      i += 1
      continue
    }

    if (trimmed === '$$' || (trimmed.startsWith('$$') && !trimmed.endsWith('$$'))) {
      const mathLines = []
      if (trimmed.length > 2) mathLines.push(trimmed.slice(2))
      i += 1
      while (i < lines.length) {
        const cur = lines[i].trim()
        if (/^#{1,6}\s/.test(cur)) break // unclosed formula: stop before the next heading, never swallow it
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

    // A heading glued to a list marker ("4. ### Example 2", "- ## Summary") is still a heading.
    const gluedHeading = trimmed.match(/^(?:\d{1,2}[.)]|[-*•])\s+(#{2,4})\s+(.+)$/)
    if (gluedHeading) {
      const Tag = `h${gluedHeading[1].length}`
      blocks.push(<Tag key={`gh-${i}`}>{renderInlineMarkdown(gluedHeading[2])}</Tag>)
      i += 1
      continue
    }

    if (trimmed.startsWith('#### ')) {
      blocks.push(<h4 key={`h4-${i}`}>{renderInlineMarkdown(trimmed.slice(5))}</h4>)
    } else if (trimmed.startsWith('### ')) {
      blocks.push(<h3 key={`h3-${i}`}>{renderInlineMarkdown(trimmed.slice(4))}</h3>)
    } else if (trimmed.startsWith('## ')) {
      const title = trimmed.slice(3)
      const skip = /^(References|Did you know|What the sources)/i.test(title)
      blocks.push(
        <h2 key={`h2-${i}`} id={slugify(title)} data-section={title}>
          {renderInlineMarkdown(title)}
          {actions?.explainSection && !skip && (
            <button
              type="button"
              className="explain-btn no-print"
              onClick={() => actions.explainSection(title.replace(/[*$]/g, ''))}
              title="Ask the tutor to explain this part again in simpler words"
            >
              💬 Explain simpler
            </button>
          )}
        </h2>
      )
    } else if (trimmed.startsWith('# ')) {
      blocks.push(<h1 key={`h1-${i}`}>{renderInlineMarkdown(trimmed.slice(2))}</h1>)
    } else if (trimmed.startsWith('> ') || trimmed === '>') {
      const text = trimmed.replace(/^>\s?/, '')
      const kind = text.startsWith('💡')
        ? 'key'
        : text.startsWith('⚠')
        ? 'warn'
        : text.startsWith('🎯')
        ? 'exam'
        : text.startsWith('🌍')
        ? 'real'
        : 'note'
      blocks.push(
        <blockquote key={`bq-${i}`} className={`teacher-callout callout-${kind}`}>
          {renderInlineMarkdown(text)}
        </blockquote>
      )
    } else if (trimmed.startsWith('- ') || trimmed.startsWith('* ') || trimmed.startsWith('• ')) {
      blocks.push(
        <div key={`bl-${i}`} className="md-bullet">
          <span className="bullet-dot">•</span>
          <div>{renderInlineMarkdown(trimmed.slice(2))}</div>
        </div>
      )
    } else if (/^\d{1,2}[.)]\s+/.test(trimmed)) {
      const [, num, rest] = trimmed.match(/^(\d{1,2})[.)]\s+([\s\S]*)$/)
      blocks.push(
        <div key={`ol-${i}`} className="md-num">
          <span className="num-badge">{num}</span>
          <div>{renderInlineMarkdown(rest)}</div>
        </div>
      )
    } else if (/^\*\*In words:?\*\*/i.test(trimmed)) {
      blocks.push(
        <p key={`iw-${i}`} className="md-para md-inwords">
          {renderInlineMarkdown(trimmed)}
        </p>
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

  // Group the lesson into chunks (one per "## " heading). Chunks off-screen are not drawn by the browser
  // until you scroll near them (CSS content-visibility), which makes long lessons open much faster.
  const chunks = []
  blocks.forEach((b) => {
    if (!chunks.length || (b && b.type === 'h2')) chunks.push([])
    chunks[chunks.length - 1].push(b)
  })
  return (
    <div className="lesson-markdown">
      {chunks.map((c, i) => (
        <div key={i} className="lesson-chunk">
          {c}
        </div>
      ))}
    </div>
  )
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

    ctx.strokeStyle = '#1f6f4a'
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
      ctx.strokeStyle = '#c8961e'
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
      ctx.fillStyle = 'rgba(200, 150, 30, 0.14)'
      ctx.fillRect(toPxX(left), 0, Math.max(2, toPxX(right) - toPxX(left)), h)

      ctx.strokeStyle = '#c8961e'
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
        <span className="eyebrow">Break it down</span>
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
                  `Give me two concrete examples and a clear step-by-step breakdown for "${activeStage.label}" in ${topicName} (${subjectName}).`
                )
              }
            >
              Show me examples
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
      <span className="eyebrow">Play with it</span>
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

/* Popup shown as soon as a lesson is requested: quote -> facts -> "start reading" -> confetti */
function LessonLaunchModal({ build, topic, quote, onStart, onClose, studentId }) {
  const [factIdx, setFactIdx] = useState(0)
  const facts = build.facts || []
  const done = build.stage === 'done'
  const canStart = build.sectionsReady > 0
  const firedRef = useRef(false)

  useEffect(() => {
    if (facts.length < 2) return undefined
    const timer = setInterval(() => setFactIdx((i) => i + 1), 6500)
    return () => clearInterval(timer)
  }, [facts.length])

  useEffect(() => {
    if (done && !firedRef.current) {
      firedRef.current = true
      try {
        confetti({ particleCount: 140, spread: 75, origin: { y: 0.65 }, zIndex: 2000 })
      } catch {
        /* confetti is decoration only */
      }
    }
  }, [done])

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const researched = build.researchDone
  const factsReady = facts.length > 0
  const writing = build.total > 0
  const pct = done
    ? 100
    : writing
    ? Math.round(30 + (70 * Math.max(0, build.step - 1)) / Math.max(1, build.total))
    : factsReady
    ? 26
    : researched
    ? 18
    : 6
  const steps = build.cached
    ? [{ label: 'Already in the library', state: 'done' }, { label: 'Ready instantly', state: done ? 'done' : 'active' }]
    : [
        { label: 'Reading Wikipedia and the web', state: researched ? 'done' : 'active' },
        { label: 'Finding good YouTube videos', state: researched ? 'done' : 'active' },
        { label: 'Collect key facts', state: factsReady ? 'done' : researched ? 'active' : 'todo' },
        {
          label: writing ? `Write lesson (${Math.min(build.step, build.total)}/${build.total})` : 'Write lesson',
          state: done ? 'done' : writing ? 'active' : 'todo',
        },
      ]
  const fact = facts.length ? facts[factIdx % facts.length] : null
  const factSource = fact?.source ? build.sources?.[fact.source - 1] : null
  const chips = [
    ...(build.sources || []).map((s) => ({ key: s.url, label: s.source || 'Web', href: s.url, kind: 'web' })),
    ...(build.videos || []).map((v) => ({ key: v.url, label: v.channel || 'YouTube', href: v.url, kind: 'video' })),
  ]

  return (
    <div className="launch-overlay no-print" role="dialog" aria-modal="true" aria-label={`Building lesson on ${topic}`}>
      <div className="launch-card">
        <button type="button" className="launch-close" onClick={onClose} aria-label="Hide this">
          ×
        </button>

        <div className="builder-top">
          <div className={`builder-orb ${done ? 'is-done' : ''}`} aria-hidden="true">
            <span className="builder-ring ring-1" />
            <span className="builder-ring ring-2" />
            <span className="builder-core">{done ? '✓' : '∑'}</span>
          </div>
          <div className="builder-headline">
            <span className="eyebrow">
              {done ? 'Your lesson is ready' : build.cached ? 'Ready straight away' : 'Putting your lesson together'}
            </span>
            <h3>{topic}</h3>
            <p className="builder-label">
              {done
                ? [
                    `${build.sectionsReady} sections`,
                    `${build.sources?.length || 0} web source${build.sources?.length === 1 ? '' : 's'}`,
                    `${build.videos?.length || 0} video${build.videos?.length === 1 ? '' : 's'}`,
                  ].join(' • ')
                : writing
                ? `Writing: ${build.sectionLabel}…`
                : build.label}
            </p>
          </div>
        </div>

        <div className="builder-progress">
          <div className="builder-progress-fill" style={{ width: `${pct}%` }} />
        </div>

        <ol className="builder-steps">
          {steps.map((st) => (
            <li key={st.label} className={`builder-step ${st.state}`}>
              <span className="step-dot">{st.state === 'done' ? '✓' : ''}</span>
              {st.label}
            </li>
          ))}
        </ol>

        {fact ? (
          <div className="fact-card" key={`f-${factIdx}`}>
            <span className="fact-kicker">💡 Did you know? · {fact.title}</span>
            <p>{renderInlineMarkdown(fact.fact)}</p>
            <div className="fact-footer">
              {factSource ? (
                <a href={factSource.url} target="_blank" rel="noreferrer">
                  Source: {factSource.source || factSource.title} ↗
                </a>
              ) : (
                <span />
              )}
              {facts.length > 1 && (
                <span className="fact-dots">
                  {facts.map((_, i) => (
                    <span key={i} className={i === factIdx % facts.length ? 'dot on' : 'dot'} />
                  ))}
                </span>
              )}
            </div>
          </div>
        ) : (
          <div className="fact-card quote-card" key="quote">
            <span className="fact-kicker">While you wait</span>
            <p>“{quote.text}”</p>
            <div className="fact-footer">
              <span className="quote-who">
                — {quote.author}, <em>{quote.role}</em>
              </span>
              <span className="typing-dots" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
            </div>
          </div>
        )}

        {chips.length > 0 && (
          <div className="source-chips">
            <span className="chips-label">Reading from:</span>
            {chips.map((c, i) => (
              <a
                key={c.key}
                href={c.href}
                target="_blank"
                rel="noreferrer"
                className={`source-chip ${c.kind}`}
                style={{ animationDelay: `${i * 120}ms` }}
              >
                {c.kind === 'video' ? '▶ ' : '🔗 '}
                {c.label}
              </a>
            ))}
          </div>
        )}

        <div className="launch-actions">
          <button type="button" className="primary-btn launch-start" disabled={!canStart} onClick={onStart}>
            {done ? 'Open my lesson →' : canStart ? 'Start reading →' : 'Writing the first part…'}
          </button>
          {!done && canStart && <span className="launch-hint">The rest will keep coming in while you read.</span>}
        </div>

        {!done && <NotifyMeButton apiBase={API_BASE} studentId={studentId} />}

        {build.warnings?.length > 0 && (
          <p className="builder-warning">
            {build.warnings.length === 1 ? 'One part' : `${build.warnings.length} parts`} didn’t load this time:{' '}
            {build.warnings.map((w) => (w.length > 60 ? 'one section' : `“${w}”`)).join(', ')}. Everything else is fine. Tap
            “Write a new version” in a few minutes to get the full lesson.
          </p>
        )}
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
  English: ['Aa', '“ ”', '¶', '✍', 'ABC', '?!'],
  'Data Science': ['μ', 'σ', 'ŷ', 'R²', '∑', 'df'],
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
  if (/\b(english|grammar|essay|comprehension|literature|poem|poetry|novel|tenses?|vocabulary|figures? of speech|concord|letter writing|summary writing|idioms?|phonetics|punctuation)\b/.test(t)) {
    return 'English'
  }
  if (/\b(data science|pandas|numpy|dataset|regression|statistics|statistical|probability distribution|hypothesis test|machine learning|visuali[sz]ation|standard deviation)\b/.test(t)) {
    return 'Data Science'
  }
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
  if (/\b(mth|math|series|taylor|maclaurin|limit|sequence|bisection|newton's method|newton method|integral|integrat|simpson|derivative|matrix|calculus|algebra|trigonometry|quadratic|root)\b/.test(t)) {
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

/* A tab is built the first time it is opened and then kept (just hidden) when you leave it,
   so going back to a long lesson is instant instead of rebuilding every formula. */
const KeepAlive = React.memo(KeepAliveInner, (prev, next) => !prev.active && !next.active)

function KeepAliveInner({ active, render }) {
  const [seen, setSeen] = useState(active)
  useEffect(() => {
    if (active) setSeen(true)
  }, [active])
  if (!seen && !active) return null
  return (
    <div className={active ? 'page-stage' : undefined} hidden={!active}>
      {render()}
    </div>
  )
}

const SUBJECT_CHOICES = [
  'Mathematics', 'Further Mathematics', 'Statistics', 'Physics', 'Chemistry', 'Biology', 'Agricultural Science',
  'Geography', 'Economics', 'Accounting', 'Commerce', 'Government', 'History', 'Literature in English',
  'English Language', 'Computer Science', 'Data Science', 'Engineering', 'Medicine & Health', 'Law',
  'Christian Religious Studies', 'Islamic Religious Studies', 'Civic Education', 'French',
]

const NAV_LABELS = {
  Curriculum: 'Courses',
  Explore: 'Lesson',
  'Exam & Planner': 'Exam Prep',
  Topics: 'My Notes',
}

const LEVEL_XP = 200
const LEVEL_NAMES = ['Curious Starter', 'Steady Learner', 'Sharp Thinker', 'Problem Solver', 'Topic Master', 'Scholar', 'Professor']

// Counts consecutive days the student opened StudyPilot (stored in this browser).
function updateDailyStreak() {
  try {
    const today = new Date().toISOString().slice(0, 10)
    const last = window.localStorage.getItem('studypilot_last_day')
    let streak = Number(window.localStorage.getItem('studypilot_streak') || 0)
    try {
      const days = JSON.parse(window.localStorage.getItem('studypilot_days') || '[]')
      if (!days.includes(today)) window.localStorage.setItem('studypilot_days', JSON.stringify([...days, today].slice(-400)))
    } catch {
      /* ignore */
    }
    if (last !== today) {
      const yesterday = new Date(Date.now() - 86400000).toISOString().slice(0, 10)
      streak = last === yesterday ? streak + 1 : 1
      window.localStorage.setItem('studypilot_last_day', today)
      window.localStorage.setItem('studypilot_streak', String(streak))
    }
    return Math.max(1, streak)
  } catch {
    return 1
  }
}

/* Click-to-play YouTube: shows a light thumbnail; the heavy player loads only when tapped. */
function LiteYouTube({ id, title }) {
  const [playing, setPlaying] = useState(false)
  const [saver] = useDataSaver()
  if (playing) {
    return (
      <div className="lite-yt playing">
        <iframe
          src={`https://www.youtube-nocookie.com/embed/${id}?autoplay=1`}
          title={title}
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
          allowFullScreen
        />
      </div>
    )
  }
  return (
    <button type="button" className="lite-yt" onClick={() => setPlaying(true)} aria-label={`Play video: ${title}`}>
      {saver ? (
        <span className="lite-yt-saver">Data saver is on. Tap to load this video (uses data).</span>
      ) : (
        <img src={`https://i.ytimg.com/vi/${id}/hqdefault.jpg`} alt="" loading="lazy" />
      )}
      <span className="lite-yt-play">▶</span>
    </button>
  )
}

/* Lesson contents sidebar: jump to sections, see what you've read, reading progress, next section. */
function LessonToc({ content, building }) {
  const sections = useMemo(
    () =>
      String(content || '')
        .split(/\r?\n/)
        .filter((l) => /^##\s+/.test(l.trim()))
        .map((l) => l.trim().replace(/^##\s+/, ''))
        .map((title) => ({ title: title.replace(/[*$`]/g, ''), id: slugify(title) })),
    [content]
  )
  const [activeId, setActiveId] = useState('')
  const [read, setRead] = useState({})
  const [progress, setProgress] = useState(0)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    const heads = sections.map((s) => document.getElementById(s.id)).filter(Boolean)
    if (!heads.length) return undefined
    const obs = new IntersectionObserver(
      (entries) => {
        entries.forEach((e) => {
          if (e.isIntersecting) {
            setActiveId(e.target.id)
            setRead((r) => (r[e.target.id] ? r : { ...r, [e.target.id]: true }))
          }
        })
      },
      { rootMargin: '0px 0px -65% 0px' }
    )
    heads.forEach((h) => obs.observe(h))
    return () => obs.disconnect()
  }, [sections])

  useEffect(() => {
    let raf = 0
    const onScroll = () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => {
        const el = document.querySelector('.reader-main')
        if (!el) return
        const rect = el.getBoundingClientRect()
        const total = rect.height - window.innerHeight
        setProgress(total > 0 ? Math.min(1, Math.max(0, -rect.top / total)) : 1)
      })
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    onScroll()
    return () => {
      window.removeEventListener('scroll', onScroll)
      cancelAnimationFrame(raf)
    }
  }, [content])

  const go = (id) => {
    document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    setOpen(false)
  }
  const idx = sections.findIndex((s) => s.id === activeId)
  const next = sections[idx + 1]
  const readCount = sections.filter((s) => read[s.id]).length

  if (!sections.length) return null
  return (
    <>
      <div className="reading-progress no-print" aria-hidden="true">
        <div style={{ transform: `scaleX(${progress})` }} />
      </div>
      <aside className={`lesson-toc no-print ${open ? 'open' : ''}`}>
        <button type="button" className="toc-toggle" onClick={() => setOpen((o) => !o)}>
          📑 Contents · {readCount}/{sections.length} read
        </button>
        <nav className="toc-list">
          {sections.map((s, i) => (
            <button
              key={s.id + i}
              type="button"
              className={`toc-item ${s.id === activeId ? 'active' : ''} ${read[s.id] ? 'read' : ''}`}
              onClick={() => go(s.id)}
            >
              <span className="toc-dot">{read[s.id] ? '✓' : i + 1}</span>
              <span className="toc-title">{s.title}</span>
            </button>
          ))}
          {building && <div className="toc-writing">More coming…</div>}
        </nav>
        {next && (
          <button type="button" className="primary-btn toc-next" onClick={() => go(next.id)}>
            Next: {next.title.length > 28 ? `${next.title.slice(0, 28)}…` : next.title} →
          </button>
        )}
      </aside>
    </>
  )
}

const ORB_SUBJECTS = ['General', 'Mathematics', 'English', 'Data Science', 'Computer Science', 'Physics', 'Chemistry', 'Biology', 'Economics']

/* The animated subject symbol has its OWN timer, so it no longer re-draws the whole app every 2 seconds. */
function useOrbTicker(ms = 2200) {
  const [idx, setIdx] = useState(0)
  useEffect(() => {
    const timer = setInterval(() => {
      if (!document.hidden) setIdx((p) => p + 1)
    }, ms)
    return () => clearInterval(timer)
  }, [ms])
  const subject = ORB_SUBJECTS[Math.floor(idx / 2) % ORB_SUBJECTS.length]
  const symbols = SUBJECT_CENTER_SYMBOLS[subject] || SUBJECT_CENTER_SYMBOLS.General
  return { idx, setIdx, subject, symbol: symbols[idx % symbols.length] }
}

function BrandMark() {
  const { symbol } = useOrbTicker(3000)
  return <div className="brand-mark">{symbol}</div>
}

function AliveOrb() {
  const { subject, symbol, setIdx } = useOrbTicker(2200)
  return (
    <div className="alive-orb-stage" onClick={() => setIdx((p) => p + 1)} title="Tap me">
      <div className="orbit-track track-outer">
        {ORB_RING_SYMBOLS.slice(0, 8).map((sym, idx) => (
          <span key={`o-${sym}`} className="orbit-satellite" style={{ '--i': idx, '--total': 8 }}>
            {sym}
          </span>
        ))}
      </div>
      <div className="orbit-track track-inner">
        {ORB_RING_SYMBOLS.slice(8, 14).map((sym, idx) => (
          <span key={`i-${sym}`} className="orbit-satellite inner-sat" style={{ '--i': idx, '--total': 6 }}>
            {sym}
          </span>
        ))}
      </div>
      <div className="alive-orb">
        <span className="orb-symbol" key={`${subject}-${symbol}`}>
          {symbol}
        </span>
        <span className="orb-caption">{subject}</span>
      </div>
    </div>
  )
}

function StudyPilotWorkspace() {
  const [sid] = useState(getOrCreateStudentId)
  const [page, setPage] = useState(() => {
    try {
      return new URLSearchParams(window.location.search).get('class') ? 'Progress' : 'Home'
    } catch {
      return 'Home'
    }
  })
  const [playCode, setPlayCode] = useState('')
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
  const [notes, setNotes] = useState(() => {
    try {
      return window.localStorage.getItem('studypilot_notes') || ''
    } catch {
      return ''
    }
  })
  const [uploadedFilename, setUploadedFilename] = useState(() => {
    try {
      return window.localStorage.getItem('studypilot_notes_file') || ''
    } catch {
      return ''
    }
  })
  const [topicsList, setTopicsList] = useState([])
  const [lesson, setLesson] = useState('')
  const [topicPack, setTopicPack] = useState(null)
  const [packStatus, setPackStatus] = useState('idle') // idle | loading | ready | failed
  const EMPTY_BUILD = {
    active: false,
    stage: '',
    label: '',
    facts: [],
    sources: [],
    videos: [],
    researchDone: false,
    step: 0,
    total: 0,
    sectionLabel: '',
    warnings: [],
    sectionsReady: 0,
    cached: false,
  }
  const [build, setBuild] = useState(EMPTY_BUILD)
  const [launchOpen, setLaunchOpen] = useState(false)
  const launchOpenRef = useRef(false)
  launchOpenRef.current = launchOpen
  const [readyToast, setReadyToast] = useState('')
  const [launchQuoteIdx, setLaunchQuoteIdx] = useState(0)
  const [lessonLength, setLessonLength] = useState('full')
  const abortRef = useRef(null)
  const [exploreResult, setExploreResult] = useState(null)
  const [sources, setSources] = useState([])
  const [videos, setVideos] = useState([])
  const [chat, setChat] = useState([])
  const [question, setQuestion] = useState('')
  const [progress, setProgress] = useState([])
  const [xp, setXp] = useState(() => {
    try {
      return Number(window.localStorage.getItem('studypilot_xp') || 0)
    } catch {
      return 0
    }
  })
  const [xpToasts, setXpToasts] = useState([])
  const [streak] = useState(() => updateDailyStreak())
  const [theme, setTheme] = useState(() => {
    try {
      return window.localStorage.getItem('studypilot_theme') || 'light'
    } catch {
      return 'light'
    }
  })
  const [exploreTab, setExploreTab] = useState('lesson')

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

  const [busy, setBusy] = useState(false)
  const [busyLabel, setBusyLabel] = useState('')
  const [errorMsg, setErrorMsg] = useState('')

  const inputRef = useRef(null)

  const activeQuote = SCHOLAR_QUOTES[quoteIdx % SCHOLAR_QUOTES.length]

  useEffect(() => {
    return () => {
      if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel()
      }
    }
  }, [])

  function addXp(pts, reason = '') {
    const points = Math.round(Number(pts) || 0)
    if (!points) return
    setXp((prev) => {
      const next = prev + points
      try {
        window.localStorage.setItem('studypilot_xp', String(next))
      } catch {
        /* private mode */
      }
      if (Math.floor(next / LEVEL_XP) > Math.floor(prev / LEVEL_XP)) {
        try {
          confetti({ particleCount: 90, spread: 70, origin: { y: 0.3 }, zIndex: 2000 })
        } catch {
          /* decoration */
        }
      }
      return next
    })
    const id = Date.now() + Math.random()
    setXpToasts((t) => [...t.slice(-3), { id, text: `+${points} XP${reason ? ` · ${reason}` : ''}` }])
    setTimeout(() => setXpToasts((t) => t.filter((x) => x.id !== id)), 2200)
  }

  useEffect(() => {
    try {
      window.localStorage.setItem('studypilot_notes', notes.slice(0, 400000))
      window.localStorage.setItem('studypilot_notes_file', notes ? uploadedFilename : '')
    } catch {
      /* storage full: notes still work for this visit */
    }
  }, [notes, uploadedFilename])

  useEffect(() => {
    try {
      window.localStorage.setItem('studypilot_theme', theme)
    } catch {
      /* private mode */
    }
    document.documentElement.dataset.theme = theme
  }, [theme])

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

  const [pdfProgress, setPdfProgress] = useState(null) // null = idle, 0-100 while making the PDF
  const [pdfError, setPdfError] = useState('')

  async function handleDownloadPdf() {
    if (pdfProgress !== null || !currentLessonText) return
    setPdfError('')
    setPdfProgress(0)
    const title = currentTopicTitle || 'Lesson'
    const safeName = `${title.replace(/[^\w\- ]+/g, '').trim().replace(/\s+/g, '-') || 'lesson'}-StudyPilot.pdf`
    try {
      // The server makes the PDF in a second or two (phones are far too slow to build it themselves).
      const res = await fetch(`${API_BASE}/api/lesson-pdf`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Student-Token': getOrCreateStudentToken(sid), 'X-Student-Id': sid },
        body: JSON.stringify({
          title,
          subtitle: `StudyPilot lesson notes · ${subject} (${educationLevel}) · ${new Date().toLocaleDateString()}`,
          markdown: currentLessonText,
          sources: activeSources.slice(0, 15).map((s) => ({ title: s.title || s.source || '', url: s.url || '' })),
          videos: activeVideos.slice(0, 10).map((v) => ({ title: v.title || '', channel: v.channel || '', url: v.url || '' })),
        }),
      })
      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        throw new Error(data.detail || `server said ${res.status}`)
      }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = safeName
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 60000)
      addXp?.(5, 'Saved a lesson as PDF')
    } catch (err) {
      // Show why (phones have no console), and let the student choose the browser's print-to-PDF instead.
      console.warn('[StudyPilot] PDF download failed:', err)
      setPdfError(String(err?.message || err || 'unknown error').slice(0, 160))
    } finally {
      setPdfProgress(null)
    }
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

  // NOTE: the topic fact used to be fetched on every pause while typing, which burned
  // Groq quota before the lesson even started. It is now fetched once in startTopicDirect.

  async function run(fn, label = 'Working…') {
    setBusy(true)
    setBusyLabel(label)
    setErrorMsg('')
    try {
      return await fn()
    } catch (err) {
      const msg = err?.message || 'We couldn’t reach the server. Check your internet and try again.'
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

  function openSavedLesson(saved) {
    if (!saved) return
    abortRef.current?.abort()
    const t = saved.topic
    const text = saved.text || ''
    setTopic(t)
    setTopicQuery(t)
    if (saved.subject) setSubject(saved.subject)
    setThreeLevelsData(null)
    setTopicPack(null)
    setLesson(text)
    setSources(saved.sources || [])
    setVideos(saved.videos || [])
    setExploreResult({ topic: t, explanation: text, sources: saved.sources || [], videos: saved.videos || [] })
    setBuild({ ...EMPTY_BUILD, stage: 'done', label: 'Lesson ready' })
    setLaunchOpen(false)
    setExploreTab('lesson')
    setChat([])
    setErrorMsg('')
    hydrateSolvedQuestionsFor(t)
    setPage('Explore')
    window.scrollTo({ top: 0 })
  }

  useEffect(() => {
    const pending = readPendingLesson()
    if (!pending) return
    let gone = false
    fetch(`${API_BASE}/api/lesson-jobs/${pending.jobId}?after=0&wait=0`, { headers: { 'X-Student-Id': sid }, cache: 'no-store' })
      .then((r) => {
        if (gone) return
        if (r.status === 404) {
          clearPendingLesson(pending.jobId)
          return
        }
        if (r.ok) startTopicDirect(pending.topic, pending.subject || subject, 'Explore', '', { resumeJobId: pending.jobId })
      })
      .catch(() => null) // offline: try again next time the app opens
    return () => {
      gone = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const base = 'StudyPilot'
    const writing = build.active && build.stage !== 'done'
    const set = () => {
      if (writing) document.title = `⏳ Writing: ${topic || 'your lesson'}`
      else if (build.stage === 'done' && document.visibilityState === 'hidden') document.title = '✅ Your lesson is ready'
      else document.title = base
    }
    set()
    const onVis = () => {
      if (document.visibilityState === 'visible') document.title = writing ? `⏳ Writing: ${topic || 'your lesson'}` : base
    }
    document.addEventListener('visibilitychange', onVis)
    return () => document.removeEventListener('visibilitychange', onVis)
  }, [build.active, build.stage, topic])

  async function startTopicDirect(
    targetTopic,
    targetSubject = subject,
    nextPage = 'Explore',
    extraInstruction = '',
    options = {}
  ) {
    const clean = cleanTopicTitle(targetTopic)
    if (!clean) {
      setErrorMsg('Type a topic first.')
      inputRef.current?.focus()
      return
    }

    if (typeof navigator !== 'undefined' && navigator.onLine === false && !options.force) {
      const saved = findOfflineLesson(clean)
      if (saved) {
        openSavedLesson(saved)
        return
      }
      setErrorMsg(`You're offline. "${clean}" isn't saved on this phone yet. Connect to data to get it, or open one of your saved lessons below.`)
      return
    }

    let effectiveSubject = inferSubjectFromTopic(clean, targetSubject || subject)
    setSubject(effectiveSubject)
    setTopic(clean)
    setTopicQuery(clean)
    setThreeLevelsData(null)
    setTopicPack(null)

    // Stop any lesson that is still being built for a previous topic.
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller

    setLesson('')
    setSources([])
    setVideos([])
    setTopicFact('')
    setExploreResult({ topic: clean, explanation: '', sources: [], videos: [] })
    setBuild({ ...EMPTY_BUILD, active: true, stage: 'research', label: 'Starting…' })
    setLaunchQuoteIdx(Math.floor(Math.random() * SCHOLAR_QUOTES.length))
    setLaunchOpen(true)
    setExploreTab('lesson')
    setChat([])
    hydrateSolvedQuestionsFor(clean)
    setPage(nextPage)

    await run(async () => {
      let resolvedTopic = clean
      let text = ''
      let streamError = null
      let gotSources = []
      let gotVideos = []

      try {
        await lessonJobRequest(
          {
            topic: clean,
            subject: effectiveSubject,
            education_level: educationLevel,
            level,
            teaching_style: teachingStyle,
            learner_context: buildTeacherPromptContext(extraInstruction),
            student_id: sid,
            length: lessonLength,
            notes,
            force: Boolean(options.force),
          },
          sid,
          (ev) => {
            if (controller.signal.aborted) return
            switch (ev.type) {
              case 'stage':
                setBuild((b) => ({ ...b, stage: ev.stage, label: ev.label }))
                break
              case 'topic':
                resolvedTopic = cleanTopicTitle(ev.topic || clean)
                if (ev.subject && ev.subject !== 'General') {
                  // the server worked out the real subject (e.g. "Newton-Raphson" -> Mathematics)
                  effectiveSubject = ev.subject
                  setSubject(ev.subject)
                }
                setTopic(resolvedTopic)
                setTopicQuery(resolvedTopic)
                setExploreResult((prev) => ({ ...(prev || {}), topic: resolvedTopic }))
                break
              case 'research': {
                const src = Array.isArray(ev.sources) ? ev.sources : []
                const vids = Array.isArray(ev.videos) ? ev.videos : []
                gotSources = src
                gotVideos = vids
                setSources(src)
                setVideos(vids)
                setExploreResult((prev) => ({ ...(prev || {}), sources: src, videos: vids }))
                setBuild((b) => ({ ...b, sources: src, videos: vids, researchDone: true }))
                break
              }
              case 'facts': {
                const facts = Array.isArray(ev.facts) ? ev.facts : []
                setBuild((b) => ({ ...b, facts }))
                if (facts[0]) setTopicFact(facts.slice(0, 2).map((f) => f.fact).join(' '))
                break
              }
              case 'progress':
                setBuild((b) => ({ ...b, step: ev.step, total: ev.total, sectionLabel: ev.label }))
                break
              case 'cached':
                setBuild((b) => ({ ...b, cached: true }))
                break
              case 'section':
                setBuild((b) => ({ ...b, sectionsReady: b.sectionsReady + 1 }))
                text = text ? `${text}\n\n${ev.markdown}` : ev.markdown
                setLesson(normalizeMathSource(text))
                setExploreResult((prev) => ({ ...(prev || {}), explanation: normalizeMathSource(text) }))
                break
              case 'warning':
                if (ev.debug) console.warn('[StudyPilot] section problem:', ev.debug)
                setBuild((b) => ({ ...b, warnings: [...b.warnings, ev.section || ev.detail] }))
                break
              case 'error':
                if (ev.debug) console.warn('[StudyPilot] lesson problem:', ev.debug)
                streamError = ev.detail
                break
              default:
                break
            }
          },
          controller.signal,
          options.resumeJobId || ''
        )
      } catch (err) {
        if (err?.name === 'AbortError') return
        throw err
      }
      if (controller.signal.aborted) return
      if (streamError) {
        setBuild((b) => ({ ...b, active: false }))
        setLaunchOpen(false)
        throw new Error(streamError)
      }
      setBuild((b) => ({ ...b, stage: 'done', label: 'Lesson ready' }))
      if (!launchOpenRef.current) setReadyToast(resolvedTopic)
      notifyLessonReady(resolvedTopic)

      // keep a copy on the phone so it opens later with no data
      try {
        saveOfflineLesson({ topic: resolvedTopic, subject: effectiveSubject, text: normalizeMathSource(text), sources: gotSources, videos: gotVideos })
      } catch {
        /* storage full or blocked: not a problem */
      }

      if (isDataSaver()) {
        setPackStatus('failed')
      } else {

      // Fetch the supplementary AI content in the background, ONE AFTER ANOTHER.
      // Running these at the same time as each other used to blow Groq's per-minute token limit.
      setPackStatus('loading')
      ;(async () => {
        try {
          const res = await request(
            '/api/topic-pack',
            json({ topic: resolvedTopic, subject: effectiveSubject, education_level: educationLevel, notes }),
            sid
          )
          const hasContent = res?.pack && Object.keys(res.pack).some((k) => !['topic', 'verified'].includes(k))
          if (hasContent) setTopicPack({ ...res.pack, topic: resolvedTopic })
          setPackStatus(hasContent ? 'ready' : 'failed')
        } catch {
          setPackStatus('failed')
        }
        try {
          const res = await request(
            '/api/three-levels',
            json({ topic: resolvedTopic, subject: effectiveSubject, education_level: educationLevel, notes }),
            sid
          )
          if (res?.levels) setThreeLevelsData(res.levels)
        } catch {
          /* keep defaults */
        }
      })()
      }

      Promise.all([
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
    }, `Writing your lesson on "${clean}"…`)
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
        ? `Correct! ${practiceItem.explain || ''}`
        : `Not quite. ${practiceItem.misconceptionDetail} ${practiceItem.explain || ''}`,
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
    }, 'Reading your explanation…')
  }

  async function handleSubmitTransfer(idx) {
    setTransferChoice(idx)
    const isCorrect = idx === blueprintPack.transferQuestion.correct
    setTransferFeedback({
      isCorrect,
      text: isCorrect
        ? `Nice, you got it! ${blueprintPack.transferQuestion.explain}`
        : `Not quite: ${blueprintPack.transferQuestion.misconceptionDetail}`,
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
    }, 'Finding the topics in your notes…')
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
    }, `Reading ${file.name}…`)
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
          history: nextHistory.map((m) => ({ role: m.role, content: m.content })),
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
    }, 'Thinking…')
  }

  async function handleSnapPhoto(dataUrl, preview) {
    if (busy) return
    const note = String(question || '').trim()
    const userMsg = { role: 'user', content: note ? `📷 Photo of a question. ${note}` : '📷 Photo of a question', image: preview }
    const base = [...chat, userMsg]
    setChat(base)
    setQuestion('')
    setPage('Tutor')
    await run(async () => {
      const d = await request(
        '/api/snap',
        json({ image: dataUrl, media_type: 'image/jpeg', subject, education_level: educationLevel, note }),
        sid
      )
      setChat([
        ...base,
        { role: 'assistant', content: normalizeMathSource(d?.markdown || ''), lessonTopic: d?.readable ? d?.topic || '' : '' },
      ])
      if (d?.readable) addXp(10)
    }, 'Reading your photo…')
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
    }, 'Deleting your data…')
  }

  const currentLessonText = lesson || exploreResult?.explanation || ''
  const apiPost = (path, body) => request(path, json(body), sid)
  const renderLessonMarkdown = (md) => <LessonMarkdown content={md} />
  const openLesson = (name) => {
    const t = String(name || '').trim()
    if (t) startTopicDirect(t, inferSubjectFromTopic(t, subject), 'Explore')
  }
  const myTopics = Array.from(
    new Set([topic, ...(studentModel.progress || progress || []).map((p) => p.topic)].filter((t) => t && !/^Topic Lesson$/.test(t)))
  ).slice(0, 12)
  const myWeakTopics = Array.from(
    new Set([
      ...(studentModel.misconceptions || []).map((m) => m.topic),
      ...loadJSON('studypilot_exams', []).flatMap((e) => e.weak || []),
      ...(studentModel.progress || []).filter((p) => Number(p.score ?? 0) < 45).map((p) => p.topic),
    ].filter(Boolean))
  ).slice(0, 8)
  const labSim = useMemo(() => pickSimulation(topic || exploreResult?.topic || '', subject), [topic, exploreResult?.topic, subject])
  const currentTopicTitle = cleanTopicTitle(exploreResult?.topic || topic || 'Topic Lesson')
  const tutorActionsLatest = {
    explainSection: (title) =>
      handleSendChat(
        null,
        `Explain the "${title}" part of my ${currentTopicTitle} lesson again in much simpler words, as if I am seeing it for the first time. ` +
          'Use one small example with real numbers (or real sentences/code if it is not maths), explain every symbol or term in plain words, ' +
          'show every step without skipping, then ask me ONE quick question to check that I understood.'
      ),
    explainFormula: (expr) =>
      handleSendChat(
        null,
        `Explain this formula from my ${currentTopicTitle} lesson symbol by symbol in plain words: $$${expr}$$ ` +
          'Tell me what each symbol means, read the whole formula out as a normal sentence, then plug in simple numbers and calculate it step by step.'
      ),
  }
  const tutorActionsRef = useRef(tutorActionsLatest)
  tutorActionsRef.current = tutorActionsLatest
  // A stable object: lesson text is not re-processed every time the page re-renders.
  const tutorActions = useMemo(
    () => ({
      explainSection: (title) => tutorActionsRef.current.explainSection(title),
      explainFormula: (expr) => tutorActionsRef.current.explainFormula(expr),
    }),
    []
  )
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
    <div className={`app-shell theme-${theme} ${busy ? 'is-pulsing' : ''}`}>
      <div className="ambient-glow glow-a" aria-hidden="true" />
      <div className="ambient-glow glow-b" aria-hidden="true" />

      <FeedbackButton apiPost={apiPost} sid={sid} page={page} topic={topic} educationLevel={educationLevel} />

      <header className="top-bar no-print">
        <div className="brand-block" onClick={() => setPage('Home')}>
          <BrandMark />
          <div>
            <div className="brand-title">StudyPilot</div>
            <div className="brand-sub">Learn it properly, one step at a time</div>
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
              {NAV_LABELS[tab] || tab}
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
          <span className="streak-pill" title="Days in a row you studied">🔥 {streak}</span>
          <div className="xp-pill" title={`${LEVEL_XP - (xp % LEVEL_XP)} XP to the next level`}>
            <span className="xp-level">
              Lv {Math.floor(xp / LEVEL_XP) + 1} · {LEVEL_NAMES[Math.min(LEVEL_NAMES.length - 1, Math.floor(xp / LEVEL_XP))]}
            </span>
            <span className="xp-track">
              <span className="xp-fill" style={{ width: `${((xp % LEVEL_XP) / LEVEL_XP) * 100}%` }} />
            </span>
            <span className="xp-num">{xp} XP</span>
          </div>
          <button
            type="button"
            className="theme-toggle"
            onClick={() => setTheme((t) => (t === 'light' ? 'dark' : 'light'))}
            title="Switch light / dark mode"
            aria-label="Switch light or dark mode"
          >
            {theme === 'light' ? '🌙' : '☀️'}
          </button>
        </div>
      </header>

      <div className="xp-toasts no-print" aria-live="polite">
        {xpToasts.map((t) => (
          <div key={t.id} className="xp-toast">
            {t.text}
          </div>
        ))}
      </div>


      {errorMsg && (
        <div className="banner-error no-print" role="alert">
          <span>{errorMsg}</span>
          <button type="button" className="banner-action" onClick={() => setErrorMsg('')}>
            Dismiss
          </button>
        </div>
      )}

      {busy && !build.active && (
        <div className="banner-status no-print" aria-live="polite">
          <span className="spinner-dot" />
          <span>{busyLabel || 'Working…'}</span>
        </div>
      )}

      <OfflineBanner />
      {readyToast && (
        <div className="ready-toast no-print" role="status">
          <span className="ready-toast-text">
            ✅ Your lesson on <strong>{readyToast}</strong> is ready.
          </span>
          <button
            type="button"
            className="primary-btn"
            onClick={() => {
              setReadyToast('')
              setExploreTab('lesson')
              setPage('Explore')
              window.scrollTo({ top: 0 })
            }}
          >
            Read it
          </button>
          <button type="button" className="ready-toast-x" aria-label="Close" onClick={() => setReadyToast('')}>
            ×
          </button>
        </div>
      )}
      {playCode && (
        <ChallengePlay
          apiBase={API_BASE}
          studentId={sid}
          code={playCode}
          renderText={renderInlineMarkdown}
          onClose={() => {
            setPlayCode('')
            addXp(15)
          }}
        />
      )}
      <main className="main-content">
        <KeepAlive active={page === 'Home'} render={() => (
          <>
          <section className="home-panel">
            <div className="hero-card">
              <div className="hero-layout">
                <div className="hero-copy">
                  <span className="eyebrow">Hi there 👋</span>
                  <h1>What are we learning today?</h1>
                  <p>
                    Type any topic from class, from WAEC or JAMB, or from your course outline. You’ll get
                    plain explanations, lots of worked examples and good videos, all in one place.
                  </p>
                </div>

                <AliveOrb />
              </div>

              <ExamCountdown onOpen={() => setPage('Exam & Planner')} />

              <form className="search-form" onSubmit={handleFirstPageTopicSubmit}>
                <input
                  ref={inputRef}
                  type="text"
                  className="topic-input"
                  placeholder="e.g. Quadratic equations, Photosynthesis, Concord, Supply and demand"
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
                  <option value="General">Any subject (we'll figure it out)</option>
                  {Array.from(new Set([...SUBJECT_CHOICES, subject].filter((x) => x && x !== 'General'))).map((x) => (
                    <option key={x} value={x}>
                      {x}
                    </option>
                  ))}
                </select>
                <button type="submit" className="primary-btn" disabled={busy}>
                  Teach me
                </button>
              </form>

              <div className="snap-strip">
                <SnapButton onPhoto={handleSnapPhoto} disabled={busy} label="📷 Snap a question" className="secondary-btn snap-btn" />
                <span>Stuck on a question from your textbook or a past paper? Take a photo and I'll solve it with you, step by step.</span>
              </div>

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
                  See all courses →
                </button>
              </div>

              <InstallAppButton />

              <div className="quote-strip">
                <div>
                  <span className="quote-label">A thought for today</span>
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
                  Another one
                </button>
              </div>

              {topicFact && (
                <div className="topic-fact">
                  <strong>Did you know? ({cleanTopicTitle(topicQuery || topic)}):</strong>{' '}
                  {renderInlineMarkdown(topicFact)}
                </div>
              )}

              {(weakSpots.length > 0 || (studentModel.misconceptions || []).length > 0) && (
                <div className="weak-spot-strip">
                  <div>
                    <strong>Things to fix:</strong>{' '}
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
                        `I keep getting these wrong: ${[
                          ...(studentModel.misconceptions || []).map((m) => m.tag),
                          ...weakSpots,
                        ].join(', ')}. Please explain them again with simple examples.`
                      )
                    }
                  >
                    Help me fix them
                  </button>
                </div>
              )}
            </div>

            <SavedLessons onOpen={openSavedLesson} />
            <ReminderCard />

            <div className="two-col-grid">
              <div className="surface-card notes-box">
                <div className="card-head">
                  <h2>Got lecture notes?</h2>
                  <p>
                    Upload your slides or PDF, or paste your notes. We’ll pull out the topics so you can study
                    them one by one.
                  </p>
                </div>
                <textarea
                  className="notes-textarea"
                  rows={6}
                  placeholder="Paste your notes here…"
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
                    Find the topics
                  </button>
                  <label className="secondary-btn upload-btn">
                    Upload a file
                    <input type="file" hidden onChange={handleFileUpload} />
                  </label>
                </div>
              </div>

              <div className="surface-card prefs-box">
                <div className="card-head">
                  <h2>How you like to learn</h2>
                  <p>Set your class level and how much detail you want.</p>
                </div>

                <div className="field-group">
                  <label htmlFor="edu-level">Your level</label>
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
                  <label htmlFor="detail-level">How much detail</label>
                  <select
                    id="detail-level"
                    value={level}
                    onChange={(e) => setLevel(e.target.value)}
                  >
                    <option value="Very detailed, Socratic step-by-step teacher walkthrough with multiple worked examples and full solution breakdowns">
                      Full detail, every step shown
                    </option>
                    <option value="Foundational teacher walkthrough starting from everyday intuition and examples">
                      Start from the basics
                    </option>
                    <option value="Exam-focused step-by-step mastery with edge-case examples">
                      Exam focus, tricky questions
                    </option>
                  </select>
                </div>

                <div className="field-group">
                  <label htmlFor="lesson-length">Lesson length</label>
                  <select
                    id="lesson-length"
                    value={lessonLength}
                    onChange={(e) => setLessonLength(e.target.value)}
                  >
                    <option value="full">Full notes (about 15–20 pages, 6 worked examples)</option>
                    <option value="standard">Shorter notes (about 6–8 pages, faster)</option>
                  </select>
                </div>

                <div className="field-group">
                  <label>Homework help</label>
                  <button
                    type="button"
                    className={homeworkMode ? 'primary-btn' : 'secondary-btn'}
                    onClick={() => setHomeworkMode((p) => !p)}
                  >
                    {homeworkMode
                      ? 'Give me hints first, not the answer'
                      : 'Show me the full solution'}
                  </button>
                </div>
              </div>
            </div>
          </section>
          </>
        )} />

        <KeepAlive active={page === 'Curriculum'} render={() => (
          <>
          <section className="curriculum-panel surface-card">
            <div className="panel-top">
              <div>
                <span className="eyebrow">Courses</span>
                <h2>Pick a course</h2>
              </div>
              <button type="button" className="secondary-btn" onClick={() => setPage('Home')}>
                ← Back to Home
              </button>
            </div>

            <div className="search-form" style={{ marginBottom: '14px' }}>
              <input
                type="text"
                className="topic-input"
                placeholder="Search by course code or topic, e.g. MTH 101, CSC 201, Calculus"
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
                Clear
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
                    Start this course
                  </button>
                </div>
              ))}
            </div>
          </section>
          </>
        )} />

        <KeepAlive active={page === 'Explore'} render={() => (
          <>
          <TutorActions.Provider value={tutorActions}>
          <section className="explore-panel surface-card printable-lesson">
            <div className="explore-header no-print">
              <button type="button" className="secondary-btn" onClick={() => setPage('Home')}>
                ← Back to Home
              </button>
              <div className="explore-title-group">
                <span className="eyebrow">
                  {subject} · your score {masteryScore}%{masteryUnlocked ? ' ✓' : ' (aim for 75%)'}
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
                  onClick={() => {
                    setFlashcardsOpen((prev) => !prev)
                    setExploreTab('practice')
                  }}
                  disabled={!currentLessonText}
                >
                  {flashcardsOpen ? 'Hide Cards' : 'Flashcards'}
                </button>
                <button
                  type="button"
                  className="secondary-btn"
                  onClick={handleDownloadPdf}
                  disabled={!currentLessonText || pdfProgress !== null}
                >
                  {pdfProgress !== null ? 'Preparing PDF…' : 'Download PDF'}
                </button>
                <ChallengeMaker
                  apiBase={API_BASE}
                  studentId={sid}
                  topic={currentTopicTitle}
                  subject={subject}
                  educationLevel={educationLevel}
                  onOpen={setPlayCode}
                  disabled={!currentLessonText || busy}
                />
                {pdfError && (
                  <div className="pdf-error" role="alert">
                    <span>
                      We couldn’t make the PDF on this device. <small>({pdfError})</small>
                    </span>
                    <button type="button" className="secondary-btn" onClick={handleDownloadPdf}>
                      Try again
                    </button>
                    <button
                      type="button"
                      className="secondary-btn"
                      onClick={() => {
                        setPdfError('')
                        setExploreTab('lesson')
                        setTimeout(() => window.print(), 350)
                      }}
                    >
                      Use print instead
                    </button>
                  </div>
                )}
                <select
                  className="lang-select"
                  value=""
                  disabled={!currentLessonText || busy}
                  aria-label="Explain this topic in another language"
                  onChange={(e) => {
                    const lang = e.target.value
                    if (!lang) return
                    handleSendChat(
                      null,
                      `Explain ${currentTopicTitle} to me in ${lang}, in simple everyday words, with one small worked example. ` +
                        `Keep maths symbols and technical terms in English where needed, but explain them in ${lang}. ` +
                        'End with one short question to check that I understood.'
                    )
                  }}
                >
                  <option value="">Explain in…</option>
                  <option value="Nigerian Pidgin English">Pidgin</option>
                  <option value="Yoruba">Yorùbá</option>
                  <option value="Hausa">Hausa</option>
                  <option value="Igbo">Igbo</option>
                  <option value="very simple English, as if I were 12 years old">Very simple English</option>
                </select>
                <button type="button" className="primary-btn" onClick={() => setPage('Tutor')}>
                  Ask the tutor
                </button>
              </div>
            </div>

            <div className="print-header">
              <h1>{currentTopicTitle}</h1>
              <p>
                StudyPilot lesson notes • {subject} ({educationLevel})
              </p>
            </div>

            {topicFact && (
              <div className="topic-fact no-print" style={{ marginBottom: '16px' }}>
                <strong>Did you know? ({currentTopicTitle}):</strong>{' '}
                {renderInlineMarkdown(topicFact)}
              </div>
            )}

            {build.active && launchOpen && (
              <LessonLaunchModal
                build={build}
                topic={currentTopicTitle}
                quote={SCHOLAR_QUOTES[launchQuoteIdx % SCHOLAR_QUOTES.length]}
                onStart={() => setLaunchOpen(false)}
                onClose={() => setLaunchOpen(false)}
                studentId={sid}
              />
            )}

            {build.active && !launchOpen && build.stage !== 'done' && (
              <button type="button" className="build-mini no-print" onClick={() => setLaunchOpen(true)}>
                <span className="typing-dots" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
                Writing {build.sectionLabel || 'your lesson'} ({Math.min(build.step, build.total)}/{build.total || '…'}) —
                show progress
              </button>
            )}

            {build.cached && build.stage === 'done' && (
              <div className="library-strip no-print">
                This lesson was already in our library, so it opened straight away.
                <button
                  type="button"
                  className="banner-action"
                  disabled={busy}
                  onClick={() => startTopicDirect(currentTopicTitle, subject, 'Explore', '', { force: true })}
                >
                  Write a new version
                </button>
              </div>
            )}

            {currentLessonText ? (
              <>
                <div className="explore-tabs no-print" role="tablist">
                  {[
                    ['lesson', '📖 Lesson'],
                    ['games', '🎮 Games'],
                    ['lab', labSim ? '🧪 Simulation lab' : '🧪 Visual lab'],
                    ['media', `🎥 Videos & sources${activeVideos.length + activeSources.length ? ` (${activeVideos.length + activeSources.length})` : ''}`],
                    ['practice', '✍️ Practice & check'],
                  ].map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      role="tab"
                      aria-selected={exploreTab === id}
                      className={`explore-tab ${exploreTab === id ? 'active' : ''}`}
                      onClick={() => setExploreTab(id)}
                    >
                      {label}
                    </button>
                  ))}
                </div>

                {exploreTab === 'lesson' && (
                  <div className="reader-layout">
                    <LessonToc content={currentLessonText} building={build.active && build.stage !== 'done'} />
                    <div className="reader-main">
                {cramMode ? (
                  <div className="example-card">
                    <span className="eyebrow">Last-minute revision</span>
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
                  <>
                    <LessonMarkdown content={currentLessonText} />
                    {build.active && build.stage !== 'done' && (
                      <div className="writing-indicator no-print">
                        <span className="typing-dots">
                          <i />
                          <i />
                          <i />
                        </span>
                        Writing {build.sectionLabel || 'the next section'}…
                      </div>
                    )}
                  </>
                )}

                    </div>
                  </div>
                )}

                {exploreTab === 'games' && (
                  <div className="worked-examples-box no-print">
                    <GameHub
                      topic={currentTopicTitle}
                      subject={subject}
                      educationLevel={educationLevel}
                      apiPost={(path, body) => request(path, json(body), sid)}
                      onXp={addXp}
                    />
                  </div>
                )}

                {exploreTab === 'lab' &&
                  (labSim ? (
                    <div className="worked-examples-box no-print">
                      <div className="sim-head">
                        <span className="eyebrow">Try it yourself</span>
                        <h3>{labSim.title}</h3>
                      </div>
                      <labSim.Component />
                    </div>
                  ) : (
                <div className="worked-examples-box no-print">
                  <TopicVisualExplorer
                    topicName={currentTopicTitle}
                    subjectName={subject}
                    onAskAboutStage={(prompt) => handleSendChat(null, prompt)}
                  />
                </div>
                  ))}

                {exploreTab === 'media' && (
                  <>
                <div className="worked-examples-box no-print">
                  <div className="worked-head">
                    <div>
                      <span className="eyebrow">Videos worth watching</span>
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
                            {embedId && <LiteYouTube id={embedId} title={vid.title || currentTopicTitle} />}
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
                                Watch on YouTube ↗
                              </a>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  ) : (
                    <p className="muted-copy">
                      No video results were returned for this search yet. Try clicking "Ask the tutor" to
                      walk through examples step by step.
                    </p>
                  )}
                </div>

                {activeSources.length > 0 && (
                  <div className="worked-examples-box no-print">
                    <div className="worked-head">
                      <div>
                        <span className="eyebrow">Where this lesson came from</span>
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
                          <p>{src.snippet || src.summary || 'Read the full page.'}</p>
                          <span className="chip-btn" style={{ alignSelf: 'flex-start' }}>
                            Open ↗
                          </span>
                        </a>
                      ))}
                    </div>
                  </div>
                )}
                  </>
                )}

                {exploreTab === 'practice' && (
                  <>
                {packFor?.workedExamples?.length ? (
                <div className="worked-examples-box no-print">
                  <div className="worked-head">
                    <div>
                      <span className="eyebrow">Step by step</span>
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
                      {teacherPaceMode ? 'Show All Steps' : 'One step at a time'}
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
                                `Break down Step ${sIdx + 1} of "${selectedExample.title}" again, slower, with a simple example.`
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
                        <strong>What to remember:</strong> {renderInlineMarkdown(selectedExample.takeaway)}
                      </div>
                    )}
                  </div>
                </div>
                ) : (
                  <div className="worked-examples-box no-print">
                    <p className="muted-copy">
                      {packStatus === 'loading'
                        ? 'Getting the worked examples ready…'
                        : 'We couldn’t load extra examples just now. The lesson above already has worked examples, or use "Ask the tutor" for more.'}
                    </p>
                  </div>
                )}


                <div className="worked-examples-box no-print">
                  <div className="example-card">
                    <span className="eyebrow">Quick check</span>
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
                        <strong>Done:</strong> {diagScore} / {blueprintPack.diagnostic.length}{' '}
                        baseline checks passed.
                      </div>
                    )}
                  </div>
                </div>

                <div className="worked-examples-box no-print">
                  <div className="example-card">
                    <span className="eyebrow">Explain it three ways</span>
                    <div className="worked-head">
                      <h4>Switch Explanation Lens for {currentTopicTitle}</h4>
                      <div className="example-tabs">
                        {[
                          { id: 'analogy', label: 'Everyday Analogy' },
                          { id: 'formal', label: 'Formal Definition' },
                          { id: 'worked_example', label: 'Worked example' },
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
                        Flashcard ({(cardIdx % flashcards.length) + 1} / {flashcards.length})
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
                    <span className="eyebrow">Practice</span>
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
                        Check my answer
                      </button>
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={handleRequestHint}
                        disabled={hintLevel >= 4}
                      >
                        {hintLevel === 0
                          ? 'Give me a hint'
                          : hintLevel < 4
                          ? `Another hint (${hintLevel}/4)`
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
                    <span className="eyebrow">Teach it back</span>
                    <h4>Teach {currentTopicTitle} back in your own words</h4>
                    <form onSubmit={handleSubmitTeachBack}>
                      <textarea
                        className="notes-textarea"
                        rows={3}
                        placeholder={`Explain ${currentTopicTitle} in your own words, like you’re teaching a friend…`}
                        value={teachBackInput}
                        onChange={(e) => setTeachBackInput(e.target.value)}
                      />
                      <div className="notes-actions">
                        <button type="submit" className="primary-btn" disabled={!teachBackInput.trim() || busy}>
                          How did I do?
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
                    <span className="eyebrow">Try a new situation</span>
                    <h4>{renderInlineMarkdown(blueprintPack.transferQuestion.prompt)}</h4>
                    <div className="sandbox-controls">
                      <label>How sure are you? (1–5): <strong>{transferConfidence}/5</strong></label>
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
                            `Give me another example on ${currentTopicTitle} and solve it step by step.`
                          )
                        }
                      >
                        {masteryUnlocked
                          ? 'You’re ready for the next challenge →'
                          : `Get to 75% to unlock the next challenge (you’re on ${masteryScore}%)`}
                      </button>
                    </div>
                  </div>
                </div>

                {checkPromptOpen && (
                  <div className="worked-examples-box no-print">
                    <div className="example-card">
                      <span className="eyebrow">Check-in</span>
                      <h4>How is {currentTopicTitle} feeling so far?</h4>
                      <div className="lesson-toolbar-actions">
                        <button
                          type="button"
                          className="secondary-btn"
                          onClick={() =>
                            handleSendChat(
                              null,
                              `Ask me one question on ${currentTopicTitle} to test me, then show me a new example.`
                            )
                          }
                        >
                          Ask me a question first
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
                                    style={{ color: isRight ? '#e0b44c' : '#ffb3be' }}
                                  >
                                    {isRight ? 'Nice work! ' : 'Step check: '}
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

                  </>
                )}
              </>
            ) : build.active ? null : (
              <div className="empty-state">
                <p>No lesson open yet. Type a topic on Home, or pick a course.</p>
              </div>
            )}
          </section>
          </TutorActions.Provider>
          </>
        )} />

        <KeepAlive active={page === 'Concept Map'} render={() => (
          <>
          <ConceptMapView
            apiPost={apiPost}
            topic={topic || exploreResult?.topic || ''}
            subject={subject}
            educationLevel={educationLevel}
            progress={studentModel.progress || progress}
            onStartLesson={openLesson}
          />
          </>
        )} />

        <KeepAlive active={page === 'Exam & Planner'} render={() => (
          <>
          <ExamStudio
            apiPost={apiPost}
            subject={subject}
            educationLevel={educationLevel}
            defaultTopics={myTopics}
            weakTopics={myWeakTopics}
            renderText={renderInlineMarkdown}
            renderMarkdown={renderLessonMarkdown}
            onXp={addXp}
            onStartLesson={openLesson}
          />
          </>
        )} />

        <KeepAlive active={page === 'Topics'} render={() => (
          <>
          <MyNotesView
            apiPost={apiPost}
            notes={notes}
            setNotes={setNotes}
            uploadedFilename={uploadedFilename}
            topicsList={topicsList}
            onUpload={handleFileUpload}
            onExtractTopics={handleExtractTopics}
            subject={subject}
            educationLevel={educationLevel}
            onStartLesson={openLesson}
            renderText={renderInlineMarkdown}
            renderMarkdown={renderLessonMarkdown}
            onXp={addXp}
            busy={busy}
          />
          </>
        )} />

        <KeepAlive active={page === 'Tutor'} render={() => (
          <>
          <section className="tutor-panel surface-card">
            <div className="panel-top">
              <div>
                <span className="eyebrow">
                  Tutor · {homeworkMode ? 'hints first' : 'full answers'}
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
                      'Give me a different example on this topic and solve it step by step.'
                    )
                  }
                  disabled={busy}
                >
                  Another example
                </button>
                <button type="button" className="secondary-btn" onClick={() => setPage('Explore')}>
                  Back to the lesson
                </button>
              </div>
            </div>

            <div className="chat-log">
              {chat.length === 0 ? (
                <div className="empty-state">
                  <p>
                    Ask me anything about this topic. If you're stuck on a step, tell me which one and I'll go
                    through it slowly. You can also paste a question from your past paper, take a photo of it with
                    📷, or tap 🎙 and just say it.
                  </p>
                </div>
              ) : (
                chat.map((m, i) => (
                  <div key={i} className={`chat-msg ${m.role}`}>
                    <div className="msg-role">
                      {m.role === 'user' ? 'You' : 'Your tutor'}
                    </div>
                    {m.image && <img className="chat-photo" src={m.image} alt="Your photo" />}
                    <LessonMarkdown content={m.content} />
                    {m.lessonTopic && (
                      <button type="button" className="secondary-btn chat-lesson-btn" onClick={() => openLesson(m.lessonTopic)} disabled={busy}>
                        Teach me the whole topic: {m.lessonTopic} →
                      </button>
                    )}
                  </div>
                ))
              )}
            </div>

            <form className="chat-form" onSubmit={handleSendChat}>
              <input
                type="text"
                className="chat-input"
                placeholder="Ask anything. Stuck on a step? Tell me where."
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    handleSendChat(e)
                  }
                }}
              />
              <VoiceButton disabled={busy} onText={(t, done) => (done ? handleSendChat(null, t) : setQuestion(t))} />
              <SnapButton onPhoto={handleSnapPhoto} disabled={busy} label="📷" className="mic-btn snap-icon-btn" />
              <button type="submit" className="primary-btn" disabled={!question.trim() || busy}>
                Send
              </button>
            </form>
            {busy && busyLabel === 'Reading your photo…' && <p className="snap-wait">Reading your photo… this takes about 10 seconds.</p>}
          </section>
          </>
        )} />

        <KeepAlive active={page === 'Progress'} render={() => (
          <>
          <ProgressDashboard
            apiPost={apiPost}
            sid={sid}
            studentModel={studentModel}
            setStudentModel={setStudentModel}
            progress={studentModel.progress?.length ? studentModel.progress : progress}
            xp={xp}
            streak={streak}
            levelName={`${Math.floor(xp / LEVEL_XP) + 1} · ${LEVEL_NAMES[Math.min(LEVEL_NAMES.length - 1, Math.floor(xp / LEVEL_XP))]}`}
            onStartLesson={openLesson}
            renderText={renderInlineMarkdown}
            onXp={addXp}
            onResolve={async (id) => {
              const res = await request(`/api/resolve-misconception/${encodeURIComponent(sid)}/${id}`, { method: 'POST' }, sid).catch(() => null)
              if (res?.student_model) setStudentModel(res.student_model)
            }}
            onDeleteData={handleResetPrivacyData}
          />
          <ClassPanel apiBase={API_BASE} studentId={sid} xp={xp} streak={streak} onStartLesson={openLesson} />
          </>
        )} />
      </main>
    </div>
  )
}

function GuestChallenge({ code, onDone }) {
  const theme = (() => {
    try {
      return window.localStorage.getItem('studypilot_theme') || 'light'
    } catch {
      return 'light'
    }
  })()
  return (
    <div className={`app-shell theme-${theme} guest-shell`}>
      <ChallengePlay apiBase={API_BASE} studentId={getOrCreateStudentId()} code={code} guest renderText={renderInlineMarkdown} onClose={onDone} />
    </div>
  )
}

export default function App() {
  const [resetKey, setResetKey] = useState(0)
  const [guestCode, setGuestCode] = useState(() => {
    try {
      return (new URLSearchParams(window.location.search).get('challenge') || '').toUpperCase()
    } catch {
      return ''
    }
  })
  if (guestCode) {
    return (
      <GuestChallenge
        code={guestCode}
        onDone={() => {
          window.history.replaceState(null, '', window.location.pathname)
          setGuestCode('')
        }}
      />
    )
  }
  return (
    <AppErrorBoundary
      key={resetKey}
      onReset={() => setResetKey((k) => k + 1)}
    >
      <TrialGate apiBase={API_BASE} studentId={getOrCreateStudentId()}>
        <StudyPilotWorkspace />
      </TrialGate>
    </AppErrorBoundary>
  )
}