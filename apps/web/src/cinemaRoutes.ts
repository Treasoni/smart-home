export const isRemoteCinema = () => location.pathname.startsWith('/wall/')

export function cinemaPath(page: 'watch' | 'manage', remote = isRemoteCinema()) {
  if (remote) return page === 'watch' ? '/wall/' : '/wall/setup'
  return page === 'watch' ? '/cinema' : '/setup'
}

export const isCinemaSetup = () => location.pathname.replace(/\/$/, '') === cinemaPath('manage')

export function cinemaFamilyUrl(port: string) {
  const origin = isRemoteCinema() ? location.origin : 'https://' + location.hostname + ':' + port
  return origin + cinemaPath('watch')
}

export const cinemaAsset = (filename: string) => (isRemoteCinema() ? '/wall/' : '/') + filename
