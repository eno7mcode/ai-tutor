import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import './style.css'

class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  render() {
    if (this.state.error) {
      return (
        <div
          style={{
            minHeight: '100vh',
            padding: '28px',
            background: '#07090e',
            color: '#eef1f7',
            fontFamily: 'system-ui, -apple-system, sans-serif'
          }}
        >
          <h2 style={{ marginTop: 0 }}>StudyPilot hit a display error</h2>
          <p style={{ color: '#98a2b3' }}>
            The app caught a render error instead of going blank.
          </p>
          <pre
            style={{
              padding: '14px',
              borderRadius: '10px',
              background: '#121726',
              color: '#ff9aa9',
              whiteSpace: 'pre-wrap'
            }}
          >
            {String(this.state.error?.message || this.state.error)}
          </pre>
          <button
            type="button"
            onClick={() => this.setState({ error: null })}
            style={{
              marginTop: '12px',
              padding: '10px 16px',
              borderRadius: '10px',
              border: 0,
              background: '#7c6cff',
              color: '#fff',
              fontWeight: 700,
              cursor: 'pointer'
            }}
          >
            Reload view
          </button>
        </div>
      )
    }

    return this.props.children
  }
}

// Installable app: register the offline helper (only in the built site, not during `npm run dev`).
if ('serviceWorker' in navigator && import.meta.env && import.meta.env.PROD) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => null)
  })
}

createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>
)