/* Snap a question (camera) and Ask by voice (microphone) for the tutor. */
import React, { useEffect, useRef, useState } from 'react'

/* Shrink the photo on the phone before sending: a 4 MB camera photo becomes ~150-250 KB.
   Saves the student's data and makes the upload fast on 3G. */
function shrinkImage(file, maxSide = 1600, quality = 0.82) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => {
      try {
        const scale = Math.min(1, maxSide / Math.max(img.naturalWidth, img.naturalHeight))
        const w = Math.max(1, Math.round(img.naturalWidth * scale))
        const h = Math.max(1, Math.round(img.naturalHeight * scale))
        const canvas = document.createElement('canvas')
        canvas.width = w
        canvas.height = h
        const ctx = canvas.getContext('2d')
        ctx.fillStyle = '#fff' // transparent PNGs become white, not black
        ctx.fillRect(0, 0, w, h)
        ctx.drawImage(img, 0, 0, w, h)
        const full = canvas.toDataURL('image/jpeg', quality)
        // a small copy to show in the chat
        const ts = Math.min(1, 360 / Math.max(w, h))
        const tc = document.createElement('canvas')
        tc.width = Math.round(w * ts)
        tc.height = Math.round(h * ts)
        tc.getContext('2d').drawImage(canvas, 0, 0, tc.width, tc.height)
        resolve({ dataUrl: full, preview: tc.toDataURL('image/jpeg', 0.7) })
      } catch (e) {
        reject(e)
      } finally {
        URL.revokeObjectURL(url)
      }
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      reject(new Error("That file isn't a photo we can open. Try a JPG or PNG."))
    }
    img.src = url
  })
}

export function SnapButton({ onPhoto, disabled, label = '📷 Snap a question', className = 'secondary-btn snap-btn' }) {
  const inputRef = useRef(null)
  const [preparing, setPreparing] = useState(false)
  const [err, setErr] = useState('')

  const onChange = async (e) => {
    const file = e.target.files && e.target.files[0]
    e.target.value = '' // let the same photo be picked again
    if (!file) return
    setErr('')
    setPreparing(true)
    try {
      const { dataUrl, preview } = await shrinkImage(file)
      await onPhoto(dataUrl, preview)
    } catch (ex) {
      setErr(ex?.message || 'Something went wrong with that photo.')
    } finally {
      setPreparing(false)
    }
  }

  return (
    <>
      <button type="button" className={className} disabled={disabled || preparing} onClick={() => inputRef.current?.click()}>
        {preparing ? 'Getting photo ready…' : label}
      </button>
      <input ref={inputRef} type="file" accept="image/*" capture="environment" hidden onChange={onChange} />
      {err && <span className="snap-error">{err}</span>}
    </>
  )
}

/* Speech to text with the phone's own voice typing (Chrome on Android, Safari on iPhone).
   Hidden on browsers that can't do it. */
export function VoiceButton({ onText, disabled }) {
  const recRef = useRef(null)
  const [listening, setListening] = useState(false)
  const [supported, setSupported] = useState(false)
  const [hint, setHint] = useState('')

  useEffect(() => {
    setSupported(Boolean(window.SpeechRecognition || window.webkitSpeechRecognition))
    return () => {
      try {
        recRef.current?.abort()
      } catch {
        /* ignore */
      }
    }
  }, [])

  if (!supported) return null

  const start = () => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition
    const rec = new SR()
    rec.lang = 'en-NG' // Nigerian English; the phone falls back to English if it doesn't have it
    rec.interimResults = true
    rec.continuous = false
    rec.maxAlternatives = 1
    let finalText = ''
    rec.onresult = (ev) => {
      let interim = ''
      for (let i = ev.resultIndex; i < ev.results.length; i += 1) {
        const t = ev.results[i][0].transcript
        if (ev.results[i].isFinal) finalText += t
        else interim += t
      }
      onText((finalText + interim).trim(), false)
    }
    rec.onerror = (ev) => {
      if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') setHint('Allow the microphone for this site to talk to your tutor.')
      else if (ev.error === 'no-speech') setHint("I didn't hear anything. Tap the mic and speak a little louder.")
      else if (ev.error === 'network') setHint('Voice typing needs data. Type your question instead.')
    }
    rec.onend = () => {
      setListening(false)
      if (finalText.trim()) onText(finalText.trim(), true)
    }
    recRef.current = rec
    setHint('')
    try {
      rec.start()
      setListening(true)
    } catch {
      setListening(false)
    }
  }

  const stop = () => {
    try {
      recRef.current?.stop()
    } catch {
      /* ignore */
    }
  }

  return (
    <>
      <button
        type="button"
        className={`mic-btn ${listening ? 'is-listening' : ''}`}
        onClick={listening ? stop : start}
        disabled={disabled}
        aria-label={listening ? 'Stop listening' : 'Ask by voice'}
        title={listening ? 'Tap to stop' : 'Ask by voice'}
      >
        {listening ? '■' : '🎙'}
      </button>
      {hint && <span className="snap-error">{hint}</span>}
    </>
  )
}