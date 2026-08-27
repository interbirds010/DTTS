import type { CustomVoiceResult } from '~~/shared/types/tts'

const MAX_WAV_BYTES = 10 * 1024 * 1024

function upstreamMessage(error: unknown): string {
  if (!error || typeof error !== 'object') return '목소리를 등록하지 못했습니다.'
  const candidate = error as {
    data?: { detail?: string, statusMessage?: string }
    message?: string
  }
  return candidate.data?.detail || candidate.data?.statusMessage || candidate.message
    || '목소리를 등록하지 못했습니다.'
}

export default defineEventHandler(async (event): Promise<CustomVoiceResult> => {
  const parts = await readMultipartFormData(event)
  const value = (name: string) => parts?.find(part => part.name === name)?.data.toString('utf8').trim() || ''
  const displayName = value('displayName')
  const promptText = value('promptText')
  const consentConfirmed = value('consentConfirmed') === 'true'
  const audio = parts?.find(part => part.name === 'audio')

  if (!displayName || displayName.length > 30) {
    throw createError({ statusCode: 400, statusMessage: '목소리 이름은 1~30자로 입력해 주세요.' })
  }
  if (!promptText || promptText.length > 500) {
    throw createError({ statusCode: 400, statusMessage: '녹음 대본은 1~500자로 입력해 주세요.' })
  }
  if (!consentConfirmed) {
    throw createError({ statusCode: 400, statusMessage: '음성 사용 권한을 확인해 주세요.' })
  }
  if (!audio?.filename || !audio.data.length) {
    throw createError({ statusCode: 400, statusMessage: 'WAV 음성 파일을 선택해 주세요.' })
  }
  if (!audio.filename.toLowerCase().endsWith('.wav') || audio.data.length > MAX_WAV_BYTES) {
    throw createError({ statusCode: 400, statusMessage: '10MB 이하의 WAV 파일만 등록할 수 있습니다.' })
  }

  const config = useRuntimeConfig(event)
  try {
    return await $fetch<CustomVoiceResult>(`${config.aiServerUrl}/api/voices/custom`, {
      method: 'POST',
      timeout: 30_000,
      body: {
        display_name: displayName,
        prompt_text: promptText,
        audio_base64: audio.data.toString('base64'),
        consent_confirmed: true,
      },
    })
  }
  catch (error) {
    throw createError({ statusCode: 502, statusMessage: upstreamMessage(error), cause: error })
  }
})
