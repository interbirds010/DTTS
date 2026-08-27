export default defineEventHandler(async (event) => {
  const sessionId = getRouterParam(event, 'sessionId')
  const config = useRuntimeConfig(event)
  try {
    const audio = await $fetch<ArrayBuffer>(
      `${config.aiServerUrl}/api/voice-training/sessions/${encodeURIComponent(sessionId || '')}/validation-audio`,
      { responseType: 'arrayBuffer', timeout: 30_000 },
    )
    setResponseHeaders(event, {
      'Content-Type': 'audio/wav',
      'Cache-Control': 'no-store',
      'Content-Disposition': 'inline; filename="voice-validation.wav"',
    })
    return send(event, Buffer.from(audio))
  }
  catch (error: any) {
    throw createError({ statusCode: 502, statusMessage: error?.data?.detail || '시험 음성을 불러오지 못했습니다.', cause: error })
  }
})
