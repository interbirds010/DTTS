import type { EmotionId, VoiceSummary } from '../types/tts'

export const dttsOriginalVoiceIds = new Set([
  'nari',
  'nseoa',
  'nyuna',
  'njia',
  'nminjun',
  'njihoon',
  'ndoyoon',
  'nharam',
  'ntaeo',
])

export function isPersonalVoiceId(value: unknown): value is string {
  return typeof value === 'string' && value.startsWith('custom-')
}

export function normalizeVoiceEmotion(voiceId: unknown, emotionId: EmotionId): EmotionId {
  return isPersonalVoiceId(voiceId) ? 'normal' : emotionId
}

export function normalizeVoiceSummaryEmotion(
  voice: VoiceSummary | undefined,
  emotionId: EmotionId,
): EmotionId {
  if (!voice) return emotionId
  return voice.configured_emotions.includes(emotionId) ? emotionId : 'normal'
}

export function isDttsOriginalVoice(voice: Pick<VoiceSummary, 'voice_id' | 'tags'>): boolean {
  return voice.tags.includes('dtts-original') || dttsOriginalVoiceIds.has(voice.voice_id)
}

export function groupVoicesForEditor(voices: VoiceSummary[]) {
  const basic: VoiceSummary[] = []
  const custom: VoiceSummary[] = []
  for (const voice of voices) {
    if (voice.is_custom) custom.push(voice)
    else basic.push(voice)
  }
  return [
    { label: '기본 음성', voices: basic },
    { label: '내 목소리', voices: custom },
  ].filter(group => group.voices.length > 0)
}

export function normalizeVoiceDisplayName(value: unknown): string {
  if (typeof value !== 'string') throw new Error('목소리 이름을 입력해 주세요.')
  const displayName = value.trim()
  if (!displayName) throw new Error('목소리 이름을 입력해 주세요.')
  if (displayName.length > 30) throw new Error('목소리 이름은 30자 이하여야 합니다.')
  return displayName
}
