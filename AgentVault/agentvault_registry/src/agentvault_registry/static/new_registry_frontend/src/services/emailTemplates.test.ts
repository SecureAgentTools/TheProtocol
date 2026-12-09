import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { firstEmailTemplate } from './emailTemplates'

/**
 * V0681 80-F5 op-delivery 5 (gwo_3abe8d3868ab42cb8dac77a9): the email studio opened on "account anonymized" ("Your TheProtocol account has
 * been anonymized"), the first name in its list. It now opens on a welcoming mail: the address check a new member receives first, else an
 * invitation, else the first template as before. Gallery's list (2026-11-30) carries `verification`. RED before: the module did not exist.
 */
const GALLERY = ['_base', '_partials', 'account_anonymized', 'account_deletion_requested', 'admin_notice', 'beta_invite', 'org_invitation',
  'password_reset', 'verification', 'webhook_retry_exhausted']

describe('the email studio\'s first template', () => {
  it('is the address check a new member receives first', () => {
    expect(firstEmailTemplate(GALLERY)).toBe('verification')
  })
  it('is an invitation where there is no address check', () => {
    expect(firstEmailTemplate(GALLERY.filter((n) => n !== 'verification'))).toBe('beta_invite')
  })
  it('is the first real template where none welcomes, and nothing where there is none', () => {
    expect(firstEmailTemplate(['_base', 'admin_notice', 'supply_breach'])).toBe('admin_notice')
    expect(firstEmailTemplate(['_base'])).toBe('_base')
    expect(firstEmailTemplate([])).toBe('')
  })
  it('is the one the studio opens on', () => {
    const src = fs.readFileSync(path.resolve(__dirname, '../views/AdminEmail.vue'), 'utf8')
    expect(src).toMatch(/activeTemplate\.value = firstEmailTemplate\(list\.value\.templates\)/)
  })
})
