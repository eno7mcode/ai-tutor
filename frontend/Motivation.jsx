/* Learning together: Challenge a friend, Class codes, Exam-night rescue, Daily reminder. */
import React, { useEffect, useMemo, useRef, useState } from 'react'

/* ---------------------------------------------------------------- shared helpers */
export function getMyName() {
  try {
    return window.localStorage.getItem('studypilot_name') || ''
  } catch {
    return ''
  }
}

export function setMyName(name) {
  try {
    if (name && name.trim()) window.localStorage.setItem('studypilot_name', name.trim().slice(0, 40))
  } catch {
    /* ignore */
  }
}

function appLink(params = '') {
  const base = `${window.location.origin}/`
  return params ? `${base}?${params}` : base
}

function ShareRow({ text, link, label = 'Send on WhatsApp' }) {
  const [copied, setCopied] = useState(false)
  const full = `${text} ${link}`.trim()
  const canShare = typeof navigator !== 'undefined' && typeof navigator.share === 'function'
  return (
    <div className="share-row">
      <a className="primary-btn wa-btn" href={`https://wa.me/?text=${encodeURIComponent(full)}`} target="_blank" rel="noreferrer">
        {label}
      </a>
      {canShare && (
        <button type="button" className="secondary-btn" onClick={() => navigator.share({ text, url: link }).catch(() => null)}>
          Other apps
        </button>
      )}
      <button
        type="button"
        className="secondary-btn"
        onClick={() => {
          navigator.clipboard?.writeText(full).then(() => {
            setCopied(true)
            setTimeout(() => setCopied(false), 1800)
          })
        }}
      >
        {copied ? 'Copied ✓' : 'Copy link'}
      </button>
    </div>
  )
}

async function call(apiBase, studentId, path, body, method) {
  const r = await fetch(`${apiBase}${path}`, {
    method: method || (body ? 'POST' : 'GET'),
    headers: { 'Content-Type': 'application/json', 'X-Student-Id': studentId || '' },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(data.detail || 'Something went wrong. Please try again.')
  return data
}

const fmtTime = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`

/* ---------------------------------------------------------------- challenge a friend */

/* Button on the lesson page: makes 10 questions and opens the challenge so you play first. */
export function ChallengeMaker({ apiBase, studentId, topic, subject, educationLevel, onOpen, disabled }) {
  const [busy, setBusy] = useState(false)
  const [askName, setAskName] = useState(false)
  const [name, setName] = useState(getMyName)
  const [err, setErr] = useState('')

  async function make() {
    if (!name.trim()) {
      setAskName(true)
      return
    }
    setMyName(name)
    setBusy(true)
    setErr('')
    try {
      const res = await call(apiBase, studentId, '/api/challenges', { topic, subject, education_level: educationLevel, name })
      setAskName(false)
      onOpen(res.code)
    } catch (e) {
      setErr(e.message)
    }
    setBusy(false)
  }

  return (
    <span className="challenge-maker">
      <button type="button" className="secondary-btn" onClick={make} disabled={disabled || busy || !topic}>
        {busy ? 'Making 10 questions…' : '⚔️ Challenge a friend'}
      </button>
      {askName && (
        <span className="inline-ask">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Your first name" maxLength={40} autoFocus />
          <button type="button" className="primary-btn" onClick={make} disabled={!name.trim() || busy}>
            Go
          </button>
        </span>
      )}
      {err && <span className="snap-error">{err}</span>}
    </span>
  )
}

/* Full-screen challenge: works for testers AND for friends who opened a WhatsApp link (no account needed). */
export function ChallengePlay({ apiBase, studentId, code, onClose, guest = false, renderText = (t) => t }) {
  const [data, setData] = useState(null)
  const [err, setErr] = useState('')
  const [name, setName] = useState(getMyName)
  const [step, setStep] = useState('intro')
  const [idx, setIdx] = useState(0)
  const [answers, setAnswers] = useState([])
  const [picked, setPicked] = useState(null)
  const [secs, setSecs] = useState(0)
  const [result, setResult] = useState(null)
  const [sending, setSending] = useState(false)
  const timer = useRef(null)

  useEffect(() => {
    call(apiBase, studentId, `/api/challenge/${encodeURIComponent(code)}`)
      .then(setData)
      .catch((e) => setErr(e.message))
    return () => clearInterval(timer.current)
  }, [apiBase, studentId, code])

  const best = data?.board?.[0]
  const qs = data?.questions || []

  function start() {
    setMyName(name)
    setStep('play')
    setSecs(0)
    timer.current = setInterval(() => setSecs((s) => s + 1), 1000)
  }

  async function finish(all) {
    clearInterval(timer.current)
    setStep('done')
    setSending(true)
    try {
      const res = await call(apiBase, studentId, `/api/challenge/${encodeURIComponent(code)}/submit`, {
        student_id: studentId,
        name,
        answers: all,
        seconds: secs,
      })
      setResult(res)
    } catch (e) {
      setErr(e.message)
    }
    setSending(false)
  }

  function choose(i) {
    if (picked !== null) return
    setPicked(i)
    setTimeout(() => {
      const all = [...answers, i]
      setAnswers(all)
      setPicked(null)
      if (idx + 1 >= qs.length) finish(all)
      else setIdx(idx + 1)
    }, 260)
  }

  const shareText = result
    ? `I scored ${result.score}/${result.total} on "${result.topic}" on StudyPilot 📚 Can you beat me?`
    : `Can you beat my score on "${data?.topic}" on StudyPilot? 📚`

  return (
    <div className="challenge-screen" role="dialog" aria-modal="true" aria-label="Challenge">
      <div className="challenge-card">
        {!guest && (
          <button type="button" className="launch-close" onClick={onClose} aria-label="Close">
            ×
          </button>
        )}
        {err && <p className="snap-error">{err}</p>}
        {!data && !err && <p className="muted">Loading the challenge…</p>}

        {data && step === 'intro' && (
          <div className="challenge-intro">
            <span className="eyebrow">⚔️ Challenge</span>
            <h2>{data.topic}</h2>
            <p>
              {guest ? (
                <>
                  <strong>{data.from}</strong> thinks you can't beat them. {qs.length} quick questions, no sign-up.
                </>
              ) : (
                <>Play it first so your friends have a score to beat. {qs.length} quick questions.</>
              )}
            </p>
            {best && (
              <p className="challenge-best">
                Score to beat: <strong>{best.score}/{best.total}</strong> by {best.name} in {fmtTime(best.seconds)}
              </p>
            )}
            <label className="challenge-name">
              Your first name
              <input value={name} onChange={(e) => setName(e.target.value)} maxLength={40} placeholder="e.g. Tolu" />
            </label>
            <button type="button" className="primary-btn" disabled={!name.trim()} onClick={start}>
              Start
            </button>
          </div>
        )}

        {data && step === 'play' && qs[idx] && (
          <div className="challenge-play">
            <div className="challenge-meta">
              <span>
                Question {idx + 1} of {qs.length}
              </span>
              <span>⏱ {fmtTime(secs)}</span>
            </div>
            <div className="challenge-bar">
              <span style={{ width: `${(idx / qs.length) * 100}%` }} />
            </div>
            <p className="challenge-q">{renderText(qs[idx].q)}</p>
            <div className="challenge-options">
              {qs[idx].options.map((o, i) => (
                <button key={i} type="button" className={`challenge-opt ${picked === i ? 'is-picked' : ''}`} onClick={() => choose(i)}>
                  <span className="opt-letter">{'ABCD'[i]}</span>
                  <span>{renderText(o)}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {step === 'done' && (
          <div className="challenge-done">
            {sending && <p className="muted">Marking your answers…</p>}
            {result && (
              <>
                <span className="eyebrow">{result.rank === 1 ? '🏆 Top of the table!' : 'Done!'}</span>
                <h2>
                  {result.score}/{result.total}
                </h2>
                <p className="muted">
                  in {fmtTime(secs)}
                  {result.rank ? ` · you're number ${result.rank} of ${result.board.length}` : ''}
                </p>

                <h3>Scoreboard</h3>
                <ol className="board">
                  {result.board.slice(0, 10).map((b, i) => (
                    <li key={i} className={b.me ? 'is-me' : ''}>
                      <span>{b.name}</span>
                      <span>
                        {b.score}/{b.total} · {fmtTime(b.seconds)}
                      </span>
                    </li>
                  ))}
                </ol>

                <h3>Send it to more friends</h3>
                <ShareRow text={shareText} link={appLink(`challenge=${code}`)} />

                {result.review.some((r) => !r.right) && (
                  <>
                    <h3>The ones you missed</h3>
                    <div className="challenge-review">
                      {result.review
                        .filter((r) => !r.right)
                        .map((r, i) => (
                          <div key={i} className="chal-review-item">
                            <p className="chal-review-q">{renderText(r.q)}</p>
                            <p>
                              ✅ <strong>{renderText(r.options[r.correct] ?? '')}</strong>
                              {r.chosen !== null && r.chosen !== undefined && r.options[r.chosen] !== undefined && (
                                <span className="muted"> (you chose {renderText(r.options[r.chosen])})</span>
                              )}
                            </p>
                            {r.explain && <p className="muted">{renderText(r.explain)}</p>}
                          </div>
                        ))}
                    </div>
                  </>
                )}

                <div className="challenge-end">
                  {guest ? (
                    <button type="button" className="primary-btn" onClick={onClose}>
                      Learn "{result.topic}" properly on StudyPilot →
                    </button>
                  ) : (
                    <button type="button" className="primary-btn" onClick={onClose}>
                      Back to studying
                    </button>
                  )}
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

/* ---------------------------------------------------------------- class codes */
export function ClassPanel({ apiBase, studentId, xp, streak, onStartLesson }) {
  const [classes, setClasses] = useState(null)
  const [name, setName] = useState(getMyName)
  const [joinCode, setJoinCode] = useState(() => {
    try {
      return (new URLSearchParams(window.location.search).get('class') || '').toUpperCase()
    } catch {
      return ''
    }
  })
  const [newClass, setNewClass] = useState('')
  const [mode, setMode] = useState(joinCode ? 'join' : '')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  async function load() {
    try {
      if (getMyName()) await call(apiBase, studentId, '/api/class/sync', { xp, streak, name: getMyName() }).catch(() => null)
      const res = await call(apiBase, studentId, '/api/class/mine')
      setClasses(res.classes || [])
    } catch {
      setClasses([])
    }
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBase, studentId])

  async function act(path, body) {
    setBusy(true)
    setErr('')
    try {
      setMyName(name)
      await call(apiBase, studentId, path, body)
      setMode('')
      setNewClass('')
      setJoinCode('')
      if (window.location.search.includes('class=')) window.history.replaceState(null, '', window.location.pathname)
      await load()
    } catch (e) {
      setErr(e.message)
    }
    setBusy(false)
  }

  return (
    <section className="surface-card class-panel">
      <div className="saved-head">
        <div>
          <h3>My class</h3>
          <p className="muted">Learn with your classmates: one code, one scoreboard. Teachers see which topics the class finds hard.</p>
        </div>
        <div className="class-actions">
          <button type="button" className={`secondary-btn ${mode === 'join' ? 'active' : ''}`} onClick={() => setMode(mode === 'join' ? '' : 'join')}>
            Join with a code
          </button>
          <button type="button" className={`secondary-btn ${mode === 'create' ? 'active' : ''}`} onClick={() => setMode(mode === 'create' ? '' : 'create')}>
            Start a class
          </button>
        </div>
      </div>

      {mode && (
        <form
          className="class-form"
          onSubmit={(e) => {
            e.preventDefault()
            if (mode === 'join') act('/api/class/join', { code: joinCode, name })
            else act('/api/class/create', { name: newClass, owner_name: name })
          }}
        >
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Your name" maxLength={40} required />
          {mode === 'join' ? (
            <input
              value={joinCode}
              onChange={(e) => setJoinCode(e.target.value.toUpperCase())}
              placeholder="Class code, e.g. K7PM2Q"
              maxLength={8}
              required
              className="code-input"
            />
          ) : (
            <input value={newClass} onChange={(e) => setNewClass(e.target.value)} placeholder="Class name, e.g. SS2 Science A" maxLength={40} required />
          )}
          <button type="submit" className="primary-btn" disabled={busy}>
            {busy ? 'One moment…' : mode === 'join' ? 'Join' : 'Create'}
          </button>
        </form>
      )}
      {err && <p className="snap-error">{err}</p>}

      {classes === null && <p className="muted">Loading…</p>}
      {classes && classes.length === 0 && !mode && (
        <p className="saved-empty">You're not in a class yet. Ask your teacher or class rep for the code, or start one for your friends.</p>
      )}

      {(classes || []).map((c) => (
        <div key={c.code} className="class-card">
          <div className="class-head">
            <div>
              <strong>{c.name}</strong>
              <span className="muted">
                {' '}
                · {c.members} {c.members === 1 ? 'student' : 'students'} · code <b className="class-code">{c.code}</b>
              </span>
            </div>
          </div>
          <ol className="board">
            {c.board.slice(0, 10).map((b, i) => (
              <li key={i} className={b.me ? 'is-me' : ''}>
                <span>
                  {i === 0 ? '🥇 ' : i === 1 ? '🥈 ' : i === 2 ? '🥉 ' : ''}
                  {b.name}
                </span>
                <span>
                  {b.xp} XP{b.streak > 1 ? ` · 🔥${b.streak}` : ''}
                </span>
              </li>
            ))}
          </ol>
          {c.is_owner && c.insight && (c.insight.hard_topics.length > 0 || c.insight.mistakes.length > 0) && (
            <div className="class-insight">
              <h4>What your class finds hard</h4>
              {c.insight.hard_topics.map((t) => (
                <div key={t.topic} className="insight-row">
                  <span>
                    <strong>{t.topic}</strong> · {t.students} {t.students === 1 ? 'student' : 'students'} below 50% (average {t.average}%)
                  </span>
                  {onStartLesson && (
                    <button type="button" className="link-btn" onClick={() => onStartLesson(t.topic)}>
                      Open lesson
                    </button>
                  )}
                </div>
              ))}
              {c.insight.mistakes.map((m, i) => (
                <div key={i} className="insight-row">
                  <span>
                    Common mistake in {m.topic}: <em>{m.mistake}</em> ({m.students})
                  </span>
                </div>
              ))}
            </div>
          )}
          {c.is_owner && (
            <ShareRow
              text={`Join our class "${c.name}" on StudyPilot. Use the code ${c.code}.`}
              link={appLink(`class=${c.code}`)}
              label="Invite on WhatsApp"
            />
          )}
        </div>
      ))}
    </section>
  )
}

/* ---------------------------------------------------------------- exam-night rescue */
export function RescueMode({ apiPost, subject, educationLevel, defaultTopics = [], weakTopics = [], renderMarkdown, onMock }) {
  const [topics, setTopics] = useState(() => Array.from(new Set([...weakTopics, ...defaultTopics])).slice(0, 4).join(', '))
  const [hours, setHours] = useState(4)
  const [exam, setExam] = useState('')
  const [plan, setPlan] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const list = useMemo(
    () =>
      topics
        .split(/[,\n;]+/)
        .map((t) => t.trim())
        .filter(Boolean)
        .slice(0, 8),
    [topics]
  )

  async function makePlan(e) {
    e.preventDefault()
    setBusy(true)
    setErr('')
    try {
      const res = await apiPost('/api/rescue-plan', { subject, topics: list, education_level: educationLevel, exam, hours_left: Number(hours) })
      setPlan(res)
      try {
        window.localStorage.setItem('studypilot_rescue', JSON.stringify({ ...res, savedAt: Date.now() }))
      } catch {
        /* ignore */
      }
    } catch (ex) {
      setErr(ex.message)
    }
    setBusy(false)
  }

  useEffect(() => {
    try {
      const old = JSON.parse(window.localStorage.getItem('studypilot_rescue') || 'null')
      if (old && Date.now() - old.savedAt < 36 * 3600 * 1000) setPlan(old)
    } catch {
      /* ignore */
    }
  }, [])

  return (
    <div className="rescue">
      <div className="rescue-hero">
        <h3>Exam tomorrow? Let's use tonight well.</h3>
        <p className="muted">
          Tell me what's coming out and how much time you have. You'll get a calm plan: the points examiners love, the traps, a
          bedtime, then a 10-question mock to check yourself.
        </p>
      </div>
      <form className="rescue-form" onSubmit={makePlan}>
        <label>
          Which exam?
          <input value={exam} onChange={(e) => setExam(e.target.value)} placeholder="e.g. WAEC Chemistry Paper 2, MTH 101 exam" maxLength={80} />
        </label>
        <label>
          Topics (separate with commas)
          <textarea value={topics} onChange={(e) => setTopics(e.target.value)} rows={2} placeholder="e.g. Mole concept, Electrolysis, Organic chemistry" />
        </label>
        <label>
          Hours left tonight
          <select value={hours} onChange={(e) => setHours(e.target.value)}>
            {[1, 2, 3, 4, 5, 6].map((h) => (
              <option key={h} value={h}>
                {h} {h === 1 ? 'hour' : 'hours'}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" className="primary-btn" disabled={busy || list.length === 0}>
          {busy ? 'Making your plan…' : 'Make my rescue plan'}
        </button>
      </form>
      {err && <p className="snap-error">{err}</p>}
      {plan && (
        <div className="rescue-plan">
          {renderMarkdown ? renderMarkdown(plan.markdown) : <pre>{plan.markdown}</pre>}
          <div className="rescue-next">
            <button type="button" className="primary-btn" onClick={() => onMock(plan.topics || list)}>
              Now test me: 10-question mock
            </button>
            <span className="muted">Saved on this phone, so it still opens with no data.</span>
          </div>
        </div>
      )}
    </div>
  )
}

/* ---------------------------------------------------------------- daily reminder */
function pad(n) {
  return String(n).padStart(2, '0')
}

export function ReminderCard() {
  const [time, setTime] = useState(() => {
    try {
      return window.localStorage.getItem('studypilot_reminder_time') || '19:00'
    } catch {
      return '19:00'
    }
  })
  const [done, setDone] = useState(false)

  const { googleUrl, icsUrl } = useMemo(() => {
    const [hh, mm] = time.split(':').map((x) => parseInt(x, 10) || 0)
    const start = new Date()
    start.setHours(hh, mm, 0, 0)
    if (start < new Date()) start.setDate(start.getDate() + 1)
    const end = new Date(start.getTime() + 20 * 60000)
    const local = (d) => `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}T${pad(d.getHours())}${pad(d.getMinutes())}00`
    const link = appLink('source=reminder')
    const title = '📚 StudyPilot: 20 minutes of study'
    const details = `Keep your streak going! One lesson or 10 CBT questions is enough. ${link}`
    const g =
      'https://calendar.google.com/calendar/render?action=TEMPLATE' +
      `&text=${encodeURIComponent(title)}&dates=${local(start)}/${local(end)}` +
      `&details=${encodeURIComponent(details)}&recur=${encodeURIComponent('RRULE:FREQ=DAILY')}`
    const ics = [
      'BEGIN:VCALENDAR',
      'VERSION:2.0',
      'PRODID:-//StudyPilot//Reminder//EN',
      'BEGIN:VEVENT',
      `UID:studypilot-daily-${Date.now()}@studypilot`,
      `DTSTAMP:${local(new Date())}`,
      `DTSTART:${local(start)}`,
      `DTEND:${local(end)}`,
      'RRULE:FREQ=DAILY',
      `SUMMARY:${title}`,
      `DESCRIPTION:${details}`,
      `URL:${link}`,
      'BEGIN:VALARM',
      'TRIGGER:PT0M',
      'ACTION:DISPLAY',
      'DESCRIPTION:Time to study',
      'END:VALARM',
      'END:VEVENT',
      'END:VCALENDAR',
    ].join('\r\n')
    return { googleUrl: g, icsUrl: `data:text/calendar;charset=utf-8,${encodeURIComponent(ics)}` }
  }, [time])

  const remember = () => {
    try {
      window.localStorage.setItem('studypilot_reminder_time', time)
    } catch {
      /* ignore */
    }
    setDone(true)
  }

  return (
    <section className="surface-card reminder-card">
      <div>
        <h3>Daily study reminder</h3>
        <p className="muted">Your phone reminds you every day at the same time. 20 minutes a day beats 5 hours the night before.</p>
      </div>
      <div className="reminder-row">
        <label>
          Remind me at
          <input type="time" value={time} onChange={(e) => setTime(e.target.value || '19:00')} />
        </label>
        <a className="primary-btn" href={googleUrl} target="_blank" rel="noreferrer" onClick={remember}>
          Add to Google Calendar
        </a>
        <a className="secondary-btn" href={icsUrl} download="StudyPilot-reminder.ics" onClick={remember}>
          iPhone / other calendar
        </a>
      </div>
      {done && <p className="muted reminder-done">Done! Save the event in your calendar and you'll get a nudge every day at {time}.</p>}
    </section>
  )
}