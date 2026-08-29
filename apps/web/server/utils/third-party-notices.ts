import { readFile, readdir } from 'node:fs/promises'
import { join } from 'node:path'

export interface ThirdPartyNoticeSection {
  id: string
  title: string
  content: string
  license_files: string[]
}

export interface ThirdPartyLicenseFile {
  name: string
  content: string
}

export interface ThirdPartyLicenseBundle {
  updated_at: string
  notice: string
  sections: ThirdPartyNoticeSection[]
  license_files: ThirdPartyLicenseFile[]
}

const separatorPattern = /^={10,}$/
const licenseReferencePattern = /licenses\/([A-Za-z0-9_.-]+\.txt)/g

export function parseThirdPartyNotice(notice: string): Pick<ThirdPartyLicenseBundle, 'updated_at' | 'sections'> {
  const normalized = notice.replace(/\r\n/g, '\n')
  const lines = normalized.split('\n')
  const updatedAt = normalized.match(/^Audit date:\s*(\d{4}-\d{2}-\d{2})$/m)?.[1] || ''
  const sections: ThirdPartyNoticeSection[] = []

  for (let index = 0; index < lines.length - 2; index += 1) {
    if (!separatorPattern.test(lines[index] || '') || !separatorPattern.test(lines[index + 2] || '')) continue

    const title = (lines[index + 1] || '').trim()
    if (!title) continue
    let end = index + 3
    while (end < lines.length && !separatorPattern.test(lines[end] || '')) end += 1
    const content = lines.slice(index + 3, end).join('\n').trim()
    const licenseFiles = [...content.matchAll(licenseReferencePattern)].map(match => match[1] as string)

    sections.push({
      id: title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''),
      title,
      content,
      license_files: [...new Set(licenseFiles)],
    })
    index = end - 1
  }

  return { updated_at: updatedAt, sections }
}

export async function loadThirdPartyLicenseBundle(rootDir: string): Promise<ThirdPartyLicenseBundle> {
  const notice = await readFile(join(rootDir, 'THIRD_PARTY_NOTICES.txt'), 'utf8')
  const licenseDir = join(rootDir, 'licenses')
  const licenseNames = (await readdir(licenseDir))
    .filter(name => name.toLowerCase().endsWith('.txt'))
    .sort((left, right) => left.localeCompare(right, 'en'))
  const licenseFiles = await Promise.all(licenseNames.map(async name => ({
    name,
    content: await readFile(join(licenseDir, name), 'utf8'),
  })))

  return {
    ...parseThirdPartyNotice(notice),
    notice,
    license_files: licenseFiles,
  }
}
