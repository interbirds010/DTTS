import type { EmotionId } from '../types/tts'

export function isPersonalVoiceId(value: unknown): value is string {
  return typeof value === 'string' && value.startsWith('custom-')
}

export function normalizeVoiceEmotion(voiceId: unknown, emotionId: EmotionId): EmotionId {
  return isPersonalVoiceId(voiceId) ? 'normal' : emotionId
}

export function normalizeVoiceDisplayName(value: unknown): string {
  if (typeof value !== 'string') throw new Error('목소리 이름을 입력해 주세요.')
  const displayName = value.trim()
  if (!displayName) throw new Error('목소리 이름을 입력해 주세요.')
  if (displayName.length > 30) throw new Error('목소리 이름은 30자 이하여야 합니다.')
  return displayName
}
