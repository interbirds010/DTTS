import { readFile } from 'node:fs/promises'
import { resolve } from 'node:path'

type PronunciationEntry = {
  word?: unknown
  selected_reading?: unknown
}

type PronunciationFile = {
  entries?: unknown
}

export type CompactPronunciationPayload = {
  schema_version: 'dtts.pronunciation.compact.v1'
  entries: Array<[word: string, selectedReading: string]>
}

function validatedEntries(value: unknown, filename: string): Array<[string, string]> {
  if (!value || typeof value !== 'object' || !Array.isArray((value as PronunciationFile).entries)) {
    throw new Error(`${filename}의 발음사전 형식이 올바르지 않습니다.`)
  }

  const entries: Array<[string, string]> = []
  for (const valueEntry of (value as PronunciationFile).entries as PronunciationEntry[]) {
    const word = typeof valueEntry?.word === 'string' ? valueEntry.word.trim() : ''
    const reading = typeof valueEntry?.selected_reading === 'string'
      ? valueEntry.selected_reading.trim()
      : ''
    if (!word || !reading || word === reading) continue
    entries.push([word, reading])
  }
  return entries
}

async function readPronunciationFile(dataDir: string, filename: string): Promise<Array<[string, string]>> {
  const path = resolve(dataDir, filename)
  const content = await readFile(path, 'utf8')
  return validatedEntries(JSON.parse(content.replace(/^\uFEFF/, '')), filename)
}

export async function loadCompactPronunciationPayload(dataDir: string): Promise<CompactPronunciationPayload> {
  const [generated, manual] = await Promise.all([
    readPronunciationFile(dataDir, 'krdict-generated.json'),
    readPronunciationFile(dataDir, 'manual-overrides.json'),
  ])

  // 낮은 우선순위부터 병합해 같은 표제어가 있으면 DTTS 수동 예외가 이깁니다.
  const merged = new Map<string, string>(generated)
  for (const [word, reading] of manual) merged.set(word, reading)

  return {
    schema_version: 'dtts.pronunciation.compact.v1',
    entries: [...merged.entries()],
  }
}
