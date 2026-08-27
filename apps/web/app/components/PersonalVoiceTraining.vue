<script setup lang="ts">
import {
  PhCheck,
  PhMicrophone,
  PhSpinnerGap,
  PhStop,
  PhTrash,
} from '@phosphor-icons/vue'

import type { VoiceEngine, VoiceTrainingSession, VoiceTrainingSessionCreate } from '~~/shared/types/tts'
import { encodeMonoPcm16Wav, levelSpeechVolume, mergePcmChunks } from '~/utils/pcm-wav'
import { findRestorableVoiceTrainingSession, normalizeVoiceEngine, voiceEngineLabel } from '~/utils/voice-training'

const props = withDefaults(defineProps<{ engine?: VoiceEngine }>(), {
  engine: 'gpt-sovits',
})

const editor = useEditorStore()
const displayName = ref('')
const consentConfirmed = ref(false)
const session = ref<VoiceTrainingSession | null>(null)
const currentIndex = ref(0)
const recording = ref(false)
const recordingDuration = ref(0)
const busy = ref(false)
const errorMessage = ref<string | null>(null)
const previewUrls = ref<Record<number, string>>({})
let pollTimer: ReturnType<typeof setInterval> | undefined
let stream: MediaStream | null = null
let context: AudioContext | null = null
let source: MediaStreamAudioSourceNode | null = null
let processor: ScriptProcessorNode | null = null
let chunks: Float32Array[] = []
let sampleCount = 0

const activeClip = computed(() => session.value?.clips[currentIndex.value] || null)
const recordedCount = computed(() => session.value?.clips.filter(clip => clip.recorded).length || 0)
const allRecorded = computed(() => Boolean(session.value?.clips.every(clip => clip.recorded)))
const minimumDuration = computed(() => session.value?.minimum_duration_seconds || 30)
const durationReady = computed(() => (session.value?.total_duration_seconds || 0) >= minimumDuration.value)
const trainingActive = computed(() => session.value && !['recording', 'pending_review', 'ready', 'failed'].includes(session.value.status))
const validationAudioUrl = computed(() => session.value?.status === 'pending_review'
  ? `/api/voice-training/sessions/${session.value.session_id}/validation-audio`
  : null)
const manualReviewRequired = computed(() => session.value?.manual_review_required === true)
const activeEngine = computed(() => normalizeVoiceEngine(session.value?.engine || props.engine))
const activeEngineLabel = computed(() => voiceEngineLabel(activeEngine.value))
const engineDescription = computed(() => activeEngine.value === 'chatterbox-multilingual-v3'
  ? '안내 문장을 약 30초 녹음하면 좋은 구간을 골라 Chatterbox Multilingual V3로 내 목소리를 복제합니다. 녹음과 목소리는 이 PC에만 저장됩니다.'
  : '안내 문장을 약 30초 녹음하면 여러 시험 문장에서 안정적인 구간을 자동으로 골라 GPT-SoVITS V2Pro 제로샷 목소리로 등록합니다. 녹음과 목소리는 이 PC에만 저장됩니다.')

function requestError(error: unknown): string {
  if (!error || typeof error !== 'object') return '요청을 처리하지 못했습니다.'
  const candidate = error as { data?: { statusMessage?: string, detail?: string }, message?: string }
  return candidate.data?.statusMessage || candidate.data?.detail || candidate.message || '요청을 처리하지 못했습니다.'
}

async function blobToBase64(blob: Blob): Promise<string> {
  const bytes = new Uint8Array(await blob.arrayBuffer())
  let binary = ''
  const chunkSize = 32_768
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize))
  }
  return btoa(binary)
}

async function createSession() {
  errorMessage.value = null
  busy.value = true
  try {
    const body: VoiceTrainingSessionCreate = {
      display_name: displayName.value,
      consent_confirmed: consentConfirmed.value,
      engine: props.engine,
    }
    session.value = await $fetch('/api/voice-training/sessions', {
      method: 'POST',
      body,
    })
    currentIndex.value = 0
  }
  catch (error) {
    errorMessage.value = requestError(error)
  }
  finally {
    busy.value = false
  }
}

function releaseRecording() {
  processor?.disconnect()
  source?.disconnect()
  processor = null
  source = null
  stream?.getTracks().forEach(track => track.stop())
  stream = null
  void context?.close()
  context = null
  recording.value = false
}

async function finishRecording(save: boolean) {
  if (!recording.value && !context && !stream) return
  const sampleRate = context?.sampleRate || 48_000
  const samples = mergePcmChunks(chunks)
  releaseRecording()
  chunks = []
  sampleCount = 0
  if (!save || !samples.length || !session.value) return

  busy.value = true
  errorMessage.value = null
  try {
    const wav = encodeMonoPcm16Wav(levelSpeechVolume(samples, sampleRate), sampleRate)
    const previousUrl = previewUrls.value[currentIndex.value]
    if (previousUrl) URL.revokeObjectURL(previousUrl)
    previewUrls.value[currentIndex.value] = URL.createObjectURL(wav)
    const updated = await $fetch<VoiceTrainingSession>(
      `/api/voice-training/sessions/${session.value.session_id}/clips/${currentIndex.value}`,
      { method: 'PUT', body: { audio_base64: await blobToBase64(wav) } },
    )
    session.value = updated
    const next = updated.clips.find(clip => !clip.recorded)
    if (next) currentIndex.value = next.index
  }
  catch (error) {
    errorMessage.value = requestError(error)
  }
  finally {
    busy.value = false
  }
}

async function startRecording() {
  if (!navigator.mediaDevices?.getUserMedia || !activeClip.value) {
    errorMessage.value = '이 브라우저에서는 마이크 녹음을 지원하지 않습니다.'
    return
  }
  await finishRecording(false)
  recordingDuration.value = 0
  chunks = []
  sampleCount = 0
  errorMessage.value = null
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    })
    context = new AudioContext({ sampleRate: 48_000 })
    await context.resume()
    source = context.createMediaStreamSource(stream)
    processor = context.createScriptProcessor(4096, 1, 1)
    processor.onaudioprocess = (event) => {
      if (!recording.value || !context) return
      const samples = new Float32Array(event.inputBuffer.getChannelData(0))
      chunks.push(samples)
      sampleCount += samples.length
      recordingDuration.value = sampleCount / context.sampleRate
      if (recordingDuration.value >= 15) void finishRecording(true)
    }
    source.connect(processor)
    processor.connect(context.destination)
    recording.value = true
  }
  catch (error) {
    releaseRecording()
    errorMessage.value = error instanceof DOMException && error.name === 'NotAllowedError'
      ? '마이크 권한이 거부되었습니다. 브라우저 주소창에서 권한을 허용해 주세요.'
      : '마이크를 시작하지 못했습니다.'
  }
}

async function startTraining() {
  if (!session.value) return
  busy.value = true
  errorMessage.value = null
  try {
    session.value = await $fetch(`/api/voice-training/sessions/${session.value.session_id}/start`, { method: 'POST' })
    startPolling()
  }
  catch (error) {
    errorMessage.value = requestError(error)
  }
  finally {
    busy.value = false
  }
}

async function approveVoice() {
  if (!session.value || session.value.status !== 'pending_review') return
  busy.value = true
  errorMessage.value = null
  try {
    session.value = await $fetch<VoiceTrainingSession>(
      `/api/voice-training/sessions/${session.value.session_id}/approve`,
      { method: 'POST' },
    )
    await editor.loadVoices()
  }
  catch (error) {
    errorMessage.value = requestError(error)
  }
  finally {
    busy.value = false
  }
}

async function revalidateVoice() {
  if (!session.value || session.value.status !== 'pending_review') return
  busy.value = true
  errorMessage.value = null
  try {
    session.value = await $fetch<VoiceTrainingSession>(
      `/api/voice-training/sessions/${session.value.session_id}/revalidate`,
      { method: 'POST' },
    )
    startPolling()
  }
  catch (error) {
    errorMessage.value = requestError(error)
  }
  finally {
    busy.value = false
  }
}

async function refreshSession() {
  if (!session.value) return
  try {
    const previousStatus = session.value.status
    const updated = await $fetch<VoiceTrainingSession>(`/api/voice-training/sessions/${session.value.session_id}`)
    const becameReady = session.value.status !== 'ready' && updated.status === 'ready'
    session.value = updated
    if (previousStatus !== 'recording' && updated.status === 'recording') {
      const retryClip = updated.clips.find(clip => !clip.recorded)
      if (retryClip) currentIndex.value = retryClip.index
    }
    if (becameReady) await editor.loadVoices()
    if (['recording', 'pending_review', 'ready', 'failed'].includes(updated.status) && pollTimer) {
      clearInterval(pollTimer)
      pollTimer = undefined
    }
  }
  catch {
    // A transient poll failure should not discard an in-progress local training job.
  }
}

function startPolling() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = setInterval(() => void refreshSession(), 3000)
}

async function discardSession() {
  if (!session.value || trainingActive.value) return
  if (!window.confirm('현재 녹음과 등록 작업을 삭제할까요?')) return
  busy.value = true
  try {
    await $fetch(`/api/voice-training/sessions/${session.value.session_id}`, { method: 'DELETE' })
    Object.values(previewUrls.value).forEach(url => URL.revokeObjectURL(url))
    previewUrls.value = {}
    session.value = null
    displayName.value = ''
    consentConfirmed.value = false
  }
  catch (error) {
    errorMessage.value = requestError(error)
  }
  finally {
    busy.value = false
  }
}

function beginNewRecordingSession() {
  if (!session.value || session.value.status !== 'failed') return
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = undefined
  }
  Object.values(previewUrls.value).forEach(url => URL.revokeObjectURL(url))
  previewUrls.value = {}
  displayName.value = session.value.display_name
  consentConfirmed.value = false
  session.value = null
  currentIndex.value = 0
  errorMessage.value = null
}

onMounted(async () => {
  try {
    const sessions = await $fetch<VoiceTrainingSession[]>('/api/voice-training/sessions')
    session.value = findRestorableVoiceTrainingSession(sessions)
    if (trainingActive.value) startPolling()
  }
  catch {
    // The form remains available even when no previous session can be restored.
  }
})

onBeforeUnmount(() => {
  if (pollTimer) clearInterval(pollTimer)
  releaseRecording()
  Object.values(previewUrls.value).forEach(url => URL.revokeObjectURL(url))
})
</script>

<template>
  <div class="mt-6 rounded-2xl border border-blue-200 bg-blue-50/40 p-4 sm:p-5">
    <div class="flex items-start justify-between gap-3">
      <div>
        <div class="flex flex-wrap items-center gap-2">
          <h3 class="text-sm font-black text-ink">30초 안내 녹음 등록</h3>
          <span class="rounded-md bg-studio px-2 py-0.5 text-[11px] font-black text-white">권장</span>
          <span class="rounded-md border border-violet-200 bg-white px-2 py-0.5 text-[11px] font-black text-violet-700">{{ activeEngineLabel }}</span>
        </div>
        <p class="mt-1 text-xs leading-5 font-medium text-slate-500">
          {{ engineDescription }}
        </p>
      </div>
      <button
        v-if="session && !trainingActive"
        type="button"
        class="flex size-9 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-red-50 hover:text-red-600"
        aria-label="현재 등록 작업 삭제"
        :disabled="busy"
        @click="discardSession"
      >
        <PhTrash :size="17" weight="bold" />
      </button>
    </div>

    <form v-if="!session" class="mt-5 grid gap-4" @submit.prevent="createSession">
      <label class="grid gap-2 text-sm font-black text-slate-700">
        목소리 이름
        <input v-model.trim="displayName" required maxlength="30" placeholder="예: 내 목소리" class="h-11 rounded-xl border border-slate-300 bg-white px-3 font-medium outline-none focus:border-studio focus:ring-3 focus:ring-blue-100">
      </label>
      <label class="flex cursor-pointer items-start gap-3 rounded-xl bg-white p-4 text-sm leading-6 font-semibold text-slate-600">
        <input v-model="consentConfirmed" required type="checkbox" class="mt-1 size-4 accent-blue-600">
        본인 음성이거나 등록 및 음성 생성에 사용할 권한을 받은 음성임을 확인합니다.
      </label>
      <button type="submit" :disabled="busy" class="flex h-11 w-fit items-center gap-2 rounded-xl bg-studio px-5 text-sm font-black text-white disabled:opacity-60">
        <PhSpinnerGap v-if="busy" :size="18" class="animate-spin" />
        <PhMicrophone v-else :size="18" weight="bold" />
        30초 안내 녹음 시작
      </button>
    </form>

    <div v-else-if="session.status === 'recording'" class="mt-5">
      <div class="flex flex-wrap items-center justify-between gap-2 text-xs font-black">
        <span class="text-slate-600">{{ recordedCount }} / {{ session.clips.length }}개 · 실제 발화 {{ session.total_duration_seconds.toFixed(1) }} / {{ minimumDuration.toFixed(1) }}초</span>
        <span :class="durationReady && allRecorded ? 'text-emerald-700' : 'text-studio'">{{ session.progress }}%</span>
      </div>
      <div class="mt-2 h-2 overflow-hidden rounded-full bg-white">
        <div class="h-full rounded-full bg-studio transition-[width]" :style="{ width: `${session.progress}%` }" />
      </div>

      <div class="mt-5 grid grid-cols-4 gap-2 sm:grid-cols-8" role="tablist" aria-label="녹음 문장 선택">
        <button
          v-for="clip in session.clips"
          :key="clip.index"
          type="button"
          class="flex h-9 items-center justify-center rounded-lg border text-xs font-black transition"
          :class="currentIndex === clip.index ? 'border-studio bg-studio text-white' : clip.recorded ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-slate-200 bg-white text-slate-500'"
          @click="currentIndex = clip.index"
        >
          <PhCheck v-if="clip.recorded" :size="14" weight="bold" />
          <span v-else>{{ clip.index + 1 }}</span>
        </button>
      </div>

      <div v-if="activeClip" class="mt-4 rounded-xl border border-slate-200 bg-white p-4">
        <p class="text-xs font-black text-studio">{{ activeClip.index + 1 }}번 문장</p>
        <p class="mt-2 text-base leading-7 font-bold text-slate-800">{{ activeClip.prompt_text }}</p>
        <p class="mt-2 text-xs leading-5 font-medium text-slate-400">문장을 바꾸지 말고 평소 목소리로, 마이크와 같은 거리를 유지해 읽어주세요.</p>
        <p
          v-if="activeClip.quality_message"
          class="mt-2 rounded-lg px-3 py-2 text-xs leading-5 font-bold"
          :class="activeClip.quality_status === 'retry' ? 'bg-red-50 text-red-700' : activeClip.quality_status === 'ready' ? 'bg-emerald-50 text-emerald-700' : 'bg-blue-50 text-studio'"
        >
          {{ activeClip.quality_message }}
        </p>
        <p v-if="activeClip.quality_status === 'retry' && activeClip.recognized_text" class="mt-2 text-xs leading-5 font-medium text-slate-500">
          자동 인식 결과: “{{ activeClip.recognized_text }}”
        </p>
        <div class="mt-4 flex flex-wrap items-center gap-3">
          <button v-if="!recording" type="button" :disabled="busy" class="flex h-11 items-center gap-2 rounded-xl border border-red-200 bg-red-50 px-4 text-sm font-black text-red-700 disabled:opacity-50" @click="startRecording">
            <span class="size-2.5 rounded-full bg-red-600" />{{ activeClip.recorded ? '다시 녹음' : '녹음 시작' }}
          </button>
          <button v-else type="button" class="flex h-11 items-center gap-2 rounded-xl bg-red-600 px-4 text-sm font-black text-white" @click="finishRecording(true)">
            <PhStop :size="17" weight="fill" />녹음 끝내기
          </button>
          <span class="font-mono text-sm font-black" :class="recording ? 'text-red-600' : 'text-slate-500'">{{ recordingDuration.toFixed(1) }} / 15.0초</span>
          <span v-if="activeClip.duration_seconds" class="text-xs font-bold text-emerald-700">저장됨 {{ activeClip.duration_seconds.toFixed(1) }}초</span>
        </div>
        <audio v-if="previewUrls[activeClip.index]" :src="previewUrls[activeClip.index]" controls preload="metadata" class="mt-3 h-10 w-full" />
      </div>

      <p v-if="allRecorded && !durationReady" class="mt-4 rounded-xl bg-amber-50 px-4 py-3 text-sm font-bold text-amber-700">
        앞뒤 무음을 제외한 실제 발화가 {{ session.total_duration_seconds.toFixed(1) }}초입니다. {{ minimumDuration.toFixed(0) }}초를 넘도록 짧은 문장을 조금 더 천천히 다시 녹음해 주세요.
      </p>
      <p v-if="session.error" class="mt-4 rounded-xl bg-red-50 px-4 py-3 text-sm leading-6 font-bold text-red-700">{{ session.error }}</p>
      <button type="button" :disabled="busy || recording || !allRecorded || !durationReady" class="mt-4 flex h-11 items-center gap-2 rounded-xl bg-violet-600 px-5 text-sm font-black text-white disabled:cursor-not-allowed disabled:opacity-40" @click="startTraining">
        <PhSpinnerGap v-if="busy" :size="18" class="animate-spin" />
        <PhMicrophone v-else :size="18" weight="bold" />
        품질 검사 후 목소리 등록
      </button>
      <p class="mt-2 text-xs leading-5 font-medium text-slate-400">각 문장의 발음과 녹음 상태를 확인하고, 가장 안정적인 구간으로 시험 음성을 만든 뒤 통과한 목소리만 등록합니다.</p>
    </div>

    <div v-else class="mt-5">
      <div class="h-2 overflow-hidden rounded-full bg-white">
        <div class="h-full rounded-full transition-[width]" :class="session.status === 'failed' ? 'bg-red-500' : session.status === 'ready' ? 'bg-emerald-500' : 'bg-violet-600'" :style="{ width: `${session.progress}%` }" />
      </div>
      <div class="mt-3 flex items-center gap-2 text-sm font-black" :class="session.status === 'failed' ? 'text-red-700' : session.status === 'ready' ? 'text-emerald-700' : 'text-violet-700'">
        <PhSpinnerGap v-if="trainingActive" :size="18" class="animate-spin" />
        <PhCheck v-else-if="session.status === 'ready'" :size="18" weight="bold" />
        {{ session.stage_label }} ({{ session.progress }}%)
      </div>
      <p class="mt-1 text-xs font-bold text-slate-500">사용 엔진: {{ activeEngineLabel }}</p>
      <p v-if="session.error" class="mt-3 rounded-xl bg-red-50 px-4 py-3 text-xs leading-5 font-bold text-red-700">{{ session.error }}</p>
      <div v-if="session.status === 'pending_review'" class="mt-4 rounded-xl border bg-white p-4" :class="manualReviewRequired ? 'border-amber-300' : 'border-violet-200'">
        <p class="text-sm font-black text-slate-800">등록 전 시험 음성을 확인해 주세요.</p>
        <p class="mt-1 text-xs font-black text-violet-700">시험 음성 엔진: {{ activeEngineLabel }}</p>
        <p class="mt-1 text-xs leading-5 font-medium text-slate-500">첫 음절, 떨림과 목소리 유사도를 직접 들어본 뒤 만족할 때만 등록을 완료합니다.</p>
        <div v-if="manualReviewRequired" class="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-3 text-xs leading-5 font-bold text-amber-800" role="alert">
          <p>{{ session.review_warning || '화자 유사도가 자동 등록 기준보다 낮습니다.' }}</p>
          <p v-if="session.speaker_similarity !== null && session.speaker_similarity_threshold !== null" class="mt-1">
            측정 {{ Math.round(session.speaker_similarity * 100) }}% · 자동 기준 {{ Math.round(session.speaker_similarity_threshold * 100) }}% · 사용자 검토 가능 하한 70%
          </p>
          <p class="mt-1">발음과 기본 음질은 통과했습니다. 시험 음성을 끝까지 듣고 사용할 수 있다고 판단할 때만 승인해 주세요.</p>
        </div>
        <div v-if="session.pronunciation_score !== null && session.speaker_similarity !== null" class="mt-3 grid grid-cols-2 gap-2">
          <div class="rounded-lg bg-blue-50 px-3 py-2">
            <p class="text-[11px] font-bold text-slate-500">발음 정확도</p>
            <p class="mt-0.5 text-base font-black text-studio">{{ Math.round(session.pronunciation_score * 100) }}%</p>
          </div>
          <div class="rounded-lg bg-emerald-50 px-3 py-2">
            <p class="text-[11px] font-bold text-slate-500">내 목소리 유사도</p>
            <p class="mt-0.5 text-base font-black text-emerald-700">{{ Math.round(session.speaker_similarity * 100) }}%</p>
          </div>
        </div>
        <audio v-if="validationAudioUrl" :src="validationAudioUrl" controls preload="metadata" class="mt-3 h-10 w-full" aria-label="개인 목소리 등록 시험 음성" />
        <div class="mt-4 flex flex-wrap gap-2">
          <button v-if="session.speaker_similarity !== null" type="button" :disabled="busy" class="flex h-11 items-center gap-2 rounded-xl bg-emerald-600 px-5 text-sm font-black text-white disabled:opacity-50" @click="approveVoice">
            <PhSpinnerGap v-if="busy" :size="18" class="animate-spin" />
            <PhCheck v-else :size="18" weight="bold" />
            {{ manualReviewRequired ? '직접 듣고 이 목소리로 승인' : '이 목소리로 등록 완료' }}
          </button>
          <button v-else type="button" :disabled="busy" class="flex h-11 items-center gap-2 rounded-xl bg-violet-600 px-5 text-sm font-black text-white disabled:opacity-50" @click="revalidateVoice">
            <PhSpinnerGap v-if="busy" :size="18" class="animate-spin" />
            <PhMicrophone v-else :size="18" weight="bold" />
            내 목소리 유사도 다시 평가
          </button>
        </div>
      </div>
      <button v-if="session.status === 'failed'" type="button" :disabled="busy" class="mt-4 flex h-11 items-center gap-2 rounded-xl bg-violet-600 px-5 text-sm font-black text-white disabled:opacity-50" @click="beginNewRecordingSession">
        <PhMicrophone :size="18" weight="bold" />
        새 녹음으로 다시 시도
      </button>
      <p v-if="session.status === 'ready'" class="mt-2 text-xs leading-5 font-medium text-slate-500">편집기의 목소리 목록에서 {{ session.display_name }}을 선택할 수 있습니다.</p>
    </div>

    <p v-if="errorMessage" role="alert" class="mt-4 rounded-xl bg-red-50 px-4 py-3 text-sm font-bold text-red-700">{{ errorMessage }}</p>
  </div>
</template>
