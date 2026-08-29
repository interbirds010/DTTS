import { describe, expect, it } from 'vitest'

import { groupVoicesForEditor, isDttsOriginalVoice, normalizeVoiceDisplayName, normalizeVoiceEmotion, normalizeVoiceSummaryEmotion } from '../shared/utils/voice'
import type { VoiceSummary } from '../shared/types/tts'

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
    expect(normalizeVoiceEmotion('nari', 'happy')).toBe('happy')
    expect(normalizeVoiceEmotion('custom-my-voice', 'angry')).toBe('normal')
  })

  it('recognizes DTTS original voices without classifying existing voices', () => {
    const summary = (voice_id: string, tags: string[] = []) => ({ voice_id, tags })
    for (const voiceId of ['nari', 'nseoa', 'nyuna', 'njia', 'nminjun', 'njihoon', 'ndoyoon', 'nharam']) {
      expect(isDttsOriginalVoice(summary(voiceId))).toBe(true)
    }
    expect(isDttsOriginalVoice(summary('ntaeo'))).toBe(true)
    expect(isDttsOriginalVoice(summary('unrelated-builtin'))).toBe(false)
    expect(isDttsOriginalVoice(summary('future-original', ['dtts-original']))).toBe(true)
  })

  it('uses configured emotions for a normal-only non-personal voice', () => {
    const voice: VoiceSummary = {
      voice_id: 'ntaeo',
      display_name: '태오',
      description: '',
      language: 'ko',
      gender: 'male',
      tags: ['dtts-original'],
      configured_emotions: ['normal'],
      missing_emotions: ['happy', 'sad', 'angry'],
      engine: 'chatterbox-multilingual-v3',
    }

    expect(normalizeVoiceSummaryEmotion(voice, 'angry')).toBe('normal')
    expect(normalizeVoiceSummaryEmotion(voice, 'normal')).toBe('normal')
  })

  it('groups new, existing, and personal voices while preserving their voice IDs', () => {
    const voice = (voice_id: string, tags: string[] = [], is_custom = false): VoiceSummary => ({
      voice_id,
      display_name: voice_id,
      description: '',
      language: 'ko',
      gender: null,
      tags,
      configured_emotions: ['normal', 'happy', 'sad', 'angry'],
      missing_emotions: [],
      is_custom,
    })
    const groups = groupVoicesForEditor([
      voice('unrelated-builtin'),
      voice('nari', ['dtts-original']),
      voice('custom-owner', [], true),
    ])

    expect(groups.map(group => group.label)).toEqual(['기본 음성', '내 목소리'])
    expect(groups[0]!.voices.map(voice => voice.voice_id)).toEqual(['unrelated-builtin', 'nari'])
    expect(groups[1]!.voices[0]!.voice_id).toBe('custom-owner')
  })
})
