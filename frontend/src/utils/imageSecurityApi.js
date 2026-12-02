export const detectionApi = '/api/detection'
export const interventionApi = '/api/interventions'

export async function requestJson(url, { method, form, json, signal } = {}) {
  const response = await fetch(url, {
    method,
    signal,
    body: form ?? (json === undefined ? undefined : JSON.stringify(json)),
    headers: json === undefined ? undefined : { 'Content-Type': 'application/json' },
  })
  const data = await response.json().catch(() => null)
  if (!response.ok || !data) {
    const message = typeof data?.error === 'string' ? data.error : data?.error?.message
    throw Object.assign(new Error(message || `请求失败（HTTP ${response.status}）`), { data })
  }
  return data
}
