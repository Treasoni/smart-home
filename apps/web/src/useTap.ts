import { useEffect, useRef, type ButtonHTMLAttributes } from 'react'

// A press can leave a small marker and come back, or gain a second finger
// anywhere on the canvas. Only activate on the browser's single click event.
export function useTap() {
  const active = useRef<AbortController | null>(null)
  const released = useRef<{ button: HTMLButtonElement; key: string } | null>(null)
  useEffect(() => () => active.current?.abort(), [])

  return (key: string, activate: () => void): ButtonHTMLAttributes<HTMLButtonElement> => ({
    onPointerDown(e) {
      active.current?.abort()
      released.current = null
      if (!e.isPrimary || e.button !== 0) return
      const { currentTarget: button, pointerId, clientX, clientY, timeStamp } = e
      const gesture = new AbortController()
      active.current = gesture
      const options = { signal: gesture.signal, capture: true }
      const cancel = () => gesture.abort()
      const moved = (event: PointerEvent) => event.pointerId !== pointerId ||
        Math.hypot(event.clientX - clientX, event.clientY - clientY) > (e.pointerType === 'touch' ? 8 : 4)
      window.addEventListener('pointerdown', cancel, options)
      window.addEventListener('pointercancel', cancel, options)
      // Focus moving between buttons also fires blur during pointerdown.
      window.addEventListener('blur', cancel, { signal: gesture.signal })
      document.addEventListener('visibilitychange', cancel, options)
      window.addEventListener('pointermove', event => { if (moved(event)) cancel() }, options)
      window.addEventListener('pointerup', event => {
        cancel()
        if (moved(event) || event.timeStamp - timeStamp > 650) return
        if (button.contains(document.elementFromPoint(event.clientX, event.clientY))) {
          released.current = { button, key }
        }
      }, options)
    },
    onKeyDown(e) {
      if (e.repeat && (e.key === 'Enter' || e.key === ' ')) e.preventDefault()
    },
    onClick(e) {
      const press = released.current
      released.current = null
      // Keyboard and assistive technology can activate without a pointer.
      if (e.detail === 0 || (press?.button === e.currentTarget && press.key === key)) activate()
    },
  })
}
