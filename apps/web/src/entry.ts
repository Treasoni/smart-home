// Load only the active surface's components and stylesheet.
if (location.pathname.replace(/\/$/, '') === '/cinema') {
  document.title = '家庭影院 · Smart Home'
  void import('./Cinema')
} else {
  void import('./main')
}
