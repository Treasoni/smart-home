// Only the Home launch document gets a fallback. Do not intercept API calls,
// images, media, setup links, or the public /wall/ application on this origin.
self.addEventListener('fetch', event => {
  const request = event.request
  if (request.method !== 'GET' || request.mode !== 'navigate') return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin || url.search ||
      (url.pathname !== '/' && url.pathname !== '/index.html')) return
  event.respondWith(openHome(request))
})

async function openHome(request) {
  // Internet connectivity says nothing about reachability on the home Wi-Fi.
  // Keep all HTTP responses, including access denials and maintenance pages.
  try {
    return await fetch(request, { cache: 'no-store', signal: AbortSignal.timeout(10000) })
  } catch {
    // Self-contained, no Cache Storage, no account details, no queued actions.
    return new Response(`<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>连接中断 · Smart Home</title>
  <style>
    body { margin: 0; min-height: 100vh; min-height: 100svh; display: grid; place-items: center;
      font: 16px/1.65 system-ui, sans-serif; background: #f8f7f3; color: #282521; }
    main { width: min(340px, 84vw); }
    svg { width: 54px; display: block; }
    h1 { font-size: 24px; line-height: 1.35; margin: 24px 0 10px; }
    p { color: #655e56; margin: 0 0 28px; }
    a { display: block; padding: 11px; border-radius: 24px; text-align: center; text-decoration: none;
      background: #ac4c22; color: white; font-weight: 600; }
    a:focus-visible { outline: 3px solid currentColor; outline-offset: -6px; }
    @media (prefers-color-scheme: dark) {
      body { background: #191815; color: #fcfaf7; } p { color: #c3bdb5; }
    }
  </style>
</head>
<body>
  <main>
    <svg viewBox="0 0 40 40" fill="none" aria-hidden="true">
      <rect width="40" height="40" rx="13" fill="#b95529"/>
      <path d="M8.5 18.5 20 8.8l11.5 9.7m-20.5 0v9a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-9M15.5 21a6.8 6.8 0 0 1 9 0"
        stroke="#fff" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.3"/>
      <circle cx="20" cy="24.25" r="1.55" fill="#fff"/>
    </svg>
    <h1>暂时连不上家庭中枢</h1>
    <p>请检查中枢是否开机、手机是否连上家庭 Wi-Fi。如果中枢地址变了，请重新扫描连接二维码。</p>
    <a href="/">重新连接</a>
  </main>
  <script>window.addEventListener('online', () => location.replace('/'), { once: true })</script>
</body>
</html>`, {
      status: 503,
      headers: {
        'Content-Type': 'text/html; charset=utf-8',
        'Cache-Control': 'no-store',
        'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'",
      },
    })
  }
}
