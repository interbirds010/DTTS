import { describe, expect, it } from 'vitest'

import { isCustomVoiceId } from '../server/utils/voice-id'

describe('custom voice id validation', () => {
  it('accepts prompt-only, trained, and zero-shot custom voice ids', () => {
    expect(isCustomVoiceId('custom-123456789abc')).toBe(true)
    expect(isCustomVoiceId('custom-trained-91dcca66a7ff')).toBe(true)
    expect(isCustomVoiceId('custom-zero-shot-28fdac42a0f3')).toBe(true)
  })

  it('rejects built-in, malformed, and path-like ids', () => {
    expect(isCustomVoiceId('nari')).toBe(false)
    expect(isCustomVoiceId('custom-trained-not-hex')).toBe(false)
    expect(isCustomVoiceId('custom-zero-shot-28fdac42a0f3-extra')).toBe(false)
    expect(isCustomVoiceId('custom-trained-91dcca66a7ff/../nari')).toBe(false)
  })
})
