import type { Page } from '@playwright/test'

// The household and cinema have separate administrators, credentials and sessions.
export async function loginAdmin({ request }: Page) {
  const { setup_required } = await (await request.get('/api/auth/session', { failOnStatusCode: true })).json()
  await request.post('/api/auth/' + (setup_required ? 'setup' : 'login'), {
    headers: { 'X-Smart-Home': '1' }, failOnStatusCode: true,
    data: { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD },
  })
}
