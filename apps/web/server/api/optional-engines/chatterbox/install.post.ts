import type { ChatterboxInstallStatus } from '~~/shared/types/tts'

export default defineEventHandler(async (): Promise<ChatterboxInstallStatus> => {
  const config = useRuntimeConfig()
  return await $fetch<ChatterboxInstallStatus>(`${config.aiServerUrl}/api/system/chatterbox/install`, {
    method: 'POST',
    timeout: 10_000,
  })
})
