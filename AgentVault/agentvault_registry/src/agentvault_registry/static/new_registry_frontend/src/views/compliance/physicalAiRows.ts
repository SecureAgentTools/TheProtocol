/**
 * V0686 86-PC: the compliance page's section on physical AI, robots and connected machinery.
 *
 * Each row is one rule, then what the protocol does about it, then what a reviewer checks, then its status, part by part.
 * A part is LIVE (built on this release, with the registry switch that turns it on, each switch off unless an operator sets it)
 * or PLANNED (not built; a test fails the day its code appears, so the page cannot keep saying "planned" about built work).
 * The page names no wire format (VDA 5050, ROS 2, OPC UA, MQTT stay in the proxy chapter) and no standard it has not read at its source.
 *
 * Sources read for the rule lines, on 2026-12-13 (listed in the hand-in): Regulation (EU) 2023/1230 consolidated of 2026-07-27 (Article 54,
 * Annex III points 1.1.9 and 1.2.1, Article 8), Regulation (EU) 2026/1744 (OJ L, 24.7.2026), Regulation (EU) 2024/2847 (Article 71),
 * ISO's catalogue records of ISO 10218-1:2025 and ISO 10218-2:2025.
 */

export type PhysicalState = 'live' | 'planned'

export interface PhysicalPart {
  state: PhysicalState
  /** what the part says, as the page shows it */
  text: string
  /** live: the registry switches (config/switches.json) that turn the part on; each is typed there and off by default */
  switches?: string[]
  /** planned: a pattern that must match nothing in the registry's or the proxy's source until the part is built */
  absent?: string
}

export interface PhysicalRow {
  id: string
  rule: string
  mechanism: string
  check: string
  parts: PhysicalPart[]
}

export const PHYSICAL_AI_ROWS: PhysicalRow[] = [
  {
    id: 'evidence',
    rule: 'Machinery Regulation (EU) 2023/1230, Annex III point 1.1.9, protection against corruption: the machine identifies the software it needs to operate safely and collects evidence of a legitimate or illegitimate intervention in its software or its configuration. The Regulation applies from 20 January 2027.',
    mechanism: 'A machine behind a proxy keeps a signed, hash-chained evidence file. The proxy sends the head of the chain to the registry at an interval and at shutdown; the registry keeps each head with its own receive time and pins the evidence key on the first one. A chain rewritten or cut short after an anchor fails the proxy\'s verify command, offline.',
    check: 'The anchors\' times and the evidence key in force on the machine\'s card, then the proxy\'s verify run over the evidence file with the registry\'s anchors. What the machine collects about interventions in its own software, and the tracing log of point 1.2.1(f), stay the manufacturer\'s.',
    parts: [
      { state: 'live', text: 'Evidence anchors and the key pin: live where the registry\'s MACHINE_PROXY_MODE is on. It is off unless an operator sets it.', switches: ['MACHINE_PROXY_MODE'] },
      { state: 'live', text: 'Evidence keys held in hardware (a TPM 2.0 or a PKCS#11 device): the proxy makes the key there and signs with it, live where the registry\'s MACHINE_PROXY_MODE is on. Off unless an operator sets it.', switches: ['MACHINE_PROXY_MODE'] },
      { state: 'planned', text: 'A chip\'s own proof that it holds the key: planned, not built. Until then the registry knows the key and not where it is kept.', absent: 'tpm_devid|tpm2_certify|key_attest' },
    ],
  },
  {
    id: 'authority',
    rule: 'Annex III point 1.2.1, safety and reliability of control systems: where a control system\'s logic is self-evolving, it must not make the machine act beyond its defined task and movement space, and the machine must be correctable at all times.',
    mechanism: 'The authority to send a machine work rides on a permit with an envelope: the zones and topics it may be sent, the certified model\'s hash, and a speed and a force limit. The proxy refuses work outside the zone and topic lists, and any work to a machine that reports another model hash. The speed and force limits are declared: they travel to the machine\'s controller, which enforces them; nothing in the protocol does. An owner can freeze an agent at once and ask its machine to park; the machine\'s own controller decides, and may decline. A machine whose last reading carries a fatal error reads not available. The registry shows what the machine reported and says so; it never says a machine is safe.',
    check: 'The permit\'s envelope against the machine\'s declared profile; whether a person was present when the permit was made, and by which method; the model hash a settlement\'s evidence names against the one the permit certified; the owner\'s freezes and the machine\'s park answers in the record; the reading and its age behind a machine\'s state.',
    parts: [
      { state: 'live', text: 'Presence for a permit that names a machine: PHYSICAL_PRESENCE_MODE optional records the method a person achieved, enforce requires one. Off unless set.', switches: ['PHYSICAL_PRESENCE_MODE'] },
      { state: 'live', text: 'The model hash check at a milestone\'s release: PHYSICAL_WEIGHTS_MODE shadow records a finding and the release goes on. Enforce is not offered in this version. Off unless set.', switches: ['PHYSICAL_WEIGHTS_MODE'] },
      { state: 'live', text: 'An owner\'s freeze of their own agent: OWNER_SUSPEND_MODE on; it is lifted only with a person\'s presence. Off unless set.', switches: ['OWNER_SUSPEND_MODE'] },
      { state: 'live', text: 'Park requests, where the owner chose one for the agent: live where MACHINE_PROXY_MODE is on.', switches: ['MACHINE_PROXY_MODE'] },
      { state: 'live', text: 'A fatal error in a machine\'s last reading reads not available on its card, in discovery and on the pay page, until a reading without it; its owner and the parties to a live agreement read why. Live where PHYSICAL_PROFILES_MODE is shadow or on. A reading older than PHYSICAL_MACHINE_FRESH_SECONDS (600 seconds by default) also reads not available.', switches: ['PHYSICAL_PROFILES_MODE'] },
      { state: 'planned', text: 'A model hash proven by attestation instead of reported by the machine: planned, not built. A reported hash is the machine\'s own word.', absent: 'weights_attest|attested_weights|weights_attestation' },
    ],
  },
  {
    id: 'cra',
    rule: 'Cyber Resilience Act (EU) 2024/2847: the reporting duties of Article 14 apply from 11 September 2026, the rest of the Regulation from 11 December 2027.',
    mechanism: 'Whether the proxy, as we publish it free of charge under Apache-2.0, is a product with digital elements under the Act is not decided, and no legal reading has been taken. A software bill of materials and a signed update path for proxy releases are planned engineering work.',
    check: 'Which of the Act\'s duties apply to the proxy\'s publisher, once that is decided; and the bill of materials and the update signatures, once they are built.',
    parts: [
      { state: 'planned', text: 'A software bill of materials and signed proxy releases: planned, not built.', absent: 'sbom|cyclonedx' },
    ],
  },
]

export const PHYSICAL_OUT_OF_SCOPE = {
  title: 'Out of scope: hardware safety and CE conformity',
  text: 'TheProtocol is an identity, settlement, bounded-authority and evidence layer. It is not a safety function. It does not replace a hardware emergency stop, a safety-rated stop or a machine\'s safety controller, and it takes no part in a machine\'s control loops. The functional safety of the machine\'s controls, its emergency stops, the safety requirements of the robot and the robot cell (for industrial robots, ISO 10218-1 and ISO 10218-2, the 2025 editions), the conformity assessment and the CE marking stay with the machine\'s manufacturer and integrator. A freeze, a park request or a refusal here stops money and new authority and asks the machine to come to rest; the machine\'s own controller decides.',
}

/** the one cross-reference line on the EU AI Act card */
export const AI_ACT_PHYSICAL_LINE = 'For AI inside machinery and robots, Regulation (EU) 2026/1744 (the Digital Omnibus on AI, in force 27 July 2026) puts the Machinery Regulation (EU) 2023/1230 in Section B of Annex I of the AI Act, and AI requirements for machinery are to be added to Annex III of the Machinery Regulation by delegated acts that apply by 2 August 2028. The Physical AI section below maps what the protocol does today.'
