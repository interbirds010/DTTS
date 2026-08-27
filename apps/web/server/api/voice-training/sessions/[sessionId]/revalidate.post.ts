import type { VoiceTrainingSession } from '~~/shared/types/tts'

export default defineEventHandler(async (event): Promise<VoiceTrainingSession> => {
  const sessionId = getRouterParam(event, 'sessionId')
  const config = useRuntimeConfig(event)
  try {
    return await $fetch(`${config.aiServerUrl}/api/voice-training/sessions/${encodeURIComponent(sessionId || '')}/revalidate`, {
      method: 'POST', timeout: 30_000,
    })
  }
  catch (error: any) {
    throw createError({ statusCode: 502, statusMessage: error?.data?.detail || '내 목소리 유사도를 다시 평가하지 못했습니다.', cause: error })
  }
})
