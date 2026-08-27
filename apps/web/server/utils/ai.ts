import type { SentenceRequest } from '~~/shared/types/tts'

import { getCachedTts, makeTtsCacheKey, setCachedTts } from './tts-cache'

export async function requestTts(sentence: SentenceRequest): Promise<Buffer> {
  const config = useRuntimeConfig()
  const cacheKey = makeTtsCacheKey(sentence)
  const cached = getCachedTts(cacheKey)
  if (cached) return cached
  let response: Response

  try {
    response = await fetch(`${config.aiServerUrl}/api/tts`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: sentence.text,
        voice_id: sentence.voiceId,
        emotion_id: sentence.emotionId,
        emotion_strength: 0.7,
        speed: sentence.speed,
      }),
      signal: AbortSignal.timeout(180_000),
    })
  }
  catch (error) {
    throw createError({
      statusCode: 503,
      statusMessage: '로컬 AI 음성 서버에 연결할 수 없습니다.',
      cause: error,
    })
  }

  if (!response.ok) {
    const detail = (await response.text()).slice(0, 500)
    throw createError({
      statusCode: response.status === 422 ? 400 : 502,
      statusMessage: `AI 음성 생성 실패: ${detail}`,
    })
  }

  const audio = Buffer.from(await response.arrayBuffer())
  setCachedTts(cacheKey, audio)
  return audio
}
