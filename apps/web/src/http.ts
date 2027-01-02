import { androidWrite, isAndroidHome } from './nativeHome'

export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly code?: string) {
    super(message)
  }
}

export async function fetchLocal(path: string, options: RequestInit): Promise<Response> {
  let response: Response
  try {
    response = isAndroidHome && options.method && options.method !== 'GET' && options.method !== 'HEAD'
      ? await androidWrite(path, options)
      : await fetch('/api/' + path, {
          ...options,
          cache: 'no-store',
          headers: {
            ...options.headers,
            ...(options.method && options.method !== 'GET' ? { 'X-Smart-Home': '1' } : {}),
          },
        })
  } catch {
    throw new ApiError(0, '无法连接本地服务，请检查连接后重试')
  }
  if (response.status === 401 && path !== 'auth/login') {
    window.dispatchEvent(new Event('session-expired'))
  }
  if (!response.ok) {
    const result = await response.json().catch(() => null)
    throw new ApiError(response.status, result?.detail || '本地服务暂时不可用，请稍后重试',
      response.headers.get('X-Error-Code') ?? undefined)
  }
  return response
}

export async function request<T>(path: string, method = 'GET', data?: object, timeout = 8000): Promise<T> {
  const response = await fetchLocal(path, {
    method, signal: AbortSignal.timeout(timeout),
    headers: data ? { 'Content-Type': 'application/json' } : {},
    body: data && JSON.stringify(data),
  })
  if (response.status === 204) return undefined as T
  const result = await response.json().catch(() => null)
  if (!result) throw new ApiError(0, '本地服务暂时不可用，请稍后重试')
  return result
}
