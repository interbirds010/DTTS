import type { VoiceSummary } from '~~/shared/types/tts'

export default defineEventHandler(async (): Promise<VoiceSummary[]> => {
  const config = useRuntimeConfig()
  try {
    return await $fetch<VoiceSummary[]>(`${config.aiServerUrl}/api/voices`, {
      timeout: 5000,
    })
  }
  catch (error) {
    throw createError({
      statusCode: 503,
      statusMessage: '목소리 목록을 불러올 수 없습니다.',
      cause: error,
    })
  }
})
