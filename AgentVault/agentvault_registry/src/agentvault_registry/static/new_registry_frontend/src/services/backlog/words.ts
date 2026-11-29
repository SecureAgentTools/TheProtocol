// V0677 77-B3: the backlog's words for its states, kinds and sizes (one place for the tab, the item page, the organization's section and the roadmap).
import { useI18n } from '@/composables/useI18n'

export function useBacklogWords() {
  const { t } = useI18n()
  const STATE: Record<string, () => string> = {
    proposed: () => t('backlog.state.proposed', 'Proposed'), accepted: () => t('backlog.state.accepted', 'Accepted'),
    scheduled: () => t('backlog.state.scheduled', 'Scheduled'), in_work: () => t('backlog.state.in_work', 'In work'),
    done: () => t('backlog.state.done', 'Done'), dropped: () => t('backlog.state.dropped', 'Dropped'),
  }
  const KIND: Record<string, () => string> = {
    code: () => t('backlog.kind.code', 'Code'), test: () => t('backlog.kind.test', 'Test'), docs: () => t('backlog.kind.docs', 'Docs'),
    design: () => t('backlog.kind.design', 'Design'), ops: () => t('backlog.kind.ops', 'Operations'), research: () => t('backlog.kind.research', 'Research'),
  }
  const SIZE: Record<string, () => string> = {
    S: () => t('backlog.size.S', 'Small'), M: () => t('backlog.size.M', 'Medium'), L: () => t('backlog.size.L', 'Large'),
  }
  return {
    stateWord: (s: string) => (STATE[s] ? STATE[s]() : s),
    kindWord: (k: string) => (KIND[k] ? KIND[k]() : k),
    sizeWord: (s: string) => (SIZE[s] ? SIZE[s]() : s),
  }
}
