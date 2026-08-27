import { requestTts } from '~~/server/utils/ai'
import { parseRenderRequest } from '~~/server/utils/requests'
import { createStoredZip } from '~~/server/utils/zip'
import { adjustPcmWavVolume } from '~~/server/utils/wav'

function filename(text: string, index: number): string {
  const label = text
    .replace(/[<>:"/\\|?*\u0000-\u001F]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[.!?…]+$/g, '')
    .slice(0, 32) || `sentence-${index + 1}`
  return `${String(index + 1).padStart(2, '0')}-${label}.wav`
}

export default defineEventHandler(async (event) => {
  const request = parseRenderRequest(await readBody(event))
  const entries: Array<{ name: string, data: Buffer }> = []

  for (const [index, block] of request.blocks.entries()) {
    try {
      entries.push({
        name: filename(block.text, index),
        data: adjustPcmWavVolume(await requestTts(block), block.volume),
      })
    }
    catch (error) {
      throw createError({
        statusCode: 502,
        statusMessage: `${index + 1}번 문장 생성에 실패했습니다.`,
        cause: error,
      })
    }
  }

  const archive = createStoredZip(entries)
  setResponseHeaders(event, {
    'Content-Type': 'application/zip',
    'Cache-Control': 'no-store',
    'Content-Disposition': 'attachment; filename="dtts-sentences.zip"',
    'X-Sentence-Count': String(entries.length),
  })
  return send(event, archive)
})
