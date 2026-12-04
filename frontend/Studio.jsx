import React, { useEffect, useMemo, useRef, useState } from 'react'
import { RescueMode, setMyName } from './Motivation'

/*
 * StudyPilot Studio tabs:
 *   <ExamStudio/>         Exam & Planner: JAMB/WAEC-style CBT, mistake micro-lessons, new-version questions, study plan
 *   <ConceptMapView/>     Concept Map: prerequisites -> topic -> what comes next, coloured by mastery
 *   <MyNotesView/>        My Notes: ask questions answered only from your notes, study pack from notes
 *   <ProgressDashboard/>  Progress: streak calendar, mastery, reviews due, badges, exam history, WhatsApp share
 *   <ExamCountdown/>      Small Home widget for the study plan
 *
 * Shared props: apiPost(path, body) -> Promise<json>; renderText(md) -> inline nodes; renderMarkdown(md) -> block.
 */

/* ---------------- small helpers ---------------- */
export function loadJSON(key, fallback) {
  try {
    const raw = window.localStorage.getItem(key)
    return raw ? JSON.parse(raw) : fallback
  } catch {
    return fallback
  }
}
export function saveJSON(key, value) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* storage full or private mode */
  }
}
const todayISO = () => new Date().toISOString().slice(0, 10)
const fmtTime = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
const norm = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9 ]/g, '').trim()

export function masteryFor(name, progress) {
  const n = norm(name)
  if (!n) return null
  const hit = (progress || []).find((p) => {
    const t = norm(p.topic)
    return t && (t === n || t.includes(n) || n.includes(t))
  })
  return hit ? Math.round(Number(hit.score ?? 0)) : null
}

function shareToWhatsApp(text) {
  window.open(`https://wa.me/?text=${encodeURIComponent(text)}`, '_blank', 'noopener')
}

function Pill({ tone = 'grey', children }) {
  return <span className={`studio-pill tone-${tone}`}>{children}</span>
}

function masteryTone(score) {
  if (score === null || score === undefined) return 'grey'
  return score >= 75 ? 'green' : score >= 45 ? 'amber' : 'red'
}

/* ======================================================================
 * Mini quiz (used for spaced-repetition reviews and notes quizzes)
 * ====================================================================== */
export function MiniQuiz({ questions, renderText, onDone, title = 'Quick quiz' }) {
  const [idx, setIdx] = useState(0)
  const [chosen, setChosen] = useState(null)
  const [score, setScore] = useState(0)
  const [done, setDone] = useState(false)
  const q = questions[idx]

  function choose(i) {
    if (chosen !== null) return
    setChosen(i)
    if (i === q.correct) setScore((s) => s + 1)
  }
  function next() {
    if (idx + 1 >= questions.length) {
      setDone(true)
      onDone?.(score + 0, questions.length)
    } else {
      setIdx((x) => x + 1)
      setChosen(null)
    }
  }
  if (!q) return null
  if (done) {
    return (
      <div className="mini-quiz done">
        <strong>
          {title}: {score} / {questions.length}
        </strong>{' '}
        {score === questions.length ? 'Perfect!' : score >= questions.length * 0.6 ? 'Good work.' : 'Worth another look.'}
      </div>
    )
  }
  return (
    <div className="mini-quiz">
      <div className="mini-quiz-top">
        <span>
          {title} · {idx + 1}/{questions.length}
        </span>
        <span>Score {score}</span>
      </div>
      <p className="mini-quiz-q">{renderText(q.q)}</p>
      <div className="mini-quiz-opts">
        {q.options.map((o, i) => (
          <button
            key={i}
            type="button"
            className={`cbt-option ${chosen === null ? '' : i === q.correct ? 'right' : i === chosen ? 'wrong' : 'dim'}`}
            onClick={() => choose(i)}
          >
            <span className="cbt-letter">{'ABCD'[i]}</span> {renderText(o)}
          </button>
        ))}
      </div>
      {chosen !== null && (
        <div className="mini-quiz-explain">
          {chosen === q.correct ? '✅ ' : '❌ '}
          {renderText(q.explain || '')}
          <button type="button" className="primary-btn" onClick={next}>
            {idx + 1 >= questions.length ? 'Finish' : 'Next →'}
          </button>
        </div>
      )}
    </div>
  )
}

/* ======================================================================
 * EXAM & PLANNER
 * ====================================================================== */
export function ExamStudio(props) {
  const [view, setView] = useState('cbt')
  const [cbtPreset, setCbtPreset] = useState(null)
  return (
    <section className="surface-card studio">
      <div className="panel-top">
        <div>
          <span className="eyebrow">Exam prep</span>
          <h2>Exam & Planner</h2>
          <p className="studio-sub">Practise under real exam conditions, learn from every mistake, and follow a plan all the way to exam day.</p>
        </div>
        <div className="studio-switch">
          <button type="button" className={view === 'cbt' ? 'active' : ''} onClick={() => setView('cbt')}>
            CBT practice
          </button>
          <button type="button" className={view === 'plan' ? 'active' : ''} onClick={() => setView('plan')}>
            Study plan
          </button>
          <button type="button" className={view === 'rescue' ? 'active' : ''} onClick={() => setView('rescue')}>
            Exam tomorrow?
          </button>
        </div>
      </div>
      {view === 'rescue' ? (
        <RescueMode
          {...props}
          onMock={(topics) => {
            setCbtPreset({ topics, count: 10 })
            setView('cbt')
          }}
        />
      ) : view === 'cbt' ? (
        <CbtPractice {...props} preset={cbtPreset} clearPreset={() => setCbtPreset(null)} />
      ) : (
        <StudyPlanner
          {...props}
          onPractise={(topics, count = 10) => {
            setCbtPreset({ topics, count })
            setView('cbt')
          }}
        />
      )}
    </section>
  )
}

const STYLE_OPTIONS = [
  ['jamb', 'JAMB UTME (CBT)'],
  ['waec', 'WAEC / NECO'],
  ['university', 'University test'],
  ['general', 'General practice'],
]

function CbtPractice({ apiPost, subject, educationLevel, defaultTopics = [], renderText, renderMarkdown, onXp, onStartLesson, preset, clearPreset }) {
  const [phase, setPhase] = useState('setup') // setup | loading | exam | results
  const [form, setForm] = useState(() => ({
    style: /jss|sss|waec/i.test(educationLevel) ? 'waec' : /university|100l|graduate/i.test(educationLevel) ? 'university' : 'jamb',
    subject: subject && subject !== 'General' ? subject : 'Mathematics',
    topics: defaultTopics.slice(0, 5).join(', '),
    count: 20,
  }))
  const [error, setError] = useState('')
  const [questions, setQuestions] = useState([])
  const [answers, setAnswers] = useState({})
  const [flags, setFlags] = useState({})
  const [current, setCurrent] = useState(0)
  const [timeLeft, setTimeLeft] = useState(0)
  const [timeUsed, setTimeUsed] = useState(0)
  const [confirmSubmit, setConfirmSubmit] = useState(false)
  const startedAt = useRef(0)
  const examRef = useRef(null)

  useEffect(() => {
    if (preset) {
      setForm((f) => ({ ...f, topics: preset.topics.join(', '), count: preset.count || 10 }))
      clearPreset?.()
    }
  }, [preset])

  useEffect(() => {
    if (phase !== 'exam') return undefined
    const t = setInterval(() => {
      setTimeLeft((s) => {
        if (s <= 1) {
          clearInterval(t)
          setTimeout(() => submit(), 0)
          return 0
        }
        return s - 1
      })
    }, 1000)
    return () => clearInterval(t)
  }, [phase])

  // JAMB-style keyboard: A-D choose, N next, P previous, F flag
  useEffect(() => {
    if (phase !== 'exam') return undefined
    const onKey = (e) => {
      if (e.target && /input|textarea|select/i.test(e.target.tagName)) return
      if (!examRef.current || !examRef.current.offsetParent) return // the exam tab is hidden: ignore keys
      const k = e.key.toLowerCase()
      if ('abcd'.includes(k) && k.length === 1) setAnswers((a) => ({ ...a, [current]: 'abcd'.indexOf(k) }))
      else if (k === 'n') setCurrent((c) => Math.min(questions.length - 1, c + 1))
      else if (k === 'p') setCurrent((c) => Math.max(0, c - 1))
      else if (k === 'f') setFlags((f) => ({ ...f, [current]: !f[current] }))
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [phase, current, questions.length])

  async function start(customQuestions) {
    setError('')
    let qs = customQuestions
    if (!qs) {
      setPhase('loading')
      try {
        const res = await apiPost('/api/cbt/generate', {
          subject: form.subject,
          topics: form.topics.split(',').map((t) => t.trim()).filter(Boolean),
          education_level: educationLevel,
          count: Number(form.count),
          style: form.style,
        })
        qs = res?.questions || []
      } catch (err) {
        setError(err?.message || 'Could not create the exam.')
        setPhase('setup')
        return
      }
    }
    if (!qs.length) {
      setError('No questions came back. Try different topics.')
      setPhase('setup')
      return
    }
    setQuestions(qs)
    setAnswers({})
    setFlags({})
    setCurrent(0)
    const perQ = form.style === 'jamb' ? 60 : 72
    setTimeLeft(qs.length * perQ)
    startedAt.current = Date.now()
    setPhase('exam')
  }

  function submit() {
    setConfirmSubmit(false)
    setTimeUsed(Math.round((Date.now() - startedAt.current) / 1000))
    setPhase('results')
  }

  const results = useMemo(() => {
    if (phase !== 'results') return null
    const byTopic = {}
    let score = 0
    questions.forEach((q, i) => {
      const ok = answers[i] === q.correct
      if (ok) score += 1
      const t = q.topic || 'General'
      byTopic[t] = byTopic[t] || { right: 0, total: 0 }
      byTopic[t].total += 1
      if (ok) byTopic[t].right += 1
    })
    return { score, total: questions.length, pct: Math.round((score / Math.max(1, questions.length)) * 100), byTopic }
  }, [phase])

  const saved = useRef(false)
  useEffect(() => {
    if (phase === 'results' && results && !saved.current) {
      saved.current = true
      const history = loadJSON('studypilot_exams', [])
      history.push({
        date: todayISO(),
        style: form.style,
        subject: form.subject,
        score: results.score,
        total: results.total,
        pct: results.pct,
        weak: Object.entries(results.byTopic)
          .filter(([, v]) => v.right / v.total < 0.6)
          .map(([t]) => t),
      })
      saveJSON('studypilot_exams', history.slice(-30))
      onXp?.(10 + results.score * 3, 'Finished a CBT')
    }
    if (phase !== 'results') saved.current = false
  }, [phase, results])

  if (phase === 'setup' || phase === 'loading') {
    return (
      <div className="cbt-setup">
        <div className="cbt-setup-grid">
          <label className="field-group">
            <span>Exam style</span>
            <select value={form.style} onChange={(e) => setForm({ ...form, style: e.target.value })}>
              {STYLE_OPTIONS.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </label>
          <label className="field-group">
            <span>Subject</span>
            <input className="topic-input" value={form.subject} onChange={(e) => setForm({ ...form, subject: e.target.value })} />
          </label>
          <label className="field-group wide">
            <span>Topics (comma separated; leave empty for the whole subject)</span>
            <input
              className="topic-input"
              placeholder="e.g. Quadratic equations, Logarithms, Probability"
              value={form.topics}
              onChange={(e) => setForm({ ...form, topics: e.target.value })}
            />
          </label>
          <label className="field-group">
            <span>Questions</span>
            <select value={form.count} onChange={(e) => setForm({ ...form, count: Number(e.target.value) })}>
              {[10, 20, 30, 40].map((n) => (
                <option key={n} value={n}>
                  {n} questions (~{Math.round((n * (form.style === 'jamb' ? 60 : 72)) / 60)} min)
                </option>
              ))}
            </select>
          </label>
        </div>
        {defaultTopics.length > 0 && (
          <div className="quick-chips">
            <span className="chips-label">Your topics:</span>
            {defaultTopics.slice(0, 8).map((t) => (
              <button
                key={t}
                type="button"
                className="chip-btn"
                onClick={() =>
                  setForm((f) => ({ ...f, topics: Array.from(new Set([...f.topics.split(',').map((x) => x.trim()).filter(Boolean), t])).join(', ') }))
                }
              >
                + {t}
              </button>
            ))}
          </div>
        )}
        {error && <div className="game-error">{error}</div>}
        <div className="cbt-start-row">
          <button type="button" className="primary-btn big" disabled={phase === 'loading'} onClick={() => start()}>
            {phase === 'loading' ? 'Setting your questions…' : 'Start the exam'}
          </button>
          <span className="studio-hint">On a laptop you can use the keys like in the real CBT: A–D to answer, N next, P back, F flag.</span>
        </div>
      </div>
    )
  }

  if (phase === 'exam') {
    const q = questions[current]
    const answered = Object.keys(answers).length
    return (
      <div className="cbt-exam" ref={examRef}>
        <div className="cbt-bar">
          <span className="cbt-title">
            {STYLE_OPTIONS.find(([v]) => v === form.style)?.[1]} · {form.subject}
          </span>
          <span className={`cbt-timer ${timeLeft < 60 ? 'low' : ''}`}>⏱ {fmtTime(timeLeft)}</span>
          <span>
            Answered {answered}/{questions.length}
          </span>
          <button type="button" className="primary-btn" onClick={() => setConfirmSubmit(true)}>
            Submit
          </button>
        </div>
        {confirmSubmit && (
          <div className="cbt-confirm">
            {answered < questions.length ? `You have ${questions.length - answered} unanswered question(s). ` : ''}Submit now?
            <button type="button" className="primary-btn" onClick={submit}>
              Yes, submit
            </button>
            <button type="button" className="secondary-btn" onClick={() => setConfirmSubmit(false)}>
              Keep going
            </button>
          </div>
        )}
        <div className="cbt-layout">
          <div className="cbt-question-card" key={current}>
            <div className="cbt-qhead">
              <span>
                Question {current + 1} of {questions.length}
              </span>
              <Pill tone={q.difficulty === 'hard' ? 'red' : q.difficulty === 'easy' ? 'green' : 'amber'}>{q.difficulty}</Pill>
            </div>
            <p className="cbt-q">{renderText(q.q)}</p>
            <div className="cbt-options">
              {q.options.map((o, i) => (
                <button
                  key={i}
                  type="button"
                  className={`cbt-option ${answers[current] === i ? 'selected' : ''}`}
                  onClick={() => setAnswers((a) => ({ ...a, [current]: i }))}
                >
                  <span className="cbt-letter">{'ABCD'[i]}</span> {renderText(o)}
                </button>
              ))}
            </div>
            <div className="cbt-nav">
              <button type="button" className="secondary-btn" disabled={current === 0} onClick={() => setCurrent((c) => c - 1)}>
                ← Previous
              </button>
              <button type="button" className={`secondary-btn ${flags[current] ? 'flagged' : ''}`} onClick={() => setFlags((f) => ({ ...f, [current]: !f[current] }))}>
                {flags[current] ? '🚩 Flagged' : '🏳️ Flag for review'}
              </button>
              <button type="button" className="secondary-btn" disabled={current === questions.length - 1} onClick={() => setCurrent((c) => c + 1)}>
                Next →
              </button>
            </div>
          </div>
          <div className="cbt-grid">
            {questions.map((_, i) => (
              <button
                key={i}
                type="button"
                className={`cbt-cell ${i === current ? 'current' : ''} ${answers[i] !== undefined ? 'answered' : ''} ${flags[i] ? 'flag' : ''}`}
                onClick={() => setCurrent(i)}
              >
                {i + 1}
              </button>
            ))}
            <div className="cbt-legend">
              <span className="dot answered" /> answered <span className="dot flag" /> flagged
            </div>
          </div>
        </div>
      </div>
    )
  }

  // results
  const r = results
  const grade = r.pct >= 75 ? 'Excellent' : r.pct >= 60 ? 'Good' : r.pct >= 45 ? 'Fair' : 'Needs work'
  const wrongIdx = questions.map((q, i) => i).filter((i) => answers[i] !== questions[i].correct)
  return (
    <div className="cbt-results">
      <div className="cbt-score-card">
        <div className={`score-ring tone-${r.pct >= 60 ? 'green' : r.pct >= 45 ? 'amber' : 'red'}`} style={{ '--pct': r.pct }}>
          <span>{r.pct}%</span>
        </div>
        <div>
          <h3>
            {r.score} / {r.total} · {grade}
          </h3>
          <p className="studio-sub">
            Time used {fmtTime(timeUsed)}. {form.style === 'jamb' ? `Rough JAMB equivalent: about ${Math.round(r.pct * 0.95)} / 100 in this subject.` : ''}
          </p>
          <div className="lesson-toolbar-actions">
            <button type="button" className="primary-btn" onClick={() => setPhase('setup')}>
              New exam
            </button>
            {wrongIdx.length > 0 && (
              <button type="button" className="secondary-btn" onClick={() => start(wrongIdx.map((i) => questions[i]))}>
                Retry my {wrongIdx.length} wrong question{wrongIdx.length === 1 ? '' : 's'}
              </button>
            )}
            <button
              type="button"
              className="secondary-btn"
              onClick={() =>
                shareToWhatsApp(`I scored ${r.score}/${r.total} (${r.pct}%) on a ${form.subject} practice CBT on StudyPilot 📚🔥 Can you beat it?`)
              }
            >
              Share on WhatsApp
            </button>
          </div>
        </div>
      </div>

      <h4 className="studio-h4">Score by topic</h4>
      <div className="topic-bars">
        {Object.entries(r.byTopic)
          .sort((a, b) => a[1].right / a[1].total - b[1].right / b[1].total)
          .map(([t, v]) => {
            const pct = Math.round((v.right / v.total) * 100)
            return (
              <div key={t} className="topic-bar">
                <span className="topic-bar-name">{t}</span>
                <div className="meter-bar">
                  <div style={{ width: `${pct}%` }} className={`fill tone-${masteryTone(pct)}`} />
                </div>
                <span className="topic-bar-num">
                  {v.right}/{v.total}
                </span>
                {pct < 60 && (
                  <button type="button" className="chip-btn" onClick={() => onStartLesson?.(t)}>
                    Learn it
                  </button>
                )}
              </div>
            )
          })}
      </div>

      <h4 className="studio-h4">Review every question</h4>
      <div className="cbt-review">
        {questions.map((q, i) => (
          <ReviewItem
            key={i}
            index={i}
            q={q}
            chosen={answers[i]}
            apiPost={apiPost}
            educationLevel={educationLevel}
            renderText={renderText}
            renderMarkdown={renderMarkdown}
            onStartLesson={onStartLesson}
            onXp={onXp}
          />
        ))}
      </div>
    </div>
  )
}

function ReviewItem({ index, q, chosen, apiPost, educationLevel, renderText, renderMarkdown, onStartLesson, onXp }) {
  const right = chosen === q.correct
  const [open, setOpen] = useState(!right && index < 3)
  const [lesson, setLesson] = useState('')
  const [loading, setLoading] = useState('')
  const [variant, setVariant] = useState(null)
  const [err, setErr] = useState('')

  async function explain() {
    setLoading('explain')
    setErr('')
    try {
      const res = await apiPost('/api/cbt/explain', { q: q.q, options: q.options, correct: q.correct, chosen: chosen ?? null, topic: q.topic, education_level: educationLevel })
      setLesson(res?.lesson || '')
    } catch (e) {
      setErr(e?.message || 'Could not explain right now.')
    }
    setLoading('')
  }
  async function newVersion() {
    setLoading('variant')
    setErr('')
    try {
      const res = await apiPost('/api/cbt/variation', { q: q.q, options: q.options, correct: q.correct, topic: q.topic, education_level: educationLevel })
      setVariant(res?.question || null)
    } catch (e) {
      setErr(e?.message || 'Could not create a new version.')
    }
    setLoading('')
  }

  return (
    <div className={`review-q ${right ? 'right' : 'wrong'}`}>
      <button type="button" className="review-q-head" onClick={() => setOpen((o) => !o)}>
        <span className="review-mark">{right ? '✓' : chosen === undefined ? '–' : '✗'}</span>
        <span className="review-q-text">
          {index + 1}. {renderText(q.q)}
        </span>
        <span className="review-q-topic">{q.topic}</span>
      </button>
      {open && (
        <div className="review-q-body">
          <div className="review-opts">
            {q.options.map((o, i) => (
              <div key={i} className={`review-opt ${i === q.correct ? 'right' : i === chosen ? 'wrong' : ''}`}>
                <span className="cbt-letter">{'ABCD'[i]}</span> {renderText(o)}
                {i === q.correct && <em> ← correct</em>}
                {i === chosen && i !== q.correct && <em> ← your answer</em>}
              </div>
            ))}
          </div>
          {q.explain && <p className="review-explain">💡 {renderText(q.explain)}</p>}
          <div className="lesson-toolbar-actions">
            {!right && (
              <button type="button" className="primary-btn" disabled={!!loading} onClick={explain}>
                {loading === 'explain' ? 'Explaining…' : 'Why did I get this wrong?'}
              </button>
            )}
            <button type="button" className="secondary-btn" disabled={!!loading} onClick={newVersion}>
              {loading === 'variant' ? 'Creating…' : 'Try a similar question'}
            </button>
            <button type="button" className="secondary-btn" onClick={() => onStartLesson?.(q.topic)}>
              Read the lesson
            </button>
          </div>
          {err && <div className="game-error">{err}</div>}
          {lesson && <div className="micro-lesson">{renderMarkdown(lesson)}</div>}
          {variant && (
            <MiniQuiz
              questions={[variant]}
              renderText={renderText}
              title="New version"
              onDone={(s) => s && onXp?.(5, 'Beat a new version')}
            />
          )}
        </div>
      )}
    </div>
  )
}

/* ---------------- Study plan ---------------- */
const TASK_ICON = { learn: '📖', practice: '✍️', review: '🔁', quiz: '⚡', mock: '📝', rest: '🌿' }

function StudyPlanner({ apiPost, defaultTopics = [], weakTopics = [], onStartLesson, onPractise }) {
  const [plan, setPlan] = useState(() => loadJSON('studypilot_plan', null))
  const [done, setDone] = useState(() => loadJSON('studypilot_plan_done', {}))
  const [form, setForm] = useState(() => ({
    exam_date: plan?.exam_date || new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10),
    minutes: plan?.minutes_per_day || 60,
    topics: (plan?.topics || defaultTopics).join(', '),
    weak: (plan?.weak || weakTopics).join(', '),
    name: plan?.name || 'My exam',
  }))
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [editing, setEditing] = useState(!plan)

  async function generate() {
    setError('')
    setLoading(true)
    try {
      const topics = form.topics.split(',').map((t) => t.trim()).filter(Boolean)
      const weak = form.weak.split(',').map((t) => t.trim()).filter(Boolean)
      const res = await apiPost('/api/study-plan', { exam_date: form.exam_date, minutes_per_day: Number(form.minutes), topics, weak_topics: weak })
      const full = { ...res, topics, weak, name: form.name || 'My exam' }
      setPlan(full)
      saveJSON('studypilot_plan', full)
      setDone({})
      saveJSON('studypilot_plan_done', {})
      setEditing(false)
    } catch (err) {
      setError(err?.message || 'Could not build the plan.')
    }
    setLoading(false)
  }
  function toggle(key) {
    setDone((d) => {
      const next = { ...d, [key]: !d[key] }
      saveJSON('studypilot_plan_done', next)
      return next
    })
  }
  function runTask(t) {
    if (t.type === 'learn' || (t.type === 'review' && t.topic && t.topic !== 'mistakes')) onStartLesson?.(t.topic)
    else if (t.type === 'practice') onPractise?.([t.topic], 10)
    else if (t.type === 'quiz') onPractise?.(plan.topics, 15)
    else if (t.type === 'mock') onPractise?.(plan.topics, 40)
  }

  if (editing || !plan) {
    return (
      <div className="cbt-setup">
        <div className="cbt-setup-grid">
          <label className="field-group">
            <span>Exam name</span>
            <input className="topic-input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. JAMB 2027, MTH 205 exam" />
          </label>
          <label className="field-group">
            <span>Exam date</span>
            <input type="date" className="topic-input" value={form.exam_date} onChange={(e) => setForm({ ...form, exam_date: e.target.value })} />
          </label>
          <label className="field-group">
            <span>Study time per day: {form.minutes} min</span>
            <input type="range" min="25" max="240" step="5" value={form.minutes} onChange={(e) => setForm({ ...form, minutes: Number(e.target.value) })} />
          </label>
          <label className="field-group wide">
            <span>Topics to cover (comma separated)</span>
            <input className="topic-input" value={form.topics} onChange={(e) => setForm({ ...form, topics: e.target.value })} placeholder="e.g. Indices, Logarithms, Quadratics, Probability" />
          </label>
          <label className="field-group wide">
            <span>Weak topics (get extra practice first)</span>
            <input className="topic-input" value={form.weak} onChange={(e) => setForm({ ...form, weak: e.target.value })} />
          </label>
        </div>
        {error && <div className="game-error">{error}</div>}
        <div className="cbt-start-row">
          <button type="button" className="primary-btn big" disabled={loading} onClick={generate}>
            {loading ? 'Planning…' : 'Make my plan'}
          </button>
          {plan && (
            <button type="button" className="secondary-btn" onClick={() => setEditing(false)}>
              Cancel
            </button>
          )}
        </div>
      </div>
    )
  }

  const today = todayISO()
  const allTasks = plan.days.flatMap((d) => d.tasks.map((t, i) => `${d.date}-${i}`))
  const doneCount = allTasks.filter((k) => done[k]).length
  const daysLeft = Math.max(0, Math.round((new Date(plan.exam_date) - new Date(today)) / 86400000))
  const weeks = []
  plan.days.forEach((d, i) => {
    const w = Math.floor(i / 7)
    weeks[w] = weeks[w] || []
    weeks[w].push(d)
  })

  return (
    <div className="plan-view">
      <div className="plan-head">
        <div className="countdown-big">
          <span className="countdown-num">{daysLeft}</span>
          <span>days to {plan.name}</span>
        </div>
        <div className="plan-progress">
          <div className="meter-bar">
            <div className="fill tone-green" style={{ width: `${(doneCount / Math.max(1, allTasks.length)) * 100}%` }} />
          </div>
          <span>
            {doneCount} of {allTasks.length} sessions done · {plan.minutes_per_day} min/day
          </span>
          <span className="studio-hint">{plan.note}</span>
        </div>
        <button type="button" className="secondary-btn" onClick={() => setEditing(true)}>
          Change plan
        </button>
      </div>
      {weeks.map((week, wi) => (
        <div key={wi} className="plan-week">
          <h4 className="studio-h4">Week {wi + 1}</h4>
          <div className="plan-days">
            {week.map((d) => {
              const isToday = d.date === today
              const past = d.date < today
              return (
                <div key={d.date} className={`plan-day ${isToday ? 'today' : ''} ${past ? 'past' : ''}`}>
                  <div className="plan-date">
                    {isToday ? 'Today' : new Date(d.date).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })}
                  </div>
                  {d.tasks.map((t, i) => {
                    const key = `${d.date}-${i}`
                    return (
                      <div key={key} className={`plan-task type-${t.type} ${done[key] ? 'done' : ''}`}>
                        <input type="checkbox" checked={!!done[key]} onChange={() => toggle(key)} aria-label={`Mark ${t.label} done`} />
                        <span className="plan-task-label">
                          {TASK_ICON[t.type] || '•'} {t.label}
                        </span>
                        {t.type !== 'rest' && (
                          <button type="button" className="plan-go" onClick={() => runTask(t)}>
                            Start
                          </button>
                        )}
                      </div>
                    )
                  })}
                </div>
              )
            })}
          </div>
        </div>
      ))}
    </div>
  )
}

/* Small Home-page widget */
export function ExamCountdown({ onOpen }) {
  const plan = loadJSON('studypilot_plan', null)
  if (!plan) return null
  const today = todayISO()
  const day = plan.days.find((d) => d.date === today)
  const daysLeft = Math.max(0, Math.round((new Date(plan.exam_date) - new Date(today)) / 86400000))
  return (
    <button type="button" className="countdown-widget" onClick={onOpen}>
      <span className="countdown-num">{daysLeft}</span>
      <span className="countdown-text">
        <strong>days to {plan.name}</strong>
        <span>{day ? `Today: ${day.tasks.map((t) => t.label).join(' · ')}` : 'Open your study plan'}</span>
      </span>
      <span className="countdown-go">Open plan →</span>
    </button>
  )
}

/* ======================================================================
 * CONCEPT MAP
 * ====================================================================== */
export function ConceptMapView({ apiPost, topic, subject, educationLevel, progress, onStartLesson }) {
  const [query, setQuery] = useState(topic || '')
  const [map, setMap] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const loaded = useRef('')

  async function build(t = query, force = false) {
    if (!t.trim()) return
    setLoading(true)
    setError('')
    try {
      const res = await apiPost('/api/concept-map', { topic: t.trim(), subject, education_level: educationLevel, force })
      setMap(res)
    } catch (err) {
      setError(err?.message || 'Could not build the map.')
    }
    setLoading(false)
  }
  useEffect(() => {
    if (topic && loaded.current !== topic) {
      loaded.current = topic
      setQuery(topic)
      build(topic)
    }
  }, [topic])

  const shaky =
    map &&
    (map.prerequisites.find((p) => {
      const m = masteryFor(p.name, progress)
      return m !== null && m < 45
    }) ||
      (map.common_blocker && map.prerequisites.find((p) => norm(p.name).includes(norm(map.common_blocker).split(' ')[0]))))

  const Node = ({ item, kind, i }) => {
    const m = masteryFor(item.name, progress)
    return (
      <div className={`map-node kind-${kind} tone-${masteryTone(m)}`} style={{ animationDelay: `${i * 90}ms` }}>
        <div className="map-node-top">
          <strong>{item.name}</strong>
          <Pill tone={masteryTone(m)}>{m === null ? 'not started' : `${m}%`}</Pill>
        </div>
        {item.why && <p>{item.why}</p>}
        <button type="button" className="chip-btn" onClick={() => onStartLesson?.(item.name)}>
          {m === null ? 'Learn' : m >= 75 ? 'Revise' : 'Practise'}
        </button>
      </div>
    )
  }

  return (
    <section className="surface-card studio">
      <div className="panel-top">
        <div>
          <span className="eyebrow">Where does this topic fit?</span>
          <h2>Concept Map</h2>
          <p className="studio-sub">Stuck on a topic? It's usually because of something that comes before it. This shows you what.</p>
        </div>
      </div>
      <form
        className="search-form map-search"
        onSubmit={(e) => {
          e.preventDefault()
          build(query)
        }}
      >
        <input className="topic-input" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Any topic, e.g. Taylor series, Photosynthesis, Concord" />
        <button type="submit" className="primary-btn" disabled={loading || !query.trim()}>
          {loading ? 'Mapping…' : 'Show me'}
        </button>
      </form>
      {error && <div className="game-error">{error}</div>}
      {!map && !loading && !error && (
        <div className="studio-empty">
          <span className="studio-empty-icon">🗺️</span>
          <p>Type a topic above to see what you need to know first, the main ideas, and what comes after it.</p>
        </div>
      )}
      {loading && <div className="game-loading">Drawing the map for {query}…</div>}
      {map && !loading && (
        <>
          {shaky && (
            <div className="map-blocker">
              <span>⚠️</span>
              <div>
                <strong>Finding {map.topic} hard? Start with {shaky.name}.</strong> That's where most students get stuck
                {masteryFor(shaky.name, progress) !== null ? ` (your mastery: ${masteryFor(shaky.name, progress)}%)` : ''}.
              </div>
              <button type="button" className="primary-btn" onClick={() => onStartLesson?.(shaky.name)}>
                Learn {shaky.name}
              </button>
            </div>
          )}
          <div className="map-board">
            <div className="map-col">
              <h4 className="studio-h4">1. Know these first</h4>
              {map.prerequisites.map((p, i) => (
                <Node key={p.name} item={p} kind="pre" i={i} />
              ))}
            </div>
            <div className="map-arrow" aria-hidden="true">
              →
            </div>
            <div className="map-col center">
              <h4 className="studio-h4">2. The topic</h4>
              <div className={`map-center tone-${masteryTone(masteryFor(map.topic, progress))}`}>
                <span className="map-center-name">{map.topic}</span>
                {map.summary && <p>{map.summary}</p>}
                <ul>
                  {map.key_ideas.map((k) => (
                    <li key={k}>{k}</li>
                  ))}
                </ul>
                <button type="button" className="primary-btn" onClick={() => onStartLesson?.(map.topic)}>
                  Open the lesson
                </button>
              </div>
            </div>
            <div className="map-arrow" aria-hidden="true">
              →
            </div>
            <div className="map-col">
              <h4 className="studio-h4">3. Then learn</h4>
              {map.next.map((p, i) => (
                <Node key={p.name} item={p} kind="next" i={i} />
              ))}
            </div>
          </div>
          {map.related.length > 0 && (
            <div className="map-related">
              <span className="chips-label">Related topics:</span>
              {map.related.map((r) => (
                <button key={r.name} type="button" className="chip-btn" title={r.why} onClick={() => build(r.name)}>
                  {r.name}
                </button>
              ))}
            </div>
          )}
          <div className="map-legend">
            <Pill tone="green">mastered</Pill> <Pill tone="amber">in progress</Pill> <Pill tone="red">needs work</Pill> <Pill tone="grey">not started</Pill>
          </div>
        </>
      )}
    </section>
  )
}

/* ======================================================================
 * MY NOTES
 * ====================================================================== */
export function MyNotesView({ apiPost, notes, setNotes, uploadedFilename, topicsList, onUpload, onExtractTopics, subject, educationLevel, onStartLesson, renderText, renderMarkdown, onXp, busy }) {
  const [question, setQuestion] = useState('')
  const [thread, setThread] = useState([])
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState('')
  const [pack, setPack] = useState(null)
  const [packLoading, setPackLoading] = useState(false)
  const [cardIdx, setCardIdx] = useState(0)
  const [flipped, setFlipped] = useState(false)
  const [draft, setDraft] = useState('')
  const has = (notes || '').trim().length > 40
  const pages = (notes.match(/\[(Page|Slide) \d+\]/g) || []).length

  async function ask(e) {
    e?.preventDefault()
    const q = question.trim()
    if (!q) return
    setAsking(true)
    setError('')
    try {
      const res = await apiPost('/api/notes/ask', { notes, question: q })
      setThread((t) => [{ q, a: res?.answer || '', parts: res?.parts || [] }, ...t])
      setQuestion('')
      onXp?.(3, 'Asked your notes')
    } catch (err) {
      setError(err?.message || 'Could not answer from your notes.')
    }
    setAsking(false)
  }
  async function makePack() {
    setPackLoading(true)
    setError('')
    try {
      const res = await apiPost('/api/notes/study-pack', { notes, subject, education_level: educationLevel })
      setPack(res)
      setCardIdx(0)
      setFlipped(false)
    } catch (err) {
      setError(err?.message || 'Could not create study material.')
    }
    setPackLoading(false)
  }

  if (!has) {
    return (
      <section className="surface-card studio">
        <div className="panel-top">
          <div>
            <span className="eyebrow">Your own notes</span>
            <h2>My Notes</h2>
          </div>
        </div>
        <div className="notes-empty">
          <div className="notes-steps">
            <div>
              <span>1</span>
              <strong>Upload</strong> your lecture notes, slides or past questions (PDF, Word, PowerPoint or text).
            </div>
            <div>
              <span>2</span>
              <strong>Ask questions.</strong> Answers come only from your notes, and show which page they came from.
            </div>
            <div>
              <span>3</span>
              <strong>Revise.</strong> Get flashcards, a quiz and a list of topics, all from your notes.
            </div>
          </div>
          <label className="upload-drop">
            <span className="upload-icon">📄</span>
            <strong>Tap to upload a file</strong>
            <span className="studio-hint">PDF · DOCX · PPTX · XLSX · EPUB · TXT</span>
            <input type="file" hidden onChange={onUpload} accept=".pdf,.docx,.pptx,.xlsx,.epub,.txt,.md" />
          </label>
          <div className="notes-or">or paste your notes</div>
          <textarea className="notes-textarea" rows={6} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Paste lecture notes here…" />
          <button type="button" className="primary-btn" disabled={draft.trim().length < 40 || busy} onClick={() => setNotes(draft)}>
            Use these notes
          </button>
        </div>
      </section>
    )
  }

  return (
    <section className="surface-card studio">
      <div className="panel-top">
        <div>
          <span className="eyebrow">Your own notes</span>
          <h2>My Notes</h2>
          <p className="studio-sub">
            {uploadedFilename || 'Pasted notes'} · {notes.length >= 1000 ? `${Math.round(notes.length / 1000)}k` : notes.length} characters{pages ? ` · ${pages} pages/slides` : ''}
          </p>
        </div>
        <div className="lesson-toolbar-actions">
          <label className="secondary-btn upload-btn">
            Replace file
            <input type="file" hidden onChange={onUpload} accept=".pdf,.docx,.pptx,.xlsx,.epub,.txt,.md" />
          </label>
          <button type="button" className="secondary-btn" onClick={() => setNotes('')}>
            Clear notes
          </button>
        </div>
      </div>

      <div className="notes-ask">
        <h4 className="studio-h4">Ask your notes</h4>
        <form className="chat-form" onSubmit={ask}>
          <input className="chat-input" value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. Explain the bisection method the way my lecturer did" />
          <button type="submit" className="primary-btn" disabled={asking || !question.trim()}>
            {asking ? 'Reading…' : 'Ask'}
          </button>
        </form>
        {error && <div className="game-error">{error}</div>}
        {thread.map((t, i) => (
          <div key={i} className="notes-answer">
            <div className="notes-q">{t.q}</div>
            <div className="notes-a">{renderMarkdown(t.a)}</div>
            {t.parts.length > 0 && (
              <div className="notes-sources">
                <span className="chips-label">From your notes:</span>
                {t.parts.map((p, k) => (
                  <span key={k} className="notes-chip" title={p.snippet}>
                    {p.label}
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>

      <div className="two-col-grid">
        <div className="example-card">
          <h4>Topics in your notes</h4>
          {topicsList.length ? (
            <div className="notes-topics">
              {topicsList.map((t, i) => (
                <button key={i} type="button" className="chip-btn" title={t.description} onClick={() => onStartLesson?.(t.title)}>
                  {t.title}
                </button>
              ))}
            </div>
          ) : (
            <button type="button" className="secondary-btn" disabled={busy} onClick={onExtractTopics}>
              Find the topics in my notes
            </button>
          )}
        </div>
        <div className="example-card">
          <h4>Revise from your notes</h4>
          {!pack ? (
            <button type="button" className="primary-btn" disabled={packLoading} onClick={makePack}>
              {packLoading ? 'Making flashcards & quiz…' : 'Make flashcards and a quiz'}
            </button>
          ) : (
            <>
              {pack.flashcards.length > 0 && (
                <div className={`notes-card ${flipped ? 'flipped' : ''}`} onClick={() => setFlipped((f) => !f)} role="button" tabIndex={0}>
                  <span className="notes-card-count">
                    Card {cardIdx + 1}/{pack.flashcards.length} · tap to turn over
                  </span>
                  <p>{renderText(flipped ? pack.flashcards[cardIdx].back : pack.flashcards[cardIdx].front)}</p>
                  {flipped && pack.flashcards[cardIdx].source && <span className="notes-chip">{pack.flashcards[cardIdx].source}</span>}
                </div>
              )}
              <div className="lesson-toolbar-actions">
                <button
                  type="button"
                  className="secondary-btn"
                  onClick={() => {
                    setCardIdx((c) => (c + 1) % pack.flashcards.length)
                    setFlipped(false)
                  }}
                >
                  Next card →
                </button>
              </div>
              {pack.quiz.length > 0 && <MiniQuiz questions={pack.quiz} renderText={renderText} title="Quiz from your notes" onDone={(s) => onXp?.(5 + s * 2, 'Notes quiz')} />}
            </>
          )}
        </div>
      </div>
    </section>
  )
}

/* ======================================================================
 * PROGRESS DASHBOARD
 * ====================================================================== */
const BADGES = [
  { id: 'first', icon: '🌱', name: 'First step', test: (s) => s.lessons >= 1, how: 'Study your first topic' },
  { id: 'five', icon: '📚', name: 'Bookworm', test: (s) => s.lessons >= 5, how: 'Study 5 topics' },
  { id: 'streak3', icon: '🔥', name: 'On fire', test: (s) => s.streak >= 3, how: '3-day streak' },
  { id: 'streak7', icon: '⚡', name: 'Unstoppable', test: (s) => s.streak >= 7, how: '7-day streak' },
  { id: 'xp500', icon: '💎', name: 'XP hunter', test: (s) => s.xp >= 500, how: 'Earn 500 XP' },
  { id: 'cbt', icon: '📝', name: 'Exam ready', test: (s) => s.bestExam >= 70, how: 'Score 70%+ in a CBT' },
  { id: 'master', icon: '🏆', name: 'Topic master', test: (s) => s.mastered >= 3, how: 'Master 3 topics (75%+)' },
  { id: 'review', icon: '🔁', name: 'Never forget', test: (s) => s.reviews >= 3, how: 'Finish 3 reviews' },
]

export function ProgressDashboard({ apiPost, sid, studentModel, setStudentModel, progress, xp, streak, levelName, onStartLesson, renderText, onXp, onResolve, onDeleteData }) {
  const days = loadJSON('studypilot_days', [])
  const exams = loadJSON('studypilot_exams', [])
  const [reviewsDone, setReviewsDone] = useState(() => loadJSON('studypilot_reviews_done', 0))
  const [reviewing, setReviewing] = useState(null) // {topic, questions}
  const [reviewErr, setReviewErr] = useState('')
  const [loadingTopic, setLoadingTopic] = useState('')

  const topics = [...(progress || [])].sort((a, b) => Number(a.score ?? 0) - Number(b.score ?? 0))
  const mastered = topics.filter((t) => Number(t.score) >= 75).length
  const avg = topics.length ? Math.round(topics.reduce((s, t) => s + Number(t.score ?? 0), 0) / topics.length) : 0
  const bestExam = exams.reduce((m, e) => Math.max(m, e.pct || 0), 0)
  const stats = { lessons: topics.length, streak, xp, bestExam, mastered, reviews: reviewsDone }

  // last 12 weeks heat map
  const daySet = new Set(days)
  const cells = Array.from({ length: 84 }, (_, i) => {
    const d = new Date(Date.now() - (83 - i) * 86400000).toISOString().slice(0, 10)
    return { d, on: daySet.has(d) }
  })

  async function startReview(topic) {
    setReviewErr('')
    setLoadingTopic(topic)
    try {
      const res = await apiPost('/api/cbt/generate', { subject: 'General', topics: [topic], education_level: 'University / College', count: 5, style: 'general' })
      setReviewing({ topic, questions: (res?.questions || []).slice(0, 5) })
    } catch (err) {
      setReviewErr(err?.message || 'Could not start the review.')
    }
    setLoadingTopic('')
  }
  async function finishReview(score) {
    const topic = reviewing.topic
    try {
      const res = await apiPost('/api/revisions/review', { student_id: sid, topic, score })
      if (res?.student_model) setStudentModel(res.student_model)
    } catch {
      /* the quiz still counts locally */
    }
    const n = reviewsDone + 1
    setReviewsDone(n)
    saveJSON('studypilot_reviews_done', n)
    onXp?.(10 + score * 2, 'Finished a review')
    setTimeout(() => setReviewing(null), 2500)
  }

  const due = studentModel?.due_reviews || []
  return (
    <section className="surface-card studio">
      <div className="panel-top">
        <div>
          <span className="eyebrow">How you're doing</span>
          <h2>Progress</h2>
        </div>
        <div className="lesson-toolbar-actions">
          <button
            type="button"
            className="secondary-btn"
            onClick={() =>
              shareToWhatsApp(
                `I'm on a ${streak}-day study streak on StudyPilot 🔥 Level ${levelName}, ${xp} XP, ${mastered} topic(s) mastered. Join me and let's study together! 📚`
              )
            }
          >
            Share on WhatsApp
          </button>
          <button type="button" className="secondary-btn" onClick={onDeleteData}>
            Delete my data
          </button>
        </div>
      </div>

      <div className="stat-cards">
        <div className="stat-card">
          <span className="stat-icon">⭐</span>
          <strong>{xp}</strong>
          <span>XP · {levelName}</span>
        </div>
        <div className="stat-card">
          <span className="stat-icon">🔥</span>
          <strong>{streak}</strong>
          <span>day streak</span>
        </div>
        <div className="stat-card">
          <span className="stat-icon">📚</span>
          <strong>{topics.length}</strong>
          <span>topics studied</span>
        </div>
        <div className="stat-card">
          <span className="stat-icon">🎯</span>
          <strong>{avg}%</strong>
          <span>average mastery</span>
        </div>
        <div className="stat-card">
          <span className="stat-icon">📝</span>
          <strong>{bestExam ? `${bestExam}%` : '—'}</strong>
          <span>best CBT</span>
        </div>
      </div>

      <div className="two-col-grid">
        <div className="example-card">
          <h4>Days you studied (last 12 weeks)</h4>
          <div className="heatmap">
            {cells.map((c) => (
              <span key={c.d} className={`heat ${c.on ? 'on' : ''}`} title={c.d} />
            ))}
          </div>
          <p className="studio-hint">Each green box is a day you studied. Try not to break the chain.</p>
        </div>
        <div className="example-card">
          <h4>Revise today</h4>
          {reviewErr && <div className="game-error">{reviewErr}</div>}
          {reviewing ? (
            <MiniQuiz questions={reviewing.questions} renderText={renderText} title={`Review: ${reviewing.topic}`} onDone={(s) => finishReview(s)} />
          ) : due.length === 0 ? (
            <p className="studio-hint">Nothing to revise today. Topics you've studied will show up here just before you start forgetting them.</p>
          ) : (
            <div className="due-list">
              {due.slice(0, 6).map((r) => (
                <div key={r.topic} className="due-item">
                  <span>{r.topic}</span>
                  <button type="button" className="primary-btn" disabled={!!loadingTopic} onClick={() => startReview(r.topic)}>
                    {loadingTopic === r.topic ? 'Loading…' : 'Quick 5-question test'}
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <h4 className="studio-h4">Badges</h4>
      <div className="badge-grid">
        {BADGES.map((b) => {
          const got = b.test(stats)
          return (
            <div key={b.id} className={`badge ${got ? 'got' : ''}`} title={b.how}>
              <span className="badge-icon">{b.icon}</span>
              <strong>{b.name}</strong>
              <span>{got ? 'Earned!' : b.how}</span>
            </div>
          )
        })}
      </div>

      <h4 className="studio-h4">Your topics (weakest first)</h4>
      {topics.length === 0 ? (
        <p className="studio-hint">Study a topic and it'll show up here with your score.</p>
      ) : (
        <div className="topic-bars">
          {topics.map((t) => {
            const s = Math.round(Number(t.score ?? 0))
            return (
              <div key={t.topic} className="topic-bar">
                <span className="topic-bar-name">{t.topic}</span>
                <div className="meter-bar">
                  <div className={`fill tone-${masteryTone(s)}`} style={{ width: `${s}%` }} />
                </div>
                <span className="topic-bar-num">{s}%</span>
                <button type="button" className="chip-btn" onClick={() => onStartLesson?.(t.topic)}>
                  {s >= 75 ? 'Revise' : 'Practise'}
                </button>
              </div>
            )
          })}
        </div>
      )}

      {exams.length > 0 && (
        <>
          <h4 className="studio-h4">Recent CBT scores</h4>
          <div className="exam-bars">
            {exams.slice(-10).map((e, i) => (
              <div key={i} className="exam-bar" title={`${e.date} · ${e.subject} · ${e.score}/${e.total}`}>
                <div className={`fill tone-${masteryTone(e.pct)}`} style={{ height: `${Math.max(6, e.pct)}%` }} />
                <span>{e.pct}%</span>
              </div>
            ))}
          </div>
        </>
      )}

      {(studentModel?.misconceptions || []).length > 0 && (
        <>
          <h4 className="studio-h4">Mistakes to fix</h4>
          <div className="due-list">
            {studentModel.misconceptions.map((m) => (
              <div key={m.id} className="due-item">
                <span>
                  <strong>{m.topic}:</strong> {m.tag}
                </span>
                <span className="lesson-toolbar-actions">
                  <button type="button" className="chip-btn" onClick={() => onStartLesson?.(m.topic)}>
                    Learn again
                  </button>
                  <button type="button" className="chip-btn" onClick={() => onResolve?.(m.id)}>
                    I've got it now
                  </button>
                </span>
              </div>
            ))}
          </div>
        </>
      )}
      <p className="studio-hint" style={{ marginTop: 14 }}>
        When you said you were sure, you were right {studentModel?.calibration_score ?? 100}% of the time.
      </p>
    </section>
  )
}

/* ======================================================================
 * FEEDBACK (for the student trial)
 * ====================================================================== */
const FACES = [
  [1, '😣', 'Bad'],
  [2, '😕', 'Not great'],
  [3, '😐', 'Okay'],
  [4, '🙂', 'Good'],
  [5, '😍', 'Love it'],
]

export function FeedbackButton({ apiPost, sid, page, topic, educationLevel }) {
  const [open, setOpen] = useState(false)
  const [rating, setRating] = useState(null)
  const [message, setMessage] = useState('')
  const [contact, setContact] = useState('')
  const [state, setState] = useState('idle') // idle | sending | sent | error
  const [error, setError] = useState('')

  async function send(e) {
    e.preventDefault()
    setState('sending')
    setError('')
    try {
      await apiPost('/api/feedback', { student_id: sid, rating, message, contact, page, topic, education_level: educationLevel })
      setState('sent')
      setTimeout(() => {
        setOpen(false)
        setState('idle')
        setRating(null)
        setMessage('')
      }, 2200)
    } catch (err) {
      setError(err?.message || 'That didn’t send. Please try again.')
      setState('error')
    }
  }

  return (
    <>
      <button type="button" className="feedback-fab no-print" onClick={() => setOpen((o) => !o)}>
        {open ? 'Close' : 'Feedback'}
      </button>
      {open && (
        <form className="feedback-panel no-print" onSubmit={send}>
          {state === 'sent' ? (
            <div className="feedback-thanks">
              <strong>Thank you!</strong>
              <p>We read every message. It really helps.</p>
            </div>
          ) : (
            <>
              <strong>How is StudyPilot working for you?</strong>
              <div className="feedback-faces">
                {FACES.map(([v, face, label]) => (
                  <button key={v} type="button" className={rating === v ? 'picked' : ''} onClick={() => setRating(v)} title={label} aria-label={label}>
                    {face}
                  </button>
                ))}
              </div>
              <textarea
                rows={4}
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                placeholder="What confused you, what broke, or what should we add? Be honest."
              />
              <input value={contact} onChange={(e) => setContact(e.target.value)} placeholder="Name or WhatsApp number (optional)" />
              {error && <div className="game-error">{error}</div>}
              <button type="submit" className="primary-btn" disabled={state === 'sending' || (!rating && !message.trim())}>
                {state === 'sending' ? 'Sending…' : 'Send'}
              </button>
            </>
          )}
        </form>
      )}
    </>
  )
}

/* ======================================================================
 * EARLY-TESTING WELCOME (only the first N people get in; see backend/trial.py)
 * ====================================================================== */
export function TrialGate({ apiBase = '', studentId, children }) {
  const [status, setStatus] = useState(null) // null = loading; {joined, places_left, max, needs_code}
  const [name, setName] = useState('')
  const [code, setCode] = useState('')
  const [contact, setContact] = useState('')
  const [full, setFull] = useState(false)
  const [waitDone, setWaitDone] = useState(0)
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)

  useEffect(() => {
    fetch(`${apiBase}/api/trial/status?student_id=${encodeURIComponent(studentId)}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error('status'))))
      .then((s) => {
        if (s.name) setMyName(s.name)
        setStatus(s)
        if (!s.joined && s.places_left <= 0) setFull(true)
      })
      .catch(() => setStatus({ joined: true })) // older server or offline: never lock people out by mistake
  }, [apiBase, studentId])

  async function post(path, body) {
    const r = await fetch(`${apiBase}${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    const data = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(data.detail || 'Something went wrong. Please try again.')
    return data
  }

  async function join(e) {
    e.preventDefault()
    setSending(true)
    setError('')
    try {
      const res = await post('/api/trial/join', { student_id: studentId, name, code, contact })
      if (res.joined) setMyName(res.name || name)
      if (res.joined) setStatus((s) => ({ ...s, joined: true, name: res.name, number: res.number, justJoined: true }))
      else if (res.full) setFull(true)
    } catch (err) {
      setError(err.message)
    }
    setSending(false)
  }

  async function wait(e) {
    e.preventDefault()
    setSending(true)
    setError('')
    try {
      const res = await post('/api/trial/waitlist', { name, contact })
      setWaitDone(res.position || 1)
    } catch (err) {
      setError(err.message)
    }
    setSending(false)
  }

  if (!status) return <div className="trial-screen"><div className="trial-card"><p>Loading…</p></div></div>
  if (status.joined) {
    return (
      <>
        {status.justJoined && (
          <div className="trial-welcome-toast" onAnimationEnd={() => setStatus((s) => ({ ...s, justJoined: false }))}>
            Welcome, {status.name}! You’re tester #{status.number}. Please use the Feedback button and be honest. 🙏
          </div>
        )}
        {children}
      </>
    )
  }

  return (
    <div className="trial-screen">
      <div className="trial-card">
        <h1>StudyPilot</h1>
        <p className="trial-lead">Learn any topic properly, one step at a time.</p>
        {!full ? (
          <form onSubmit={join}>
            <div className="trial-seats">
              <strong>
                {status.places_left} of {status.max} places left
              </strong>
              <span>We’re testing with a small group first, so we can fix things fast.</span>
            </div>
            <label>
              Your name
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Ada" autoFocus />
            </label>
            <label>
              WhatsApp number <span className="trial-optional">(optional, so we can ask how it went)</span>
              <input value={contact} onChange={(e) => setContact(e.target.value)} placeholder="e.g. 0803 123 4567" inputMode="tel" />
            </label>
            {status.needs_code && (
              <label>
                Invite code
                <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="The code you were sent" />
              </label>
            )}
            {error && <div className="game-error">{error}</div>}
            <button type="submit" className="primary-btn big" disabled={sending || name.trim().length < 2}>
              {sending ? 'Saving your place…' : 'Take my place'}
            </button>
            <p className="trial-small">In return, we only ask for honest feedback. There’s a Feedback button on every page.</p>
          </form>
        ) : waitDone ? (
          <div className="trial-seats">
            <strong>You’re on the list</strong>
            <span>You’re number {waitDone} on the waiting list. We’ll message you as soon as a place opens.</span>
          </div>
        ) : (
          <form onSubmit={wait}>
            <div className="trial-seats">
              <strong>All {status.max} places are taken</strong>
              <span>Leave your name and WhatsApp number and we’ll let you in as soon as we open more places.</span>
            </div>
            <label>
              Your name
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Ada" />
            </label>
            <label>
              WhatsApp number or email
              <input value={contact} onChange={(e) => setContact(e.target.value)} placeholder="e.g. 0803 123 4567" />
            </label>
            {error && <div className="game-error">{error}</div>}
            <button type="submit" className="primary-btn big" disabled={sending}>
              {sending ? 'Adding you…' : 'Put me on the waiting list'}
            </button>
          </form>
        )}
      </div>
    </div>
  )
}