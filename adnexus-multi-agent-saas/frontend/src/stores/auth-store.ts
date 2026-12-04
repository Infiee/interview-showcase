import { create } from 'zustand'
import { getCookie, setCookie, removeCookie } from '@/lib/cookies'

const ACCESS_TOKEN_KEY = 'adnexus_access_token'
const USER_INFO_KEY = 'adnexus_user_info'

export interface AuthUser {
  id: string
  email: string
  name: string
  role: 'super_admin' | 'internal_bd' | 'advertiser'
  title: string
  tenant_id: string
  tenant_name: string
  tenant_code: string
  plan_tier: string
}

interface AuthState {
  auth: {
    user: AuthUser | null
    setUser: (user: AuthUser | null) => void
    accessToken: string
    setAccessToken: (accessToken: string) => void
    setSession: (token: string, user: AuthUser) => void
    resetAccessToken: () => void
    reset: () => void
  }
}

function parseCookieJson<T>(raw: string | undefined, fallback: T): T {
  if (!raw) return fallback
  try {
    return JSON.parse(raw) as T
  } catch {
    return fallback
  }
}

export const useAuthStore = create<AuthState>()((set) => {
  const initToken = parseCookieJson<string>(getCookie(ACCESS_TOKEN_KEY), '')
  const initUser = parseCookieJson<AuthUser | null>(getCookie(USER_INFO_KEY), null)

  return {
    auth: {
      user: initUser,
      setUser: (user) =>
        set((state) => {
          if (user) {
            setCookie(USER_INFO_KEY, JSON.stringify(user))
          } else {
            removeCookie(USER_INFO_KEY)
          }
          return { ...state, auth: { ...state.auth, user } }
        }),
      accessToken: initToken,
      setAccessToken: (accessToken) =>
        set((state) => {
          setCookie(ACCESS_TOKEN_KEY, JSON.stringify(accessToken))
          return { ...state, auth: { ...state.auth, accessToken } }
        }),
      setSession: (accessToken, user) =>
        set((state) => {
          setCookie(ACCESS_TOKEN_KEY, JSON.stringify(accessToken))
          setCookie(USER_INFO_KEY, JSON.stringify(user))
          return { ...state, auth: { ...state.auth, accessToken, user } }
        }),
      resetAccessToken: () =>
        set((state) => {
          removeCookie(ACCESS_TOKEN_KEY)
          return { ...state, auth: { ...state.auth, accessToken: '' } }
        }),
      reset: () =>
        set((state) => {
          removeCookie(ACCESS_TOKEN_KEY)
          removeCookie(USER_INFO_KEY)
          return {
            ...state,
            auth: { ...state.auth, user: null, accessToken: '' },
          }
        }),
    },
  }
})
