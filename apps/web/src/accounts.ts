import { request } from './http'
import type { Access, Kind } from './rooms'

export type Role = 'admin' | 'member'
export type User = { id: string; username: string; role: Role; enabled: boolean }
export type Session = { setup_required: boolean; user: User | null }
export type UserChanges = { role?: Role; enabled?: boolean } | { password: string }

export type RoomPermission = { room_id: string; name: string; kind: Kind; access: Access }
type PermissionChange = { room_id: string; previous: Access; access: Access }

export const roles = { admin: '管理员', member: '家庭成员' }
export const accounts = {
  session: () => request<Session>('auth/session'),
  signIn: (setup: boolean, username: string, password: string) =>
    request<User>(setup ? 'auth/setup' : 'auth/login', 'POST', { username, password }),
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
}
