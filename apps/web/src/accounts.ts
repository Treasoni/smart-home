import { request } from './http'
import { cinemaPath } from './cinemaRoutes'
import type { Access, Kind } from './rooms'

export type Role = 'admin' | 'member'
export type User = { id: string; username: string; role: Role; enabled: boolean; cinema?: boolean }
export type Claim = { device_id: string; issued: boolean }
export type Session = { setup_required: boolean; claim?: Claim; user: User | null; box?: boolean; remote?: boolean }
export type ConnectInfo = {
  available: boolean; host: string; url: string; fingerprint: string; qr: string
  phone?: { host: string; link: string; qr: string }
}
export type RemoteAccess = {
  status: 'disabled' | 'unbound' | 'online' | 'offline' | 'revoked' | 'activation_required'
    | 'activating' | 'activation_waiting' | 'activation_failed' | 'factory_ready' | 'factory_failed' | 'activation_config_error'
  base_domain: string | null
  prefix: string | null
  url: string | null
  qr: string | null
}
export type UserChanges = { role?: Role; enabled?: boolean; cinema?: boolean } | { password: string }

export type RoomPermission = { room_id: string; name: string; kind: Kind; access: Access }
type PermissionChange = { room_id: string; previous: Access; access: Access }

export const cinemaUrl = (page: 'watch' | 'manage', remote: boolean) =>
  remote ? cinemaPath(page, true)
    : 'https://' + location.hostname + (page === 'watch' ? ':18622' : ':18621') + cinemaPath(page, false)

export const roles = { admin: '管理员', member: '家庭成员' }
export const accounts = {
  session: () => request<Session>('auth/session'),
  signIn: (setup: boolean, username: string, password: string, claim_code?: string) =>
    request<User>(setup ? 'auth/setup' : 'auth/login', 'POST', { username, password, claim_code }),
  logout: () => request<void>('auth/logout', 'POST'),
  password: (current_password: string, new_password: string) =>
    request<void>('auth/password', 'POST', { current_password, new_password }),
  list: () => request<User[]>('users'),
  permissions: (id: string) => request<RoomPermission[]>('users/' + id + '/room-permissions'),
  savePermissions: (id: string, changes: PermissionChange[]) =>
    request<RoomPermission[]>('users/' + id + '/room-permissions', 'PATCH', { changes }),
  create: (username: string, password: string, role: Role) =>
    request<User>('users', 'POST', { username, password, role }),
  update: (id: string, changes: UserChanges) => request<User>('users/' + id, 'PATCH', changes),
  connect: () => request<ConnectInfo>('connect'),
  remoteAccess: () => request<RemoteAccess>('account/remote-access'),
  activateFactory: () => request<RemoteAccess>('account/remote-access/activate-factory', 'POST', { confirm: true }),
  activate: (code: string) => request<RemoteAccess>('account/remote-access/activate', 'POST', { code }),
  bindRemoteAccess: (prefix: string) => request<RemoteAccess>('account/remote-access', 'PUT', { prefix }),
  unbindRemoteAccess: () => request<RemoteAccess>('account/remote-access', 'DELETE'),
}
