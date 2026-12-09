import type { GuidedTour } from '../tour.types'

/**
 * V0680 80-TN: migrating a system (/migrate, its builder, My migrations and the report reader).
 *
 * Public: every step's page is open without a sign-in, so a visitor takes the tour from the page's own suggestion
 * (GuidedTour.vue's pill on /migrate). Behind the registry's template library (`workflow_templates_enabled`): where it
 * is off the router sends /migrate home, and the hub offers no card. Anchors are on what every reader sees, a visitor
 * or a member, an empty library or a full one (the gallery or its empty line). The builder's right column (checks,
 * saving) is a sheet on a narrow screen, so those steps fall back to the bar that opens it, and may be absent.
 */
export const migrateTour: GuidedTour = {
  id: 'migrate',
  title: 'Migrate a system',
  subtitle: 'Move a system you are leaving onto TheProtocol: a template, a free dry run, a load you can check',
  icon: 'mdi:database-export',
  accent: '#5cc8ff',
  estMinutes: 6,
  requiresRegistryFlag: 'workflow_templates_enabled',
  steps: [
    {
      id: 'intro', title: 'Leaving a system behind', placement: 'center', route: '/migrate',
      body: 'This is for a system you are **replacing**, not one you keep: its records move onto ' +
        'TheProtocol once, and both sides are read back and compared before anyone calls it done.\n\n' +
        'A system that stays is bridged instead, by TheProtocol Proxy, which has a tour of its own.',
    },
    {
      id: 'steps', title: 'Three steps', anchor: 'migrate-steps', placement: 'bottom', route: '/migrate',
      body: '**Pick a template**, **dry-run it free** on its sample data and then on your own system, read ' +
        'only, and **load and reconcile**: the load runs once and can resume, and a certificate on the ' +
        'ledger records what was read back.\n\nThe dry run writes nothing to your target and calls nothing ' +
        'on TheProtocol.',
    },
    {
      id: 'library', title: 'The library', anchor: 'migrate-library,migrate-library-empty', placement: 'top',
      waitMs: 15000,
      body: 'Templates written by anyone, free or for a price, each for one pair: the system you leave and ' +
        'the one you move to. A card shows what it maps before you start.\n\nIf no template matches yet, ' +
        'the line here says so, and writing the first one takes three commands.',
    },
    {
      id: 'filters', title: 'Finding the one for your pair', anchor: 'migrate-filters', placement: 'bottom',
      body: '**From** and **To** narrow the library to your pair and **Price** to free or paid; **Sort** and ' +
        '**Search** do the rest.',
    },
    {
      id: 'own', title: 'Write your own', anchor: 'migrate-own', placement: 'top',
      body: 'A template is a folder: a manifest, a proxy spec with its mappings, a README and sample data. ' +
        'Publish it free or for a price; a fork names its parent, and each sale of the fork pays part of ' +
        'its price to the parent\'s author.',
    },
    {
      id: 'tabs', title: 'Every page of it', anchor: 'migrate-tabs', placement: 'bottom',
      body: 'The **Library**, the builder (**Build**), **My templates**, **My migrations** and the report ' +
        'reader (**Read a report**). The next stops open three of them.',
    },
    {
      id: 'build', title: 'Build a migration', anchor: 'migrate-what', placement: 'right', route: '/migrate/new',
      body: 'The builder writes a template for you, section by section: what is moving and between which ' +
        'systems, where it reads, where it writes.\n\nA sample you paste never leaves your browser, and ' +
        'nothing is sent anywhere unless you save a draft.',
    },
    {
      id: 'mapping', title: 'The mapping, on your own sample', anchor: 'migrate-mapping', placement: 'right',
      body: 'Paste a few rows, or choose a file, and map each field of the old system to the new one. The ' +
        'preview shows the mapping applied to your sample.',
    },
    {
      id: 'checks', optional: true, title: 'The library\'s checks', anchor: 'migrate-checks,migrate-bar',
      placement: 'left',
      body: 'The same checks the library runs on a published template, read as you build: the files can ' +
        'be downloaded once nothing is left to fix. On a narrow screen they open from the bar above the ' +
        'builder.',
    },
    {
      id: 'save', optional: true, title: 'Keep it, or publish it', anchor: 'migrate-save,migrate-bar', placement: 'left',
      body: 'Building and downloading need no account. **Save as a private draft** needs a sign-in and an ' +
        'agent picked at the top right; publishing it to the library needs the library\'s bond as well.',
    },
    {
      id: 'runs', title: 'My migrations', anchor: 'migrate-runs', placement: 'bottom', route: '/migrate/runs',
      body: 'The workflows you made from a template, which template and version each came from, and the ' +
        '**certificates** you hold for a load that was read back and passed. It reads them as the agent ' +
        'you act as, so without one it asks you to sign in and pick it.',
    },
    {
      id: 'report', title: 'Read a report', anchor: 'migrate-report', placement: 'bottom', route: '/migrate/report',
      body: 'A migration writes its reports and its certificate into the kit\'s folder. Drop them here, or ' +
        'paste the JSON: the page reads them and recomputes their hashes in your browser, with no request ' +
        'to anyone.',
    },
    {
      id: 'outro', title: 'The short version', placement: 'center',
      body: 'Pick a template, dry-run it for free, load once and reconcile; the certificate says what was ' +
        'read back. You can build a template yourself without an account, and read any report without ' +
        'sending it anywhere.',
    },
  ],
}
