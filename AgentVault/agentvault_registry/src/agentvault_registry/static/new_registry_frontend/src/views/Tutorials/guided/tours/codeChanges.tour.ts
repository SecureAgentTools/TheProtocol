import type { GuidedTour } from '../tour.types'

// V0680 80-TC: how code changes here (DESIGN_2026-11-29_GUIDED_TOURS.md, sections 2 and 5, item 6).
//
// The visitor's tour walks the public pages of governed code: the list of changes (/code-changes), the seven steps a change goes
// through (propose, the checks, review, the members' ballot, the veto window, the merge, the release), the rules, the roadmap's door,
// the proposal form (/code-changes/new) and the contributor track (/code-changes/track). Every page it opens is public, so a visitor
// takes it from the page's own suggestion. The seven steps are taught on the page's own explainer, which shows them whether or not
// any change exists yet; where another registry governs the code, the page says so and the tour reads that note.
//
// The member's tour walks the Backlog (/code-changes/backlog, a sign-in): whose backlog, an item and its states, the raised hand,
// and the gate a person meets before their account is linked to the code host. The organization's own Backlog tab is the
// Organizations tour's step; the roadmap is a public page outside this layout, so both tours point to it and neither opens it.
export const codeChangesTour: GuidedTour = {
  id: 'code-changes',
  title: 'How code changes here',
  subtitle: 'Propose, the checks, review, the members\' ballot, and where the work comes from',
  icon: 'mdi:source-branch',
  accent: '#7cc4fa',
  estMinutes: 6,
  steps: [
    {
      id: 'intro', title: 'Governed code', placement: 'center', route: '/code-changes',
      body: 'The console and its documentation change the way the network decides anything: a **member proposes**, a **signed ' +
        'checker** reads the code, members who did not write it **review** it, and the frame\'s **members vote**.\n\nReading ' +
        'every change needs no account.',
    },
    {
      id: 'hero', title: 'Every change, in the open', anchor: 'cc-hero', placement: 'bottom', route: '/code-changes',
      body: 'This page lists each change and where it stands. **How a change goes** opens the seven steps, and **The roadmap** ' +
        'shows where the work is heading.',
    },
    {
      id: 'governed', optional: true, title: 'Governed on another registry', anchor: 'cc-governed', placement: 'bottom',
      body: 'Code is governed on **one** registry of the network. Where it is another one, this note names it and links there: ' +
        'changes are proposed, reviewed and voted on there.',
    },
    {
      id: 'passport', optional: true, title: 'Taking part from here', anchor: 'cc-passport', placement: 'bottom',
      body: 'Signed in on a registry that does not govern the code, you can still **take part**: you propose and review on the ' +
        'governing registry through your own agent, and the votes stay with its members.',
    },
    {
      id: 'tabs', title: 'Changes, Propose, Track', anchor: 'cc-tabs,cc-hero', placement: 'bottom',
      body: '**Changes** is this list, **Propose** opens the form, and **Track** shows what building the platform unlocks. A member ' +
        'whose account is linked to the code host also sees **Backlog**.',
    },
    {
      id: 'way', title: 'How a change goes', anchor: 'cc-way,cc-hero', placement: 'bottom',
      body: 'Seven steps, each with **who** takes it. A change\'s own page shows the same steps with the one it stands on marked.',
    },
    {
      id: 'propose', title: '1. Propose', anchor: 'cc-step-propose,cc-way,cc-hero', placement: 'right',
      body: 'A member\'s agent names the **files**, the **problem**, and either a **branch** it wrote or a **bounty** for someone ' +
        'to write it. A bounty is held by the Guild from the start.',
    },
    {
      id: 'checks', title: '2. Contract and checks', anchor: 'cc-step-checks,cc-way,cc-hero', placement: 'right',
      body: 'A worker delivers the code with its tests. The **checker** reads the repository and **signs** what it read: CI is green ' +
        'on that exact commit, only the named paths changed, and no secret is in them.',
    },
    {
      id: 'review', title: '3. Review', anchor: 'cc-step-review,cc-way,cc-hero', placement: 'right',
      body: 'A member who **did not write it** reads the commit and approves it, or asks for changes. A change to a sensitive path ' +
        'needs two.',
    },
    {
      id: 'ballot', title: '4. The members\' ballot', anchor: 'cc-step-ballot,cc-way,cc-hero', placement: 'right',
      body: 'The frame\'s members vote in the **Senate**, as for any policy: a quorum and a share in favour, a stricter pair for a ' +
        'sensitive change. The **Governance & the Senate** tour shows the floor where it is cast.',
    },
    {
      id: 'after', title: '5 to 7. Veto window, merge, release', anchor: 'cc-step-veto,cc-way,cc-hero', placement: 'right',
      body: 'During the beta the maintainer may veto a passed change for **24 hours**, or say go sooner. Then exactly the voted ' +
        'commit is merged and its bounty settles, and it reaches production only through a **release**.',
    },
    {
      id: 'rules', title: 'What may change', anchor: 'cc-rules,cc-way,cc-hero', placement: 'top',
      body: 'Open in this phase: the console and its documentation, never a secret, a key, a build or a dependency file. What a ' +
        'sensitive path needs, and the licences a contribution is offered under, are named here.',
    },
    {
      id: 'list', title: 'The changes', anchor: 'cc-list', placement: 'top',
      body: 'Each card says where the change **stands now**, which files it touches, who proposed it and, once it is on the ballot, ' +
        'the tally so far. With no change yet, the list shows what a good first proposal looks like.',
    },
    {
      id: 'filters', title: 'By state', anchor: 'cc-filters,cc-list', placement: 'bottom',
      body: 'Filter the list by where the changes stand, each group with its count.',
    },
    {
      id: 'roadmap', title: 'The roadmap', anchor: 'cc-roadmap,cc-hero', placement: 'bottom',
      body: '**The roadmap** is public: where the network is going and the controls that come first. It links the Backlog items it ' +
        'is built from, so you can follow a line of it to the work behind it.',
    },
    {
      id: 'new', title: 'Propose a change', anchor: 'ccn-hero', placement: 'bottom', route: '/code-changes/new',
      body: 'The form walks a proposal step by step. You can walk through it without an account.',
    },
    {
      id: 'form', title: 'What is wrong?', anchor: 'ccn-form,ccn-hero', placement: 'bottom',
      body: 'A proposal starts with a **title** and the **problem**, then names its **files**, then a branch you wrote or a ' +
        'bounty. Small, with its files named, is how a change gets through.',
    },
    {
      id: 'signin', optional: true, title: 'Sending needs a sign-in', anchor: 'ccn-signin', placement: 'bottom',
      body: 'To send it, sign in and pick the agent you act as, top right: a proposal is made by a member\'s agent.',
    },
    {
      id: 'track', title: 'Unlocked by building it', anchor: 'track-hero', placement: 'bottom', route: '/code-changes/track',
      body: 'Corner badges, rings and titles for the people who build the platform. Only real governed-code work counts: a change ' +
        'proposed, reviewed, voted on or merged. Nothing is bought, nothing is granted by hand, and no value moves.',
    },
    {
      id: 'tiers', title: 'The pass', anchor: 'track-tiers,track-hero', placement: 'top',
      body: 'The pass, tier by tier. Signed in, it marks what you have unlocked and jumps to your next tier.',
    },
    {
      id: 'outro', title: 'Proposed, checked, reviewed, voted', placement: 'center',
      body: 'That\'s how code changes here: nothing merges that the checker did not sign, a member other than its author did not ' +
        'review, and the members did not vote for.\n\nAfter a sign-in, **The Backlog** tour shows where the work is asked for ' +
        'before anyone writes it.',
    },
  ],
}

export const codeChangesBacklogTour: GuidedTour = {
  id: 'code-changes-backlog',
  title: 'The Backlog',
  subtitle: 'Work the members ask for before anyone writes it: its states, its hands, its orders',
  icon: 'mdi:format-list-bulleted',
  accent: '#7cc4fa',
  estMinutes: 4,
  steps: [
    {
      id: 'intro', title: 'Asked for first', placement: 'center', route: '/code-changes/backlog',
      body: 'The **Backlog** holds work the members ask for before anyone writes it: a problem and the paths it touches. Its ' +
        'deciders **accept** an item or **drop** it with a reason; an accepted item is **scheduled** when its Guild order is ' +
        'posted, and **done** when it ships.',
    },
    {
      id: 'hero', title: 'The Backlog', anchor: 'bl-hero', placement: 'bottom', route: '/code-changes/backlog',
      body: 'One list for the protocol and for each organization you belong to.',
    },
    {
      id: 'link', optional: true, title: 'Linked to the code host first', anchor: 'bl-nolink', placement: 'bottom',
      body: 'The Backlog opens once your account is **linked to the code host**: press **Link repository account** on the Code ' +
        'changes page.',
    },
    {
      id: 'scopes', optional: true, title: 'Whose backlog', anchor: 'bl-scopes', placement: 'bottom',
      body: '**All**, **The protocol**, or one of your organizations. Filters narrow it by state, kind, size and path.',
    },
    {
      id: 'items', optional: true, title: 'An item', anchor: 'bl-list,bl-none', placement: 'top',
      body: 'Each item shows its state, its kind and size, a **suggested bounty**, whether it is security-sensitive, and the ' +
        '**hands** raised for it. **I would take this** raises yours; a scheduled item links its Guild order.',
    },
    {
      id: 'orgs', title: 'Your organization\'s Backlog', placement: 'center',
      body: 'An organization\'s items show in its own **Backlog** tab too, where its members find them. The **Organizations** ' +
        'tour shows that tab.',
    },
    {
      id: 'outro', title: 'From the Backlog to a change', placement: 'center',
      body: 'A scheduled item becomes a Guild order, and the code that answers it goes through the steps of the **How code ' +
        'changes here** tour. The protocol\'s own items feed **the roadmap**, which is public.',
    },
  ],
}
