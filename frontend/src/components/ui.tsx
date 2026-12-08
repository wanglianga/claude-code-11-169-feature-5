import React, { createContext, useCallback, useContext, useState } from 'react'

// ------------------------------------------------------------ Toast
interface ToastMsg { id: number; type: 'success' | 'error' | 'info'; text: string }
const ToastCtx = createContext<(type: ToastMsg['type'], text: string) => void>(() => {})
export const useToast = () => useContext(ToastCtx)

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastMsg[]>([])
  const push = useCallback((type: ToastMsg['type'], text: string) => {
    const id = Date.now() + Math.random()
    setToasts((t) => [...t, { id, type, text }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 5200)
  }, [])
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toast-stack">
        {toasts.map((t) => (
          <div key={t.id} className={`toast toast-${t.type}`}>{t.text}</div>
        ))}
      </div>
    </ToastCtx.Provider>
  )
}

// ------------------------------------------------------------ 基础组件
export function Badge({ tone = 'gray', children }: { tone?: string; children: React.ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>
}

export function StatusBadge({ map, code }: { map: Record<string, { label: string; tone: string }>; code: string }) {
  const m = map[code] || { label: code, tone: 'gray' }
  return <Badge tone={m.tone}>{m.label}</Badge>
}

export function Card({ title, extra, children, className = '' }: {
  title?: React.ReactNode; extra?: React.ReactNode; children: React.ReactNode; className?: string
}) {
  return (
    <section className={`card ${className}`}>
      {title && (
        <header className="card-head">
          <h3>{title}</h3>
          {extra}
        </header>
      )}
      <div className="card-body">{children}</div>
    </section>
  )
}

export function Button({ children, onClick, variant = 'default', size, disabled, type = 'button', title }: {
  children: React.ReactNode; onClick?: () => void; variant?: 'default' | 'primary' | 'danger' | 'ghost' | 'success' | 'warn'
  ; size?: 'sm'; disabled?: boolean; type?: 'button' | 'submit'; title?: string
}) {
  return (
    <button type={type} title={title} disabled={disabled}
      className={`btn btn-${variant}${size === 'sm' ? ' btn-sm' : ''}`} onClick={onClick}>
      {children}
    </button>
  )
}

export function Modal({ open, title, onClose, children, wide }: {
  open: boolean; title: React.ReactNode; onClose: () => void; children: React.ReactNode; wide?: boolean
}) {
  if (!open) return null
  return (
    <div className="modal-mask" onClick={onClose}>
      <div className={`modal${wide ? ' modal-wide' : ''}`} onClick={(e) => e.stopPropagation()}>
        <header className="modal-head">
          <h3>{title}</h3>
          <button className="modal-x" onClick={onClose}>×</button>
        </header>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  )
}

export function Field({ label, children, hint, required }: {
  label: string; children: React.ReactNode; hint?: string; required?: boolean
}) {
  return (
    <label className="field">
      <span className="field-label">{required && <i className="req">*</i>}{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  )
}

export function Empty({ text = '暂无数据' }: { text?: string }) {
  return <div className="empty">{text}</div>
}

export function Loading({ text = '加载中…' }: { text?: string }) {
  return <div className="loading">{text}</div>
}

export function ErrorBox({ text }: { text: string }) {
  return <div className="error-box">{text}</div>
}

export function CheckList({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  return (
    <div className={`check-row ${ok ? 'check-ok' : 'check-bad'}`}>
      <span className="check-icon">{ok ? '✓' : '✗'}</span>
      <span>{children}</span>
    </div>
  )
}
