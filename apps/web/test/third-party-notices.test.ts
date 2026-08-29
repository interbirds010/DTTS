import { mkdtemp, mkdir, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

import { loadThirdPartyLicenseBundle, parseThirdPartyNotice } from '../server/utils/third-party-notices'

const sampleNotice = `DTTS THIRD-PARTY SOFTWARE, MODEL, AND DATA NOTICES
Audit date: 2026-08-29

==========================================================================
1. SAMPLE MODEL
==========================================================================

Provider: Example
License file: licenses/SAMPLE_LICENSE.txt

==========================================================================
NO WARRANTY / REVIEW STATUS
==========================================================================

Review before release.
`

describe('외부 라이선스 고지 로딩', () => {
  it('갱신일, 섹션과 섹션별 라이선스 파일을 고지문에서 파싱한다', () => {
    expect(parseThirdPartyNotice(sampleNotice)).toEqual({
      updated_at: '2026-08-29',
      sections: [
        {
          id: '1-sample-model',
          title: '1. SAMPLE MODEL',
          content: 'Provider: Example\nLicense file: licenses/SAMPLE_LICENSE.txt',
          license_files: ['SAMPLE_LICENSE.txt'],
        },
        {
          id: 'no-warranty-review-status',
          title: 'NO WARRANTY / REVIEW STATUS',
          content: 'Review before release.',
          license_files: [],
        },
      ],
    })
  })

  it('Setup과 공유하는 원본 고지 및 라이선스 전문을 그대로 읽는다', async () => {
    const rootDir = await mkdtemp(join(tmpdir(), 'dtts-licenses-'))
    await mkdir(join(rootDir, 'licenses'))
    await writeFile(join(rootDir, 'THIRD_PARTY_NOTICES.txt'), sampleNotice)
    await writeFile(join(rootDir, 'licenses', 'SAMPLE_LICENSE.txt'), 'unaltered license text\n')

    const result = await loadThirdPartyLicenseBundle(rootDir)

    expect(result.notice).toBe(sampleNotice)
    expect(result.license_files).toEqual([
      { name: 'SAMPLE_LICENSE.txt', content: 'unaltered license text\n' },
    ])
  })
})
