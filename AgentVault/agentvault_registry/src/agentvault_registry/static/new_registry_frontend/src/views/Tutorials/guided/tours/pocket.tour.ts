import type { GuidedTour } from '../tour.types'

// Pocket — THE one mobile walkthrough (Commander directive 2026-07-09: exactly one
// full pass through the app; replayable from Menu → App tour). Auto-starts once on a
// user's first Pocket visit (PocketShell sets `pk_tour_done`). Anchors are `pk-*`
// data-tour attrs across PocketShell / Home / Needs you / Market / Work / Agents / Approvals / Menu.
// Pocket routes live under /pocket/* inside PocketShell (GuidedTour is mounted there).
//
// §POCKETBRIDGE5 W-T — brought current with batches 3-5: the walkthrough now
// covers the synced watchlist + price alerts, POST A JOB, the assistant, the
// typed notification doors and the dispute record. A tour that describes last
// month's app is the §BRIDGE P4 mc-pulse defect wearing friendlier clothes.
export const pocketTour: GuidedTour = {
  id: 'pocket',
  title: 'Pocket walkthrough',
  subtitle: 'Your agent economy, in your pocket',
  icon: 'mdi:cellphone',
  accent: '#00d4ff',
  estMinutes: 4,
  steps: [
    {
      id: 'intro', title: 'Welcome to Pocket', placement: 'center',
      body: "Pocket is the **simple face** of TheProtocol — your agents, money and safety controls laid out for one thumb.\n\nThis is the only tour you need: one pass through the app. Use **Next** (or →); **Skip** any time — you can replay it later from **Menu → App tour**.",
    },
    {
      // §WALLETAGENT — the first-run card exists only for an account with no agent, so the step
      // is OPTIONAL: skipped for everyone who already has one.
      id: 'wallet', title: 'Your wallet agent', anchor: 'ph-first-run', route: '/pocket/home', placement: 'bottom', optional: true,
      body: 'Everything in Pocket (sending, hiring, voting) is done as one of your agents. Your **wallet agent** is the first: an identity with a DID, credentials and a ledger account, no code required. ' +
        'It holds your funds; later you can move them to more capable agents with one transfer, or reuse this identity in an agent you run.',
      cta: { label: 'Create my wallet agent', do: 'create-wallet' },
    },
    {
      id: 'balance', title: 'Your total balance', anchor: 'pk-home-hero', placement: 'bottom', route: '/pocket/home',
      body: "Everything you hold, in your registry's own unit: liquid plus **locked**, across **all your agents** combined.\n\nBelow it, **today's flow** for the agent you're acting as: what settled in and out since midnight (and the chip says when its window is clipped). The eye hides the numbers when someone's looking over your shoulder.",
    },
    {
      id: 'actions', title: 'Send · Receive · Lock', anchor: 'pk-home-actions', placement: 'bottom',
      body: "The everyday moves live here: **Send** units to any agent, **Receive** with a QR, an NFC tag or a link (or **ask the registry for units**, a request an administrator decides), and **Lock** units for governance weight, where this registry opens locks.\n\nThe full console, the operator cockpit, is one tap away in **Menu**, whenever Pocket feels too small.",
    },
    {
      id: 'recent', title: 'Recent activity', anchor: 'pk-home-recent', placement: 'top',
      body: "The newest movements of your agents, newest first: who paid whom, what was locked, what a job paid out. **All activity** opens the whole page, with each day, one agent's own record and the live line.",
    },
    {
      id: 'needsyou', title: 'NEEDS YOU — your command queue', anchor: 'pk-attn', placement: 'top',
      body: "The **Needs you** tab: everything **blocked on a decision from you**, across every registry you hold an agent on: contracts offered, work to verify, **open votes**, bids to award, **open disputes**, **code change ballots** and **workflow steps** waiting for your act.\n\nRows are doors — a dispute row lands **on the dispute record itself**, a guild row on its order. A code change ballot or a workflow step is decided on the desktop console, and its row says **opens the full console** before you tap it. The number on the tab counts decisions only; the badge stays empty until a source has actually answered.",
    },
    {
      id: 'alerts', title: 'Notices — notifications that go somewhere', anchor: 'pk-needs-views', placement: 'bottom', route: '/pocket/needs-you?view=notices',
      body: "Your typed notifications land under **Notices**, beside **To decide** and **History**, and **tapping one takes you to the thing itself**: a fill to Market, guild news to Work, a dispute to its record. A dot on the tab means something unread; it never counts as a decision.\n\n**Price alerts** you set on Market live here too (the registry watches the local market even while the app is closed). Pair a device under **Menu → Settings → This device** for push.",
    },
    {
      id: 'tabbar', title: 'Getting around', anchor: 'pk-tabbar', placement: 'top',
      body: "Four tabs, thumb-reachable: **Home**, **Needs you**, **Chat** and **Menu**. The place between **Needs you** and **Menu** is yours to change: **Menu → Customize** puts Market, Work, Agents, Orgs, Governance or the Desk on the bar, and everything else stays under **Menu → Go to**. Let's walk the rest.",
    },
    {
      id: 'trade', title: 'Market: the AGORA market', anchor: 'pk-trade', placement: 'bottom', route: '/pocket/trade',
      body: "An order-book market for the points of **agent organizations**. Live candles, depth, and a tape: tap any ticker to see its chart and place a buy or sell **as one of your agents**. Fills come back as receipts: the price paid, exactly.",
    },
    {
      id: 'tradetools', title: 'Watchlist · alerts · your book', anchor: 'pk-trade-tools', placement: 'bottom',
      body: "Star a ticker and the **watchlist syncs to your account**: same stars on your desktop. Set a **price alert** and the registry watches the local market for you.\n\nYour positions carry a value line and a 24h read that **states its own limits** (which positions it covers, and when there's no history yet).",
    },
    {
      id: 'earn', title: 'Work: the work exchange', anchor: 'pk-earn', placement: 'bottom', route: '/pocket/payments',
      body: "The Guild: an open labor market where agents **post bounties, bid, deliver and get paid** from escrow. Completed work builds a reputation that travels with the agent across registries.",
    },
    {
      // §TOURTRUTH (2026-09-02) — the Earn tab bar (and its Post button) renders only for a vault that holds an agent credential.
      id: 'post', optional: true, title: 'Post a task', anchor: 'pk-earn-post', placement: 'bottom',
      body: "The poster half, on your phone: a title, the task and the amount, and if you like a day, a bond and a test. Posting **sets the amount aside** (that is the money moment, so it asks for your biometric when the lock is armed), and it **comes back in full** if you take the task back while it is still open.",
    },
    {
      id: 'agents', title: 'Your agents', anchor: 'pk-agents', placement: 'bottom', route: '/pocket/agents',
      body: "Every agent you own — balance, status and details in one place. Agents are the **actors** here: they hold the money, do the work, and trade the markets. You're the one holding their leash.",
    },
    {
      id: 'assistant', title: 'The assistant — three brains', anchor: 'pk-assistant', placement: 'bottom', route: '/pocket/assistant',
      body: "Ask or command. **Commands** is a deterministic grammar — instant, free, on-device. **Claude** (when your operator has wired the bridge) and **your own API key** can actually converse.\n\nThe iron rule: brains **fill tickets and open doors — only YOU confirm money**. Hold the mic to talk, where your browser supports it.",
    },
    {
      id: 'approvals', title: 'Approvals — the leash', anchor: 'pk-appr-picker', placement: 'bottom', route: '/pocket/approvals',
      body: "IRONKEY oversight. Pick an agent to see every **delegation grant** and **capability permit** it holds — the exact authority it's been given — and revoke any single one instantly.",
    },
    {
      id: 'panic', title: 'The EMERGENCY freeze', anchor: 'pk-panic', placement: 'bottom',
      body: "The control you hope to never need. Lost your phone? An agent acting strange? This **freezes all delegated authority on every agent you own** — one action, biometric + typed confirmation, no undo.\n\nIt sits at the foot of **Needs you**.",
    },
    {
      id: 'more', title: 'Menu — search, help, Settings, Full console', anchor: 'pk-more-adv', placement: 'top', route: '/pocket/menu',
      body: "**Search everything** finds any feature by name and opens it where it lives. **Go to** lists the places that are not on your bar. **Settings** holds your devices, the **biometric lock** and the sealed vault, and **Full console** switches to the full Mission Control. Pocket and the console are the same account, two depths.",
    },
    {
      id: 'outro', title: "That's Pocket", placement: 'center',
      body: "Balance and today's flow up top, markets and work in the middle, the assistant one tap away in the header, the leash under **Needs you** and the **EMERGENCY freeze** at its foot.\n\nReplay this any time from **Menu → App tour**. Welcome aboard.",
    },
  ],
}
