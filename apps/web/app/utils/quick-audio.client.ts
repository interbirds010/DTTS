interface ParsedWav {
  channels: number
  sampleRate: number
  bitsPerSample: number
  blockAlign: number
  data: Uint8Array
}

function ascii(view: DataView, offset: number, length: number): string {
  return Array.from({ length }, (_, index) => String.fromCharCode(view.getUint8(offset + index))).join('')
}

function parseWav(buffer: ArrayBuffer): ParsedWav {
  const view = new DataView(buffer)
  if (buffer.byteLength < 44 || ascii(view, 0, 4) !== 'RIFF' || ascii(view, 8, 4) !== 'WAVE') {
    throw new Error('빠른 생성 결과가 올바른 WAV 형식이 아닙니다.')
  }
  let offset = 12
  let format: Omit<ParsedWav, 'data'> | null = null
  let data: Uint8Array | null = null
  while (offset + 8 <= buffer.byteLength) {
    const id = ascii(view, offset, 4)
    const size = view.getUint32(offset + 4, true)
    const start = offset + 8
    const end = start + size
    if (end > buffer.byteLength) throw new Error('빠른 생성 WAV가 손상되었습니다.')
    if (id === 'fmt ') {
      const audioFormat = view.getUint16(start, true)
      const channels = view.getUint16(start + 2, true)
      const sampleRate = view.getUint32(start + 4, true)
      const blockAlign = view.getUint16(start + 12, true)
      const bitsPerSample = view.getUint16(start + 14, true)
      if (audioFormat !== 1 || bitsPerSample !== 16) throw new Error('16-bit PCM WAV만 병합할 수 있습니다.')
      format = { channels, sampleRate, bitsPerSample, blockAlign }
    }
    else if (id === 'data') {
      data = new Uint8Array(buffer.slice(start, end))
    }
    offset = end + (size % 2)
  }
  if (!format || !data) throw new Error('빠른 생성 WAV에 오디오 데이터가 없습니다.')
  return { ...format, data }
}

function encodeWav(format: Omit<ParsedWav, 'data'>, data: Uint8Array): Blob {
  const buffer = new ArrayBuffer(44 + data.byteLength)
  const view = new DataView(buffer)
  const write = (offset: number, value: string) => {
    for (let index = 0; index < value.length; index++) view.setUint8(offset + index, value.charCodeAt(index))
  }
  write(0, 'RIFF')
  view.setUint32(4, 36 + data.byteLength, true)
  write(8, 'WAVE')
  write(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, format.channels, true)
  view.setUint32(24, format.sampleRate, true)
  view.setUint32(28, format.sampleRate * format.blockAlign, true)
  view.setUint16(32, format.blockAlign, true)
  view.setUint16(34, format.bitsPerSample, true)
  write(36, 'data')
  view.setUint32(40, data.byteLength, true)
  new Uint8Array(buffer, 44).set(data)
  return new Blob([buffer], { type: 'audio/wav' })
}

export async function applyQuickVolume(audio: Blob, volume: number): Promise<Blob> {
  const wav = parseWav(await audio.arrayBuffer())
  const gain = Math.min(2, Math.max(0, volume))
  if (gain === 1) return audio
  const data = new Uint8Array(wav.data)
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength)
  for (let offset = 0; offset < data.byteLength; offset += 2) {
    const sample = Math.round(view.getInt16(offset, true) * gain)
    view.setInt16(offset, Math.min(32767, Math.max(-32768, sample)), true)
  }
  return encodeWav(wav, data)
}

export async function mergeQuickWavs(inputs: Array<{ audio: Blob, pauseMs: number, volume?: number }>): Promise<Blob> {
  if (inputs.length === 0) throw new Error('병합할 빠른 생성 음성이 없습니다.')
  const parsed = await Promise.all(inputs.map(async input => ({
    wav: parseWav(await applyQuickVolume(input.audio, input.volume ?? 1).then(audio => audio.arrayBuffer())),
    pauseMs: input.pauseMs,
  })))
  const first = parsed[0]!.wav
  const parts: Uint8Array[] = []
  let totalLength = 0
  parsed.forEach(({ wav, pauseMs }, index) => {
    if (wav.channels !== first.channels || wav.sampleRate !== first.sampleRate
      || wav.bitsPerSample !== first.bitsPerSample || wav.blockAlign !== first.blockAlign) {
      throw new Error('빠른 생성 음성 형식이 서로 다릅니다.')
    }
    parts.push(wav.data)
    totalLength += wav.data.byteLength
    if (index < parsed.length - 1 && pauseMs > 0) {
      const silence = new Uint8Array(Math.round(first.sampleRate * pauseMs / 1000) * first.blockAlign)
      parts.push(silence)
      totalLength += silence.byteLength
    }
  })
  const combined = new Uint8Array(totalLength)
  let offset = 0
  for (const part of parts) {
    combined.set(part, offset)
    offset += part.byteLength
  }
  return encodeWav(first, combined)
}

const crcTable = Array.from({ length: 256 }, (_, index) => {
  let value = index
  for (let bit = 0; bit < 8; bit++) value = (value & 1) ? 0xEDB88320 ^ (value >>> 1) : value >>> 1
  return value >>> 0
})

function crc32(data: Uint8Array): number {
  let crc = 0xFFFFFFFF
  for (const byte of data) crc = (crc >>> 8) ^ crcTable[(crc ^ byte) & 0xFF]!
  return (crc ^ 0xFFFFFFFF) >>> 0
}

function concat(parts: Uint8Array[]): Uint8Array {
  const output = new Uint8Array(parts.reduce((total, part) => total + part.byteLength, 0))
  let offset = 0
  for (const part of parts) {
    output.set(part, offset)
    offset += part.byteLength
  }
  return output
}

export async function createQuickZip(entries: Array<{ name: string, audio: Blob }>): Promise<Blob> {
  const encoder = new TextEncoder()
  const localParts: Uint8Array[] = []
  const centralParts: Uint8Array[] = []
  let localOffset = 0
  for (const entry of entries) {
    const name = encoder.encode(entry.name)
    const data = new Uint8Array(await entry.audio.arrayBuffer())
    const checksum = crc32(data)
    const local = new Uint8Array(30)
    const lv = new DataView(local.buffer)
    lv.setUint32(0, 0x04034B50, true)
    lv.setUint16(4, 20, true)
    lv.setUint16(6, 0x0800, true)
    lv.setUint32(14, checksum, true)
    lv.setUint32(18, data.byteLength, true)
    lv.setUint32(22, data.byteLength, true)
    lv.setUint16(26, name.byteLength, true)
    localParts.push(local, name, data)

    const central = new Uint8Array(46)
    const cv = new DataView(central.buffer)
    cv.setUint32(0, 0x02014B50, true)
    cv.setUint16(4, 20, true)
    cv.setUint16(6, 20, true)
    cv.setUint16(8, 0x0800, true)
    cv.setUint32(16, checksum, true)
    cv.setUint32(20, data.byteLength, true)
    cv.setUint32(24, data.byteLength, true)
    cv.setUint16(28, name.byteLength, true)
    cv.setUint32(42, localOffset, true)
    centralParts.push(central, name)
    localOffset += local.byteLength + name.byteLength + data.byteLength
  }
  const directory = concat(centralParts)
  const end = new Uint8Array(22)
  const ev = new DataView(end.buffer)
  ev.setUint32(0, 0x06054B50, true)
  ev.setUint16(8, entries.length, true)
  ev.setUint16(10, entries.length, true)
  ev.setUint32(12, directory.byteLength, true)
  ev.setUint32(16, localOffset, true)
  const zip = concat([...localParts, directory, end])
  const buffer = zip.buffer.slice(zip.byteOffset, zip.byteOffset + zip.byteLength) as ArrayBuffer
  return new Blob([buffer], { type: 'application/zip' })
}
