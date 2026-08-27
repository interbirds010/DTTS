import { describe, expect, it } from 'vitest'

import type { VoiceTrainingSession } from '../shared/types/tts'
import {
  findRestorableVoiceTrainingSession,
  normalizeVoiceEngine,
  preferredVoiceTrainingEngine,
  voiceEngineLabel,
} from '../app/utils/voice-training'

function session(status: VoiceTrainingSession['status'], sessionId: string): VoiceTrainingSession {
  return {
    session_id: sessionId,
    display_name: '내 목소리',
    status,
    stage_label: '',
    progress: 0,
    clips: [],
    total_duration_seconds: 0,
    minimum_duration_seconds: 30,
    created_at: '2026-08-27T00:00:00Z',
    updated_at: '2026-08-27T00:00:00Z',
    voice_id: null,
    error: null,
    pronunciation_score: null,
    speaker_similarity: null,
    speaker_similarity_threshold: null,
    manual_review_required: false,
    review_warning: null,
  }
}

describe('voice training session restoration', () => {
  it('skips a failed session and restores the newest resumable session', () => {
    const resumable = session('recording', 'training-recording')

    expect(findRestorableVoiceTrainingSession([
      session('failed', 'training-failed'),
      resumable,
      session('ready', 'training-ready'),
    ])).toBe(resumable)
  })

  it('does not restore terminal sessions', () => {
    expect(findRestorableVoiceTrainingSession([
      session('failed', 'training-failed'),
      session('ready', 'training-ready'),
    ])).toBeNull()
  })

  it('restores an in-progress quality check', () => {
    const active = session('validating_model', 'training-active')

    expect(findRestorableVoiceTrainingSession([active])).toBe(active)
  })
})

describe('voice training engine selection', () => {
  it('uses Chatterbox only when its optional installation is complete', () => {
    expect(preferredVoiceTrainingEngine(true)).toBe('chatterbox-multilingual-v3')
    expect(preferredVoiceTrainingEngine(false)).toBe('gpt-sovits')
  })

  it('falls back old sessions and voices without an engine to GPT-SoVITS', () => {
    expect(normalizeVoiceEngine(undefined)).toBe('gpt-sovits')
    expect(voiceEngineLabel(undefined)).toBe('GPT-SoVITS V2Pro')
  })

  it('keeps the Chatterbox engine name visible', () => {
    expect(voiceEngineLabel('chatterbox-multilingual-v3')).toBe('Chatterbox Multilingual V3')
  })
})
