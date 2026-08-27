import type { VoiceEngine, VoiceTrainingSession } from '~~/shared/types/tts'

const terminalStatuses = new Set<VoiceTrainingSession['status']>(['ready', 'failed'])

export function findRestorableVoiceTrainingSession(sessions: VoiceTrainingSession[]): VoiceTrainingSession | null {
  return sessions.find(item => !terminalStatuses.has(item.status)) || null
}

export function preferredVoiceTrainingEngine(chatterboxInstalled: boolean): VoiceEngine {
  return chatterboxInstalled ? 'chatterbox-multilingual-v3' : 'gpt-sovits'
}

export function normalizeVoiceEngine(engine: VoiceEngine | null | undefined): VoiceEngine {
  return engine === 'chatterbox-multilingual-v3' ? engine : 'gpt-sovits'
}

export function voiceEngineLabel(engine: VoiceEngine | null | undefined): string {
  return normalizeVoiceEngine(engine) === 'chatterbox-multilingual-v3'
    ? 'Chatterbox Multilingual V3'
    : 'GPT-SoVITS V2Pro'
}
