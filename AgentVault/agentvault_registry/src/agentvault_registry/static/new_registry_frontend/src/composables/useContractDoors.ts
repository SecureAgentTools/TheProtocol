/** V0689 89-CP: where the buttons that ask nothing lead: to the dispute, to the form filled in again, to another of your agents. */
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import type { Button, ContractLike } from '@/services/contracts/next'

export function useContractDoors(reload: () => void) {
  const router = useRouter()
  const auth = useAuthStore() as any

  return async function go(button: Button, contract: ContractLike) {
    const dispute = (contract as any).dispute_id
    switch (button.act) {
      case 'see_dispute':
      case 'add_evidence':
        await router.push({ name: 'disputes', query: dispute ? { id: dispute } : {} })
        break
      case 'offer_again':
        await router.push({ name: 'guild-tab', params: { tab: 'contracts' }, query: { view: 'new', from: contract.id } })
        break
      case 'act_as':
        if (button.did && (await auth.switchAgent(button.did))) reload()
        break
      case 'ask_terms':
        await router.push({ path: '/ourchat', query: { to: contract.client_did } })
        break
    }
  }
}
