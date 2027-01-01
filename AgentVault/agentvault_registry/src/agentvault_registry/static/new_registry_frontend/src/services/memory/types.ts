/** V0692 92-M4: the translator a page hands to plain functions (composables/useI18n: t with a fallback, tp with values). */
export type PlainT = (key: string, fallback: string) => string
export type TP = (key: string, fallback: string, params: Record<string, any>) => string
