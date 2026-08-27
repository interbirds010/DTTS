import { randomUUID } from 'node:crypto'
import { mkdir, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'

import { requestTts } from '~~/server/utils/ai'
import { parseRenderRequest } from '~~/server/utils/requests'
import {
  adjustPcmWavVolume,
  mergePcmWavs,
} from '~~/server/utils/wav'

export default defineEventHandler(async (event) => {
  const request = parseRenderRequest(await readBody(event))
  const generated: Array<{ audio: Buffer, pauseMs: number }> = []

  for (const [index, block] of request.blocks.entries()) {
    try {
      generated.push({ audio: adjustPcmWavVolume(await requestTts(block), block.volume), pauseMs: block.pauseMs })
    }
    catch (error) {
      throw createError({
        statusCode: 502,
        statusMessage: `${index + 1}번 문장 생성에 실패했습니다.`,
        cause: error,
      })
    }
  }

  let merged: Buffer
  try {
    merged = mergePcmWavs(generated)
  }
  catch (error) {
    throw createError({ statusCode: 502, statusMessage: '문장 오디오 병합에 실패했습니다.', cause: error })
  }

  const config = useRuntimeConfig()
  const storageDir = resolve(process.cwd(), config.audioStorageDir)
  await mkdir(storageDir, { recursive: true })
  const audioId = `story-${Date.now()}-${randomUUID()}`
  await writeFile(resolve(storageDir, `${audioId}.wav`), merged)

  setResponseHeaders(event, {
    'Content-Type': 'audio/wav',
    'Cache-Control': 'no-store',
    'Content-Disposition': `attachment; filename="${audioId}.wav"`,
    'X-Audio-Id': audioId,
    'X-Sentence-Count': String(request.blocks.length),
  })
  return send(event, merged)
})
