/**
 * services/guild/sentence.ts (90-GW): a sentence that ends in a short date keeps one full stop. Several languages shorten a month with a
 * dot ("1. Jan.", "1 janv."), so "until {date}." would end in two.
 */
export const oneStop = (s: string): string => s.replace(/(?<!\.)\.\.$/, '.')
