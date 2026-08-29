const PRONUNCIATION_DICTIONARY_URL = '/api/pronunciation-dictionary'

const KOREAN_TOKEN_PATTERN = /[가-힣]+/g
// 긴 조사를 먼저 검사해야 `으로`를 `로`보다 앞에서 정확히 분리할 수 있습니다.
const KOREAN_PARTICLES = [...new Set([
  '으로부터', '에게서', '한테서', '으로써', '으로서',
  '부터', '까지', '처럼', '보다', '에게', '한테', '께서', '에서', '으로',
  '와', '과', '은', '는', '이', '가', '을', '를', '도', '만', '에', '의', '로',
])].sort((left, right) => right.length - left.length)

type CompactPronunciationPayload = {
  schema_version: string
  entries: unknown
}

let baseDictionaryPromise: Promise<ReadonlyMap<string, string>> | null = null

function validateCompactPayload(value: unknown): ReadonlyMap<string, string> {
  if (!value || typeof value !== 'object') throw new Error('로컬 발음사전 응답이 비어 있습니다.')
  const payload = value as CompactPronunciationPayload
  if (payload.schema_version !== 'dtts.pronunciation.compact.v1' || !Array.isArray(payload.entries)) {
    throw new Error('로컬 발음사전 응답 형식이 올바르지 않습니다.')
  }

  const dictionary = new Map<string, string>()
  for (const entry of payload.entries) {
    if (!Array.isArray(entry) || entry.length !== 2) continue
    const [word, reading] = entry
    if (typeof word !== 'string' || typeof reading !== 'string' || !word || !reading) continue
    dictionary.set(word, reading)
  }
  return dictionary
}

export function loadPronunciationDictionary(): Promise<ReadonlyMap<string, string>> {
  if (!baseDictionaryPromise) {
    baseDictionaryPromise = fetch(PRONUNCIATION_DICTIONARY_URL, { cache: 'no-store' })
      .then(async (response) => {
        if (!response.ok) throw new Error(`로컬 발음사전을 불러오지 못했습니다. (${response.status})`)
        return validateCompactPayload(await response.json())
      })
      .catch((error) => {
        baseDictionaryPromise = null
        throw error
      })
  }
  return baseDictionaryPromise
}

function lookupToken(token: string, dictionary: ReadonlyMap<string, string>): string {
  const exact = dictionary.get(token)
  if (exact !== undefined) return exact

  for (const particle of KOREAN_PARTICLES) {
    if (!token.endsWith(particle) || token.length <= particle.length) continue
    const stem = token.slice(0, -particle.length)
    const reading = dictionary.get(stem)
    if (reading !== undefined) return `${reading}${particle}`
  }
  return token
}

export function applyKoreanPronunciationDictionary(
  text: string,
  baseDictionary: ReadonlyMap<string, string>,
  userOverrides?: ReadonlyMap<string, string>,
): string {
  // 향후 사용자 사전은 최상위 계층으로 한 번만 병합합니다. 치환 결과를 다시
  // 조회하지 않으므로 A→B, B→C 항목이 있어도 한 문장에서 연쇄 치환되지 않습니다.
  const dictionary = userOverrides?.size
    ? new Map<string, string>([...baseDictionary, ...userOverrides])
    : baseDictionary
  return text.replace(KOREAN_TOKEN_PATTERN, token => lookupToken(token, dictionary))
}

export async function normalizeQuickTtsPronunciation(
  text: string,
  userOverrides?: ReadonlyMap<string, string>,
): Promise<string> {
  const dictionary = await loadPronunciationDictionary()
  return applyKoreanPronunciationDictionary(text, dictionary, userOverrides)
}

export function resetPronunciationDictionaryForTest(): void {
  baseDictionaryPromise = null
}

export const pronunciationDictionaryContract = {
  url: PRONUNCIATION_DICTIONARY_URL,
  particles: KOREAN_PARTICLES,
} as const
