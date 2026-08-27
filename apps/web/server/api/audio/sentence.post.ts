import { parseSentenceRequest } from '~~/server/utils/requests'
import { requestTts } from '~~/server/utils/ai'
import { adjustPcmWavVolume, parsePcmWav } from '~~/server/utils/wav'

export default defineEventHandler(async (event) => {
  const sentence = parseSentenceRequest(await readBody(event))
  const audio = await requestTts(sentence)
  const previewAudio = adjustPcmWavVolume(audio, sentence.volume)
  try {
    parsePcmWav(previewAudio)
  }
  catch (error) {
    throw createError({ statusCode: 502, statusMessage: 'AI 서버가 잘못된 WAV를 반환했습니다.', cause: error })
  }

  setResponseHeaders(event, {
    'Content-Type': 'audio/wav',
    'Cache-Control': 'no-store',
    'Content-Disposition': 'inline; filename="sentence.wav"',
  })
  return send(event, previewAudio)
})
