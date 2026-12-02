const recordId = /^[0-9a-f]{32}$/
const maxRecords = 10

export function readRecentImageRecords(key) {
  try {
    const saved = JSON.parse(localStorage.getItem(key))
    if (!Array.isArray(saved)) return []
    return saved.filter((item) => typeof item?.id === 'string' && recordId.test(item.id) &&
      Number.isFinite(item.openedAt) && item.openedAt >= 0 && item.openedAt <= 8.64e15)
      .slice(0, maxRecords)
      .map(({ id, openedAt, title, detail }) => ({
        id, openedAt, title: typeof title === 'string' ? title : '', detail: typeof detail === 'string' ? detail : '',
      }))
  } catch {
    return null
  }
}

export function updateRecentImageRecords(records, { id, title, detail }, openedAt = Date.now()) {
  if (typeof id !== 'string' || !recordId.test(id)) return records
  const previous = records.find((item) => item.id === id)
  const item = {
    id,
    title: title?.trim().slice(0, 160) || previous?.title || '',
    detail: detail || previous?.detail || '',
    openedAt,
  }
  return [item, ...records.filter((record) => record.id !== id)].slice(0, maxRecords)
}
