// 92-CN: a key made with a key names it (made_by_key_id). What a list shows of that, from the keys it holds.
type Listed = { id: number | string; description?: string | null; made_by_key_id?: number | null }

/** The keys this one made, directly or through those, among the listed ones. */
export function keysMadeBy(keys: Listed[], id: number | string): Array<number> {
  const made = new Set([Number(id)])
  let grew = true
  while (grew) {
    grew = false
    for (const k of keys) {
      if (k.made_by_key_id != null && made.has(Number(k.made_by_key_id)) && !made.has(Number(k.id))) {
        made.add(Number(k.id))
        grew = true
      }
    }
  }
  made.delete(Number(id))
  return [...made]
}

/** The maker's name as the list has it, else its number (a revoked key is not listed). */
export function makerName(keys: Listed[], madeBy: number): string {
  return keys.find(k => Number(k.id) === Number(madeBy))?.description || `#${madeBy}`
}
