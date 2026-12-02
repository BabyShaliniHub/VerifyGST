import { BASE_URL } from './api'

export class ApiRequestError extends Error {
  readonly kind: 'offline' | 'service'
  readonly status: number | null
  readonly code: string | null

  constructor(
    kind: 'offline' | 'service',
    message: string,
    status: number | null = null,
    code: string | null = null,
  ) {
    super(message)
    this.kind = kind
    this.status = status
    this.code = code
  }
}

/** A message that is safe to show: the API's own fixed text, or a generic one. */
export function errorMessage(error: unknown): string {
  return error instanceof ApiRequestError ? error.message : 'Something went wrong. Please try again.'
}

export async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${BASE_URL}${path}`, init)
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiRequestError(
      'offline',
      'The VerifiGST service could not be reached. Check that the backend is running and try again.',
    )
  }

  if (!response.ok) {
    let message = `The service returned an error (${response.status}).`
    let code: string | null = null
    try {
      const body = (await response.json()) as { error?: { code?: unknown; message?: unknown } } | null
      if (typeof body?.error?.message === 'string') message = body.error.message
      if (typeof body?.error?.code === 'string') code = body.error.code
    } catch {
      // Keep the generic message.
    }
    throw new ApiRequestError('service', message, response.status, code)
  }

  try {
    return (await response.json()) as T
  } catch {
    throw new ApiRequestError('service', 'The service sent an unreadable response.', response.status)
  }
}

export function postJson<T>(path: string, body: unknown): Promise<T> {
  return requestJson<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}
