import type {
  EmotionId,
  RenderBlock,
  RenderRequest,
  SentenceRequest,
} from '~~/shared/types/tts'
import { normalizeVoiceEmotion } from '../../shared/utils/voice'

const emotions = new Set<EmotionId>(['normal', 'happy', 'sad', 'angry'])
const voicePattern = /^[a-z0-9][a-z0-9_-]{0,63}$/

function asRecord(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw createError({ statusCode: 400, statusMessage: '요청 형식이 올바르지 않습니다.' })
  }
  return value as Record<string, unknown>
}

function parseSentence(value: unknown): SentenceRequest {
  const body = asRecord(value)
  const text = typeof body.text === 'string' ? body.text.trim() : ''
  const voiceId = typeof body.voiceId === 'string' ? body.voiceId : ''
  const emotionId = body.emotionId
  const speed = body.speed
  const volume = body.volume === undefined ? 1 : body.volume

  if (!text || text.length > 500) {
    throw createError({ statusCode: 400, statusMessage: '문장은 1자 이상 500자 이하여야 합니다.' })
  }
  if (!voicePattern.test(voiceId)) {
    throw createError({ statusCode: 400, statusMessage: '목소리 ID가 올바르지 않습니다.' })
  }
  if (typeof emotionId !== 'string' || !emotions.has(emotionId as EmotionId)) {
    throw createError({ statusCode: 400, statusMessage: '감정 값이 올바르지 않습니다.' })
  }
  if (typeof speed !== 'number' || speed < 0.5 || speed > 2) {
    throw createError({ statusCode: 400, statusMessage: '속도는 0.5에서 2.0 사이여야 합니다.' })
  }
  if (typeof volume !== 'number' || volume < 0 || volume > 2) {
    throw createError({ statusCode: 400, statusMessage: '볼륨은 0%에서 200% 사이여야 합니다.' })
  }

  return {
    text,
    voiceId,
    emotionId: normalizeVoiceEmotion(voiceId, emotionId as EmotionId),
    speed,
    volume,
  }
}

export function parseSentenceRequest(value: unknown): SentenceRequest {
  return parseSentence(value)
}

export function parseRenderRequest(value: unknown): RenderRequest {
  const body = asRecord(value)
  if (!Array.isArray(body.blocks) || body.blocks.length < 1 || body.blocks.length > 100) {
    throw createError({ statusCode: 400, statusMessage: '문장 블록은 1개 이상 100개 이하여야 합니다.' })
  }

  const blocks: RenderBlock[] = body.blocks.map((value) => {
    const block = asRecord(value)
    const sentence = parseSentence(block)
    const pauseMs = block.pauseMs
    if (typeof pauseMs !== 'number' || pauseMs < 0 || pauseMs > 5000) {
      throw createError({ statusCode: 400, statusMessage: '쉼은 0ms에서 5000ms 사이여야 합니다.' })
    }
    return { ...sentence, pauseMs: Math.round(pauseMs) }
  })

  return { blocks }
}
