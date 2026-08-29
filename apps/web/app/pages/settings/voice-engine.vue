<script setup lang="ts">
import {
  PhArrowLeft,
  PhBrowser,
  PhCheck,
  PhCheckCircle,
  PhCloudSlash,
  PhCpu,
  PhDesktopTower,
  PhDownloadSimple,
  PhInfo,
  PhLightning,
  PhMicrophone,
  PhPencilSimple,
  PhSpinnerGap,
  PhStop,
  PhTrash,
  PhUploadSimple,
  PhX,
} from '@phosphor-icons/vue'

import type { CustomVoiceResult, GenerationMode, VoiceEngine } from '~~/shared/types/tts'
import { encodeMonoPcm16Wav, levelSpeechVolume, mergePcmChunks } from '~/utils/pcm-wav'
import { preferredVoiceTrainingEngine, voiceEngineLabel } from '~/utils/voice-training'
import { normalizeVoiceDisplayName } from '~~/shared/utils/voice'

const generation = useGenerationStore()
const editor = useEditorStore()
const defaultRecordingScript = '안녕하세요. 오늘은 편안한 목소리로 새로운 이야기를 천천히 시작해 보겠습니다.'
const maxRecordingSeconds = 9.8
let statusTimer: ReturnType<typeof setInterval> | undefined
const displayName = ref('')
const recordingPromptText = ref(defaultRecordingScript)
const uploadPromptText = ref('')
const selectedFile = ref<File | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const consentConfirmed = ref(false)
const registering = ref(false)
const registrationError = ref<string | null>(null)
const registrationSuccess = ref<string | null>(null)
const deletingVoiceId = ref<string | null>(null)
const editingVoiceId = ref<string | null>(null)
const editingVoiceName = ref('')
const renamingVoiceId = ref<string | null>(null)
const voiceListError = ref<string | null>(null)
const voiceListMessage = ref<string | null>(null)
const chatterboxActionError = ref<string | null>(null)
const recording = ref(false)
const recordingDuration = ref(0)
const audioPreviewUrl = ref<string | null>(null)
const audioInputMode = ref<'record' | 'upload'>('record')
const registrationPanel = ref<'training' | 'quick'>('training')
let recordingStream: MediaStream | null = null
let recordingContext: AudioContext | null = null
let recordingSource: MediaStreamAudioSourceNode | null = null
let recordingProcessor: ScriptProcessorNode | null = null
let recordingChunks: Float32Array[] = []
let recordedSampleCount = 0

const customVoices = computed(() => editor.voices.filter(voice => voice.is_custom))
const trainingEngine = computed<VoiceEngine>(() => preferredVoiceTrainingEngine(generation.chatterboxStatus?.installed === true))
const promptText = computed({
  get: () => audioInputMode.value === 'record' ? recordingPromptText.value : uploadPromptText.value,
  set: (value: string) => {
    if (audioInputMode.value === 'record') recordingPromptText.value = value
    else uploadPromptText.value = value
  },
})

function requestErrorMessage(error: unknown): string {
  if (!error || typeof error !== 'object') return '요청을 처리하지 못했습니다.'
  const candidate = error as {
    data?: { statusMessage?: string, message?: string }
    message?: string
  }
  return candidate.data?.statusMessage || candidate.data?.message || candidate.message
    || '요청을 처리하지 못했습니다.'
}

function selectAudio(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0] || null
  setSelectedAudio(file)
  recordingDuration.value = 0
  registrationError.value = null
  registrationSuccess.value = null
}

function setSelectedAudio(file: File | null) {
  if (audioPreviewUrl.value) URL.revokeObjectURL(audioPreviewUrl.value)
  selectedFile.value = file
  audioPreviewUrl.value = file ? URL.createObjectURL(file) : null
}

function selectAudioInputMode(mode: 'record' | 'upload') {
  if (audioInputMode.value === mode) return
  finishRecording(false)
  setSelectedAudio(null)
  recordingDuration.value = 0
  registrationError.value = null
  registrationSuccess.value = null
  if (fileInput.value) fileInput.value.value = ''
  audioInputMode.value = mode
}

function finishRecording(save: boolean) {
  if (!recording.value && !recordingContext && !recordingStream) return
  const sampleRate = recordingContext?.sampleRate || 48_000
  const samples = mergePcmChunks(recordingChunks)

  recordingProcessor?.disconnect()
  recordingSource?.disconnect()
  recordingProcessor = null
  recordingSource = null
  recordingStream?.getTracks().forEach(track => track.stop())
  recordingStream = null
  void recordingContext?.close()
  recordingContext = null
  recording.value = false

  if (save && samples.length) {
    const limitedSamples = samples.subarray(0, Math.floor(sampleRate * maxRecordingSeconds))
    const wav = encodeMonoPcm16Wav(levelSpeechVolume(limitedSamples, sampleRate), sampleRate)
    setSelectedAudio(new File([wav], `voice-recording-${Date.now()}.wav`, { type: 'audio/wav' }))
    if (fileInput.value) fileInput.value.value = ''
    registrationError.value = recordingDuration.value < 3
      ? '녹음이 너무 짧습니다. 3초 이상 녹음해 주세요.'
      : null
  }
  recordingChunks = []
  recordedSampleCount = 0
}

function stopRecording() {
  finishRecording(true)
}

async function startRecording() {
  registrationError.value = null
  registrationSuccess.value = null
  if (!navigator.mediaDevices?.getUserMedia) {
    registrationError.value = '이 브라우저에서는 마이크 녹음을 지원하지 않습니다.'
    return
  }

  finishRecording(false)
  setSelectedAudio(null)
  recordingDuration.value = 0
  recordingChunks = []
  recordedSampleCount = 0
  try {
    recordingStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: false,
        noiseSuppression: false,
        autoGainControl: false,
      },
    })
    recordingContext = new AudioContext({ sampleRate: 48_000 })
    await recordingContext.resume()
    recordingSource = recordingContext.createMediaStreamSource(recordingStream)
    recordingProcessor = recordingContext.createScriptProcessor(4096, 1, 1)
    recordingProcessor.onaudioprocess = (event) => {
      if (!recording.value || !recordingContext) return
      const samples = new Float32Array(event.inputBuffer.getChannelData(0))
      recordingChunks.push(samples)
      recordedSampleCount += samples.length
      recordingDuration.value = Math.min(maxRecordingSeconds, recordedSampleCount / recordingContext.sampleRate)
      if (recordingDuration.value >= maxRecordingSeconds) stopRecording()
    }
    recordingSource.connect(recordingProcessor)
    recordingProcessor.connect(recordingContext.destination)
    recording.value = true
  }
  catch (error) {
    finishRecording(false)
    const name = error instanceof DOMException ? error.name : ''
    registrationError.value = name === 'NotAllowedError'
      ? '마이크 권한이 거부되었습니다. 브라우저 주소창에서 권한을 허용해 주세요.'
      : '마이크를 시작하지 못했습니다. 연결 상태와 브라우저 권한을 확인해 주세요.'
  }
}

async function registerVoice() {
  registrationError.value = null
  registrationSuccess.value = null
  if (!selectedFile.value) {
    registrationError.value = 'WAV 음성 파일을 선택해 주세요.'
    return
  }

  registering.value = true
  const form = new FormData()
  form.append('displayName', displayName.value)
  form.append('promptText', promptText.value)
  form.append('consentConfirmed', String(consentConfirmed.value))
  form.append('audio', selectedFile.value)
  try {
    const result = await $fetch<CustomVoiceResult>('/api/voices/custom', {
      method: 'POST',
      body: form,
    })
    await editor.loadVoices()
    registrationSuccess.value = `${result.voice.display_name} 목소리를 등록했습니다. (${result.duration_seconds.toFixed(1)}초)`
    displayName.value = ''
    recordingPromptText.value = defaultRecordingScript
    uploadPromptText.value = ''
    setSelectedAudio(null)
    consentConfirmed.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
  catch (error) {
    registrationError.value = requestErrorMessage(error)
  }
  finally {
    registering.value = false
  }
}

async function deleteVoice(voiceId: string, voiceName: string) {
  if (!window.confirm(`'${voiceName}' 목소리를 삭제할까요?`)) return
  deletingVoiceId.value = voiceId
  registrationError.value = null
  registrationSuccess.value = null
  try {
    await $fetch(`/api/voices/custom/${voiceId}`, { method: 'DELETE' })
    await editor.loadVoices()
    registrationSuccess.value = `${voiceName} 목소리를 삭제했습니다.`
  }
  catch (error) {
    registrationError.value = requestErrorMessage(error)
  }
  finally {
    deletingVoiceId.value = null
  }
}

function beginVoiceRename(voiceId: string, displayName: string) {
  editingVoiceId.value = voiceId
  editingVoiceName.value = displayName
  voiceListError.value = null
  voiceListMessage.value = null
}

function cancelVoiceRename() {
  editingVoiceId.value = null
  editingVoiceName.value = ''
}

async function renameVoice(voiceId: string) {
  voiceListError.value = null
  voiceListMessage.value = null
  let displayName: string
  try {
    displayName = normalizeVoiceDisplayName(editingVoiceName.value)
  }
  catch (error) {
    voiceListError.value = error instanceof Error ? error.message : '목소리 이름이 올바르지 않습니다.'
    return
  }
  renamingVoiceId.value = voiceId
  try {
    await $fetch(`/api/voices/custom/${encodeURIComponent(voiceId)}`, {
      method: 'PATCH',
      body: { display_name: displayName },
    })
    await editor.loadVoices()
    voiceListMessage.value = `${displayName}(으)로 이름을 변경했습니다.`
    cancelVoiceRename()
  }
  catch (error) {
    voiceListError.value = requestErrorMessage(error)
  }
  finally {
    renamingVoiceId.value = null
  }
}

function selectMode(mode: GenerationMode) {
  generation.setMode(mode)
  editor.normalizeEmotionsForMode(mode)
}

function formatGigabytes(value: number | null | undefined): string {
  return value == null ? '확인 불가' : `${value.toFixed(1)}GB`
}

async function installChatterbox() {
  chatterboxActionError.value = null
  try {
    await generation.installChatterbox()
  }
  catch (error) {
    chatterboxActionError.value = requestErrorMessage(error)
  }
}

async function prepareQuickModel() {
  try {
    await generation.prepareQuickEngine()
  }
  catch {
    // 오류 내용은 스토어 상태를 통해 바로 화면에 표시됩니다.
  }
}

const lastCheckedLabel = computed(() => {
  if (!generation.lastCheckedAt) return '아직 확인하지 않음'
  return new Intl.DateTimeFormat('ko-KR', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  }).format(generation.lastCheckedAt)
})

onMounted(() => {
  generation.checkEngine()
  generation.checkChatterbox()
  editor.loadVoices()
  statusTimer = setInterval(() => {
    generation.checkEngine()
    generation.checkChatterbox()
  }, 10_000)
})

onBeforeUnmount(() => {
  if (statusTimer) clearInterval(statusTimer)
  finishRecording(false)
  if (audioPreviewUrl.value) URL.revokeObjectURL(audioPreviewUrl.value)
})
</script>

<template>
  <div class="min-h-[100dvh] bg-canvas px-4 py-6 sm:px-6 sm:py-10">
    <main class="mx-auto max-w-4xl">
      <NuxtLink
        to="/"
        class="inline-flex h-10 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 text-sm font-bold text-slate-600 transition hover:border-studio/35 hover:text-studio active:scale-[0.98]"
      >
        <PhArrowLeft :size="18" weight="bold" />
        편집기로 돌아가기
      </NuxtLink>

      <header class="mt-8 max-w-2xl">
        <h1 class="text-3xl font-black tracking-tight text-ink sm:text-4xl">음성 생성 설정</h1>
        <p class="mt-3 text-sm leading-6 font-medium text-slate-600 sm:text-base">
          평소에는 빠른 생성을 사용하고, 더 자연스러운 감정과 음질이 필요할 때 PC 고품질을 선택하세요.
        </p>
      </header>

      <SettingsNav />

      <section class="mt-8" aria-labelledby="generation-mode-title">
        <h2 id="generation-mode-title" class="text-base font-black text-ink">기본 생성 방식</h2>
        <div class="mt-3 grid gap-3 md:grid-cols-2">
          <button
            type="button"
            class="relative min-h-48 rounded-2xl border bg-white p-5 text-left transition active:scale-[0.99]"
            :class="generation.mode === 'quick'
              ? 'border-studio shadow-[0_12px_32px_rgba(49,95,214,0.12)] ring-3 ring-blue-100'
              : 'border-slate-200 hover:border-studio/35'"
            :aria-pressed="generation.mode === 'quick'"
            @click="selectMode('quick')"
          >
            <span class="flex size-11 items-center justify-center rounded-xl bg-blue-50 text-studio">
              <PhLightning :size="24" weight="fill" />
            </span>
            <span class="mt-5 block text-lg font-black text-ink">빠른 생성</span>
            <span class="mt-1.5 block text-sm leading-6 font-medium text-slate-500">
              별도 설치 없이 브라우저에서 직접 생성합니다. 최초 사용 시 경량 모델을 자동으로 준비합니다.
            </span>
            <span
              v-if="generation.mode === 'quick'"
              class="absolute right-4 top-4 flex size-7 items-center justify-center rounded-lg bg-studio text-white"
              aria-label="선택됨"
            >
              <PhCheck :size="17" weight="bold" />
            </span>
          </button>

          <button
            type="button"
            class="relative min-h-48 rounded-2xl border bg-white p-5 text-left transition active:scale-[0.99]"
            :class="generation.mode === 'pc-high'
              ? 'border-studio shadow-[0_12px_32px_rgba(49,95,214,0.12)] ring-3 ring-blue-100'
              : 'border-slate-200 hover:border-studio/35'"
            :aria-pressed="generation.mode === 'pc-high'"
            @click="selectMode('pc-high')"
          >
            <span class="flex size-11 items-center justify-center rounded-xl bg-blue-50 text-studio">
              <PhCpu :size="25" weight="duotone" />
            </span>
            <span class="mt-5 block text-lg font-black text-ink">PC 고품질</span>
            <span class="mt-1.5 block text-sm leading-6 font-medium text-slate-500">
              로컬 TTS 엔진과 PC GPU를 사용합니다. 음성 파일은 웹서버에 영구 저장하지 않습니다.
            </span>
            <span
              v-if="generation.mode === 'pc-high'"
              class="absolute right-4 top-4 flex size-7 items-center justify-center rounded-lg bg-studio text-white"
              aria-label="선택됨"
            >
              <PhCheck :size="17" weight="bold" />
            </span>
          </button>
        </div>
      </section>

      <section class="mt-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-[0_10px_30px_rgba(52,66,96,0.06)] sm:p-6" aria-labelledby="quick-engine-title">
        <div class="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div class="flex min-w-0 gap-3">
            <span class="flex size-11 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-studio">
              <PhBrowser :size="24" weight="duotone" />
            </span>
            <div>
              <h2 id="quick-engine-title" class="text-base font-black text-ink">브라우저 빠른 모델</h2>
              <p class="mt-1 text-sm font-bold" :class="generation.quickStatus === 'error' ? 'text-red-700' : 'text-slate-600'">
                {{ generation.quickStatus === 'ready'
                  ? `준비 완료, ${generation.quickBackend === 'webgpu' ? 'WebGPU' : 'WebAssembly'} 사용 중`
                  : generation.quickStatus === 'loading'
                    ? generation.quickProgressLabel
                    : generation.quickStatus === 'cached'
                      ? '다운로드 완료, 첫 재생이나 생성 시 캐시에서 불러옵니다.'
                    : generation.quickStatus === 'error'
                      ? generation.quickError
                      : '첫 생성 시 자동으로 준비됩니다.' }}
              </p>
              <p class="mt-1 text-xs leading-5 font-medium text-slate-400">
                Supertonic 3 모델은 브라우저 캐시에 저장되며 음성 생성 문장은 서버로 전송되지 않습니다.
              </p>
              <p class="mt-2 flex items-start gap-1.5 text-xs leading-5 font-semibold text-amber-700">
                <PhInfo :size="15" weight="bold" class="mt-0.5 shrink-0" />
                페이지 접속 또는 새로고침 후 빠른 생성 준비 과정에서 잠시 지연될 수 있습니다.
              </p>
            </div>
          </div>

          <button
            type="button"
            class="flex h-10 shrink-0 items-center justify-center gap-2 rounded-xl border border-blue-200 bg-blue-50 px-4 text-sm font-black text-studio transition hover:border-studio/40 hover:bg-blue-100 active:scale-[0.98] disabled:cursor-wait disabled:opacity-60"
            :disabled="generation.quickStatus === 'loading' || generation.quickStatus === 'ready' || generation.quickStatus === 'cached'"
            @click="prepareQuickModel"
          >
            <PhSpinnerGap v-if="generation.quickStatus === 'loading'" :size="18" weight="bold" class="animate-spin" />
            <PhDownloadSimple v-else :size="18" weight="bold" />
            {{ generation.quickStatus === 'ready'
              ? '준비 완료'
              : generation.quickStatus === 'loading'
                ? generation.quickDownloaded ? '캐시에서 불러오는 중' : '다운로드 중'
              : generation.quickStatus === 'cached'
                ? '다운로드 완료'
                : generation.quickStatus === 'error'
                  ? '다시 다운로드'
                  : '빠른 모델 다운로드' }}
          </button>
        </div>

        <div v-if="generation.quickStatus === 'loading'" class="mt-5" role="status">
          <div class="h-2 overflow-hidden rounded-full bg-slate-100">
            <div class="h-full rounded-full bg-studio transition-[width]" :style="{ width: `${generation.quickProgress}%` }" />
          </div>
          <p class="mt-2 text-xs font-bold text-slate-500">{{ generation.quickProgress }}%</p>
        </div>

        <p class="mt-5 border-t border-slate-100 pt-4 text-xs leading-5 font-medium text-amber-700">
          빠른 생성은 DTTS 오리지널 8개 목소리와 일반, 기쁨, 슬픔, 화남 감정을 제공합니다.
          더 높은 음질이나 개인 목소리가 필요할 때 PC 고품질을 사용하세요.
        </p>
      </section>

      <section class="mt-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-[0_10px_30px_rgba(52,66,96,0.06)] sm:p-6" aria-labelledby="pc-engine-title">
        <div class="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div class="flex min-w-0 gap-3">
            <span
              class="flex size-11 shrink-0 items-center justify-center rounded-xl"
              :class="generation.engineReady ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-500'"
            >
              <PhCheckCircle v-if="generation.engineReady" :size="24" weight="fill" />
              <PhCloudSlash v-else :size="24" />
            </span>
            <div>
              <h2 id="pc-engine-title" class="text-base font-black text-ink">이 PC의 로컬 엔진</h2>
              <p class="mt-1 text-sm font-bold" :class="generation.engineReady ? 'text-emerald-700' : 'text-slate-500'">
                {{ !generation.engineChecked ? '연결을 확인하고 있습니다.' : generation.engineReady ? '온라인, 고품질 생성 가능' : '오프라인 또는 설치되지 않음' }}
              </p>
              <p class="mt-1 text-xs font-medium text-slate-400">마지막 확인 {{ lastCheckedLabel }}</p>
            </div>
          </div>

          <button
            type="button"
            class="flex h-10 shrink-0 items-center justify-center gap-2 rounded-xl border border-slate-300 bg-white px-4 text-sm font-black text-slate-700 transition hover:border-studio/40 hover:text-studio active:scale-[0.98] disabled:cursor-wait disabled:text-slate-400"
            :disabled="generation.engineChecking"
            @click="generation.checkEngine()"
          >
            <PhSpinnerGap v-if="generation.engineChecking" :size="18" weight="bold" class="animate-spin" />
            <PhDesktopTower v-else :size="18" weight="duotone" />
            다시 확인
          </button>
        </div>

        <div v-if="!generation.engineReady && generation.engineChecked" class="mt-5 border-t border-slate-100 pt-5">
          <p class="text-sm leading-6 font-medium text-slate-600">
            PC 고품질 생성을 사용하려면 Windows용 로컬 엔진이 필요합니다. 설치 후에는 웹사이트가 자동으로 연결 상태를 확인합니다.
          </p>
          <button
            type="button"
            class="mt-4 flex h-11 items-center gap-2 rounded-xl bg-slate-200 px-5 text-sm font-black text-slate-500"
            disabled
            aria-describedby="installer-note"
          >
            <PhDownloadSimple :size="19" weight="bold" />
            Windows 엔진 준비 중
          </button>
          <p id="installer-note" class="mt-2 text-xs font-medium text-slate-400">
            설치 패키지가 연결되면 이 버튼이 다운로드 버튼으로 활성화됩니다.
          </p>
        </div>
      </section>

      <section class="mt-8 rounded-2xl border border-violet-200 bg-white p-5 shadow-[0_10px_30px_rgba(52,66,96,0.06)] sm:p-6" aria-labelledby="chatterbox-engine-title">
        <div class="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div class="flex min-w-0 gap-3">
            <span
              class="flex size-11 shrink-0 items-center justify-center rounded-xl"
              :class="generation.chatterboxStatus?.installed ? 'bg-emerald-50 text-emerald-700' : 'bg-violet-50 text-violet-700'"
            >
              <PhCheckCircle v-if="generation.chatterboxStatus?.installed" :size="24" weight="fill" />
              <PhCpu v-else :size="24" weight="duotone" />
            </span>
            <div>
              <div class="flex flex-wrap items-center gap-2">
                <h2 id="chatterbox-engine-title" class="text-base font-black text-ink">내 목소리 강화 모델</h2>
                <span class="rounded-md bg-violet-50 px-2 py-0.5 text-[11px] font-black text-violet-700">선택 설치</span>
              </div>
              <p class="mt-1 text-sm font-bold" :class="generation.chatterboxStatus?.installed ? 'text-emerald-700' : 'text-slate-600'">
                {{ generation.chatterboxStatus?.stage_label || '이 PC에 설치할 수 있는지 확인하고 있습니다.' }}
              </p>
              <p class="mt-1 text-xs leading-5 font-medium text-slate-400">
                Chatterbox Multilingual V3는 개인 목소리를 더 비슷하게 표현하지만, 큰 모델이라 조건을 충족하는 PC에만 설치합니다.
              </p>
            </div>
          </div>

          <button
            type="button"
            class="flex h-10 shrink-0 items-center justify-center gap-2 rounded-xl px-4 text-sm font-black transition active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
            :class="generation.chatterboxStatus?.installable
              ? 'bg-violet-600 text-white hover:bg-violet-700'
              : 'border border-slate-200 bg-slate-50 text-slate-500'"
            :disabled="!generation.chatterboxStatus?.installable || generation.chatterboxChecking"
            @click="installChatterbox"
          >
            <PhSpinnerGap v-if="generation.chatterboxStatus?.state === 'installing' || generation.chatterboxChecking" :size="18" weight="bold" class="animate-spin" />
            <PhCheck v-else-if="generation.chatterboxStatus?.installed" :size="18" weight="bold" />
            <PhDownloadSimple v-else :size="18" weight="bold" />
            {{ generation.chatterboxStatus?.installed
              ? '설치 완료'
              : generation.chatterboxStatus?.state === 'installing'
                ? '설치 중'
                : generation.chatterboxStatus?.state === 'blocked'
                  ? '설치 조건 미충족'
                  : generation.chatterboxStatus?.state === 'failed'
                    ? '다시 설치'
                    : '선택 설치' }}
          </button>
        </div>

        <div v-if="generation.chatterboxStatus" class="mt-5 grid gap-3 border-t border-slate-100 pt-5 sm:grid-cols-2">
          <div class="rounded-xl bg-slate-50 px-4 py-3">
            <p class="text-xs font-bold text-slate-400">저장 공간</p>
            <p class="mt-1 text-sm font-black text-slate-700">
              여유 {{ formatGigabytes(generation.chatterboxStatus.free_disk_gb) }} · 설치 전 최소 {{ formatGigabytes(generation.chatterboxStatus.required_free_disk_gb) }}
            </p>
          </div>
          <div class="rounded-xl bg-slate-50 px-4 py-3">
            <p class="text-xs font-bold text-slate-400">그래픽카드</p>
            <p class="mt-1 text-sm font-black text-slate-700">
              {{ generation.chatterboxStatus.gpu_name || 'NVIDIA GPU를 찾지 못함' }} · {{ formatGigabytes(generation.chatterboxStatus.gpu_vram_gb) }} VRAM
            </p>
          </div>
        </div>

        <div v-if="generation.chatterboxStatus?.state === 'installing'" class="mt-4" role="status">
          <div class="h-2 overflow-hidden rounded-full bg-violet-100">
            <div class="h-full rounded-full bg-violet-600 transition-[width]" :style="{ width: `${generation.chatterboxStatus.progress}%` }" />
          </div>
          <p class="mt-2 text-xs font-bold text-violet-700">{{ generation.chatterboxStatus.progress }}%</p>
        </div>

        <ul v-if="generation.chatterboxStatus?.blockers.length" class="mt-4 grid gap-1.5 rounded-xl bg-amber-50 px-4 py-3 text-xs leading-5 font-semibold text-amber-800">
          <li v-for="blocker in generation.chatterboxStatus.blockers" :key="blocker" class="flex items-start gap-2">
            <PhInfo :size="15" weight="bold" class="mt-0.5 shrink-0" />
            {{ blocker }}
          </li>
        </ul>

        <p v-if="chatterboxActionError || generation.chatterboxInstallError || generation.chatterboxStatus?.error" role="alert" class="mt-4 rounded-xl bg-red-50 px-4 py-3 text-sm font-bold text-red-700">
          {{ chatterboxActionError || generation.chatterboxInstallError || generation.chatterboxStatus?.error }}
        </p>

        <p class="mt-4 text-xs leading-5 font-medium text-amber-700">
          예상 다운로드는 약 {{ formatGigabytes(generation.chatterboxStatus?.estimated_download_gb) }}입니다. 6GB급 GPU에서는 기존 GPT-SoVITS와 동시에 실행하지 않고 사용할 때 엔진을 전환합니다.
        </p>
      </section>

      <section class="mt-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-[0_10px_30px_rgba(52,66,96,0.06)] sm:p-6" aria-labelledby="custom-voice-title">
        <div class="flex gap-3">
          <span class="flex size-11 shrink-0 items-center justify-center rounded-xl bg-violet-50 text-violet-700">
            <PhMicrophone :size="24" weight="duotone" />
          </span>
          <div>
            <h2 id="custom-voice-title" class="text-base font-black text-ink">내 목소리 등록</h2>
            <p class="mt-1 text-sm leading-6 font-medium text-slate-600">
              약 30초를 안내에 맞춰 녹음하면 좋은 구간을 골라 학습 대기 없이 안전하게 등록합니다.
            </p>
          </div>
        </div>

        <div class="mt-6 grid gap-3">
          <button
            type="button"
            class="flex min-h-12 w-full items-center justify-between gap-3 rounded-xl border px-4 text-left text-sm font-black transition"
            :class="registrationPanel === 'training' ? 'border-blue-300 bg-blue-50 text-studio' : 'border-slate-200 bg-slate-50 text-slate-600 hover:border-blue-200'"
            :aria-expanded="registrationPanel === 'training'"
            @click="registrationPanel = 'training'"
          >
            <span>30초 안내 녹음으로 등록 (권장)</span>
            <span class="text-lg leading-none">{{ registrationPanel === 'training' ? '−' : '+' }}</span>
          </button>
          <PersonalVoiceTraining v-if="registrationPanel === 'training'" :engine="trainingEngine" class="!mt-0" />

          <button
            type="button"
            class="flex min-h-12 w-full items-center justify-between gap-3 rounded-xl border px-4 text-left text-sm font-black transition"
            :class="registrationPanel === 'quick' ? 'border-blue-300 bg-blue-50 text-studio' : 'border-slate-200 bg-slate-50 text-slate-600 hover:border-blue-200'"
            :aria-expanded="registrationPanel === 'quick'"
            @click="registrationPanel = 'quick'"
          >
            <span>짧은 단일 WAV로 등록 (고급)</span>
            <span class="text-lg leading-none">{{ registrationPanel === 'quick' ? '−' : '+' }}</span>
          </button>
        </div>

        <form v-if="registrationPanel === 'quick'" class="mt-3 grid gap-5 rounded-xl border border-slate-200 bg-slate-50 p-4" @submit.prevent="registerVoice">
          <label class="grid gap-2 text-sm font-black text-slate-700">
            목소리 이름
            <input
              v-model.trim="displayName"
              type="text"
              maxlength="30"
              required
              placeholder="예: 내 목소리"
              class="h-11 rounded-xl border border-slate-300 px-3 font-medium outline-none transition placeholder:text-slate-400 focus:border-studio focus:ring-3 focus:ring-blue-100"
            >
          </label>

          <div class="grid gap-3 text-sm font-black text-slate-700">
            <span>음성 입력 방법</span>
            <div class="grid grid-cols-2 rounded-xl bg-slate-100 p-1" role="tablist" aria-label="음성 입력 방법">
              <button
                type="button"
                role="tab"
                class="flex h-10 items-center justify-center gap-2 rounded-lg text-sm font-black transition"
                :class="audioInputMode === 'record' ? 'bg-white text-studio shadow-sm' : 'text-slate-500 hover:text-slate-700'"
                :aria-selected="audioInputMode === 'record'"
                @click="selectAudioInputMode('record')"
              >
                <PhMicrophone :size="17" weight="bold" />
                직접 녹음
              </button>
              <button
                type="button"
                role="tab"
                class="flex h-10 items-center justify-center gap-2 rounded-lg text-sm font-black transition"
                :class="audioInputMode === 'upload' ? 'bg-white text-studio shadow-sm' : 'text-slate-500 hover:text-slate-700'"
                :aria-selected="audioInputMode === 'upload'"
                @click="selectAudioInputMode('upload')"
              >
                <PhUploadSimple :size="17" weight="bold" />
                WAV 파일 업로드
              </button>
            </div>

            <div v-if="audioInputMode === 'record'" role="tabpanel" class="grid gap-3 rounded-xl border border-slate-200 p-4">
              <label class="grid gap-2">
                <span class="flex items-center gap-2">
                  녹음에서 실제로 읽을 문장
                  <span class="rounded-md bg-blue-50 px-2 py-0.5 text-[11px] font-black text-studio">추천 문장</span>
                </span>
                <textarea
                  v-model.trim="promptText"
                  maxlength="500"
                  required
                  rows="3"
                  placeholder="녹음에서 읽을 문장을 입력해 주세요."
                  class="resize-y rounded-xl border border-slate-300 px-3 py-3 font-medium leading-6 outline-none transition placeholder:text-slate-400 focus:border-studio focus:ring-3 focus:ring-blue-100"
                />
                <span class="text-xs leading-5 font-medium text-slate-400">위 문장을 화면에 적힌 그대로 읽어주세요. 내용을 바꿨다면 바꾼 문장 그대로 녹음해야 합니다.</span>
              </label>
              <div class="flex flex-wrap items-center gap-3">
                <button
                  v-if="!recording"
                  type="button"
                  class="flex h-11 items-center justify-center gap-2 rounded-xl border border-red-200 bg-red-50 px-4 text-sm font-black text-red-700 transition hover:bg-red-100 active:scale-[0.98]"
                  @click="startRecording"
                >
                  <span class="size-2.5 rounded-full bg-red-600" />
                  {{ selectedFile ? '다시 녹음' : '녹음 시작' }}
                </button>
                <button
                  v-else
                  type="button"
                  class="flex h-11 items-center justify-center gap-2 rounded-xl bg-red-600 px-4 text-sm font-black text-white transition hover:bg-red-700 active:scale-[0.98]"
                  @click="stopRecording"
                >
                  <PhStop :size="17" weight="fill" />
                  녹음 끝내기
                </button>
                <span class="font-mono text-sm font-black" :class="recording ? 'text-red-600' : 'text-slate-500'">
                  {{ recordingDuration.toFixed(1) }} / 10.0초
                </span>
                <span v-if="recording" class="flex items-center gap-1.5 text-xs font-bold text-red-600">
                  <span class="size-2 animate-pulse rounded-full bg-red-600" /> 녹음 중
                </span>
              </div>
              <audio v-if="audioPreviewUrl" :src="audioPreviewUrl" controls preload="metadata" class="h-10 w-full" aria-label="등록 전 녹음 미리 듣기" />
              <span class="text-xs leading-5 font-medium text-slate-400">
                위 추천 문장을 보며 조용한 곳에서 3~10초 녹음하세요. 등록 가능한 16-bit 모노 WAV로 자동 변환됩니다.
              </span>
            </div>

            <div v-else role="tabpanel" class="grid gap-3 rounded-xl border border-slate-200 p-4">
              <label class="grid gap-2">
                <span>업로드 음성에서 실제로 읽은 문장</span>
                <textarea
                  v-model.trim="promptText"
                  maxlength="500"
                  required
                  rows="3"
                  placeholder="WAV 파일에서 실제로 읽은 내용을 정확히 입력해 주세요."
                  class="resize-y rounded-xl border border-slate-300 px-3 py-3 font-medium leading-6 outline-none transition placeholder:text-slate-400 focus:border-studio focus:ring-3 focus:ring-blue-100"
                />
                <span class="text-xs leading-5 font-medium text-slate-400">음성과 대본이 한 글자라도 다르면 발음과 자연스러움이 떨어질 수 있습니다.</span>
              </label>
              <label class="grid gap-2">
                <span class="flex min-h-12 cursor-pointer items-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 text-sm font-bold text-slate-600 transition hover:border-studio/50 hover:bg-blue-50">
                  <PhUploadSimple :size="19" weight="bold" class="shrink-0 text-studio" />
                  {{ selectedFile?.name || 'WAV 파일 선택' }}
                  <input ref="fileInput" type="file" accept="audio/wav,.wav" class="sr-only" @change="selectAudio">
                </span>
              </label>
              <audio v-if="audioPreviewUrl" :src="audioPreviewUrl" controls preload="metadata" class="h-10 w-full" aria-label="등록 전 업로드 음성 미리 듣기" />
              <span class="text-xs leading-5 font-medium text-slate-400">3~10초, 16-bit PCM 모노, 16~48kHz, 10MB 이하의 WAV 파일을 지원합니다.</span>
            </div>
          </div>

          <label class="flex cursor-pointer items-start gap-3 rounded-xl bg-slate-50 p-4 text-sm leading-6 font-semibold text-slate-600">
            <input v-model="consentConfirmed" type="checkbox" required class="mt-1 size-4 accent-blue-600">
            본인 음성이거나 등록 및 음성 생성에 사용할 권한을 받은 음성임을 확인합니다.
          </label>

          <p v-if="registrationError" role="alert" class="rounded-xl bg-red-50 px-4 py-3 text-sm font-bold text-red-700">
            {{ registrationError }}
          </p>
          <p v-if="registrationSuccess" role="status" class="rounded-xl bg-emerald-50 px-4 py-3 text-sm font-bold text-emerald-700">
            {{ registrationSuccess }}
          </p>

          <button
            type="submit"
            class="flex h-11 w-fit items-center justify-center gap-2 rounded-xl bg-studio px-5 text-sm font-black text-white transition hover:bg-blue-700 active:scale-[0.98] disabled:cursor-wait disabled:opacity-60"
            :disabled="registering || recording"
          >
            <PhSpinnerGap v-if="registering" :size="18" weight="bold" class="animate-spin" />
            <PhMicrophone v-else :size="18" weight="bold" />
            {{ registering ? '검사하고 등록하는 중' : '내 목소리 등록' }}
          </button>
        </form>

        <div class="mt-7 border-t border-slate-100 pt-5">
          <h3 class="text-sm font-black text-ink">등록된 내 목소리</h3>
          <p v-if="voiceListError" role="alert" class="mt-3 rounded-xl bg-red-50 px-4 py-3 text-sm font-bold text-red-700">{{ voiceListError }}</p>
          <p v-if="voiceListMessage" role="status" class="mt-3 rounded-xl bg-emerald-50 px-4 py-3 text-sm font-bold text-emerald-700">{{ voiceListMessage }}</p>
          <p v-if="editor.voicesLoading" class="mt-3 text-sm font-medium text-slate-400">목록을 불러오는 중입니다.</p>
          <p v-else-if="customVoices.length === 0" class="mt-3 text-sm font-medium text-slate-400">아직 등록한 목소리가 없습니다.</p>
          <ul v-else class="mt-3 grid gap-2">
            <li v-for="voice in customVoices" :key="voice.voice_id" class="flex items-center justify-between gap-3 rounded-xl border border-slate-200 px-4 py-3">
              <div class="min-w-0">
                <div class="flex min-w-0 flex-wrap items-center gap-2">
                  <form v-if="editingVoiceId === voice.voice_id" class="flex min-w-0 flex-1 items-center gap-1.5" @submit.prevent="renameVoice(voice.voice_id)">
                    <input v-model="editingVoiceName" required maxlength="30" :aria-label="`${voice.display_name} 새 이름`" class="h-9 min-w-0 flex-1 rounded-lg border border-blue-300 bg-white px-3 text-sm font-bold text-slate-700 outline-none focus:ring-3 focus:ring-blue-100">
                    <button type="submit" :disabled="renamingVoiceId === voice.voice_id" class="flex size-9 shrink-0 items-center justify-center rounded-lg bg-studio text-white disabled:opacity-50" :aria-label="`${voice.display_name} 이름 저장`">
                      <PhSpinnerGap v-if="renamingVoiceId === voice.voice_id" :size="16" class="animate-spin" />
                      <PhCheck v-else :size="16" weight="bold" />
                    </button>
                    <button type="button" :disabled="renamingVoiceId === voice.voice_id" class="flex size-9 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-100" aria-label="이름 변경 취소" @click="cancelVoiceRename">
                      <PhX :size="16" weight="bold" />
                    </button>
                  </form>
                  <p v-else class="truncate text-sm font-black text-slate-700">{{ voice.display_name }}</p>
                  <span
                    class="shrink-0 rounded-md px-2 py-0.5 text-[10px] font-black"
                    :class="voice.engine === 'chatterbox-multilingual-v3' ? 'bg-violet-50 text-violet-700' : 'bg-blue-50 text-studio'"
                  >
                    {{ voiceEngineLabel(voice.engine) }}
                  </span>
                </div>
                <p class="mt-0.5 text-xs font-medium text-slate-400">
                  {{ voice.training_kind === 'fine_tuned_v4'
                    ? '기존 1분 학습 방식으로 만든 개인 모델'
                    : voice.training_kind === 'zero_shot_v4' || voice.training_kind === 'zero_shot_v2pro' || voice.training_kind === 'zero_shot_v2pro_plus'
                      ? `30초 안내 녹음에서 선별한 ${voice.training_kind === 'zero_shot_v2pro_plus' ? 'V2ProPlus' : 'V2Pro'} 제로샷 개인 목소리`
                      : '단일 기준 음성으로 등록한 개인 목소리' }}
                </p>
                <p v-if="voice.pronunciation_score != null && voice.speaker_similarity != null" class="mt-1 text-xs font-bold text-slate-500">
                  발음 {{ Math.round(voice.pronunciation_score * 100) }}% · 내 목소리 유사도 {{ Math.round(voice.speaker_similarity * 100) }}%
                </p>
              </div>
              <div v-if="editingVoiceId !== voice.voice_id" class="flex shrink-0 items-center gap-1">
                <button type="button" class="flex size-9 items-center justify-center rounded-lg text-slate-400 transition hover:bg-blue-50 hover:text-studio" :disabled="Boolean(deletingVoiceId || renamingVoiceId)" :aria-label="`${voice.display_name} 이름 변경`" @click="beginVoiceRename(voice.voice_id, voice.display_name)">
                  <PhPencilSimple :size="17" weight="bold" />
                </button>
                <button
                  type="button"
                  class="flex size-9 items-center justify-center rounded-lg text-slate-400 transition hover:bg-red-50 hover:text-red-600 disabled:cursor-wait disabled:opacity-50"
                  :disabled="Boolean(deletingVoiceId || renamingVoiceId)"
                  :aria-label="`${voice.display_name} 삭제`"
                  @click="deleteVoice(voice.voice_id, voice.display_name)"
                >
                  <PhSpinnerGap v-if="deletingVoiceId === voice.voice_id" :size="17" weight="bold" class="animate-spin" />
                  <PhTrash v-else :size="17" weight="bold" />
                </button>
              </div>
            </li>
          </ul>
          <p class="mt-3 text-xs leading-5 font-medium text-slate-400">
            음성과 대본은 외부로 업로드하지 않고 이 PC의 로컬 음성 폴더에만 저장됩니다.
          </p>
        </div>
      </section>

      <aside class="mt-4 rounded-2xl border border-blue-100 bg-blue-50 px-5 py-4 text-sm leading-6 font-medium text-slate-600">
        빠른 생성은 Supertonic 3 OpenRAIL-M 모델을 사용합니다. PC 고품질은 GPT-SoVITS를 기본으로 사용하며, 호환되는 PC에서는 Chatterbox V3를 선택 설치할 수 있습니다.
      </aside>

    </main>
  </div>
</template>
