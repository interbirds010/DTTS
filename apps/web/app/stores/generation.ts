import { defineStore } from 'pinia'

import type {
  ChatterboxInstallStatus,
  EngineStatus,
  GenerationMode,
  QuickVoiceId,
  VoiceSummary,
} from '~~/shared/types/tts'

const quickVoices: VoiceSummary[] = [
  ['supertonic-f1', '하나', '여성 기본 음성'],
  ['supertonic-f2', '두나', '여성 밝은 음성'],
  ['supertonic-f3', '세나', '여성 차분한 음성'],
  ['supertonic-f4', '라라', '여성 또렷한 음성'],
  ['supertonic-f5', '미나', '여성 부드러운 음성'],
  ['supertonic-m1', '준', '남성 기본 음성'],
  ['supertonic-m2', '도윤', '남성 밝은 음성'],
  ['supertonic-m3', '시우', '남성 차분한 음성'],
  ['supertonic-m4', '건우', '남성 또렷한 음성'],
  ['supertonic-m5', '현', '남성 부드러운 음성'],
].map(([voice_id, display_name, description]) => ({
  voice_id: voice_id!,
  display_name: display_name!,
  description: description!,
  language: 'ko',
  gender: voice_id!.includes('-f') ? 'female' : 'male',
  tags: ['빠른 생성', 'Supertonic 3'],
  configured_emotions: ['normal'],
  missing_emotions: ['happy', 'sad', 'angry'],
}))

function emptyEngineStatus(): EngineStatus {
  return {
    ready: false,
    engine_ready: false,
    prompts_ready: false,
    default_voice_id: '',
    available_voices: [],
  }
}

export const useGenerationStore = defineStore('generation', {
  state: () => ({
    mode: 'quick' as GenerationMode,
    engineStatus: emptyEngineStatus(),
    engineChecked: false,
    engineChecking: false,
    lastCheckedAt: null as number | null,
    chatterboxStatus: null as ChatterboxInstallStatus | null,
    chatterboxChecking: false,
    chatterboxInstallError: null as string | null,
    quickStatus: 'idle' as 'idle' | 'cached' | 'loading' | 'ready' | 'error',
    quickDownloaded: false,
    quickProgress: 0,
    quickProgressLabel: '',
    quickBackend: null as 'webgpu' | 'wasm' | null,
    quickError: null as string | null,
  }),

  getters: {
    engineReady: state => state.engineStatus.ready === true,
    modeLabel: state => state.mode === 'pc-high' ? 'PC 고품질' : '빠른 생성',
    quickVoices: () => quickVoices,
    canGenerate: state => state.mode === 'quick' || state.engineStatus.ready === true,
  },

  actions: {
    setMode(mode: GenerationMode) {
      this.mode = mode
      if (mode === 'quick' && this.quickDownloaded && this.quickStatus === 'cached') {
        void this.prepareQuickEngine().catch(() => undefined)
      }
    },

    restoreMode(value: unknown) {
      this.mode = value === 'pc-high' ? 'pc-high' : 'quick'
    },

    restoreQuickDownloaded(value: unknown) {
      this.quickDownloaded = value === true || value === 'true'
      if (this.quickDownloaded && this.quickStatus === 'idle') {
        this.quickStatus = 'cached'
        this.quickProgress = 100
        this.quickProgressLabel = '다운로드 완료'
      }
    },

    async prepareQuickEngine() {
      if (this.quickStatus === 'ready') return
      this.quickStatus = 'loading'
      this.quickError = null
      try {
        const { prepareQuickTts } = await import('../utils/quick-tts.client')
        this.quickBackend = await prepareQuickTts((progress) => {
          this.quickProgress = Math.round(progress.current / progress.total * 100)
          this.quickProgressLabel = progress.stage === 'model'
            ? `${this.quickDownloaded ? '캐시된 모델 불러오기' : '모델 다운로드'} ${progress.current}/${progress.total}`
            : '기본 목소리 준비'
        })
        this.quickProgress = 100
        this.quickProgressLabel = '빠른 생성 준비 완료'
        this.quickDownloaded = true
        this.quickStatus = 'ready'
      }
      catch (error) {
        this.quickStatus = 'error'
        this.quickError = error instanceof Error ? error.message : '빠른 음성 모델을 준비하지 못했습니다.'
        throw error
      }
    },

    async synthesizeQuick(text: string, speed: number, voiceId: QuickVoiceId): Promise<Blob> {
      await this.prepareQuickEngine()
      const { synthesizeQuickTts } = await import('../utils/quick-tts.client')
      const result = await synthesizeQuickTts(text, speed, voiceId, (progress) => {
        if (progress.stage !== 'synthesis') return
        this.quickProgress = Math.round(progress.current / progress.total * 100)
        this.quickProgressLabel = `빠른 음성 생성 ${progress.current}/${progress.total}`
      })
      this.quickBackend = result.backend
      this.quickProgress = 100
      this.quickProgressLabel = '빠른 생성 준비 완료'
      return result.audio
    },

    async checkEngine() {
      if (this.engineChecking) return
      this.engineChecking = true
      try {
        this.engineStatus = await $fetch<EngineStatus>('/api/engine-status')
      }
      catch {
        this.engineStatus = emptyEngineStatus()
      }
      finally {
        this.engineChecked = true
        this.engineChecking = false
        this.lastCheckedAt = Date.now()
      }
    },

    async checkChatterbox() {
      if (this.chatterboxChecking) return
      this.chatterboxChecking = true
      try {
        this.chatterboxStatus = await $fetch<ChatterboxInstallStatus>('/api/optional-engines/chatterbox')
        if (this.chatterboxStatus.state !== 'failed') this.chatterboxInstallError = null
      }
      catch (error) {
        this.chatterboxInstallError = error instanceof Error
          ? error.message
          : 'Chatterbox 설치 가능 여부를 확인하지 못했습니다.'
      }
      finally {
        this.chatterboxChecking = false
      }
    },

    async installChatterbox() {
      if (this.chatterboxStatus?.state === 'installing') return
      this.chatterboxInstallError = null
      try {
        this.chatterboxStatus = await $fetch<ChatterboxInstallStatus>('/api/optional-engines/chatterbox/install', {
          method: 'POST',
        })
      }
      catch (error) {
        const candidate = error as { data?: { detail?: string }, message?: string }
        this.chatterboxInstallError = candidate.data?.detail || candidate.message
          || 'Chatterbox 설치를 시작하지 못했습니다.'
        throw error
      }
    },
  },
})
