import { Buffer } from 'node:buffer'

import { describe, expect, it } from 'vitest'

import { createStoredZip } from '../server/utils/zip'

describe('stored ZIP writer', () => {
  it('writes local files, a central directory, and an end record', () => {
    const zip = createStoredZip([
      { name: '01-첫 문장.wav', data: Buffer.from('first') },
      { name: '02-second.wav', data: Buffer.from('second') },
    ])

    expect(zip.readUInt32LE(0)).toBe(0x04034B50)
    expect(zip.includes(Buffer.from('01-첫 문장.wav'))).toBe(true)
    expect(zip.includes(Buffer.from('02-second.wav'))).toBe(true)
    expect(zip.readUInt32LE(zip.length - 22)).toBe(0x06054B50)
    expect(zip.readUInt16LE(zip.length - 12)).toBe(2)
  })
})
