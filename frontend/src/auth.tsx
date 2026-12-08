import React, { createContext, useContext, useEffect, useState } from 'react'
import { api, clearAuth, getUser, saveAuth, type UserInfo } from './api'

interface AuthCtx {
  user: UserInfo | null
  login: (username: string, password: string) => Promise<UserInfo>
  logout: () => void
  refresh: () => void
}

const Ctx = createContext<AuthCtx | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserInfo | null>(() => getUser())

  useEffect(() => {
    // 启动时若有令牌，拉取一次最新身份（令牌过期会在首个请求 401 时由页面处理）
    if (user) {
      api.get('/auth/me').then((u) => {
        const nu = u as UserInfo
        saveAuth(localStorage.getItem('aftersales_token') || '', nu)
        setUser(nu)
      }).catch(() => {
        clearAuth()
        setUser(null)
      })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const login = async (username: string, password: string) => {
    const r = await api.login(username, password)
    saveAuth(r.token, r.user)
    setUser(r.user)
    return r.user
  }
  const logout = () => {
    clearAuth()
    setUser(null)
  }
  const refresh = () => setUser(getUser())

  return <Ctx.Provider value={{ user, login, logout, refresh }}>{children}</Ctx.Provider>
}

export function useAuth(): AuthCtx {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}

export function homePathForRole(role: string): string {
  switch (role) {
    case 'cs': return '/cs'
    case 'warehouse': return '/warehouse'
    case 'finance': return '/finance'
    case 'dispatch': return '/dispatch'
    case 'supplier': return '/collab'
    case 'admin': return '/drill'
    default: return '/shop'
  }
}
