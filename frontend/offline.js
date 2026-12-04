/* Offline + data saver helpers for StudyPilot.
   - Every finished lesson is kept on the phone (last 15), so it opens with no data.
   - "Data saver" stops video pictures and the extra background downloads.
   - Install button for the home-screen app. */
import { createElement as h, useEffect, useState } from 'react'

const SAVED_KEY = 'studypilot_saved_lessons'
const SAVER_KEY = 'studypilot_data_saver'
const MAX_SAVED = 15

function readSaved() {
  try {
    const list = JSON.parse(localStorage.getItem(SAVED_KEY) || '[]')
    return Array.isArray(list) ? list : []
  } catch {
    return []
  }
}

function writeSaved(list) {
  // if the phone's storage is full, drop the oldest lessons until it fits
  let items = list.slice(0, MAX_SAVED)
  while (items.length) {
    try {
      localStorage.setItem(SAVED_KEY, JSON.stringify(items))
      window.dispatchEvent(new Event('studypilot-saved-changed'))
      return true
    } catch {
      items = items.slice(0, -1)
    }
  }
  return false
}

const keyOf = (topic) => String(topic || '').trim().toLowerCase()

export function saveOfflineLesson({ topic, subject, text, sources = [], videos = [] }) {
  if (!topic || !text || text.length < 400) return
  const rest = readSaved().filter((x) => keyOf(x.topic) !== keyOf(topic))
  const slimSources = (sources || []).slice(0, 6).map((s) => ({ url: s.url, source: s.source, title: s.title }))
  const slimVideos = (videos || []).slice(0, 3).map((v) => ({ url: v.url, title: v.title, channel: v.channel, video_id: v.video_id, id: v.id }))
  writeSaved([{ topic, subject, text, sources: slimSources, videos: slimVideos, savedAt: Date.now() }, ...rest])
}

export function listOfflineLessons() {
  return readSaved()
}

export function findOfflineLesson(topic) {
  const k = keyOf(topic)
  if (!k) return null
  const list = readSaved()
  return list.find((x) => keyOf(x.topic) === k) || list.find((x) => keyOf(x.topic).includes(k) || k.includes(keyOf(x.topic))) || null
}

export function removeOfflineLesson(topic) {
  writeSaved(readSaved().filter((x) => keyOf(x.topic) !== keyOf(topic)))
}

export function isDataSaver() {
  try {
    return localStorage.getItem(SAVER_KEY) === '1'
  } catch {
    return false
  }
}

export function setDataSaver(on) {
  try {
    localStorage.setItem(SAVER_KEY, on ? '1' : '0')
  } catch {
    /* ignore */
  }
  window.dispatchEvent(new Event('studypilot-saver-changed'))
}

export function useDataSaver() {
  const [on, setOn] = useState(isDataSaver)
  useEffect(() => {
    const f = () => setOn(isDataSaver())
    window.addEventListener('studypilot-saver-changed', f)
    return () => window.removeEventListener('studypilot-saver-changed', f)
  }, [])
  return [on, (v) => setDataSaver(v)]
}

export function useOnline() {
  const [online, setOnline] = useState(typeof navigator === 'undefined' ? true : navigator.onLine !== false)
  useEffect(() => {
    const up = () => setOnline(true)
    const down = () => setOnline(false)
    window.addEventListener('online', up)
    window.addEventListener('offline', down)
    return () => {
      window.removeEventListener('online', up)
      window.removeEventListener('offline', down)
    }
  }, [])
  return online
}

function useSavedLessons() {
  const [list, setList] = useState(readSaved)
  useEffect(() => {
    const f = () => setList(readSaved())
    window.addEventListener('studypilot-saved-changed', f)
    window.addEventListener('storage', f)
    return () => {
      window.removeEventListener('studypilot-saved-changed', f)
      window.removeEventListener('storage', f)
    }
  }, [])
  return list
}

/* ---- install as an app ---- */
let deferredPrompt = null
if (typeof window !== 'undefined') {
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault()
    deferredPrompt = e
    window.dispatchEvent(new Event('studypilot-can-install'))
  })
  window.addEventListener('appinstalled', () => {
    deferredPrompt = null
    window.dispatchEvent(new Event('studypilot-can-install'))
  })
}

function isStandalone() {
  try {
    return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true
  } catch {
    return false
  }
}

const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent || '')

export function InstallAppButton() {
  const [, force] = useState(0)
  const [tip, setTip] = useState(false)
  useEffect(() => {
    const f = () => force((n) => n + 1)
    window.addEventListener('studypilot-can-install', f)
    return () => window.removeEventListener('studypilot-can-install', f)
  }, [])
  if (isStandalone()) return null
  const canPrompt = Boolean(deferredPrompt)
  if (!canPrompt && !isIOS()) return null

  const onClick = async () => {
    if (deferredPrompt) {
      deferredPrompt.prompt()
      try {
        await deferredPrompt.userChoice
      } catch {
        /* ignore */
      }
      deferredPrompt = null
      force((n) => n + 1)
    } else {
      setTip((t) => !t)
    }
  }
  return h(
    'div',
    { className: 'install-strip' },
    h(
      'div',
      { className: 'install-copy' },
      h('strong', null, 'Put StudyPilot on your phone'),
      h('span', null, 'Opens like an app, starts faster and keeps your lessons for when you have no data.')
    ),
    h('button', { type: 'button', className: 'primary-btn install-btn', onClick }, 'Install app'),
    tip &&
      h(
        'p',
        { className: 'install-tip' },
        'On iPhone: tap the Share button (the square with an arrow) at the bottom of Safari, then "Add to Home Screen".'
      )
  )
}

export function OfflineBanner() {
  const online = useOnline()
  if (online) return null
  return h(
    'div',
    { className: 'offline-banner', role: 'status' },
    h('strong', null, 'No internet right now. '),
    'Your saved lessons still open. New lessons and the tutor need data.'
  )
}

const ago = (t) => {
  const m = Math.round((Date.now() - t) / 60000)
  if (m < 60) return m <= 1 ? 'just now' : `${m} min ago`
  const hrs = Math.round(m / 60)
  if (hrs < 24) return `${hrs} h ago`
  const d = Math.round(hrs / 24)
  return d === 1 ? 'yesterday' : `${d} days ago`
}

export function SavedLessons({ onOpen }) {
  const list = useSavedLessons()
  const [saver, setSaver] = useDataSaver()
  return h(
    'section',
    { className: 'saved-lessons surface-card' },
    h(
      'div',
      { className: 'saved-head' },
      h('div', null, h('h3', null, 'On your phone'), h('p', { className: 'muted' }, 'Lessons you finish are kept here. They open even with no data.')),
      h(
        'label',
        { className: 'saver-toggle', title: 'Uses less data: no video pictures and fewer extra downloads' },
        h('input', { type: 'checkbox', checked: saver, onChange: (e) => setSaver(e.target.checked) }),
        h('span', { className: 'saver-track', 'aria-hidden': true }),
        h('span', null, 'Data saver')
      )
    ),
    list.length === 0
      ? h('p', { className: 'saved-empty' }, 'Nothing saved yet. Finish a lesson and it will appear here.')
      : h(
          'div',
          { className: 'saved-list' },
          list.map((x) =>
            h(
              'div',
              { key: x.topic, className: 'saved-item' },
              h(
                'button',
                { type: 'button', className: 'saved-open', onClick: () => onOpen(x) },
                h('span', { className: 'saved-topic' }, x.topic),
                h('span', { className: 'saved-meta' }, `${x.subject && x.subject !== 'General' ? x.subject + ' · ' : ''}saved ${ago(x.savedAt)}`)
              ),
              h(
                'button',
                { type: 'button', className: 'saved-remove', 'aria-label': `Remove ${x.topic}`, onClick: () => removeOfflineLesson(x.topic) },
                '×'
              )
            )
          )
        )
  )
}