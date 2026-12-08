import { NavLink, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { homePathForRole, useAuth } from './auth'
import Login from './pages/Login'
import Shop from './pages/Shop'
import Apply from './pages/Apply'
import Commitment from './pages/Commitment'
import MyRmas from './pages/MyRmas'
import RmaDetailPage from './pages/RmaDetail'
import CsWorkspace from './pages/CsWorkspace'
import Warehouse from './pages/Warehouse'
import Finance from './pages/Finance'
import Dispatch from './pages/Dispatch'
import Drill from './pages/Drill'
import Pending from './pages/Pending'
import CollabEntry from './pages/CollabEntry'
import CollabGrantDetail from './pages/CollabGrantDetail'

const NAV = [
  { to: '/shop', label: '商城/订单', roles: ['customer', 'admin'] },
  { to: '/apply', label: '申请售后', roles: ['customer', 'admin'] },
  { to: '/commitment', label: '承诺说明', roles: 'all' as const },
  { to: '/my-rmas', label: '我的售后', roles: ['customer'] },
  { to: '/cs', label: '客服处理', roles: ['cs', 'admin'] },
  { to: '/warehouse', label: '仓检差异', roles: ['warehouse', 'admin'] },
  { to: '/finance', label: '财务退款', roles: ['finance', 'cs', 'admin'] },
  { to: '/dispatch', label: '库存补发', roles: ['dispatch', 'warehouse', 'admin'] },
  { to: '/collab', label: '供应商协同', roles: ['customer', 'cs', 'admin', 'supplier'] },
  { to: '/pending', label: '未完事项', roles: 'all' as const },
  { to: '/drill', label: '演练中心', roles: ['customer', 'cs', 'warehouse', 'finance', 'dispatch', 'admin'] },
]

function Shell() {
  const { user, logout } = useAuth()
  const nav = useNavigate()
  const loc = useLocation()
  if (!user) return <Navigate to="/login" replace state={{ from: loc.pathname }} />
  const items = NAV.filter((n) => n.roles === 'all' || user.role === 'admin' || (n.roles as string[]).includes(user.role))
  return (
    <div className="app-shell">
      <header className="topbar">
        <NavLink to={homePathForRole(user.role)} className="brand">
          <span className="brand-logo">🛒</span>
          <span>售后退换货演练平台</span>
        </NavLink>
        <nav className="nav">
          {items.map((n) => (
            <NavLink key={n.to} to={n.to} className={({ isActive }) => (isActive ? 'active' : '')}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="top-user">
          <div className="who">
            {user.name}
            <small>{user.role === 'customer' ? '顾客' : { cs: '客服', warehouse: '仓管', finance: '财务', dispatch: '补发岗', admin: '管理员', supplier: '供应商（限域）' }[user.role] || user.role} · {user.username}</small>
          </div>
          <div className="avatar">{user.name.slice(0, 1)}</div>
          <button className="btn-logout" onClick={() => { logout(); nav('/login') }}>退出</button>
        </div>
      </header>
      <main className="page" key={loc.pathname}>
        <Routes>
          <Route path="/shop" element={<Shop />} />
          <Route path="/apply" element={<Apply />} />
          <Route path="/commitment" element={<Commitment />} />
          <Route path="/my-rmas" element={<MyRmas />} />
          <Route path="/rma/:id" element={<RmaDetailPage />} />
          <Route path="/cs" element={<CsWorkspace />} />
          <Route path="/warehouse" element={<Warehouse />} />
          <Route path="/finance" element={<Finance />} />
          <Route path="/dispatch" element={<Dispatch />} />
          <Route path="/collab" element={<CollabEntry />} />
          <Route path="/collab/grant/:id" element={<CollabGrantDetail />} />
          <Route path="/pending" element={<Pending />} />
          <Route path="/drill" element={<Drill />} />
          <Route path="*" element={<Navigate to={homePathForRole(user.role)} replace />} />
        </Routes>
      </main>
      <footer style={{ textAlign: 'center', color: '#9aa3b5', fontSize: 12, padding: '18px' }}>
        本地演练环境 · 承运 / 库存 / 款项均为本地模拟，不接真实商店、快递或银行 · 金额单位：分（页面显示元）
      </footer>
    </div>
  )
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/*" element={<Shell />} />
    </Routes>
  )
}
