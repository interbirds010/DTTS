import { describe, expect, it } from 'vitest'

import { encodeMonoPcm16Wav, levelSpeechVolume, mergePcmChunks } from '../app/utils/pcm-wav'

describe('microphone PCM WAV', () => {
  it('merges captured audio chunks in order', () => {
    expect([...mergePcmChunks([new Float32Array([0.1, 0.2]), new Float32Array([0.3])])])
      .toEqual([expect.closeTo(0.1), expect.closeTo(0.2), expect.closeTo(0.3)])
  })

  it('encodes mono 16-bit PCM with a valid WAV header', async () => {
    const wav = encodeMonoPcm16Wav(new Float32Array([-1, 0, 1]), 48_000)
    const view = new DataView(await wav.arrayBuffer())
    const text = (offset: number, length: number) => String.fromCharCode(
      ...Array.from({ length }, (_, index) => view.getUint8(offset + index)),
    )

    expect(text(0, 4)).toBe('RIFF')
    expect(text(8, 4)).toBe('WAVE')
    expect(view.getUint16(20, true)).toBe(1)
    expect(view.getUint16(22, true)).toBe(1)
    expect(view.getUint32(24, true)).toBe(48_000)
    expect(view.getUint16(34, true)).toBe(16)
    expect(view.getUint32(40, true)).toBe(6)
    expect(view.getInt16(44, true)).toBe(-32_768)
    expect(view.getInt16(48, true)).toBe(32_767)
  })

  it('levels speech that becomes quieter without amplifying silence', () => {
    const sampleRate = 1_000
    const input = new Float32Array(3_000)
    input.fill(0.4, 0, 1_000)
    input.fill(0.08, 1_000, 2_000)
    const output = levelSpeechVolume(input, sampleRate)
    const average = (start: number, end: number) => {
      let total = 0
      for (let index = start; index < end; index++) total += Math.abs(output[index] || 0)
      return total / (end - start)
    }

    expect(average(200, 800) / average(1_200, 1_800)).toBeLessThan(1.15)
    expect(average(2_200, 2_800)).toBe(0)
    expect(Math.max(...output)).toBeLessThanOrEqual(0.92)
  })
})
