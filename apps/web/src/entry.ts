// Only the dedicated HTTPS gateway should load the family wall or its settings.
if (document.documentElement.hasAttribute('data-fnos')) {
  const setup = location.pathname.replace(/\/$/, '') === '/setup'
  if (setup && !document.documentElement.hasAttribute('data-cinema-lan')) {
    document.title = '影视墙设置 · 家庭影视墙'
    void import('./Setup')
  } else {
    document.title = '家庭影视墙'
    void import('./FnosWall')
  }
} else {
  void import('./main')
}
