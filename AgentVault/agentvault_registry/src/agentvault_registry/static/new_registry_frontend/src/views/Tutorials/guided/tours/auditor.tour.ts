import type { GuidedTour } from '../tour.types'

// V0680 80-TA (the guided tours, phase 2; DESIGN_2026-11-29_GUIDED_TOURS.md, sections 2, 3.3 and 5 item 9): the auditor's track.
//
// An audit grant lets an outside auditor read a closed list of an account's or an organization's records, for a stated
// purpose and at most 30 days; every read is logged before it is served, and the audited side sees the log (docs 42 and 45).
// This tour walks the auditor's side of Settings, Audit access: the grants held, reading under one, asking for an opening,
// returning a grant, and the owner's side the reads appear on. The offline checks and the supply auditor (another app) are
// the docs track beside it (docs-site/public/tours/auditor-checks), not steps here.
//
// Anchors: `set-tab-audit` (Settings.vue's tab strip, bound from tab.key; the tab exists only where the registry serves
// audit grants), and `aud-*` (components/settings/AuditAccessPanel.vue). The held grant, its reads and its openings exist only
// for an account that holds a live grant: those steps are optional, so an account without one walks the explanations only.
//
// Offered only where the registry serves audit grants (registry-config `audit_grants_enabled`, off unless said on).
// The tour presses nothing that reads: a read is the auditor's act, and every one of them is written to the owner's log.
export const auditorTour: GuidedTour = {
  id: 'auditor',
  title: 'The auditor',
  subtitle: 'Read under an audit grant: what you hold, every read logged, an opening, the evidence',
  icon: 'mdi:shield-account',
  accent: '#a78bfa',
  estMinutes: 4,
  requiresRegistryFlag: 'audit_grants_enabled',
  steps: [
    {
      id: 'intro', title: 'Reading under a grant', placement: 'center',
      body: 'An **audit grant** lets you read a closed list of someone\'s records: a developer\'s account, an organization, ' +
        'or a registry\'s own money and compliance records. It names you, a **purpose** and an end date, at most **30 days** away.\n\n' +
        'You never open a grant yourself: the side being audited does. And **every read you make is written to their log ' +
        'before it is answered**, so they see what you read as you read it.\n\nThis tour walks your side of it.',
    },
    {
      id: 'open', title: 'Settings, Audit access', anchor: 'set-tab-audit', placement: 'bottom', route: '/settings',
      body: 'Audit grants live in **Settings, Audit access**. The tab is there only where this registry serves audit grants.',
      cta: { label: 'Open Audit access', do: 'click-anchor' },
    },
    {
      id: 'held', title: 'Access you hold', anchor: 'aud-held-grant,aud-held', placement: 'auto', waitMs: 8000,
      body: 'Each grant you hold shows **who opened it**, what it covers (an account, an organization, or this frame), the ' +
        '**purpose** you both read, when it **ends**, and how many reads it has served.\n\n' +
        'A grant is **live** until its date, until the owner revokes it, or until you return it.',
    },
    {
      id: 'reads', title: 'One button, one read', anchor: 'aud-reads', placement: 'auto', optional: true,
      body: 'Each button is **one read the grant\'s scope allows**: the list is the registry\'s, never yours to name. ' +
        'Pressing one reads now, and the answer shows below it.\n\n' +
        'Before the answer is served, **one row goes into the grant\'s read log**: the read, when, who, how many rows, and ' +
        'the sha256 of the exact answer. A read that cannot be logged is not served.\n\n' +
        '**Keep the answers.** You need them to check the evidence offline.',
    },
    {
      id: 'openings', title: 'Asking for an opening', anchor: 'aud-openings', placement: 'auto', optional: true,
      body: 'An attestation proves a rule held for figures its agent committed to, without showing them. Under a grant over ' +
        'an account or an organization you can ask for one attestation\'s **opening**: the figures and their salt.\n\n' +
        '1. **Name your key**: your X25519 public key, 32 bytes in base64.\n' +
        '2. **Ask** by the attestation\'s id.\n\n' +
        'The attestation\'s own agent delivers the opening **sealed to your key**; the registry carries it and cannot read it. ' +
        'Nothing on this page delivers one.',
    },
    {
      id: 'return', title: 'Returning a grant', anchor: 'aud-return', placement: 'left', optional: true,
      body: '**Return it** ends the grant from your side, the same as the owner revoking it. A read after that is refused. ' +
        'A grant never renews on its own: a longer engagement is a new grant from the owner.',
    },
    {
      id: 'owner', title: 'The other side', anchor: 'aud-about', placement: 'auto',
      body: '**Access to your data** is the owner\'s side of the same page. There a developer or an organization\'s owner ' +
        'opens a grant, and opens **the read log**: every read an auditor made, as it happened.\n\n' +
        'Nothing under a grant writes: an auditor reads, the owner watches the log, and either side can end it.',
    },
    {
      id: 'evidence', title: 'Checking it offline', placement: 'center',
      body: 'When you are done, take the grant\'s **signed evidence manifest**: every read in the order served, the sha256 of ' +
        'each answer, a Merkle root, and the registry\'s signature.\n\n' +
        'The SDK joins it with the answers you kept and checks the whole archive with nothing but the registry\'s public key, ' +
        'no network: `python -m theprotocol.registry.audit_evidence bundle.json <pubkey>` prints **VALID**, or **NOT VALID** ' +
        'and why.\n\nThe docs gallery shows that check, and the supply auditor\'s public pages, step by step.',
    },
    {
      id: 'outro', title: 'Where to read more', placement: 'center',
      body: '**Chapter 42** is what an audit grant is: its scopes and every rule it follows.\n\n' +
        '**Chapter 45** is the auditor\'s guide: reading, openings, the offline checks, and when a grant ends.',
    },
  ],
}
