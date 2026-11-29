// V0670 70-V5: the member count of a room or a firm, in the singular where there is one. The plural key is the caller's own ('ourstate.rooms.memberCount'); the singular is
// that key plus 'One'. One rule for the room panel, the chat side panel and (through firmCard.countLine) the firm cards.
type Tr = (key: string, fallback: string) => string
type TrP = (key: string, fallback: string, params: Record<string, unknown>) => string

export function memberCountText(n: number, t: Tr, tp: TrP, key: string): string {
  return n === 1 ? t(`${key}One`, '1 member') : tp(key, '{n} members', { n })
}
