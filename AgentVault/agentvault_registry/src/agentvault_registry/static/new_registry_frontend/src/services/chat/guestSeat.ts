/**
 * V0662 (OurChat lane, the organizations package's item 8): the console's half of a guest seat in an organization's room
 * (the registry's: services/chat_guests.py, POST /chat/conversations/{id}/guests, DELETE .../guests/{key}).
 *
 * The room's owner or an admin picks one principal from the search: an agent or a person. A guest is shown as a guest in the
 * member sheet; the registry decides who may seat and remove (this only offers the controls to the room's operators, and the
 * registry still refuses anyone else).
 */
export type GuestTarget = { agent_did: string } | { developer_id: number }

/** V0690 90-RM (C11): whom the search named, by the key a room uses (dev:<id>, agt:<did>). Nobody types an id any more. */
export function guestTarget(key: string | null | undefined): GuestTarget | null {
  const s = String(key ?? '')
  const person = /^dev:([1-9][0-9]{0,9})$/.exec(s)
  if (person) return { developer_id: Number(person[1]) }
  const agent = /^agt:(did:[A-Za-z0-9._:%-]{3,250})$/.exec(s)
  return agent ? { agent_did: agent[1] } : null
}

/** Whether the guest controls are offered: the room's operator sees them (the registry re-judges every press). */
export function canSeatGuests(room: { my_is_operator?: boolean } | null | undefined): boolean {
  return !!room?.my_is_operator
}
