import { describe, expect, it } from 'vitest'

import { applyQuickVolume, createQuickZip, mergeQuickWavs } from '../app/utils/quick-audio.client'

function createTestWav(sampleCount: number): Blob {
  const dataSize = sampleCount * 2
  const buffer = new ArrayBuffer(44 + dataSize)
  const view = new DataView(buffer)
  const write = (offset: number, value: string) => {
    for (let index = 0; index < value.length; index++) view.setUint8(offset + index, value.charCodeAt(index))
  }
  write(0, 'RIFF')
  view.setUint32(4, 36 + dataSize, true)
  write(8, 'WAVE')
  write(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, 44100, true)
  view.setUint32(28, 88200, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  write(36, 'data')
  view.setUint32(40, dataSize, true)
  return new Blob([buffer], { type: 'audio/wav' })
}

async function createSampleWav(samples: number[]): Promise<Blob> {
  const audio = createTestWav(samples.length)
  const buffer = await audio.arrayBuffer()
  const view = new DataView(buffer)
  samples.forEach((sample, index) => view.setInt16(44 + index * 2, sample, true))
  return new Blob([buffer], { type: 'audio/wav' })
}

describe('browser quick audio utilities', () => {
  it('applies the selected volume to browser-generated PCM audio', async () => {
    const adjusted = await applyQuickVolume(await createSampleWav([1000, -2000]), 1.5)
    const view = new DataView(await adjusted.arrayBuffer())

    expect(view.getInt16(44, true)).toBe(1500)
    expect(view.getInt16(46, true)).toBe(-3000)
  })

  it('merges sentence WAV files with the selected pause', async () => {
    const merged = await mergeQuickWavs([
      { audio: createTestWav(100), pauseMs: 100 },
      { audio: createTestWav(100), pauseMs: 0 },
    ])
    const view = new DataView(await merged.arrayBuffer())

    expect(merged.type).toBe('audio/wav')
    expect(view.getUint32(40, true)).toBe(100 * 2 + 4410 * 2 + 100 * 2)
  })

  it('creates a downloadable stored ZIP in the browser', async () => {
    const zip = await createQuickZip([
      { name: '01-문장.wav', audio: createTestWav(10) },
      { name: '02-문장.wav', audio: createTestWav(10) },
    ])
    const view = new DataView(await zip.arrayBuffer())

    expect(zip.type).toBe('application/zip')
    expect(view.getUint32(0, true)).toBe(0x04034B50)
  })
})
