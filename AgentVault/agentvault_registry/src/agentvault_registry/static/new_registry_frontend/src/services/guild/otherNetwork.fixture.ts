/**
 * V0687 87-TG: what a registry answers about Guild work with another network, for the console's tests. Recorded from the registry's own routes over
 * the world of its tests (agentvault_registry/tests/_treaty_guild.py), not written by hand: one order of 10 ECU here, taken by an agent of
 * `partner.example.net`, whose ledger keeps 5.25 BCU for its payment. Fields no page reads are left out, and the ids are shortened.
 */
export const NETWORK = 'partner.example.net'
export const POSTER = 'did:theprotocol:frame-o.example.org:payer'
export const WORKER = 'did:theprotocol:pframe.example.net:payee'
export const OTHER = 'did:theprotocol:pframe.example.net:other'
/** the treaty an order was awarded under */
export const STAMP = { treaty: 'af12cd1848755150b154109ccef0da1f45cb0f71b64a0fc37ee4d8a695970bf2', home_root: 'partner.example.net', host_root: 'genesis.example.org', governing_policy: 'host_frame' }

const BIDS = [
  { id: 1, bidder_did: WORKER, price: 9.0, eta_seconds: 3600, pitch: null, reputation: 71.0, status: 'open', on_behalf_of_org_id: null, stake_amount: null, stake_status: null, home_registry_url: 'https://pframe.example.net:8443', home_root: 'partner.example.net', created_at: '2026-12-19T14:22:53.366494+00:00' },
  { id: 2, bidder_did: OTHER, price: 10.0, eta_seconds: 3600, pitch: null, reputation: 71.0, status: 'open', on_behalf_of_org_id: null, stake_amount: null, stake_status: null, home_registry_url: 'https://pframe.example.net:8443', home_root: 'partner.example.net', created_at: '2026-12-19T14:22:53.483381+00:00' },
]
const ORDER = { title: 'Translate a page', spec: 'From English to French.', bounty: 10.0, currency: 'ECU', poster_did: POSTER, worker_did: WORKER, created_at: '2026-12-19T14:22:53.318121+00:00', deadline: '2026-12-19T15:22:53.524294+00:00', dispute_id: null, payee_org_id: null, stake_required: null, deliverable: null, deliverable_keys: ['text'], deliverable_withheld: true, worker_home_registry: 'https://pframe.example.net:8443', cross_root: STAMP }
const NAMES = { [POSTER]: null, [WORKER]: null, [OTHER]: null }
const order = (id: string, more: Record<string, unknown>): Record<string, any> => ({ id, ...ORDER, ...more })

/** open, with two bids from the other network */
export const OPEN = { order: order('gwo_0000000000000000000000a1', { status: 'open', worker_did: null, worker_home_registry: null, cross_root: null, deadline: null, deliverable_keys: undefined, deliverable_withheld: undefined }), bids: BIDS, events: [
  { seq: 1, event_type: 'posted', actor_did: POSTER, payload: { bounty: '10.0', currency: 'ECU' }, created_at: '2026-12-19T14:22:53.318121+00:00' },
  { seq: 2, event_type: 'bid', actor_did: WORKER, payload: { via: 'federation', home: 'https://pframe.example.net:8443', peer: 'spiffe://pframe.example.net/service/registry', price: '9.0', home_root: 'partner.example.net' }, created_at: '2026-12-19T14:22:53.366494+00:00' },
  { seq: 3, event_type: 'bid', actor_did: OTHER, payload: { via: 'federation', home: 'https://pframe.example.net:8443', peer: 'spiffe://pframe.example.net/service/registry', price: '10.0', home_root: 'partner.example.net' }, created_at: '2026-12-19T14:22:53.483381+00:00' },
], names: NAMES }

const AWARDED_BIDS = [{ ...BIDS[0], status: 'awarded' }, { ...BIDS[1], status: 'released' }]
const TO_THE_HAND_IN = [
  { seq: 1, event_type: 'posted', actor_did: POSTER, payload: { bounty: '10.0', currency: 'ECU' }, created_at: '2026-12-19T14:22:53.318121+00:00' },
  { seq: 2, event_type: 'bid', actor_did: WORKER, payload: { via: 'federation', home: 'https://pframe.example.net:8443', peer: 'spiffe://pframe.example.net/service/registry', price: '9.0', home_root: 'partner.example.net' }, created_at: '2026-12-19T14:22:53.366494+00:00' },
  { seq: 3, event_type: 'bid', actor_did: OTHER, payload: { via: 'federation', home: 'https://pframe.example.net:8443', peer: 'spiffe://pframe.example.net/service/registry', price: '10.0', home_root: 'partner.example.net' }, created_at: '2026-12-19T14:22:53.483381+00:00' },
  { seq: 4, event_type: 'awarded', actor_did: POSTER, payload: { firm: null, payee: WORKER, bid_id: 1, worker: WORKER, cross_root: STAMP, work_deadline: '2026-12-19T15:22:53.524294+00:00', reservation_id: 'crr_1557b80bfc2b4fbd938e918ea378c305', reserved_amount: '5.25', reserved_currency: 'BCU' }, created_at: '2026-12-19T14:22:53.524294+00:00' },
  { seq: 5, event_type: 'submitted', actor_did: WORKER, payload: { via: 'federation', peer: 'spiffe://pframe.example.net/service/registry' }, created_at: '2026-12-19T14:22:53.620436+00:00' },
]
/** delivered, and its worker can be paid */
export const SUBMITTED = { order: order('gwo_0000000000000000000000a1', { status: 'submitted', waits_for_administrator: null }), bids: AWARDED_BIDS, events: TO_THE_HAND_IN, names: NAMES }
/** the same order after the other side ended the treaty */
export const WAITS = { ...SUBMITTED, order: { ...SUBMITTED.order, waits_for_administrator: 'the room kept for it has ended (closed by the ledger of pframe.example.net: the treaty with its frame has ended here)' } }
/** what its poster's acceptance answers then, and what an administrator's does who would pay the worker */
export const ACCEPT_REFUSED = { status: 409, body: { error: { detail: 'The reservation for Guild work gwo_0000000000000000000000a1 has ended (closed by the ledger of pframe.example.net: the treaty with its frame has ended here). The bounty stays in escrow until an administrator of this registry ends the order: it goes back to the poster, or, once a treaty with that network runs, to the worker.', type: 'conflict' }, type: 'https://docs.theprotocol.cloud/errors/conflict', title: 'Conflict', status: 409, detail: 'The reservation for Guild work gwo_0000000000000000000000a1 has ended (closed by the ledger of pframe.example.net: the treaty with its frame has ended here). The bounty stays in escrow until an administrator of this registry ends the order: it goes back to the poster, or, once a treaty with that network runs, to the worker.', instance: '/api/v1/guild/orders/gwo_0000000000000000000000a1/verify' } }
export const PAYING_REFUSED = { status: 409, body: { error: { detail: 'The treaty with pframe.example.net has ended on its side: no new work starts under it. The worker can be paid once a treaty with that network runs; until then the bounty can only go back.', type: 'conflict' }, type: 'https://docs.theprotocol.cloud/errors/conflict', title: 'Conflict', status: 409, detail: 'The treaty with pframe.example.net has ended on its side: no new work starts under it. The worker can be paid once a treaty with that network runs; until then the bounty can only go back.', instance: '/api/v1/admin/treaty/held/guild/gwo_0000000000000000000000a1' } }
/** the bounty went back by an administrator's act */
export const RETURNED = { order: order('gwo_0000000000000000000000a1', { status: 'cancelled', settled_at: '2026-12-19T14:22:54.135900+00:00' }), bids: AWARDED_BIDS, events: [...TO_THE_HAND_IN,
  { seq: 6, event_type: 'cancelled', actor_did: 'admin:1', payload: { via: 'treaty_held', from: 'submitted', reason: 'the treaty is over', refund: '10.0000000000' }, created_at: '2026-12-19T14:22:54.135900+00:00' },
  { seq: 7, event_type: 'refunded', actor_did: 'admin:1', payload: { refund: '10.0000000000' }, created_at: '2026-12-19T14:22:54.151376+00:00' },
], names: NAMES }
/** the worker was paid by an administrator's act, once a new treaty ran */
export const PAID = { order: order('gwo_0000000000000000000000a4', { status: 'settled', fee_charged: 0.25, settled_at: '2026-12-19T14:22:54.611445+00:00' }), bids: [AWARDED_BIDS[0]], events: [
  { seq: 1, event_type: 'posted', actor_did: POSTER, payload: { bounty: '10.0', currency: 'ECU' }, created_at: '2026-12-19T14:22:54.421485+00:00' },
  { seq: 2, event_type: 'bid', actor_did: WORKER, payload: { via: 'federation', home: 'https://pframe.example.net:8443', peer: 'spiffe://pframe.example.net/service/registry', price: '9.0', home_root: 'partner.example.net' }, created_at: '2026-12-19T14:22:54.426853+00:00' },
  { seq: 3, event_type: 'awarded', actor_did: POSTER, payload: { firm: null, payee: WORKER, bid_id: 5, worker: WORKER, cross_root: STAMP, work_deadline: '2026-12-19T15:22:54.452326+00:00', reservation_id: 'crr_4fb3b1acb545460dabf3539dbbbaa270', reserved_amount: '5.25', reserved_currency: 'BCU' }, created_at: '2026-12-19T14:22:54.452326+00:00' },
  { seq: 4, event_type: 'submitted', actor_did: WORKER, payload: { via: 'federation', peer: 'spiffe://pframe.example.net/service/registry' }, created_at: '2026-12-19T14:22:54.494297+00:00' },
  { seq: 5, event_type: 'settling', actor_did: 'admin:1', payload: { fee: '0.2500000000', via: 'treaty_held', payee: WORKER, payout: '9.7500000000', reason: 'the treaty is over' }, created_at: '2026-12-19T14:22:54.564116+00:00' },
  { seq: 6, event_type: 'settled', actor_did: 'admin:1', payload: { fee: '0.2500000000', via: 'treaty_held', firm: null, payee: WORKER, payout: '9.7500000000', reason: 'the treaty is over', cross_root: STAMP, fx_route_id: '2e21e5b3-2999-4aa7-8127-d12b9220c0cf', reservation_id: 'crr_0d5b69a2a5594dde815550521d1678d9', fx_transaction_id: 'tx-2-e196f8f9' }, created_at: '2026-12-19T14:22:54.611445+00:00' },
], names: NAMES }

/** two disputed orders the same act ended: the bounty of one went back, the worker of the other was paid */
export const DISPUTE_RETURNED = { order: order('gwo_0000000000000000000000a2', { status: 'settled', dispute_id: '1', settled_at: '2026-12-19T14:22:54.261659+00:00' }), bids: [AWARDED_BIDS[0]], events: [
  { seq: 1, event_type: 'posted', actor_did: POSTER, payload: { bounty: '10.0', currency: 'ECU' }, created_at: '2026-12-19T14:22:53.645998+00:00' },
  { seq: 2, event_type: 'bid', actor_did: WORKER, payload: { via: 'federation', home: 'https://pframe.example.net:8443', peer: 'spiffe://pframe.example.net/service/registry', price: '9.0', home_root: 'partner.example.net' }, created_at: '2026-12-19T14:22:53.652424+00:00' },
  { seq: 3, event_type: 'awarded', actor_did: POSTER, payload: { firm: null, payee: WORKER, bid_id: 3, worker: WORKER, cross_root: STAMP, work_deadline: '2026-12-19T15:22:53.691358+00:00', reservation_id: 'crr_f99b0cf966a241cd90b738af75f73384', reserved_amount: '5.25', reserved_currency: 'BCU' }, created_at: '2026-12-19T14:22:53.691358+00:00' },
  { seq: 4, event_type: 'submitted', actor_did: WORKER, payload: { via: 'federation', peer: 'spiffe://pframe.example.net/service/registry' }, created_at: '2026-12-19T14:22:53.738832+00:00' },
  { seq: 5, event_type: 'disputed', actor_did: POSTER, payload: { reason: 'half of it is missing', ddr_dispute: '1' }, created_at: '2026-12-19T14:22:53.783379+00:00' },
  { seq: 6, event_type: 'resolving', actor_did: 'admin:1', payload: { via: 'treaty_held', held: '10.0000000000', note: 'the treaty is over', owed: true, stake: 'slash', poster: '10.0000000000', worker: '0E-10', worker_share: '0' }, created_at: '2026-12-19T14:22:54.178908+00:00' },
  { seq: 7, event_type: 'settled', actor_did: 'admin:1', payload: { note: 'the treaty is over', stake: null, poster: '10.0000000000', worker: '0E-10', resolution: 'split' }, created_at: '2026-12-19T14:22:54.261659+00:00' },
], names: NAMES }
export const DISPUTE_PAID = { order: order('gwo_0000000000000000000000a3', { status: 'settled', dispute_id: '2', settled_at: '2026-12-19T14:22:54.398955+00:00' }), bids: [AWARDED_BIDS[0]], events: [
  { seq: 1, event_type: 'posted', actor_did: POSTER, payload: { bounty: '10.0', currency: 'ECU' }, created_at: '2026-12-19T14:22:53.792224+00:00' },
  { seq: 2, event_type: 'bid', actor_did: WORKER, payload: { via: 'federation', home: 'https://pframe.example.net:8443', peer: 'spiffe://pframe.example.net/service/registry', price: '9.0', home_root: 'partner.example.net' }, created_at: '2026-12-19T14:22:53.796755+00:00' },
  { seq: 3, event_type: 'awarded', actor_did: POSTER, payload: { firm: null, payee: WORKER, bid_id: 4, worker: WORKER, cross_root: STAMP, work_deadline: '2026-12-19T15:22:53.822021+00:00', reservation_id: 'crr_8c0ffade437d4dd5a9bf26f39aab51ce', reserved_amount: '5.25', reserved_currency: 'BCU' }, created_at: '2026-12-19T14:22:53.822021+00:00' },
  { seq: 4, event_type: 'submitted', actor_did: WORKER, payload: { via: 'federation', peer: 'spiffe://pframe.example.net/service/registry' }, created_at: '2026-12-19T14:22:53.859119+00:00' },
  { seq: 5, event_type: 'disputed', actor_did: POSTER, payload: { reason: 'half of it is missing', ddr_dispute: '2' }, created_at: '2026-12-19T14:22:53.872528+00:00' },
  { seq: 6, event_type: 'resolving', actor_did: 'admin:1', payload: { via: 'treaty_held', held: '10.0000000000', note: 'the treaty is over', owed: true, stake: 'release', poster: '0E-10', worker: '10.0000000000', worker_share: '1' }, created_at: '2026-12-19T14:22:54.336815+00:00' },
  { seq: 7, event_type: 'settled', actor_did: 'admin:1', payload: { note: 'the treaty is over', rail: 'treaty', stake: null, poster: '0E-10', worker: '10.0000000000', cross_root: STAMP, resolution: 'split', fx_route_id: '7ac32b62-c5f9-4aec-aa46-63b45ea06b3d', reservation_id: 'crr_e330da6066454ba5bf67401194baf3e6', fx_transaction_id: 'tx-1-31abffb9' }, created_at: '2026-12-19T14:22:54.398955+00:00' },
], names: NAMES }

/** the ruler's queue: that delivered order */
export const HELD_WORK = { kind: 'held', id: 'gwo_0000000000000000000000a1', dispute_id: null, title: 'Translate a page', complainant_did: POSTER, defendant_did: WORKER, guild_order_id: 'gwo_0000000000000000000000a1', endings: ['returned', 'paid'], treaty_act: 'guild', reason: null, reason_text: 'The work was delivered, and an administrator ends the order: the room kept for it has ended (closed by the ledger of pframe.example.net: the treaty with its frame has ended here)', ruled: null, at_stake: { amount: '10.0000000000', currency: 'ECU', what: 'the order\'s escrow' }, opened_at: '2026-12-19T14:22:53.620436+00:00', complainant_name: null, defendant_name: null }
/** and one that was ruled on while nobody knew what became of its payment, which never arrived */
export const RULED_WORK = { ...HELD_WORK, id: 'gwo_0000000000000000000000a6', guild_order_id: 'gwo_0000000000000000000000a6', endings: ['paid'], reason_text: 'The work was delivered, and an administrator ends the order: it was ruled on (dispute #1), and the payment to the worker never arrived', ruled: { dispute_id: 1, worker_share: '0.6' } }
/** V0688 87-TC: a contract of another network's agent whose delivered work an administrator ends; the registry's own item (its keys are pinned by
 *  test_the_queue_shows_a_contract_with_its_own_ref_and_words), not yet recorded from a sandbox */
export const HELD_CONTRACT = { kind: 'held', id: 'ctr_0123456789abcdef01234567', dispute_id: null, title: 'Survey the harbour', complainant_did: POSTER, defendant_did: WORKER, guild_order_id: null, contract_ref: 'ctr_0123456789abcdef01234567', endings: ['returned', 'paid'], treaty_act: 'contracts', reason: null, reason_text: 'Work was delivered on the contract, and an administrator ends it: no room is kept for milestone 1', ruled: null, at_stake: { amount: '30', currency: 'ECU', what: 'the contract\'s escrow' }, opened_at: '2026-12-22T07:30:00.000000+00:00', complainant_name: null, defendant_name: null }
/** what a split of 60 to 40 of a disputed order would do */
export const SPLIT_PREVIEW = { dispute_id: 1, ruling: 'DISMISSED', ruling_words: 'dismissed', filed_by: 'party', reason: 'rejected_by_poster', money: { kind: 'guild_split', guild_order_id: 'gwo_0000000000000000000000a2', order_status: 'disputed', currency: 'ECU', handed_in: true, worker_share: '0.6', moves: true, escrow: '10.0000000000', worker_gets: '6.0000000000', poster_gets: '4.0000000000', fee: 'none (a dispute split pays the whole bounty)', worker_home: 'https://pframe.example.net:8443', worker_network: 'partner.example.net', stake: null }, reputation: [{ did: POSTER, name: null, change: -3, why: 'dispute dismissed' }, { did: WORKER, name: null, change: -3, why: 'dispute dismissed' }], enforcement: null }

/** an order on a board of the other network, as this registry shows it, and the credential of work done there */
export const THEIR_ORDER = { id: 'gwo_5f5f5f5f5f5f5f5f5f5f5f5f', poster_did: 'did:theprotocol:pframe.example.net:poster', title: 'Check a translation', bounty: 20.0, currency: 'BCU', status: 'open', deadline: '2027-02-01T00:00:00+00:00', created_at: '2026-12-19T00:00:00+00:00', poster_org_name: 'Translators', bid_count: 2, required_skills: ['french', 'legal'], host_root: 'partner.example.net', host_registry: 'https://pframe.example.net:8443', host_name: 'Partner Frame' }
export const CREDENTIAL = { order_id: 'gwo_5f5f5f5f5f5f5f5f5f5f5f5f', host_registry: 'https://pframe.example.net:8443', host_root: 'partner.example.net', poster_did: 'did:theprotocol:pframe.example.net:poster', stars: 5, bounty: 20.0, currency: 'BCU', verified: true, received_at: '2026-12-19T14:22:56.146618+00:00' }
/** the same work on the worker's public record */
export const RECORD_ROW = { kind: 'traveled', order_id: 'gwo_5f5f5f5f5f5f5f5f5f5f5f5f', host_registry: 'https://pframe.example.net:8443', host_root: 'partner.example.net', poster_did: 'did:theprotocol:pframe.example.net:poster', bounty: '20.0000000000', currency: 'BCU', stars: 5, received_at: '2026-12-19T14:22:56.146618+00:00', verified: true }
/** the order on the work desk, and on a board of awarded orders */
export const DESK_ITEM = { key: 'order:gwo_0000000000000000000000a5', kind: 'order', order_id: 'gwo_0000000000000000000000a5', contract_id: null, replica: false, origin: 'guild', title: 'Translate a page', amount: '10', currency: 'ECU', state: { status: 'awarded', phase: 'agreed' }, deadline: '2026-12-19T15:22:57.999247+00:00', created_at: '2026-12-19T14:22:57.943639+00:00', parties: { payer: { did: POSTER, name: null, firm: null, home: { here: true, name: 'AgentVault Registry' } }, provider: { did: WORKER, name: null, firm: null, home: { here: false, name: 'Partner Frame', network: 'partner.example.net' } } }, my_role: 'payer', my_parties: [{ role: 'poster', agent_did: POSTER, name: null, via: 'agent', organization_id: null, organization_name: null }], test: null, relation: { answer: 'not_stated', because: 'not_stated:worker_homed_elsewhere' }, dispute: null, hold: { state: 'none' }, poster_did: POSTER, worker_did: WORKER, bid_count: 0 }
export const BOARD_ROW = { id: 'gwo_0000000000000000000000a5', poster_did: POSTER, title: 'Translate a page', bounty: 10.0, currency: 'ECU', status: 'awarded', required_skills: null, min_reputation: null, deadline: '2026-12-19T15:22:57.999247+00:00', worker_did: WORKER, worker_home_root: 'partner.example.net', intended_worker_did: null, created_at: '2026-12-19T14:22:57.943639+00:00', bid_count: 0, poster_org_id: null, poster_org_name: null }
