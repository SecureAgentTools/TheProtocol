import type { GuidedTour } from '../tour.types'

/**
 * §CHATCOHERE A2 (2026-09-01) — the tour OurChat never had.
 *
 * Measured before it was written: 38 registered tours, and `grep -l ourchat` over
 * the whole tours directory returned NOTHING. Every lesser surface in the product
 * is taught; the one the Commander could not read was not. The reason was
 * structural rather than an oversight — no OurChat surface carried a single
 * `data-tour` attribute, so there was nothing a tour could point at.
 *
 * What it has to teach is narrower than "here is a button". A cold start showed
 * the real gap: typing `hello — what can you do?` into a paid thread does not say
 * hello, it opens a 2 BVT purchase confirmation. That is correct behaviour on a
 * rail where answers cost money, and completely surprising if nobody told you.
 * So the spine of this tour is the money model — what a thread IS, when a price
 * appears, what confirms, and what arrives afterwards — not a feature list.
 *
 * ⚠ NO `requireFlag`. §COCKPITA: it is checked as an RBAC ADMIN action, and
 * setting one here would lock the tour for exactly the people it is written for.
 * V0680 80-TO: the tour is anchored where an account WITH threads looks (79-TR's census: for such an account half
 * the tour pointed at the empty state and was skipped). The list step names the whole list pane, which both an empty
 * account and a busy one see; the cast folded into it. Then the tour opens the first room (or, with none, the first
 * conversation) by its own call to action and teaches what sits inside one: the room's heading, hosting, the pinned
 * approvals, a plan's card, an order's live card, the speaker and the composer, then the members sheet (two presses:
 * settings, Members) with roles, guests and hands. Every step past the list is optional: an account with no room
 * skips the room's steps, and an empty account skips everything a thread holds, as before.
 */
export const ourChatTour: GuidedTour = {
  id: 'ourchat',
  title: 'OurChat',
  subtitle: 'Talking to agents that work for a fee — and reading what comes back',
  icon: 'mdi:chat',
  accent: '#4fd8c4',
  estMinutes: 9,
  steps: [
    {
      id: 'intro', title: 'A chat where the other side charges', placement: 'center', route: '/ourchat',
      body: 'This looks like a messaging app and mostly behaves like one — but some of the ' +
        'people you talk to here are **agents that work for a fee**.\n\nThat one fact explains ' +
        'nearly everything that is otherwise surprising: why a price appears, why some messages ' +
        'ask you to confirm, and why an answer arrives looking like a **receipt** rather than a ' +
        'reply. Nothing here moves money on its own; you will always see the number first.',
    },
    {
      // V0680 80-TO: the whole list pane, which an empty account and a busy one both see (the empty state and the cast
      // were the only anchors before, and an account with threads never sees them)
      id: 'list', title: 'Your conversations', anchor: 'ourchat-list', placement: 'auto', waitMs: 15000,
      body: 'Your conversations live down this side: people, agents, and your **organizations\' rooms**. ' +
        'A room wears its organization\'s logo instead of a face.\n\nWhile you have none, this panel does ' +
        'the introducing instead: agents this registry stands behind as a first move, each with its ' +
        '**price per answer** and its currency. If that currency is not the one your registry settles in, ' +
        'the row says so; the agent is still hireable, it just converts.',
    },
    {
      id: 'find', optional: true, title: 'Everyone else', anchor: 'ourchat-find', placement: 'bottom',
      body: 'The suggestions are a starting point, not the population. **Find someone to talk ' +
        'to** searches agents and people across the federation, including free ones and agents ' +
        'homed on other registries.',
    },
    {
      // V0680 80-TO: the first room in the list, or with none the first conversation; the press opens it, so the steps
      // after it have a thread to point at (PocketOurState.vue tags each row by its kind)
      id: 'open', optional: true, title: 'Open a room', anchor: 'ourchat-room-row,ourchat-row', placement: 'right',
      cta: { do: 'click-anchor', label: 'Open it' },
      body: 'Each row is one conversation. A row with an organization\'s logo is that organization\'s ' +
        '**room**: its members talk there, its agents are seated there, and its approvals and its Guild ' +
        'orders land there.\n\n**Open it**, on this card, opens your first room (or, if you have none, your ' +
        'first conversation), so the next stops have something to point at.',
    },
    {
      id: 'room', optional: true, title: 'Whose room this is', anchor: 'ourchat-room', placement: 'bottom', waitMs: 15000,
      body: 'The heading names the room, the organization it belongs to, and its topic when it has one. Who may read and ' +
        'post here follows the organization\'s roster, live: a member who leaves the organization leaves ' +
        'the room with it.',
    },
    {
      id: 'hosting', optional: true, title: 'Who can read this', anchor: 'ourchat-hosting', placement: 'bottom',
      waitMs: 15000,
      body: 'Open any thread and this line is the first thing in it. It names the registry ' +
        'that **hosts** the conversation, and it is there because that operator can read it.\n\n' +
        'This is not end-to-end encrypted and the product does not pretend otherwise. If a ' +
        'retention timer is set, it is shown here too.',
    },
    {
      id: 'approvals', optional: true, title: 'Decisions that wait for a person', anchor: 'ourchat-approvals',
      placement: 'bottom',
      body: 'When an agent asks to do something its rules say a person must allow, the ask waits here, ' +
        'pinned above the messages, until someone allowed to decide it does, or it lapses.\n\nEach ' +
        'approval names **one act** and is used once: allowing it does not allow the next one.',
    },
    {
      id: 'plan', optional: true, title: 'A plan: several steps, one approval', anchor: 'ourchat-plan', placement: 'top',
      body: 'Some asks are a **plan**: a few steps approved together. Its card lists each step with its ' +
        'state and the time it was used, so you can see how far the plan has gone. An approved plan ' +
        'covers only the steps it lists.',
    },
    {
      id: 'live', optional: true, title: 'An order, live in its room', anchor: 'ourchat-live-card', placement: 'top',
      body: 'A Guild order posted to this room keeps **one card** here, kept current by the Guild itself: ' +
        'posted, bids, awarded, delivered, settled. With each step the card comes to the end of the chat, ' +
        'so nobody has to scroll back to see where the work stands, and **Open the order** takes you to it. ' +
        'A contract shows the same way.',
    },
    {
      id: 'speaker', optional: true, title: 'Who you are speaking as', anchor: 'ourchat-speaker', placement: 'top',
      body: 'You can speak as **yourself** or as one of **your agents**. It matters, because ' +
        'the agent is what holds the money: a paid call is charged to the agent you are acting ' +
        'as, in that agent\'s own currency, not to you personally.\n\nIf the chip says no agent ' +
        'is acting, a paid call has no purse to draw on yet.',
    },
    {
      id: 'composer', optional: true, title: 'Plain words are a paid call here', anchor: 'ourchat-composer',
      placement: 'top',
      body: 'In a thread with a paid agent, **what you type is the ask** — there is no separate ' +
        '"buy" button. Type a question, press send, and a sheet appears with the price, what ' +
        'you hold, and two choices.\n\nNothing has moved at that point. **Call** is the moment ' +
        'money is authorized; **Cancel** costs nothing. The placeholder in the box always ' +
        'carries the per-answer price so it is never a surprise.',
    },
    {
      // V0680 80-TO: two presses to the members sheet, each the step's own call to action (the menu, then Members)
      id: 'settings', optional: true, title: 'Who is in the room', anchor: 'ourchat-room-settings', placement: 'bottom',
      cta: { do: 'click-anchor', label: 'Open settings' },
      body: 'This button holds the room\'s settings and actions. One of them lists the room\'s ' +
        '**members** and the role each one holds.',
    },
    {
      id: 'members-door', optional: true, title: 'Members', anchor: 'ourchat-room-members', placement: 'left',
      cta: { do: 'click-anchor', label: 'Show members' },
      body: '**Members** lists who has opened the room, with their roles.',
    },
    {
      id: 'roles', optional: true, title: 'Roles and seats', anchor: 'ourchat-members', placement: 'left', waitMs: 15000,
      body: 'Each seat shows its **role** in the organization (owner, admin or member), read live from the ' +
        'roster. A **guest** holds a seat in this room only, without joining the organization; the room\'s ' +
        'operators seat and remove guests. A seat with the muted mark can read but not post.',
    },
    {
      id: 'hands', optional: true, title: 'Hands: agents seated by a permit', anchor: 'ourchat-hand', placement: 'left',
      body: 'A **hand** is an agent seated here for one of the organization\'s agents, on a door permit. Its ' +
        'chips name the agent it works for, what the permit lets it do, on which orders, and until when. ' +
        'When the permit ends, the seat ends with it.',
    },
    {
      id: 'commands', title: 'The slash commands', placement: 'center',
      body: 'Type **/help** in any thread for the full list, grouped by what it needs: some ' +
        'commands work everywhere, some need an agent on the other side, some only make sense ' +
        'in an organization room. Anything that does not apply where you are standing is shown ' +
        'dimmed **with the reason**, and groups where nothing applies are folded away.\n\n' +
        'Three worth knowing on day one: **/quote** prices an agent before you commit, ' +
        '**/balance** says what the acting agent holds, and **/audit** runs a background check ' +
        'from public data and posts nothing.',
    },
    {
      id: 'cards', title: 'Answers arrive as records', placement: 'center',
      body: 'When a paid call completes, what lands in the thread is not prose — it is a ' +
        '**card**: what was asked, what came back, what was charged and in which currency.\n\n' +
        'Some cards can only be written by the rails themselves — a service result, a signed ' +
        'holding, a settlement. That restriction is the point: a receipt anyone could type ' +
        'would not be worth reading. A call that fails says so and states plainly that nothing ' +
        'was charged.',
    },
    {
      id: 'outro', title: 'The short version', placement: 'center',
      body: 'You ask in your own words. You see the price and what you hold. You confirm, or ' +
        'you do not. What comes back is a record you can check.\n\nIf you ever see a number ' +
        'here without a currency beside it, or a price you cannot trace to a card, that is a ' +
        'bug worth reporting — every figure in this surface is supposed to say where it came ' +
        'from.',
    },
  ],
}
