import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  applyKoreanPronunciationDictionary,
  loadPronunciationDictionary,
  pronunciationDictionaryContract,
  resetPronunciationDictionaryForTest,
} from '../app/utils/pronunciation.client'

const dictionary = new Map([
  ['국립', '궁닙'],
  ['자장면', '짜장면'],
])

describe('브라우저 공통 한국어 발음사전', () => {
  beforeEach(() => resetPronunciationDictionaryForTest())
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('정확 조회 후 미적중 토큰의 조사 하나만 분리한다', () => {
    expect(applyKoreanPronunciationDictionary('국립 국립이 국립도', dictionary))
      .toBe('궁닙 궁닙이 궁닙도')
    expect(applyKoreanPronunciationDictionary('국립에서', dictionary)).toBe('궁닙에서')
    expect(applyKoreanPronunciationDictionary('자장면 자장면을 키친타올', dictionary))
      .toBe('짜장면 짜장면을 키친타올')
  })

  it('Python 전처리와 같은 조사 집합을 longest-first로 유지한다', () => {
    const expected = new Set([
      '으로부터', '에게서', '한테서', '으로써', '으로서', '부터', '까지', '처럼',
      '보다', '에게', '한테', '께서', '에서', '으로', '와', '과', '은', '는', '이', '가',
      '을', '를', '도', '만', '에', '의', '로',
    ])
    expect(new Set(pronunciationDictionaryContract.particles)).toEqual(expected)
    expect(pronunciationDictionaryContract.particles.map(value => value.length))
      .toEqual([...pronunciationDictionaryContract.particles].map(value => value.length).sort((a, b) => b - a))
  })

  it('서술·인용·연결 어미를 조사로 오인해 치환하지 않는다', () => {
    const riskyStem = new Map([['확인', '화긴'], ['설명', '설령']])
    expect(applyKoreanPronunciationDictionary(
      '확인하고 설명이라고 말하며 확인이다',
      riskyStem,
    )).toBe('확인하고 설명이라고 말하며 확인이다')
  })

  it('검토 대기 단어와 미등록 단어를 바꾸지 않는다', () => {
    expect(applyKoreanPronunciationDictionary('효과 신조어는 그대로', dictionary))
      .toBe('효과 신조어는 그대로')
  })

  it('긴 문장과 한글 영문 혼합 문장의 비한글 영역을 보존한다', () => {
    const longText = `${'국립 기관에서 자장면을 먹었습니다. '.repeat(30)}DTTS API와 OpenAI Test 2026!`
    const normalized = applyKoreanPronunciationDictionary(longText, dictionary)
    expect(normalized.match(/궁닙/g)).toHaveLength(30)
    expect(normalized.match(/짜장면을/g)).toHaveLength(30)
    expect(normalized).toContain('DTTS API와 OpenAI Test 2026!')
  })

  it('한 원문 토큰을 한 번만 바꿔 연쇄 치환하지 않는다', () => {
    const cascading = new Map([['가나다', '라마바'], ['라마바', '사아자']])
    expect(applyKoreanPronunciationDictionary('가나다 라마바', cascading)).toBe('라마바 사아자')
  })

  it('향후 사용자 사전이 로컬 사전보다 우선한다', () => {
    const userOverrides = new Map([['국립', '사용자발음']])
    expect(applyKoreanPronunciationDictionary('국립과 국립', dictionary, userOverrides))
      .toBe('사용자발음과 사용자발음')
  })

  it('compact payload를 한 번만 가져와 Map으로 캐시한다', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
      schema_version: 'dtts.pronunciation.compact.v1',
      entries: [...dictionary],
    })))
    vi.stubGlobal('fetch', fetchMock)

    await expect(loadPronunciationDictionary()).resolves.toEqual(dictionary)
    await expect(loadPronunciationDictionary()).resolves.toEqual(dictionary)
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(fetchMock).toHaveBeenCalledWith(pronunciationDictionaryContract.url, { cache: 'no-store' })
  })
})
