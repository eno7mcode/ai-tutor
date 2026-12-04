/* "Tell me when my lesson is ready": phone notifications (Web Push) + a fallback for when the page is still running. */
import { createElement as h, useEffect, useState } from 'react'

const FLAG = 'studypilot_push_on'

const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent || '')
const isStandalone = () => {
  try {
    return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true
  } catch {
    return false
  }
}

export function pushSupported() {
  return typeof window !== 'undefined' && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
}

function keyToBytes(base64) {
  const padded = (base64 + '='.repeat((4 - (base64.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/')
  const raw = window.atob(padded)
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)))
}

function readyWorker(ms = 5000) {
  return Promise.race([navigator.serviceWorker.ready, new Promise((resolve) => setTimeout(() => resolve(null), ms))])
}

export async function turnOnNotifications(apiBase, studentId) {
  const permission = await Notification.requestPermission()
  if (permission !== 'granted') throw new Error('blocked')
  const reg = await readyWorker()
  if (!reg) throw new Error('no-worker')
  const r = await fetch(`${apiBase}/api/push/key`, { headers: { 'X-Student-Id': studentId } })
  if (!r.ok) throw new Error('no-key')
  const { key } = await r.json()
  let sub = await reg.pushManager.getSubscription()
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyToBytes(key) })
  const s = await fetch(`${apiBase}/api/push/subscribe`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Student-Id': studentId },
    body: JSON.stringify({ subscription: sub.toJSON() }),
  })
  if (!s.ok) throw new Error('save-failed')
  try {
    localStorage.setItem(FLAG, '1')
  } catch {
    /* ignore */
  }
  window.dispatchEvent(new Event('studypilot-push-changed'))
  return true
}

export function notificationsOn() {
  try {
    return pushSupported() && Notification.permission === 'granted' && localStorage.getItem(FLAG) === '1'
  } catch {
    return false
  }
}

/* If the page itself is still running in the background (e.g. a laptop tab), show the notification from here. */
export async function notifyLessonReady(topic) {
  try {
    if (!('Notification' in window) || Notification.permission !== 'granted' || document.visibilityState === 'visible') return
    const options = { body: `"${topic}" is written. Tap to start reading.`, tag: 'lesson-ready', icon: '/icons/icon-192.png', badge: '/icons/icon-192.png', data: { url: '/' } }
    const reg = pushSupported() ? await readyWorker(2000) : null
    if (reg) await reg.showNotification('Your lesson is ready ✅', options)
    else new Notification('Your lesson is ready ✅', options)
  } catch {
    /* ignore */
  }
}

export function NotifyMeButton({ apiBase, studentId }) {
  const [on, setOn] = useState(notificationsOn)
  const [state, setState] = useState('')

  useEffect(() => {
    const f = () => setOn(notificationsOn())
    window.addEventListener('studypilot-push-changed', f)
    return () => window.removeEventListener('studypilot-push-changed', f)
  }, [])

  const leaveLine = h('span', { className: 'notify-line' }, 'You can leave the app and come back. We keep writing your lesson.')

  if (!pushSupported()) {
    if (isIOS() && !isStandalone()) {
      return h('div', { className: 'notify-box' }, leaveLine, h('span', { className: 'notify-sub' }, 'To get a notification on iPhone, add StudyPilot to your Home Screen first.'))
    }
    return h('div', { className: 'notify-box' }, leaveLine)
  }
  if (on) {
    return h('div', { className: 'notify-box' }, leaveLine, h('span', { className: 'notify-on' }, "🔔 We'll send you a notification when it's ready."))
  }
  if (Notification.permission === 'denied') {
    return h('div', { className: 'notify-box' }, leaveLine, h('span', { className: 'notify-sub' }, 'Notifications are blocked for this site. You can allow them in your browser settings.'))
  }

  const click = async () => {
    setState('asking')
    try {
      await turnOnNotifications(apiBase, studentId)
      setOn(true)
      setState('')
    } catch (e) {
      setState(e?.message === 'blocked' ? 'blocked' : 'failed')
    }
  }

  return h(
    'div',
    { className: 'notify-box' },
    leaveLine,
    h(
      'button',
      { type: 'button', className: 'secondary-btn notify-btn', onClick: click, disabled: state === 'asking' },
      state === 'asking' ? 'One moment…' : '🔔 Notify me when it’s ready'
    ),
    state === 'blocked' && h('span', { className: 'notify-sub' }, "No problem. Just come back in a minute or two, and it'll be waiting."),
    state === 'failed' && h('span', { className: 'notify-sub' }, "Couldn't turn on notifications on this phone. Your lesson still keeps going: just come back.")
  )
}