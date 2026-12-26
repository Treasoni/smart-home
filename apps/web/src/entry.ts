// Load only the active surface's components and stylesheet.
const path = location.pathname.replace(/\/$/, '')
const lan = document.documentElement.hasAttribute('data-cinema-lan')

export function checkSetup(show: (enabled: boolean) => void) {
  if (lan) return
  const controller = new AbortController()
  fetch('/api/admin/session', { signal: controller.signal, cache: 'no-store', redirect: 'error' })
    .then(response => response.ok ? response.json() : null)
    .then(data => { if (!controller.signal.aborted) show(data?.enabled === true) })
    .catch(() => { /* Keep the existing home and cinema available without an admin endpoint. */ })
  return () => controller.abort()
}

if (document.documentElement.hasAttribute('data-fnos') && (path !== '/setup' || lan)) {
  document.title = '影视墙 · 飞牛影视'
  void import('./FnosWall')
} else if (path === '/setup' && !lan) {
  document.title = '影院设置 · 家庭影院'
  void import('./Setup')
} else if (path === '/cinema/tv') {
  document.title = '家庭影院 · 电视端'
  void import('./TV')
} else if (path === '/cinema' || lan) {
  document.title = '家庭影院 · Smart Home'
  void import('./Cinema')
} else {
  void import('./main')
}
