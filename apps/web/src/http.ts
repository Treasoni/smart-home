export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

export async function request<T>(path: string, method = 'GET', data?: object, timeout = 8000): Promise<T> {
  let response: Response
  try {
    response = await fetch('/api/' + path, {
      method,
      signal: AbortSignal.timeout(timeout),
      cache: 'no-store',
      headers: {
        ...(data ? { 'Content-Type': 'application/json' } : {}),
        ...(method !== 'GET' ? { 'X-Smart-Home': '1' } : {}),
      },
      body: data && JSON.stringify(data),
    })
  } catch {
    throw new ApiError(0, '无法连接本地服务，请检查连接后重试')
  }
  if (response.status === 401 && path !== 'auth/login') {
    window.dispatchEvent(new Event('session-expired'))
  }
  if (response.status === 204) return undefined as T
  const result = await response.json().catch(() => null)
  if (!response.ok || !result) {
    throw new ApiError(response.ok ? 0 : response.status, result?.detail || '本地服务暂时不可用，请稍后重试')
  }
  return result
}
