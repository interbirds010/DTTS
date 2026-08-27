import type { QuickVoiceId } from '~~/shared/types/tts'

import {
  loadTextToSpeech,
  loadVoiceStyle,
  writeWavFile,
} from './supertonic.js'

const MODEL_REVISION = '3cadd1ee6394adea1bd021217a0e650ede09a323'
const MODEL_BASE_URL = `https://huggingface.co/Supertone/supertonic-3/resolve/${MODEL_REVISION}/onnx`
const VOICE_BASE_URL = `https://huggingface.co/Supertone/supertonic-3/resolve/${MODEL_REVISION}/voice_styles`

type SupertonicTts = {
  sampleRate: number
  call: (
    text: string,
    lang: string,
    style: unknown,
    totalStep: number,
    speed: number,
    silenceDuration: number,
    progressCallback?: (step: number, total: number) => void,
  ) => Promise<{ wav: number[], duration: number[] }>
}

export interface QuickTtsProgress {
  stage: 'model' | 'voice' | 'synthesis'
  current: number
  total: number
  label: string
}

export interface QuickTtsResult {
  audio: Blob
  backend: 'webgpu' | 'wasm'
}

let tts: SupertonicTts | null = null
let backend: 'webgpu' | 'wasm' = 'wasm'
let initialization: Promise<void> | null = null
const voiceStyles = new Map<QuickVoiceId, unknown>()

function voiceFilename(voiceId: QuickVoiceId): string {
  return voiceId.replace('supertonic-', '').toUpperCase()
}

async function initialize(onProgress?: (progress: QuickTtsProgress) => void) {
  if (tts) return
  if (initialization) return initialization

  initialization = (async () => {
    const loadWith = async (provider: 'webgpu' | 'wasm') => {
      const load = loadTextToSpeech as unknown as (
        path: string,
        options: Record<string, unknown>,
        progress: (modelName: string, current: number, total: number) => void,
      ) => Promise<{ textToSpeech: unknown }>
      const result = await load(MODEL_BASE_URL, {
        executionProviders: [provider],
        graphOptimizationLevel: 'all',
      }, (modelName: string, current: number, total: number) => {
        onProgress?.({ stage: 'model', current, total, label: modelName })
      })
      tts = result.textToSpeech as SupertonicTts
      backend = provider
    }

    if ('gpu' in navigator) {
      try {
        await loadWith('webgpu')
        return
      }
      catch (error) {
        console.warn('WebGPU 빠른 생성 초기화에 실패해 WebAssembly로 전환합니다.', error)
        tts = null
      }
    }
    await loadWith('wasm')
  })().catch((error) => {
    initialization = null
    tts = null
    throw error
  })

  return initialization
}

async function getVoiceStyle(voiceId: QuickVoiceId, onProgress?: (progress: QuickTtsProgress) => void) {
  const cached = voiceStyles.get(voiceId)
  if (cached) return cached
  onProgress?.({ stage: 'voice', current: 1, total: 1, label: voiceFilename(voiceId) })
  const style = await loadVoiceStyle([`${VOICE_BASE_URL}/${voiceFilename(voiceId)}.json`])
  voiceStyles.set(voiceId, style)
  return style
}

export async function prepareQuickTts(onProgress?: (progress: QuickTtsProgress) => void): Promise<'webgpu' | 'wasm'> {
  await initialize(onProgress)
  await getVoiceStyle('supertonic-f1', onProgress)
  return backend
}

export async function synthesizeQuickTts(
  text: string,
  speed: number,
  voiceId: QuickVoiceId,
  onProgress?: (progress: QuickTtsProgress) => void,
): Promise<QuickTtsResult> {
  await initialize(onProgress)
  const style = await getVoiceStyle(voiceId, onProgress)
  if (!tts) throw new Error('빠른 음성 모델을 초기화하지 못했습니다.')

  const totalSteps = 5
  const result = await tts.call(text, 'ko', style, totalSteps, speed, 0.2, (step, total) => {
    onProgress?.({ stage: 'synthesis', current: step, total, label: '음성 생성' })
  })
  const wavLength = Math.floor(tts.sampleRate * result.duration[0]!)
  const wavBuffer = writeWavFile(result.wav.slice(0, wavLength), tts.sampleRate)
  return {
    audio: new Blob([wavBuffer], { type: 'audio/wav' }),
    backend,
  }
}
