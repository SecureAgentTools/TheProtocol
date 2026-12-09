/**
 * A transaction type as words (V0681 80-F2). The TEG stores an FX swap's type as `fx_` + its reason, and the swap's reason is already
 * `fx_swap_lock` (endpoints_treasury.py), so stored rows read `fx_fx_swap_lock`; stored rows keep that value. The words say a repeated leading
 * word once, write FX as the acronym it is, and read an empty type as a transfer.
 */
export function txTypeLabel(t?: string | null): string {
  const words = String(t || '').split(/[_-]+/).map((w) => w.trim()).filter(Boolean)
  if (!words.length) return 'transfer'
  if (words.length > 1 && words[0].toLowerCase() === words[1].toLowerCase()) words.shift()
  return words.map((w) => (w.toLowerCase() === 'fx' ? 'FX' : w)).join(' ')
}
