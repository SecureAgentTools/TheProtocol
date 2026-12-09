import type { GuidedTour } from '../tour.types'

// V0680 80-TR: the regulator tracks (DESIGN_2026-11-29_GUIDED_TOURS.md, section 2; docs 43 and 44).
//
// The visitor's track walks the public regulator page (/regulator, no sign-in): what a regulator frame is, its claim, checking a
// pasted certificate in the browser, the signed withdrawal list, what it publishes, and DEMONSTRATION wherever it shows. It runs on the
// regulator frame's own console: on a registry that is no regulator the page says so, and the tour's anchors fall back to the hero.
//
// The officials' track walks the regulator frame's own page (/admin/regulator, the regulator flag or a platform administrator): the
// permission, the binding, the four-step certificate with two people, its delivery, a withdrawal and the public page.
//
// A regulated act is named by its words (services/registryCard/regulation.ts REGULATED_ACTIONS), never by its id.
export const regulatorVisitorTour: GuidedTour = {
  id: 'regulator-visitor',
  title: 'The regulator page',
  subtitle: 'What a regulator frame claims, and checking a certificate yourself',
  icon: 'mdi:scale-balance',
  accent: '#d4a843',
  estMinutes: 4,
  // V0681 80-RT: its words describe a regulator frame, so a frame that does not state the role greys it too (frameLock.ts); a visitor
  // still checks a certificate anywhere through the registry card's Verify
  requiresRegulatorFrame: true,
  steps: [
    {
      id: 'intro', title: 'A regulator frame', placement: 'center',
      body: 'A **regulator frame** is a registry run for a state authority. It certifies other frames for **regulated acts**, such as ' +
        'the fiat purchase lane or approving an AGORA listing, and it publishes what it claims and what it withdrew, signed, so anyone ' +
        'can check a certificate without asking anyone.\n\nOn this network the regulator frames are **DEMONSTRATIONS**: no real ' +
        'authority stands behind them, and their pages say so.',
    },
    {
      id: 'hero', title: 'No account needed', anchor: 'regulator-public-hero', placement: 'bottom', route: '/regulator',
      body: 'This page needs no account. It names the authority the frame speaks for. A demonstration authority\'s page is drawn inside ' +
        'a caution frame that says **DEMONSTRATION** and that it authorizes nothing.',
    },
    {
      id: 'claim', title: 'Its claim', anchor: 'regulator-claim,regulator-public-hero', placement: 'bottom',
      body: 'The **claim**, read from the frame\'s signed licence: the jurisdictions and the domains it may certify in, and the key its ' +
        'certificates are signed with. A certificate outside the claim is not one this regulator can give.',
    },
    {
      id: 'binding', title: 'The binding', anchor: 'regulator-binding,regulator-claim,regulator-public-hero', placement: 'bottom',
      body: 'The **binding** is the authority\'s own signed statement that this frame speaks for it. The licence carries its ' +
        'fingerprint, so the page can show that the two agree.',
    },
    {
      id: 'demonstration', title: 'DEMONSTRATION, wherever it shows', anchor: 'regulator-demonstration,regulator-claim,regulator-public-hero', placement: 'bottom',
      body: '**DEMONSTRATION** shows wherever a demonstration does: on the claim, on every certificate it issues, and in a ' +
        'certificate\'s check below. Such a certificate shows how the mechanism works; it covers no regulated act.',
    },
    {
      id: 'verify', title: 'Check a certificate yourself', anchor: 'regulator-paste,regulator-verify,regulator-public-hero', placement: 'top',
      body: 'Paste a certificate here to **check it yourself**. The check runs in this browser and nothing pasted leaves it: the ' +
        'signature against the regulator\'s published key, who issued it, to which frame, for which acts, until when, and whether it ' +
        'was withdrawn. Each check says whether it passed.',
    },
    {
      id: 'withdrawn', title: 'The certificates it withdrew', anchor: 'regulator-list,regulator-withdrawn,regulator-public-hero', placement: 'top',
      body: 'A list the regulator **signs**. The page checks that signature with the licence\'s key before it shows a row. A withdrawn ' +
        'certificate no longer counts, wherever it is shown, and the frame it was issued to drops it from its card.',
    },
    {
      id: 'files', title: 'What it publishes', anchor: 'regulator-files,regulator-public-hero', placement: 'top',
      body: 'Three files at fixed addresses on the frame, for any person or program to fetch: its **licence** with the key, the ' +
        'authority\'s signed **binding**, and the signed **withdrawal list**. You never need to trust this page: you can read the ' +
        'files yourself.',
    },
    {
      id: 'outro', title: 'Checked, not trusted', placement: 'center',
      body: 'That\'s the regulator page: a claim you can read, certificates you can check, withdrawals you can see, with no account ' +
        'and nobody to ask.\n\nThe officials of a regulator frame have their own tour, on the frame\'s Regulator page.',
    },
  ],
}

export const regulatorOfficialsTour: GuidedTour = {
  id: 'regulator-officials',
  title: 'The regulator\'s officials',
  subtitle: 'Issue, deliver and withdraw a certificate, two people at a time',
  icon: 'mdi:scale-balance',
  accent: '#d4a843',
  estMinutes: 6,
  // V0680 80-R1: a tour that needs an admin flag is an operator tour, so the hub files it in the operator series and locks it for
  // a member; an official holding only the regulator flag still opens it (auth.isAdmin counts admin_regulator)
  requireAdmin: true,
  requireFlag: 'admin_regulator',
  // V0681 80-RT: its steps describe a regulator frame's certificates, so a frame that does not state the role greys it (frameLock.ts)
  requiresRegulatorFrame: true,
  steps: [
    {
      id: 'intro', title: 'The officials\' page', placement: 'center',
      body: 'This is the officials\' walk of a **regulator frame**: the page where its certificates are issued, delivered to the ' +
        'frames they certify, and withdrawn.',
    },
    {
      id: 'permission', title: 'The regulator permission', anchor: 'regulator-hero', placement: 'bottom', route: '/admin/regulator',
      body: 'You reach this page with the **regulator** permission: a narrow flag the frame\'s administrator gives an official. It ' +
        'opens this page and nothing else on the frame; a platform administrator can open it too. For a demonstration authority the ' +
        'page says so in its caution frame, and every certificate issued here says demonstration.',
    },
    {
      id: 'binding', title: 'The binding behind the claim', anchor: 'regulator-binding,regulator-claim,regulator-hero', placement: 'bottom',
      body: 'The **binding** is the authority\'s signed statement that this frame speaks for it, with the key the frame signs ' +
        'certificates with. The licence carries the binding\'s fingerprint; when the two agree the page says it verifies. Every ' +
        'certificate stays inside the claim: its jurisdictions and its domains.',
    },
    {
      id: 'steps', title: 'A two-person act, in four steps', anchor: 'regulator-steps,regulator-issue,regulator-hero', placement: 'top',
      body: '1. **The facts**: which frame, which acts, where, for how long.\n2. **Ask**: the regulator organization\'s agent asks ' +
        'for the decision in the organization\'s room; the approval names the facts\' fingerprint.\n3. **Decide**: another person, ' +
        'an owner or an approver, decides it with **presence** (a device key, not a code). The agent that asked cannot.\n4. **Issue**: ' +
        'the agent issues exactly what was decided; the approval is used once.',
    },
    {
      id: 'facts', title: 'The facts', anchor: 'regulator-form,regulator-steps,regulator-issue', placement: 'top',
      body: 'The frame it certifies (its trust domain, and its name), **what it permits** in words (the fiat purchase lane, ' +
        'approving an AGORA listing, opening an AGORA launch), the jurisdiction and the domain inside the claim, and how many days, up ' +
        'to a year. **Review the facts** freezes them for the ask.',
    },
    {
      id: 'issued', title: 'Certificates issued', anchor: 'regulator-issued,regulator-hero', placement: 'top',
      body: 'Each certificate this frame issued: the frame it certifies, what it permits in words, its state, and DEMONSTRATION when ' +
        'the authority is one.',
    },
    {
      id: 'delivery', title: 'Delivery', anchor: 'regulator-delivery,regulator-issued,regulator-hero', placement: 'top',
      body: 'The registry sends each certificate to the frame it certifies, over the federation; that frame holds it and its card ' +
        'shows it. A delivery that failed is recorded with its reason, and **Deliver again** sends it once the frame can take it.',
    },
    {
      id: 'withdraw', title: 'Withdrawing a certificate', anchor: 'regulator-withdraw,regulator-cert-withdrawn,regulator-issued,regulator-hero', placement: 'top',
      body: '**Withdraw** ends a certificate, behind a confirmation. From then on the regulator\'s signed withdrawal list names it, the ' +
        'frame it was issued to drops it, and a check on the public page says withdrawn. A withdrawal is final: a new certificate ' +
        'takes a new decision.',
    },
    {
      id: 'public', title: 'The public page', anchor: 'regulator-public-link,regulator-hero', placement: 'bottom',
      body: '**The public page** is where anyone checks a certificate: the certified frame, a counterparty, a visitor. It needs no ' +
        'account, and it has its own tour.',
    },
    {
      id: 'outro', title: 'Two people, in public', placement: 'center',
      body: 'That\'s the regulator\'s page: the binding behind its claim, certificates decided by two people with presence, delivered ' +
        'to the frames they certify, and withdrawn in public.',
    },
  ],
}
