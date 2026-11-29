// V0677 77-TR1/TR2: the translation backlog's hard-coded English (items of 2026-10-04 to 2026-11-23) is keyed. Each surface
// asks t()/tp() with its English as the fallback, so a locale bundle can say it; the raw template text and the literal toast
// titles are gone. The translations themselves ride the release's locale patches.
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const read = (p: string) => readFileSync(resolve(SRC, p), 'utf8')
const TOAST_LITERAL_TITLE = /\.show(?:Error|Success|Warning|Info|Notification)\??\.?\(\s*'/g

const SURFACES: Array<{ file: string, keyed: string[], gone: Array<string | RegExp> }> = [
  { file: 'views/AdminEvals.vue',
    keyed: ["t('adminEvalsView.title', 'Agent Evals')", "tp('adminEvalsView.board.title'", "t('adminEvalsView.empty'"],
    gone: ['> Agent Evals</h1>', '<h2 class="ae-h2">Suites</h2>', TOAST_LITERAL_TITLE] },
  { file: 'views/Leaderboard.vue', keyed: ["t('leaderboardView.modes.evals'", "t('leaderboardView.evals.empty'"], gone: [] },
  { file: 'views/AgentProfile.vue', keyed: ["t('agentProfileView.evalsTab'", "t('agentProfileView.evals.colSuite'"], gone: [] },
  { file: 'components/auth/TwoFactorSettings.vue',
    keyed: ["t('twoFactorSettings.enable'", "tp('twoFactorSettings.protectedSince'", "t('twoFactorSettings.disable'"],
    gone: [/^\s*Enable Two-Factor Authentication\s*$/m, /^\s*Disable 2FA\s*$/m] },
  { file: 'views/Settings.vue',
    keyed: ["t('settingsView.pushLogin.title'", "splitMarks(tp('settingsView.danger.prose'", "splitMarks(tp('settingsView.danger.records'"],
    gone: ['aria-label="Phone approval for sign-in"', /^\s*Permanently delete your account\. The action runs after a\s*$/m, '> Danger Zone</div>'] },
  { file: 'components/settings/InvitationsPanel.vue',
    keyed: ["t('invitationsPanel.openRegistration'", "t('invitationsPanel.title', 'Invitations')", "tp('invitationsPanel.revokeDlg.body'"],
    gone: ['<h3 class="iv-title">Invitations</h3>', /^\s*Registration on this registry is open: no code/m, TOAST_LITERAL_TITLE] },
  { file: 'components/settings/NotificationsPanel.vue',
    keyed: ["tr('notificationsPanel.title', 'Notifications')", "tr('notificationsPanel.lede'", "tr('notificationsPanel.adminBroadcasts'"],
    // the matrix loop and three handlers name their row t, so a call to the translator there must be tr()
    gone: ['<h3 class="np-title">Notifications</h3>', /(?<![\w.])t\('notificationsPanel\./, TOAST_LITERAL_TITLE] },
  { file: 'views/ForgotPasswordView.vue',
    keyed: ["t('forgotPasswordView.emailReset.tooMany'", "tp('forgotPasswordView.emailSent.body'"],
    gone: ["emailResetError.value = 'Too many reset requests"] },
  { file: 'stores/organizations.ts', keyed: ["t('orgStore.inviteMailNotSent.title'"], gone: [TOAST_LITERAL_TITLE] },
  { file: 'services/api/client.ts', keyed: ["t('apiClient.sessionExpired.title'", "t('apiClient.rateLimited.title'"], gone: [TOAST_LITERAL_TITLE] },
  { file: 'stores/ui.ts', keyed: ["t('ledgerRefusal.title', 'Ledger busy')", "t('ledgerRefusal.sentence', LEDGER_SENTENCE)"], gone: [] },
  { file: 'views/Tutorials/guided/GuidedTour.vue', keyed: ["tp('guidedTour.pill.take'", "t('guidedTour.pill.dismiss'"], gone: [] },
]

describe('the backlog’s hard-coded English is keyed (V0677)', () => {
  for (const s of SURFACES) {
    it(s.file, () => {
      const src = read(s.file)
      for (const k of s.keyed) expect(src, k).toContain(k)
      for (const g of s.gone) {
        if (typeof g === 'string') expect(src, g).not.toContain(g)
        else expect(src.match(g), String(g)).toBeNull()
      }
    })
  }
})
