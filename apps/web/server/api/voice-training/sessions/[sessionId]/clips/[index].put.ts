import type { VoiceTrainingSession } from '~~/shared/types/tts'

export default defineEventHandler(async (event): Promise<VoiceTrainingSession> => {
  const sessionId = getRouterParam(event, 'sessionId')
  const index = getRouterParam(event, 'index')
  const body = await readBody(event)
  const config = useRuntimeConfig(event)
  try {
    return await $fetch(`${config.aiServerUrl}/api/voice-training/sessions/${encodeURIComponent(sessionId || '')}/clips/${index}`, {
      method: 'PUT', body, timeout: 30_000,
    })
  }
  catch (error: any) {
    throw createError({ statusCode: 502, statusMessage: error?.data?.detail || '녹음을 저장하지 못했습니다.', cause: error })
  }
})
