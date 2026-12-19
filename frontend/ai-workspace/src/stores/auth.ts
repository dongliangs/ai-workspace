/**
 * 认证状态管理（Pinia Store）
 * ===========================================================================
 * 职责：
 *   集中管理登录态（access token、用户信息），提供 login / register / logout 等方法，
 *   并通过 localStorage 持久化 access token，刷新页面后继续使用 Bearer 鉴权。
 * ===========================================================================
 */
import { ref, computed } from 'vue'
import { defineStore } from 'pinia'
import { registerApi, loginApi, authMe } from '@/api/auth'
import { trackEvent } from '@/utils/observability'

/**
 * 用户信息。
 */
export interface AuthUser {
  email: string
  nickname: string
  id?: number,
  is_active: boolean
}

/**
 * 登录接口返回的数据结构。
 */
export interface AuthState {
  access_token: string
  user: AuthUser
}

/* -------------------------------------------------------------------------- */
/*  存储 key                                                                   */
/* -------------------------------------------------------------------------- */

const TOKEN_KEY = 'aws_auth_state'
const REMEMBER_KEY = 'aws_auth_remember'
const USER_INFO = 'auth_user'

const EMAIL_RE = /^[\w.+-]+@[\w-]+\.[\w.-]+$/

function loadPersistedToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? ''
  } catch {
    return ''
  }
}

function loadUserInfo(): AuthUser | null {
  try {
    const user = localStorage.getItem(USER_INFO)
    return user ? JSON.parse(user) : null
  } catch {
    return null
  }
}

function persistToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token)
}

function saveUserInfo(info: AuthUser) {
  localStorage.setItem(USER_INFO, JSON.stringify(info))
}

function clearPersistedState() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_INFO)
}

/* -------------------------------------------------------------------------- */
/*  Store 定义                                                                 */
/* -------------------------------------------------------------------------- */

export const useAuthStore = defineStore('auth', () => {
  // 恢复 access token 和用户展示信息。
  const token = ref<string>(loadPersistedToken())
  const user = ref<AuthUser | null>(loadUserInfo())

  const loading = ref(false)
  const error = ref('')

  const isAuthenticated = computed(() => !!token.value)

  /* -------------------------------------------------------------------------- */
  /*  登录                                                                       */
  /* -------------------------------------------------------------------------- */

  /**
   * 登录。
   *
   * @param email    邮箱
   * @param password 密码
   * @param remember 是否记住邮箱
   */
  async function login(email: string, password: string, remember: boolean) {
    error.value = ''
    email = email.trim()

    if (!email) {
      error.value = '请输入邮箱'
      throw new Error(error.value)
    }
    if (!EMAIL_RE.test(email)) {
      error.value = '邮箱格式不正确'
      throw new Error(error.value)
    }
    if (!password) {
      error.value = '请输入密码'
      throw new Error(error.value)
    }
    if (password.length < 6) {
      error.value = '密码至少 6 位'
      throw new Error(error.value)
    }

    loading.value = true
    const startedAt = performance.now()
    try {
      const result: AuthState = await loginApi(email, password)
      if (result.access_token) {
        token.value = result.access_token
        user.value = result.user
        persistToken(result.access_token)
        saveUserInfo(result.user)
      }

      // “记住我”只保存邮箱，不保存密码和长期 Cookie。
      if (remember) {
        localStorage.setItem(REMEMBER_KEY, JSON.stringify({ email }))
      } else {
        localStorage.removeItem(REMEMBER_KEY)
      }
      trackEvent('login_success', {
        duration_ms: Math.round(performance.now() - startedAt),
      })
    } catch (err) {
      trackEvent(
        'login_error',
        {
          duration_ms: Math.round(performance.now() - startedAt),
          error_message: err instanceof Error ? err.message : String(err),
        },
        { level: 'warn' },
      )
      throw err
    } finally {
      loading.value = false
    }
  }

  /* -------------------------------------------------------------------------- */
  /*  注册                                                                       */
  /* -------------------------------------------------------------------------- */

  async function register(email: string, password: string, confirm: string, nickname: string) {
    error.value = ''
    email = email.trim()

    if (!email) {
      error.value = '请输入邮箱'
      throw new Error(error.value)
    }
    if (!EMAIL_RE.test(email)) {
      error.value = '邮箱格式不正确'
      throw new Error(error.value)
    }
    if (!password) {
      error.value = '请输入密码'
      throw new Error(error.value)
    }
    if (password.length < 6) {
      error.value = '密码至少 6 位'
      throw new Error(error.value)
    }
    if (password !== confirm) {
      error.value = '两次输入的密码不一致'
      throw new Error(error.value)
    }

    loading.value = true
    const startedAt = performance.now()
    try {
      const result = await registerApi({
        email,
        password,
        confirm_password: confirm,
        nickname,
      })

      if (result.access_token) {
        token.value = result.access_token
        persistToken(result.access_token)
      }
      trackEvent('register_success', {
        duration_ms: Math.round(performance.now() - startedAt),
      })
    } catch (err) {
      trackEvent(
        'register_error',
        {
          duration_ms: Math.round(performance.now() - startedAt),
          error_message: err instanceof Error ? err.message : String(err),
        },
        { level: 'warn' },
      )
      throw err
    } finally {
      loading.value = false
    }
  }

  /* -------------------------------------------------------------------------- */
  /*  登出                                                                       */
  /* -------------------------------------------------------------------------- */

  function logout() {
    token.value = ''
    user.value = null
    error.value = ''
    clearPersistedState()
  }

  /* -------------------------------------------------------------------------- */
  /*  辅助方法                                                                   */
  /* -------------------------------------------------------------------------- */

  /**
   * 读取“记住我”保存的邮箱。
   * 旧版本保存过密码时会立即迁移成只存邮箱。
   */
  function rememberedCredentials(): { email: string } {
    const raw = localStorage.getItem(REMEMBER_KEY)
    if (!raw) return { email: '' }

    try {
      const value = JSON.parse(raw) as string | { email?: string }
      const email = typeof value === 'string' ? value : value.email ?? ''
      if (email) localStorage.setItem(REMEMBER_KEY, JSON.stringify({ email }))
      return { email }
    } catch {
      return { email: raw }
    }
  }

  function clearError() {
    error.value = ''
  }

  async function authCurrentUser() {
    loading.value = true
    try {
      const result: AuthUser = await authMe()
      user.value = result
      if (result?.is_active) {
        saveUserInfo(result)
      }
    } catch (e) {
      console.error(e)
    } finally {
      loading.value = false
    }
  }

  return {
    token,
    user,
    loading,
    error,
    isAuthenticated,
    login,
    register,
    logout,
    rememberedCredentials,
    clearError,
    authCurrentUser,
  }
})
