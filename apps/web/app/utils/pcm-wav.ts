export function mergePcmChunks(chunks: Float32Array[]): Float32Array {
  const length = chunks.reduce((total, chunk) => total + chunk.length, 0)
  const merged = new Float32Array(length)
  let offset = 0
  for (const chunk of chunks) {
    merged.set(chunk, offset)
    offset += chunk.length
  }
  return merged
}

export function levelSpeechVolume(samples: Float32Array, sampleRate: number): Float32Array {
  if (!samples.length) return new Float32Array()
  const windowSize = Math.max(1, Math.round(sampleRate * 0.2))
  const windowCount = Math.ceil(samples.length / windowSize)
  const gains = new Float32Array(windowCount)
  const targetRms = 0.16
  const silenceRms = 0.008

  for (let windowIndex = 0; windowIndex < windowCount; windowIndex++) {
    const start = windowIndex * windowSize
    const end = Math.min(samples.length, start + windowSize)
    let energy = 0
    for (let index = start; index < end; index++) {
      const sample = samples[index] || 0
      energy += sample * sample
    }
    const rms = Math.sqrt(energy / Math.max(1, end - start))
    gains[windowIndex] = rms < silenceRms
      ? 1
      : Math.max(0.3, Math.min(4, targetRms / rms))
  }

  const leveled = new Float32Array(samples.length)
  let peak = 0
  for (let index = 0; index < samples.length; index++) {
    const windowIndex = Math.floor(index / windowSize)
    const previousWindowIndex = Math.max(0, windowIndex - 1)
    const progress = (index % windowSize) / windowSize
    const currentGain = gains[windowIndex]!
    const previousGain = gains[previousWindowIndex]!
    const gain = currentGain < previousGain
      ? currentGain
      : previousGain * (1 - progress) + currentGain * progress
    const value = (samples[index] || 0) * gain
    leveled[index] = value
    peak = Math.max(peak, Math.abs(value))
  }

  if (peak > 0.92) {
    const limiter = 0.92 / peak
    for (let index = 0; index < leveled.length; index++) leveled[index] = (leveled[index] || 0) * limiter
  }
  return leveled
}

export function encodeMonoPcm16Wav(samples: Float32Array, sampleRate: number): Blob {
  if (!Number.isInteger(sampleRate) || sampleRate < 1) {
    throw new Error('샘플레이트가 올바르지 않습니다.')
  }

  const bytesPerSample = 2
  const buffer = new ArrayBuffer(44 + samples.length * bytesPerSample)
  const view = new DataView(buffer)
  const writeText = (offset: number, value: string) => {
    for (let index = 0; index < value.length; index++) {
      view.setUint8(offset + index, value.charCodeAt(index))
    }
  }

  writeText(0, 'RIFF')
  view.setUint32(4, 36 + samples.length * bytesPerSample, true)
  writeText(8, 'WAVE')
  writeText(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * bytesPerSample, true)
  view.setUint16(32, bytesPerSample, true)
  view.setUint16(34, 16, true)
  writeText(36, 'data')
  view.setUint32(40, samples.length * bytesPerSample, true)

  for (let index = 0; index < samples.length; index++) {
    const sample = Math.max(-1, Math.min(1, samples[index] || 0))
    view.setInt16(44 + index * bytesPerSample, sample < 0 ? sample * 0x8000 : sample * 0x7FFF, true)
  }
  return new Blob([buffer], { type: 'audio/wav' })
}
