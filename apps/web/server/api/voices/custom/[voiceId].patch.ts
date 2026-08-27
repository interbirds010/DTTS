import type { CustomVoiceUpdate, VoiceSummary } from '~~/shared/types/tts'
import { normalizeVoiceDisplayName } from '~~/shared/utils/voice'
import { isCustomVoiceId } from '~~/server/utils/voice-id'

export default defineEventHandler(async (event): Promise<VoiceSummary> => {
  const voiceId = getRouterParam(event, 'voiceId') || ''
  if (!isCustomVoiceId(voiceId)) {
    throw createError({ statusCode: 400, statusMessage: '변경할 목소리 ID가 올바르지 않습니다.' })
  }
  const candidate = await readBody<{ display_name?: unknown }>(event)
  let body: CustomVoiceUpdate
  try {
    body = { display_name: normalizeVoiceDisplayName(candidate?.display_name) }
  }
  catch (error) {
    throw createError({
      statusCode: 400,
      statusMessage: error instanceof Error ? error.message : '목소리 이름이 올바르지 않습니다.',
    })
  }

  const config = useRuntimeConfig(event)
  try {
    return await $fetch<VoiceSummary>(`${config.aiServerUrl}/api/voices/custom/${voiceId}`, {
      method: 'PATCH',
      body,
      timeout: 10_000,
    })
  }
  catch (error) {
    const upstream = error as { statusCode?: number, status?: number, data?: { detail?: string }, message?: string }
    const upstreamStatus = upstream.statusCode || upstream.status
    throw createError({
      statusCode: upstreamStatus && upstreamStatus >= 400 && upstreamStatus < 500 ? upstreamStatus : 502,
      statusMessage: upstream.data?.detail || upstream.message || '목소리 이름을 변경하지 못했습니다.',
      cause: error,
    })
  }
})
