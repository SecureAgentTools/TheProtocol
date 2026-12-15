/**
 * V0685 85-LB1: the root route's view, picked per frame. The public registry-config states `landing_page` (the frame's
 * LANDING_PAGE: classic or story); the story page shows only where it says story. Anything else, a config that does not
 * answer within LANDING_READ_MS, or a read that fails, shows the classic page: the switch can only ever pick the page
 * every registry showed before, never a blank root.
 */
import type { RegistryConfig } from '@/composables/useRegistryConfig'
import { registryConfigWithin } from '@/composables/useRegistryConfig'

export type LandingChoice = 'classic' | 'story'

/** How long the root route waits for the registry-config before it shows the classic page. */
export const LANDING_READ_MS = 2500

/** The view a registry-config asks for: 'story' only when it states exactly that. */
export function landingChoice(cfg: Pick<RegistryConfig, 'landing_page'> | null | undefined): LandingChoice {
  return cfg?.landing_page === 'story' ? 'story' : 'classic'
}

type Loader<T> = () => Promise<T>

/** Load the view the registry-config asks for. `read` resolves the config (or null); the default waits LANDING_READ_MS. */
export async function landingView<T>(
  classic: Loader<T>,
  story: Loader<T>,
  read: () => Promise<Pick<RegistryConfig, 'landing_page'> | null | undefined> = () => registryConfigWithin(LANDING_READ_MS),
): Promise<T> {
  let choice: LandingChoice = 'classic'
  try {
    choice = landingChoice(await read())
  } catch {
    choice = 'classic'
  }
  return choice === 'story' ? story() : classic()
}
