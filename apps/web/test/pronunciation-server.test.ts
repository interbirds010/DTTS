import { mkdtemp, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

import { loadCompactPronunciationPayload } from '../server/utils/pronunciation'

describe('로컬 발음사전 Nitro payload', () => {
  it('검토 대기 파일은 읽지 않고 KRDict 위에 수동 예외를 병합한다', async () => {
    const dataDir = await mkdtemp(join(tmpdir(), 'dtts-pronunciation-'))
    await writeFile(join(dataDir, 'krdict-generated.json'), JSON.stringify({ entries: [
      { word: '국립', selected_reading: '궁닙' },
      { word: '효과', selected_reading: '' },
      { word: '중복', selected_reading: '사전발음' },
    ] }))
    await writeFile(join(dataDir, 'manual-overrides.json'), JSON.stringify({ entries: [
      { word: '자장면', selected_reading: '짜장면' },
      { word: '중복', selected_reading: '수동발음' },
    ] }))
    await writeFile(join(dataDir, 'krdict-review-required.json'), JSON.stringify({ entries: [
      { word: '효과', selected_reading: '효꽈' },
    ] }))

    await expect(loadCompactPronunciationPayload(dataDir)).resolves.toEqual({
      schema_version: 'dtts.pronunciation.compact.v1',
      entries: [['국립', '궁닙'], ['중복', '수동발음'], ['자장면', '짜장면']],
    })
  })
})
