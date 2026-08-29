import { resolve } from 'node:path'

import { loadCompactPronunciationPayload } from '../utils/pronunciation'

export default defineEventHandler(async (event) => {
  const config = useRuntimeConfig(event)
  const dataDir = resolve(process.cwd(), config.pronunciationDataDir)
  const payload = await loadCompactPronunciationPayload(dataDir)

  // 브라우저 메모리에서 한 번만 캐시하며, 새로고침 뒤에는 갱신된 로컬 JSON을 읽습니다.
  setHeader(event, 'Cache-Control', 'no-store')
  return payload
})
