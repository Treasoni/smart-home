// Load only the active surface's components and stylesheet.
const path = location.pathname.replace(/\/$/, '')
if (path === '/cinema/tv') {
  document.title = '家庭影院 · 电视端'
  void import('./TV')
} else if (path === '/cinema') {
  document.title = '家庭影院 · Smart Home'
  void import('./Cinema')
} else {
  void import('./main')
}
