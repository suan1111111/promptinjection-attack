import { useEffect, useRef, useState } from 'react'
import { readRecentImageRecords, updateRecentImageRecords } from '../utils/recentImageRecords'

export default function useRecentImageRecords(kind) {
  const key = `image-security:recent:${kind}`
  const [records, setRecords] = useState(() => readRecentImageRecords(key) ?? [])
  const latest = useRef(records)

  useEffect(() => {
    function sync(event) {
      if (event.key !== key && event.key !== null) return
      latest.current = readRecentImageRecords(key) ?? []
      setRecords(latest.current)
    }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [key])

  function remember(record) {
    const next = updateRecentImageRecords(latest.current, record)
    latest.current = next
    setRecords(next)
    try {
      localStorage.setItem(key, JSON.stringify(next))
    } catch {
      // Keep this session's list available when browser storage is unavailable.
    }
  }

  return [records, remember]
}
