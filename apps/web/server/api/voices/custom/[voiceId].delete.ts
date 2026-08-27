import { isCustomVoiceId } from '~~/server/utils/voice-id'

export default defineEventHandler(async (event): Promise<void> => {
  const voiceId = getRouterParam(event, 'voiceId') || ''
  if (!isCustomVoiceId(voiceId)) {
    throw createError({ statusCode: 400, statusMessage: '삭제할 목소리 ID가 올바르지 않습니다.' })
  }

  const config = useRuntimeConfig(event)
  try {
    await $fetch(`${config.aiServerUrl}/api/voices/custom/${voiceId}`, {
      method: 'DELETE',
      timeout: 10_000,
    })
  }
  catch (error) {
    const candidate = error as { data?: { detail?: string }, message?: string }
    throw createError({
      statusCode: 502,
      statusMessage: candidate.data?.detail || candidate.message || '목소리를 삭제하지 못했습니다.',
      cause: error,
    })
  }
})
