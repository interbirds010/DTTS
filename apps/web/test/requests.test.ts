import { describe, expect, it } from 'vitest'

import { parseRenderRequest, parseSentenceRequest } from '../server/utils/requests'

describe('TTS request normalization', () => {
  it('keeps built-in voice emotions', () => {
    const request = parseSentenceRequest({
      text: '기쁜 문장입니다.',
      voiceId: 'ari',
      emotionId: 'happy',
      speed: 1,
      volume: 1,
    })

    expect(request.emotionId).toBe('happy')
  })

  it('normalizes personal voice sentence and render requests', () => {
    const sentence = parseSentenceRequest({
      text: '개인 목소리 문장입니다.',
      voiceId: 'custom-my-voice',
      emotionId: 'angry',
      speed: 1,
      volume: 1,
    })
    const render = parseRenderRequest({
      blocks: [{
        text: '저장된 개인 목소리 문장입니다.',
        voiceId: 'custom-my-voice',
        emotionId: 'sad',
        speed: 1,
        volume: 1,
        pauseMs: 500,
      }],
    })

    expect(sentence.emotionId).toBe('normal')
    expect(render.blocks[0]!.emotionId).toBe('normal')
  })
})
