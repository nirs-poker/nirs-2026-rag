let csrfToken = ''
let version = 0
export function sessionVersion() { return version }
export function setCsrfToken(value: string) { csrfToken = value; version++ }

export class HttpError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

export async function http<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const requestVersion = version
  const response = await fetch(path, {
    method, signal, credentials: 'same-origin',
    headers: method === 'GET' ? {} : { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
    body: method === 'GET' ? undefined : JSON.stringify(body ?? {}),
  })
  const data = await response.json().catch(() => { throw new HttpError(response.status, 'Сервер вернул некорректный ответ. Повторите запрос.') })
  if (!response.ok) {
    if (response.status === 401 && requestVersion === version && !path.includes('/auth/') && path !== '/api/me') window.dispatchEvent(new Event('poker-auth-expired'))
    throw new HttpError(response.status, typeof data.error === 'string' ? data.error : 'Запрос не выполнен.')
  }
  return data as T
}
