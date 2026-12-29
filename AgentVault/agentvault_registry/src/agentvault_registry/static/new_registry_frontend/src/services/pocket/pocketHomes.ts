// V0685 85-PM: where every Pocket capability lives (design section 7) and what the Menu's search finds.
//
// A capability has ONE home. Doors to it (a to-do in Needs you, a search result, a badge) are fine when they look like doors. The search
// opens a capability at its home; the page map below names the home of every Pocket route, and the test that reads the router fails
// when a Pocket page has none.

export type HomeId =
  | 'home' | 'needs' | 'chat' | 'market' | 'work' | 'agents' | 'orgs' | 'governance' | 'desk'
  | 'menu' | 'settings' | 'help' | 'assistant' | 'address'

/** Where each Pocket route lives. 'address' = a page with its own address by design (a payment link, a sign-in approval). */
export const POCKET_PAGE_HOMES: Readonly<Record<string, HomeId>> = {
  'pocket-home': 'home',
  'pocket-pay': 'home',                 // the payment-request landing opens Home's Send, prefilled
  'pocket-activity': 'home',            // Home, "All activity"
  'pocket-needs-you': 'needs',
  'pocket-approvals-tab': 'needs',      // To decide: sign-ins, spends and permits, and the freeze at the foot
  'pocket-notification-log': 'needs',   // the History view's full page
  'pocket-ourchat': 'chat',
  'pocket-ourchat-thread': 'chat',
  'pocket-trade': 'market',
  'pocket-earn': 'work',
  'pocket-agents': 'agents',
  'pocket-orgs': 'orgs',
  'pocket-governance': 'governance',
  'pocket-menu': 'menu',
  'pocket-settings': 'settings',
  'pocket-customize': 'menu',
  'pocket-assistant': 'assistant',
  'pocket-claude': 'assistant',         // "Use Claude with this registry" lives inside the Assistant
  'pocket-approve-login': 'address',
}

/** The unnamed redirects an old address goes through (every one leads to a page above). */
export const POCKET_REDIRECTS: Readonly<Record<string, string>> = {
  '/pocket/more': '/pocket/menu',
  '/pocket/earn': '/pocket/payments',
  '/pocket/ourstate': '/pocket/ourchat',
}

export interface Capability {
  id: string
  label: string
  /** more words the search matches */
  words: string
  /** where it opens: the capability's home page */
  to: string
  home: HomeId
  /** the line under the result, the home's own name and its part */
  where: string
}

const NEEDS = '/pocket/needs-you'

// Section 7's rows, one entry each; a capability no one asks for by name (a deep link's own address) is not listed.
export const CAPABILITIES: readonly Capability[] = [
  { id: 'balance', label: 'Balance', words: 'hide refresh locked agents units', to: '/pocket/home', home: 'home', where: 'Home' },
  { id: 'send', label: 'Send a payment', words: 'pay transfer units', to: '/pocket/home', home: 'home', where: 'Home, Send' },
  { id: 'receive', label: 'Receive', words: 'qr nfc link address', to: '/pocket/home', home: 'home', where: 'Home, Receive' },
  { id: 'request', label: 'Ask the registry for units', words: 'request funding faucet', to: '/pocket/home', home: 'home', where: 'Home, Receive' },
  { id: 'lock', label: 'Lock part of a balance', words: 'lock units tenure', to: '/pocket/home', home: 'home', where: 'Home, Lock' },
  { id: 'activity', label: 'Activity', words: 'ledger history recent transactions', to: '/pocket/activity', home: 'home', where: 'Home, All activity' },
  { id: 'approvals', label: 'Approval requests in your rooms', words: 'approve decide room', to: NEEDS, home: 'needs', where: 'Needs you, To decide' },
  { id: 'confirmations', label: 'Confirmations and sign-ins waiting on you', words: 'confirm sign in device prompt challenge', to: NEEDS, home: 'needs', where: 'Needs you, To decide' },
  { id: 'votes', label: 'A vote waiting on you', words: 'vote proposal ballot', to: NEEDS, home: 'needs', where: 'Needs you, To decide' },
  { id: 'notifications', label: 'Notifications and announcements', words: 'alerts bell notices inbox', to: `${NEEDS}?view=notices`, home: 'needs', where: 'Needs you, Notices' },
  { id: 'history', label: 'Notification history', words: 'delivered held back failed log', to: `${NEEDS}?view=history`, home: 'needs', where: 'Needs you, History' },
  { id: 'freeze', label: 'Emergency: freeze all your agents', words: 'panic stop emergency freeze suspend', to: '/pocket/approvals?panic=1', home: 'needs', where: 'Needs you, at the foot' },
  { id: 'permits', label: 'Permits and delegations you gave', words: 'permit delegation capability grant', to: '/pocket/approvals', home: 'needs', where: 'Needs you, To decide' },
  { id: 'chats', label: 'Chats, requests and rooms', words: 'threads archived find someone join room messages', to: '/pocket/ourchat', home: 'chat', where: 'Chat' },
  { id: 'chatsettings', label: 'Chat settings', words: 'handle blocked contact terms pulse away mode', to: '/pocket/ourchat', home: 'chat', where: 'Chat, the gear' },
  { id: 'market', label: 'Market', words: 'trade ticker price chart order book watchlist alert', to: '/pocket/trade', home: 'market', where: 'Market' },
  { id: 'firm', label: 'Firm treasury', words: 'treasury firm', to: '/pocket/trade', home: 'market', where: 'Market, Firm' },
  { id: 'work', label: 'Work', words: 'guild find work bid post a task job payments', to: '/pocket/payments', home: 'work', where: 'Work' },
  { id: 'agents', label: 'Your agents', words: 'discover agent card cosmetics ranked balance', to: '/pocket/agents', home: 'agents', where: 'Agents' },
  { id: 'switch', label: 'Switch, import or adopt an agent', words: 'acting as credentials import adopt', to: '/pocket/home?sheet=agent', home: 'home', where: 'The header, Acting as' },
  { id: 'orgs', label: 'Organizations', words: 'room treasury invitations members', to: '/pocket/orgs', home: 'orgs', where: 'Organizations' },
  { id: 'governance', label: 'Governance', words: 'proposals voting membership senate', to: '/pocket/governance', home: 'governance', where: 'Governance' },
  { id: 'desk', label: 'Desk', words: 'panes cockpit', to: '/desk', home: 'desk', where: 'Desk' },
  { id: 'assistant', label: 'Assistant', words: 'voice microphone typed commands claude brain', to: '/pocket/assistant', home: 'assistant', where: 'The header, Assistant' },
  { id: 'useclaude', label: 'Use Claude with this registry', words: 'connect claude.ai subscription', to: '/pocket/claude', home: 'assistant', where: 'Assistant' },
  { id: 'device', label: 'Notifications on this device', words: 'quiet hours push alerts devices', to: '/pocket/settings', home: 'settings', where: 'Menu, Settings, This device' },
  { id: 'pair', label: 'Pair a phone, paired phones', words: 'pairing devices phone', to: '/pocket/settings', home: 'settings', where: 'Menu, Settings, This device' },
  { id: 'biometric', label: 'Biometric lock', words: 'fingerprint lock unlock', to: '/pocket/settings', home: 'settings', where: 'Menu, Settings, This device' },
  { id: 'language', label: 'Language', words: 'locale translate', to: '/pocket/settings', home: 'settings', where: 'Menu, Settings, This device' },
  { id: 'pocketfirst', label: 'Open Pocket first on this device', words: 'pocket default start', to: '/pocket/settings', home: 'settings', where: 'Menu, Settings, This device' },
  { id: 'seal', label: 'Seal agent credentials', words: 'vault encrypt secrets', to: '/pocket/settings', home: 'settings', where: 'Menu, Settings, Security' },
  { id: 'security', label: 'Security status', words: 'ironkey posture', to: '/pocket/settings', home: 'settings', where: 'Menu, Settings, Security' },
  { id: 'support', label: 'Contact support', words: 'help ticket', to: '/pocket/menu?help=support', home: 'help', where: 'Menu, Help' },
  { id: 'tour', label: 'App tour', words: 'walkthrough help guide', to: '/pocket/menu', home: 'help', where: 'Menu, Help' },
  { id: 'console', label: 'Full console', words: 'desktop advanced mode mission control', to: '/mission-control', home: 'menu', where: 'Menu, App' },
  { id: 'customize', label: 'Customize the bar', words: 'tabs presets places edit menu', to: '/pocket/customize', home: 'menu', where: 'Menu, Go to' },
  { id: 'signout', label: 'Sign out', words: 'log out logout', to: '/pocket/menu', home: 'menu', where: 'Menu' },
]

const norm = (s: string): string => s.toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '')

/** Every word of the query must start a word of the capability's label or keywords. An empty query finds nothing (the Menu shows its list). */
export function searchCapabilities(query: string, list: readonly { label: string; words: string }[]): number[] {
  const q = norm(query).split(/\s+/).filter(Boolean)
  if (!q.length) return []
  const out: number[] = []
  list.forEach((c, i) => {
    const hay = norm(`${c.label} ${c.words}`).split(/[^a-z0-9\u0080-￿.]+/).filter(Boolean)
    if (q.every((w) => hay.some((h) => h.startsWith(w)))) out.push(i)
  })
  return out
}
