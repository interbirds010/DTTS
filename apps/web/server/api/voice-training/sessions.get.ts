import type { VoiceTrainingSession } from '~~/shared/types/tts'

export default defineEventHandler(async (event): Promise<VoiceTrainingSession[]> => {
  const config = useRuntimeConfig(event)
  return await $fetch(`${config.aiServerUrl}/api/voice-training/sessions`, { timeout: 10_000 })
})
