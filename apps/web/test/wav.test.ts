import { describe, expect, it } from 'vitest'

import {
  adjustPcmWavVolume,
  mergePcmWavs,
  parsePcmWav,
  prependSilencePcmWav,
} from '../server/utils/wav'

function makeWav(samples: number[], sampleRate = 8000): Buffer {
  const data = Buffer.alloc(samples.length * 2)
  samples.forEach((sample, index) => data.writeInt16LE(sample, index * 2))
  const output = Buffer.alloc(44 + data.length)
  output.write('RIFF', 0)
  output.writeUInt32LE(36 + data.length, 4)
  output.write('WAVE', 8)
  output.write('fmt ', 12)
  output.writeUInt32LE(16, 16)
  output.writeUInt16LE(1, 20)
  output.writeUInt16LE(1, 22)
  output.writeUInt32LE(sampleRate, 24)
  output.writeUInt32LE(sampleRate * 2, 28)
  output.writeUInt16LE(2, 32)
  output.writeUInt16LE(16, 34)
  output.write('data', 36)
  output.writeUInt32LE(data.length, 40)
  data.copy(output, 44)
  return output
}

describe('PCM WAV utilities', () => {
  it('parses 16-bit mono PCM', () => {
    const parsed = parsePcmWav(makeWav([120, -120, 240]))

    expect(parsed.sampleRate).toBe(8000)
    expect(parsed.channels).toBe(1)
    expect(parsed.data.length).toBe(6)
  })

  it('inserts the requested silence only between sentences', () => {
    const merged = mergePcmWavs([
      { audio: makeWav([100, 200]), pauseMs: 500 },
      { audio: makeWav([300, 400]), pauseMs: 900 },
    ])
    const parsed = parsePcmWav(merged)

    expect(parsed.data.length).toBe((2 + 4000 + 2) * 2)
    expect(parsed.data.readInt16LE(0)).toBe(100)
    expect(parsed.data.readInt16LE(4)).toBe(0)
    expect(parsed.data.readInt16LE(parsed.data.length - 2)).toBe(400)
  })

  it('can prepend an explicit amount of silence', () => {
    const padded = prependSilencePcmWav(makeWav([100, 200], 8000), 200)
    const parsed = parsePcmWav(padded)
    const silentFrames = 1600

    expect(parsed.data.length).toBe((silentFrames + 2) * 2)
    expect(parsed.data.readInt16LE(0)).toBe(0)
    expect(parsed.data.readInt16LE(silentFrames * 2)).toBe(100)
  })

  it('adjusts sentence volume with 1dB of peak headroom', () => {
    const adjusted = parsePcmWav(adjustPcmWavVolume(makeWav([1000, -2000, 20000]), 2))

    expect(adjusted.data.readInt16LE(0)).toBe(1460)
    expect(adjusted.data.readInt16LE(2)).toBe(-2920)
    expect(adjusted.data.readInt16LE(4)).toBe(29204)
  })

  it('rejects mismatched sample rates', () => {
    expect(() => mergePcmWavs([
      { audio: makeWav([100], 8000), pauseMs: 0 },
      { audio: makeWav([100], 16000), pauseMs: 0 },
    ])).toThrow('오디오 형식이 서로 다릅니다')
  })
})
