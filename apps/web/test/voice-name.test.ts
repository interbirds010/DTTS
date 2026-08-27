import { describe, expect, it } from 'vitest'

import { normalizeVoiceDisplayName, normalizeVoiceEmotion } from '../shared/utils/voice'

describe('voice display name validation', () => {
  it('trims a valid display name', () => {
    expect(normalizeVoiceDisplayName('  새 이름  ')).toBe('새 이름')
  })

  it('rejects an empty display name', () => {
    expect(() => normalizeVoiceDisplayName('   ')).toThrow('입력해 주세요')
  })

  it('rejects a display name longer than 30 characters', () => {
    expect(() => normalizeVoiceDisplayName('가'.repeat(31))).toThrow('30자')
  })
})

describe('personal voice emotion normalization', () => {
  it('keeps built-in emotions and forces custom voices to normal', () => {
    expect(normalizeVoiceEmotion('ari', 'happy')).toBe('happy')
    expect(normalizeVoiceEmotion('custom-my-voice', 'angry')).toBe('normal')
  })
})
