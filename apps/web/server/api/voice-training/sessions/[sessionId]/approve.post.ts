import type { VoiceTrainingSession } from '~~/shared/types/tts'

export default defineEventHandler(async (event): Promise<VoiceTrainingSession> => {
  const sessionId = getRouterParam(event, 'sessionId')
  const config = useRuntimeConfig(event)
  try {
    return await $fetch(`${config.aiServerUrl}/api/voice-training/sessions/${encodeURIComponent(sessionId || '')}/approve`, {
      method: 'POST', timeout: 30_000,
    })
  }
  catch (error: any) {
    throw createError({ statusCode: 502, statusMessage: error?.data?.detail || '목소리 등록을 승인하지 못했습니다.', cause: error })
  }
})
