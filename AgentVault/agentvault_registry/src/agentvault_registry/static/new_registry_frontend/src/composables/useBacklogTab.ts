// V0677 77-B3: whether the Code changes tab row shows the Backlog: the signed-in person's code host account (linked, active) and the registry's backlog
// answering (part B1's switch, CODE_BACKLOG_ENABLED). One read of each per page load, shared by every view that shows the row; a read that fails shows no tab.
import { computed, ref, type Ref } from 'vue'
import { getRepoAccount, type RepoAccountStatus } from '@/services/api/repoAccount'
import { listBacklog } from '@/services/api/backlog'
import { tabVisible } from '@/services/backlog/view'
import { useAuthStore } from '@/stores/auth'

const repo: Ref<RepoAccountStatus | null> = ref(null)
const enabled: Ref<boolean | null> = ref(null)
let inflight: Promise<void> | null = null
let readFor: string | null = null

export function useBacklogTab() {
  let auth: any = null
  try { auth = useAuthStore() } catch { auth = null }     // no store (a test, a bare mount): read as signed out
  const who = auth?.isAuthenticated ? String(auth?.user?.id ?? auth?.user?.email ?? 'signed-in') : null
  if (who && who !== readFor && !inflight) {
    readFor = who
    inflight = (async () => {
      try { repo.value = await getRepoAccount() } catch { repo.value = null }
      if (repo.value?.linked && repo.value.state === 'active') {
        try { await listBacklog({ limit: 1 }); enabled.value = true } catch { enabled.value = false }
      }
    })().finally(() => { inflight = null })
  }
  return { visible: computed(() => !!who && tabVisible(repo.value, enabled.value)), repo, enabled }
}

/** After a link is made the row asks again. */
export function refreshBacklogTab(): void { readFor = null }
export function resetBacklogTabForTests(): void { repo.value = null; enabled.value = null; inflight = null; readFor = null }
