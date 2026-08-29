import { describe, expect, it } from 'vitest'

import { parseRenderRequest, parseSentenceRequest } from '../server/utils/requests'

describe('TTS request normalization', () => {
  it('keeps built-in voice emotions', () => {
    const request = parseSentenceRequest({
      text: '기쁜 문장입니다.',
      voiceId: 'nari',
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

  it('keeps all four emotions for every DTTS original voice in sentence and full render requests', () => {
    const voices = ['nari', 'nseoa', 'nyuna', 'njia', 'nminjun', 'njihoon', 'ndoyoon', 'nharam']
    const emotions = ['normal', 'happy', 'sad', 'angry'] as const

    for (const voiceId of voices) {
      for (const emotionId of emotions) {
        const sentence = parseSentenceRequest({
          text: `${voiceId} ${emotionId} 문장`,
          voiceId,
          emotionId,
          speed: 1,
          volume: 1,
        })
        const render = parseRenderRequest({
          blocks: [{ ...sentence, pauseMs: 300 }],
        })

        expect(sentence).toMatchObject({ voiceId, emotionId })
        expect(render.blocks[0]).toMatchObject({ voiceId, emotionId })
      }
    }
  })
})
