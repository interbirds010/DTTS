import type { VoiceTrainingSession, VoiceTrainingSessionCreate } from '~~/shared/types/tts'

export default defineEventHandler(async (event): Promise<VoiceTrainingSession> => {
  const body = await readBody<VoiceTrainingSessionCreate>(event)
  const config = useRuntimeConfig(event)
  try {
    return await $fetch(`${config.aiServerUrl}/api/voice-training/sessions`, {
      method: 'POST', body, timeout: 30_000,
    })
  }
  catch (error: any) {
    throw createError({ statusCode: 502, statusMessage: error?.data?.detail || '학습 작업을 만들지 못했습니다.', cause: error })
  }
})
