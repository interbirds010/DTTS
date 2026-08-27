import type { EngineStatus } from '~~/shared/types/tts'

export default defineEventHandler(async (): Promise<EngineStatus> => {
  const config = useRuntimeConfig()
  try {
    return await $fetch<EngineStatus>(`${config.aiServerUrl}/api/tts/status`, {
      timeout: 5000,
    })
  }
  catch {
    return {
      ready: false,
      engine_ready: false,
      prompts_ready: false,
      default_voice_id: '',
      available_voices: [],
    }
  }
})
