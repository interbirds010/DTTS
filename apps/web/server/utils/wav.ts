export interface PcmWav {
  channels: number
  sampleRate: number
  bitsPerSample: number
  blockAlign: number
  data: Buffer
}

// 일부 Windows/블루투스 오디오 장치가 완전히 깨어날 시간을 확보하고,
// 영상 편집에서도 다루기 편하도록 모든 완성 WAV 앞에 한 템포 여유를 둡니다.
export function parsePcmWav(input: Buffer): PcmWav {
  if (input.length < 44 || input.toString('ascii', 0, 4) !== 'RIFF'
    || input.toString('ascii', 8, 12) !== 'WAVE') {
    throw new Error('유효한 WAV 파일이 아닙니다.')
  }

  let offset = 12
  let format: Omit<PcmWav, 'data'> | null = null
  let data: Buffer | null = null

  while (offset + 8 <= input.length) {
    const chunkId = input.toString('ascii', offset, offset + 4)
    const chunkSize = input.readUInt32LE(offset + 4)
    const chunkStart = offset + 8
    const chunkEnd = chunkStart + chunkSize
    if (chunkEnd > input.length) {
      throw new Error('WAV 청크가 손상되었습니다.')
    }

    if (chunkId === 'fmt ') {
      const audioFormat = input.readUInt16LE(chunkStart)
      const channels = input.readUInt16LE(chunkStart + 2)
      const sampleRate = input.readUInt32LE(chunkStart + 4)
      const blockAlign = input.readUInt16LE(chunkStart + 12)
      const bitsPerSample = input.readUInt16LE(chunkStart + 14)
      if (audioFormat !== 1 || bitsPerSample !== 16 || channels < 1) {
        throw new Error('16-bit PCM WAV만 병합할 수 있습니다.')
      }
      format = { channels, sampleRate, bitsPerSample, blockAlign }
    }
    else if (chunkId === 'data') {
      data = input.subarray(chunkStart, chunkEnd)
    }

    offset = chunkEnd + (chunkSize % 2)
  }

  if (!format || !data || data.length === 0) {
    throw new Error('WAV에 오디오 데이터가 없습니다.')
  }
  return { ...format, data }
}

function encodePcmWav(format: Omit<PcmWav, 'data'>, data: Buffer): Buffer {
  const output = Buffer.alloc(44 + data.length)
  output.write('RIFF', 0)
  output.writeUInt32LE(36 + data.length, 4)
  output.write('WAVE', 8)
  output.write('fmt ', 12)
  output.writeUInt32LE(16, 16)
  output.writeUInt16LE(1, 20)
  output.writeUInt16LE(format.channels, 22)
  output.writeUInt32LE(format.sampleRate, 24)
  output.writeUInt32LE(format.sampleRate * format.blockAlign, 28)
  output.writeUInt16LE(format.blockAlign, 32)
  output.writeUInt16LE(format.bitsPerSample, 34)
  output.write('data', 36)
  output.writeUInt32LE(data.length, 40)
  data.copy(output, 44)
  return output
}

export function prependSilencePcmWav(audio: Buffer, silenceMs: number): Buffer {
  const wav = parsePcmWav(audio)
  const silentFrames = Math.max(0, Math.round(wav.sampleRate * silenceMs / 1000))
  const silence = Buffer.alloc(silentFrames * wav.blockAlign)
  return encodePcmWav(wav, Buffer.concat([silence, wav.data]))
}

export function adjustPcmWavVolume(audio: Buffer, volume: number): Buffer {
  const wav = parsePcmWav(audio)
  const gain = Math.min(2, Math.max(0, volume))
  if (gain === 1) return audio
  const data = Buffer.from(wav.data)
  const targetPeak = Math.round(32767 * 10 ** (-1 / 20))
  let sourcePeak = 0
  for (let offset = 0; offset < data.length; offset += 2) {
    sourcePeak = Math.max(sourcePeak, Math.abs(data.readInt16LE(offset)))
  }
  const effectiveGain = sourcePeak > 0 && sourcePeak * gain > targetPeak
    ? targetPeak / sourcePeak
    : gain
  for (let offset = 0; offset < data.length; offset += 2) {
    const sample = Math.round(data.readInt16LE(offset) * effectiveGain)
    data.writeInt16LE(Math.min(targetPeak, Math.max(-targetPeak, sample)), offset)
  }
  return encodePcmWav(wav, data)
}

export function mergePcmWavs(inputs: Array<{ audio: Buffer, pauseMs: number }>): Buffer {
  if (inputs.length === 0) {
    throw new Error('병합할 WAV가 없습니다.')
  }

  const parsed = inputs.map(({ audio, pauseMs }) => ({ wav: parsePcmWav(audio), pauseMs }))
  const first = parsed[0]!.wav
  const parts: Buffer[] = []

  parsed.forEach(({ wav, pauseMs }, index) => {
    if (wav.channels !== first.channels || wav.sampleRate !== first.sampleRate
      || wav.bitsPerSample !== first.bitsPerSample || wav.blockAlign !== first.blockAlign) {
      throw new Error('문장 WAV의 오디오 형식이 서로 다릅니다.')
    }
    parts.push(wav.data)
    if (index < parsed.length - 1 && pauseMs > 0) {
      const silentFrames = Math.round(first.sampleRate * pauseMs / 1000)
      parts.push(Buffer.alloc(silentFrames * first.blockAlign))
    }
  })

  const data = Buffer.concat(parts)
  return encodePcmWav(first, data)
}
