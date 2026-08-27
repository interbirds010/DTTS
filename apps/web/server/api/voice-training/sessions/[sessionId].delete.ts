export default defineEventHandler(async (event): Promise<void> => {
  const sessionId = getRouterParam(event, 'sessionId')
  const config = useRuntimeConfig(event)
  await $fetch(`${config.aiServerUrl}/api/voice-training/sessions/${encodeURIComponent(sessionId || '')}`, { method: 'DELETE', timeout: 30_000 })
})
