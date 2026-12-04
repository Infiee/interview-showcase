import axios from 'axios'
import { useAuthStore, type AuthUser } from '@/stores/auth-store'

export const api = axios.create({
  baseURL: '/api/v1',
  timeout: 35000,
})

api.interceptors.request.use((config) => {
  const token = useAuthStore.getState().auth.accessToken
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

export interface DemoPersona {
  email: string
  name: string
  role: 'super_admin' | 'internal_bd' | 'advertiser'
  title: string
  tenant_id: string
  tenant_name: string
  tenant_code: string
  plan_tier: string
}

let bootstrappingPromise: Promise<void> | null = null

export async function ensureAuthSession(): Promise<void> {
  const { accessToken, user, setSession } = useAuthStore.getState().auth
  if (accessToken && user) return

  if (!bootstrappingPromise) {
    bootstrappingPromise = (async () => {
      try {
        const res = await axios.post<{ access_token: string; user: AuthUser }>(
          '/api/v1/auth/switch-persona',
          { email: 'director@adnexus.cn' }
        )
        setSession(res.data.access_token, res.data.user)
      } finally {
        bootstrappingPromise = null
      }
    })()
  }
  await bootstrappingPromise
}

export async function switchPersonaByEmail(email: string): Promise<AuthUser> {
  const res = await api.post<{ access_token: string; user: AuthUser }>(
    '/auth/switch-persona',
    { email }
  )
  useAuthStore.getState().auth.setSession(res.data.access_token, res.data.user)
  return res.data.user
}
