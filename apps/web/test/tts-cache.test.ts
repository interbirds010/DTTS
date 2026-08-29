import { Buffer } from 'node:buffer'

import { beforeEach, describe, expect, it } from 'vitest'

import type { SentenceRequest } from '../shared/types/tts'
import { clearTtsCache, getCachedTts, makeTtsCacheKey, setCachedTts } from '../server/utils/tts-cache'

const sentence: SentenceRequest = {
  text: '설거지 후, 남은 물기는 그냥 쓱 밀어도 바로 흡수돼요.',
  voiceId: 'nari',
  emotionId: 'normal',
  speed: 1,
  volume: 1,
}

describe('TTS memory cache', () => {
  beforeEach(clearTtsCache)

  it('uses all synthesis options in its key', () => {
    expect(makeTtsCacheKey(sentence)).not.toBe(makeTtsCacheKey({ ...sentence, speed: 1.1 }))
    expect(makeTtsCacheKey(sentence)).not.toBe(makeTtsCacheKey({ ...sentence, emotionId: 'happy' }))
    expect(makeTtsCacheKey(sentence)).toBe(makeTtsCacheKey({ ...sentence, volume: 1.5 }))
  })

  it('returns a previously generated WAV', () => {
    const key = makeTtsCacheKey(sentence)
    const audio = Buffer.from('cached-wav')
    setCachedTts(key, audio)
    expect(getCachedTts(key)).toBe(audio)
  })
})
