import { useSyncExternalStore } from 'react'

export interface Toast {
  id: number
  text: string
  kind: 'info' | 'error'
  link?: string
}

let toasts: Toast[] = []
let nextId = 1
const listeners = new Set<() => void>()
const emit = () => listeners.forEach((listener) => listener())

export function toast(text: string, kind: Toast['kind'] = 'info', link?: string) {
  const id = nextId++
  toasts = [...toasts.slice(-3), { id, text, kind, link }]
  emit()
  setTimeout(() => dismiss(id), kind === 'error' ? 9000 : 5000)
}

export function dismiss(id: number) {
  toasts = toasts.filter((t) => t.id !== id)
  emit()
}

export const useToasts = () =>
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => toasts,
  )
