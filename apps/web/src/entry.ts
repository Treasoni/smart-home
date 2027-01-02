import { isCinemaSetup } from './cinemaRoutes'
import { prepareHomeInstall } from './homeInstall'

// Only the dedicated HTTPS gateway should load the family wall or its settings.
// Release builds select a single entry at build time. Local builds still support both apps.
if (import.meta.env.MODE === 'cinema' ||
    (import.meta.env.MODE !== 'home' && document.documentElement.hasAttribute('data-fnos'))) {
  if (isCinemaSetup() && !document.documentElement.hasAttribute('data-cinema-lan')) {
    document.title = '影视墙设置 · 家庭影视墙'
    void import('./Setup')
  } else {
    document.title = '家庭影视墙'
    void import('./FnosWall')
  }
} else {
  void prepareHomeInstall()
  void import('./main').then(
    () => window.dispatchEvent(new Event('home-started')),
    () => window.dispatchEvent(new Event('home-start-failed')),
  )
}
