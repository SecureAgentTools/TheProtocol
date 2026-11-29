// The admin flag rule, alone (no store, no probe), so the permissions composable and the admin guard (services/api/adminGuard.ts) read ONE
// rule without importing each other. It mirrors security.require_admin_flag: a legacy `is_admin` passes every flag, otherwise the named
// `admin_<area>` flag decides. V0675 75-RO: 'regulator' mirrors security.require_admin_flag_any("admin_regulator", "admin_platform"):
// the officials' narrow flag OR platform admin opens it, and the narrow flag opens no other area.
import type { AdminAction } from '@/composables/usePermissions'

export function hasAdminFlag(user: unknown, action: AdminAction): boolean {
  const u = user as Record<string, unknown> | null | undefined
  if (!u) return false
  if (u.is_admin === true) return true
  if (action === 'regulator') return Boolean(u.admin_regulator || u.admin_platform)
  return Boolean(u[`admin_${action}`])
}
