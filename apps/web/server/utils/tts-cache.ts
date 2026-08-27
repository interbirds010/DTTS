import type { SentenceRequest } from '~~/shared/types/tts'

const maxEntries = 100
const maxBytes = 128 * 1024 * 1024
const synthesisCacheVersion = 'prosody-v27-chatterbox-consistent-pace'

const entries = new Map<string, Buffer>()
let totalBytes = 0

export function makeTtsCacheKey(sentence: SentenceRequest): string {
  return JSON.stringify([
    synthesisCacheVersion,
    sentence.text.trim(),
    sentence.voiceId,
    sentence.emotionId,
    sentence.speed,
  ])
}

export function getCachedTts(key: string): Buffer | undefined {
  const audio = entries.get(key)
  if (!audio) return undefined
  entries.delete(key)
  entries.set(key, audio)
  return audio
}

export function setCachedTts(key: string, audio: Buffer) {
  const previous = entries.get(key)
  if (previous) totalBytes -= previous.byteLength
  entries.delete(key)
  entries.set(key, audio)
  totalBytes += audio.byteLength

  while (entries.size > maxEntries || totalBytes > maxBytes) {
    const oldestKey = entries.keys().next().value
    if (typeof oldestKey !== 'string') break
    const oldest = entries.get(oldestKey)
    if (oldest) totalBytes -= oldest.byteLength
    entries.delete(oldestKey)
  }
}

export function clearTtsCache() {
  entries.clear()
  totalBytes = 0
}
