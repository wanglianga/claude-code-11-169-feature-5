import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { homePathForRole, useAuth } from '../auth'
import { ToastProvider } from '../components/ui'

export default function Login() {
  const { user, login } = useAuth()
  const nav = useNavigate()
  const [username, setUsername] = useState('lin')
  const [password, setPassword] = useState('demo123')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [accounts, setAccounts] = useState<any[]>([])

  useEffect(() => {
    if (user) nav(homePathForRole(user.role), { replace: true })
    api.demoAccounts().then((d) => setAccounts(d.accounts)).catch(() => {})
  }, [user, nav])

  const submit = async (u?: string, p?: string) => {
    setError('')
    setLoading(true)
    try {
      const usr = await login(u || username, p || password)
      nav(homePathForRole(usr.role), { replace: true })
    } catch (e: any) {
      setError(e.message || '登录失败')
    } finally {
      setLoading(false)
    }
  }

  return (
    <ToastProvider>
      <div className="login-wrap">
        <div className="login-card">
          <div className="login-logo">🔁</div>
          <h1>网店售后退换货演练平台</h1>
          <div className="sub">React + TypeScript + FastAPI + SQLite · 库存承诺协议 APPROVE_RESERVE_V1（客服批准即预留）</div>
          {error && <div className="login-err">{error}</div>}
          <form onSubmit={(e) => { e.preventDefault(); submit() }}>
            <label className="field">
              <span className="field-label">账号</span>
              <input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="如 lin / cs01 / wh01" autoComplete="username" />
            </label>
            <label className="field">
              <span className="field-label">密码</span>
              <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
            </label>
            <button className="btn btn-primary" style={{ width: '100%', padding: '11px', fontSize: 15 }} disabled={loading}>
              {loading ? '登录中…' : '登录进入演练'}
            </button>
          </form>
          <div className="quick-accounts">
            <div className="qa-title">演示账号（密码均为 demo123，点击一键填充并登录）</div>
            <div className="qa-grid">
              {accounts.map((a) => (
                <button key={a.username} type="button" className="qa-btn"
                  onClick={() => { setUsername(a.username); setPassword('demo123'); submit(a.username, 'demo123') }}>
                  <b>{a.name} · {a.username}</b>
                  <span>{({ customer: '顾客', cs: '客服', warehouse: '仓管', finance: '财务', dispatch: '补发岗', admin: '管理员', supplier: '供应商（限域）' } as any)[a.role]}
                    {a.username === 'wh02' ? '（争议复核）' : ''}</span>
                </button>
              ))}
            </div>
          </div>
          <p className="tiny mt-12" style={{ textAlign: 'center' }}>
            首次使用建议：管理员登录后到「演练中心」一键运行全部剧本；或用 lin 体验顾客申请流程。
          </p>
        </div>
      </div>
    </ToastProvider>
  )
}
