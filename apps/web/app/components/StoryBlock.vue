<script setup lang="ts">
import {
  PhCaretLeft,
  PhCaretRight,
  PhClock,
  PhDownloadSimple,
  PhGauge,
  PhPause,
  PhPlay,
  PhSpeakerHigh,
  PhSpinnerGap,
  PhTrash,
  PhUserCircle,
  PhWaveform,
} from '@phosphor-icons/vue'

import type { EmotionId, GenerationMode, StoryBlock, StoryBlockSetting, VoiceSummary } from '~~/shared/types/tts'
import { groupVoicesForEditor } from '~~/shared/utils/voice'
import { isSingleBlockPasteShortcut, nonEmptyPastedLines } from '../utils/paste'

const props = defineProps<{
  block: StoryBlock
  index: number
  voices: VoiceSummary[]
  generationMode: GenerationMode
}>()

const emit = defineEmits<{
  update: [patch: Partial<StoryBlock>]
  applyAll: [setting: StoryBlockSetting]
  split: [payload: { before: string, after: string }]
  pasteLines: [lines: string[]]
  remove: []
  preview: []
  download: []
  stop: []
  seek: [seconds: number]
}>()

const textarea = ref<HTMLTextAreaElement | null>(null)
let pasteAsSingleBlock = false
const emotionNotice = ref<string | null>(null)
let emotionNoticeTimer: ReturnType<typeof setTimeout> | null = null
const emotionOptions: Array<{ id: EmotionId, label: string }> = [
  { id: 'normal', label: '일반' },
  { id: 'happy', label: '기쁨' },
  { id: 'sad', label: '슬픔' },
  { id: 'angry', label: '화남' },
]

function resizeTextarea() {
  nextTick(() => {
    if (!textarea.value) return
    textarea.value.style.height = 'auto'
    textarea.value.style.height = `${Math.max(72, textarea.value.scrollHeight)}px`
  })
}

function updateText(event: Event) {
  const target = event.target as HTMLTextAreaElement
  emit('update', { text: target.value })
  resizeTextarea()
}

function handleEnter(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  const target = event.currentTarget as HTMLTextAreaElement
  const cursor = target.selectionStart
  emit('split', {
    before: target.value.slice(0, cursor).trimEnd(),
    after: target.value.slice(cursor).trimStart(),
  })
}

function handleKeydown(event: KeyboardEvent) {
  if (isSingleBlockPasteShortcut(event)) {
    pasteAsSingleBlock = true
    return
  }
  handleEnter(event)
}

function handleKeyup(event: KeyboardEvent) {
  if (event.key.toLowerCase() === 'v' || event.key === 'Control' || event.key === 'Meta') {
    pasteAsSingleBlock = false
  }
}

function handlePaste(event: ClipboardEvent) {
  if (pasteAsSingleBlock) {
    pasteAsSingleBlock = false
    return
  }
  const pasted = event.clipboardData?.getData('text') || ''
  const lines = nonEmptyPastedLines(pasted)
  if (lines.length < 2) return

  event.preventDefault()
  const target = event.currentTarget as HTMLTextAreaElement
  const before = target.value.slice(0, target.selectionStart)
  const after = target.value.slice(target.selectionEnd)
  lines[0] = `${before}${lines[0]}`.trim()
  lines[lines.length - 1] = `${lines.at(-1)}${after}`.trim()
  emit('pasteLines', lines)
}

function setVoice(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  if (props.generationMode === 'quick') {
    emit('update', { quickVoiceId: value })
    return
  }
  const voice = props.voices.find(item => item.voice_id === value)
  emit('update', voice && !voice.configured_emotions.includes(props.block.emotionId)
    ? { voiceId: value, emotionId: 'normal' }
    : { voiceId: value })
}

const selectedPcVoice = computed(() => {
  return props.voices.find(voice => voice.voice_id === props.block.voiceId)
})

const groupedVoices = computed(() => groupVoicesForEditor(props.voices))

const selectedVoiceId = computed(() => {
  return props.generationMode === 'quick' ? props.block.quickVoiceId : props.block.voiceId
})

const missingSelectedVoice = computed(() => {
  return props.voices.length > 0 && !props.voices.some(voice => voice.voice_id === selectedVoiceId.value)
})

const unsupportedEmotionMessage = computed(() => {
  if (props.generationMode === 'quick') return null
  const voice = selectedPcVoice.value
  if (!voice || voice.configured_emotions.length > 1) return null
  return `${voice.display_name} 목소리는 일반 감정만 지원합니다.`
})

function emotionUnavailable(emotionId: EmotionId): boolean {
  if (props.generationMode === 'quick') return false
  const voice = selectedPcVoice.value
  return Boolean(voice && !voice.configured_emotions.includes(emotionId))
}

function selectEmotion(emotionId: EmotionId) {
  if (emotionUnavailable(emotionId)) {
    emotionNotice.value = unsupportedEmotionMessage.value
    if (emotionNoticeTimer) clearTimeout(emotionNoticeTimer)
    emotionNoticeTimer = setTimeout(() => {
      emotionNotice.value = null
      emotionNoticeTimer = null
    }, 1800)
    return
  }
  emit('update', { emotionId })
}

function setSpeed(event: Event) {
  emit('update', { speed: Number((event.target as HTMLInputElement).value) })
}

function setPause(event: Event) {
  emit('update', { pauseMs: Number((event.target as HTMLInputElement).value) })
}

function setVolume(event: Event) {
  emit('update', { volume: Number((event.target as HTMLInputElement).value) / 100 })
}

function steppedValue(value: number, direction: -1 | 1, step: number, min: number, max: number) {
  const next = Math.round((value + direction * step) / step) * step
  return Math.min(max, Math.max(min, Number(next.toFixed(2))))
}

function adjustSpeed(direction: -1 | 1) {
  emit('update', { speed: steppedValue(props.block.speed, direction, 0.05, 0.5, 2) })
}

function adjustPause(direction: -1 | 1) {
  emit('update', { pauseMs: steppedValue(props.block.pauseMs, direction, 100, 0, 1500) })
}

function adjustVolume(direction: -1 | 1) {
  emit('update', { volume: steppedValue(props.block.volume, direction, 0.05, 0, 2) })
}

function formatAudioTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '0:00'
  const minutes = Math.floor(seconds / 60)
  const remainder = Math.floor(seconds % 60)
  return `${minutes}:${String(remainder).padStart(2, '0')}`
}

function seekAudio(event: Event) {
  emit('seek', Number((event.target as HTMLInputElement).value))
}

const seekProgress = computed(() => {
  if (!props.block.audioDuration) return 0
  return Math.min(100, Math.max(0, props.block.audioCurrentTime / props.block.audioDuration * 100))
})

watch(() => props.block.text, resizeTextarea)
onMounted(resizeTextarea)
onBeforeUnmount(() => {
  if (emotionNoticeTimer) clearTimeout(emotionNoticeTimer)
})
</script>

<template>
  <article
    class="group relative rounded-2xl border bg-white transition-[border-color,box-shadow,transform] duration-200"
    :class="block.status === 'error'
      ? 'border-red-300 shadow-[0_10px_30px_rgba(185,28,28,0.08)]'
      : 'border-slate-200 shadow-[0_8px_24px_rgba(52,66,96,0.06)] focus-within:border-studio/45 focus-within:shadow-[0_14px_36px_rgba(49,95,214,0.11)]'"
  >
    <div
      class="grid grid-cols-[42px_minmax(0,1fr)] items-start gap-2 px-3 pt-4 sm:grid-cols-[48px_minmax(0,1fr)] sm:px-5 sm:pt-5"
    >
      <div class="flex h-9 items-center justify-center font-mono text-xs font-semibold text-slate-400">
        {{ String(index + 1).padStart(2, '0') }}
      </div>

      <label class="sr-only" :for="`block-text-${block.id}`">
        {{ index + 1 }}번 문장
      </label>
      <textarea
        :id="`block-text-${block.id}`"
        ref="textarea"
        :value="block.text"
        rows="2"
        maxlength="500"
        placeholder="말하게 할 문장을 입력하세요. Enter로 다음 블록을 만듭니다."
        class="min-h-[72px] w-full resize-none overflow-hidden border-0 bg-transparent px-1 py-1 text-[17px] leading-8 font-medium text-ink outline-none placeholder:text-slate-400 sm:text-lg"
        @input="updateText"
        @keydown="handleKeydown"
        @keyup="handleKeyup"
        @paste="handlePaste"
      />

    </div>

    <div class="mx-4 mb-4 flex items-center gap-2.5 sm:mx-5 sm:gap-3">
      <button
        type="button"
        class="flex size-10 shrink-0 items-center justify-center rounded-full border transition active:scale-[0.96] disabled:cursor-not-allowed disabled:opacity-45"
        :class="block.status === 'playing'
          ? 'border-studio bg-studio text-white'
          : 'border-blue-200 bg-blue-50 text-studio hover:bg-blue-100'"
        :aria-label="block.status === 'playing' ? `${index + 1}번 문장 일시정지` : `${index + 1}번 문장 재생`"
        :disabled="!block.text.trim() || block.status === 'generating' || block.downloading"
        @click="block.status === 'playing' ? emit('stop') : emit('preview')"
      >
        <PhSpinnerGap v-if="block.status === 'generating'" :size="19" weight="bold" class="animate-spin" />
        <PhPause v-else-if="block.status === 'playing'" :size="18" weight="fill" />
        <PhPlay v-else :size="18" weight="fill" />
      </button>

      <div class="flex min-w-0 flex-1 items-center gap-2.5">
        <input
          :value="block.audioCurrentTime"
          :max="block.audioDuration || 0"
          type="range"
          min="0"
          step="0.05"
          class="h-1.5 min-w-0 flex-1 cursor-pointer appearance-none rounded-full bg-slate-200 accent-studio disabled:cursor-not-allowed disabled:opacity-60"
          :style="{ background: `linear-gradient(to right, #315fd6 ${seekProgress}%, #e2e8f0 ${seekProgress}%)` }"
          aria-label="재생 위치"
          :disabled="!block.audioDuration"
          @input="seekAudio"
        >
        <output class="shrink-0 font-mono text-xs font-bold tabular-nums text-slate-600">
          {{ formatAudioTime(block.audioCurrentTime) }}
          <span class="text-slate-400">/ {{ formatAudioTime(block.audioDuration) }}</span>
        </output>
      </div>

      <button
        type="button"
        class="flex size-10 shrink-0 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-600 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio active:scale-[0.96] disabled:cursor-not-allowed disabled:opacity-45"
        :aria-label="`${index + 1}번 문장 다운로드`"
        :disabled="!block.text.trim() || block.status === 'generating' || block.downloading"
        @click="emit('download')"
      >
        <PhSpinnerGap v-if="block.downloading" :size="19" weight="bold" class="animate-spin" />
        <PhDownloadSimple v-else :size="19" weight="bold" />
      </button>
    </div>

    <div class="mx-5 border-t border-slate-100 sm:mx-6" />

    <div class="px-5 py-5 sm:px-6 lg:px-7 lg:py-6">
      <div class="flex flex-wrap items-center gap-x-4 gap-y-3 border-b border-slate-100 pb-4">
        <div class="order-1 flex min-w-0 flex-wrap items-center gap-2">
          <label class="flex min-w-0 items-center gap-2 text-xs font-semibold text-slate-500">
            <PhUserCircle :size="18" weight="duotone" class="shrink-0 text-studio" />
            <span class="shrink-0">캐릭터</span>
            <select
              :value="generationMode === 'quick' ? block.quickVoiceId : block.voiceId"
              class="h-8 min-w-24 max-w-36 cursor-pointer rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-semibold text-slate-700 outline-none transition hover:border-studio/35 focus:border-studio focus:ring-2 focus:ring-studio/10"
              :disabled="voices.length === 0"
              @change="setVoice"
            >
              <option v-if="missingSelectedVoice" :value="selectedVoiceId" disabled>
                사용할 수 없는 이전 음성 ({{ selectedVoiceId }})
              </option>
              <template v-if="generationMode === 'quick'">
                <option v-for="voice in voices" :key="voice.voice_id" :value="voice.voice_id">
                  {{ voice.display_name }}
                </option>
              </template>
              <template v-else>
                <optgroup v-for="group in groupedVoices" :key="group.label" :label="group.label">
                  <option v-for="voice in group.voices" :key="voice.voice_id" :value="voice.voice_id">
                    {{ voice.display_name }}
                  </option>
                </optgroup>
              </template>
              <option v-if="voices.length === 0" value="nari">불러오는 중</option>
            </select>
          </label>
          <button
            type="button"
            class="apply-all-button h-7 whitespace-nowrap rounded-md border border-slate-200 bg-white px-2 text-slate-500 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-700 active:scale-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
            title="현재 목소리 값을 모든 블록에 적용"
            aria-label="현재 목소리 값을 모든 블록에 적용"
            @click="emit('applyAll', 'voice')"
          >모두 적용</button>
        </div>

        <div class="order-2 hidden h-6 w-px bg-slate-200 sm:block" aria-hidden="true" />

        <div class="order-3 flex w-full min-w-0 flex-wrap items-center gap-2 sm:w-auto">
          <span class="shrink-0 text-xs font-semibold text-slate-500">감정</span>
          <div class="flex items-center gap-0.5 rounded-lg bg-slate-100 p-0.5" aria-label="감정 선택">
            <button
              v-for="emotion in emotionOptions"
              :key="emotion.id"
              type="button"
              class="rounded-md px-2 py-1 text-[10px] leading-4 font-semibold transition"
              :class="emotionUnavailable(emotion.id)
                ? 'cursor-not-allowed text-slate-300 opacity-55'
                : block.emotionId === emotion.id
                  ? 'bg-white text-studio shadow-sm ring-1 ring-slate-200 active:scale-[0.97]'
                  : 'text-slate-500 hover:text-slate-800 active:scale-[0.97]'"
              :aria-pressed="block.emotionId === emotion.id"
              :aria-disabled="emotionUnavailable(emotion.id)"
              :title="emotionUnavailable(emotion.id) ? unsupportedEmotionMessage || undefined : undefined"
              @click="selectEmotion(emotion.id)"
            >
              {{ emotion.label }}
            </button>
          </div>
          <button
            type="button"
            class="apply-all-button h-7 whitespace-nowrap rounded-md border border-slate-200 bg-white px-2 text-slate-500 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-700 active:scale-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
            title="현재 감정 값을 모든 블록에 적용"
            aria-label="현재 감정 값을 모든 블록에 적용"
            @click="emit('applyAll', 'emotion')"
          >모두 적용</button>
        </div>

        <button
          type="button"
          class="order-2 ml-auto flex size-9 shrink-0 items-center justify-center rounded-lg text-slate-400 transition hover:bg-red-50 hover:text-red-600 active:scale-[0.95] sm:order-4"
          :aria-label="`${index + 1}번 문장 삭제`"
          @click="emit('remove')"
        >
          <PhTrash :size="18" />
        </button>
      </div>

      <Transition
        enter-active-class="transition duration-150"
        enter-from-class="translate-y-1 opacity-0"
        leave-active-class="transition duration-150"
        leave-to-class="translate-y-1 opacity-0"
      >
        <p
          v-if="emotionNotice"
          class="fixed left-1/2 top-1/2 z-50 -translate-x-1/2 -translate-y-1/2 rounded-xl bg-slate-900 px-5 py-3 text-center text-sm font-semibold text-white shadow-2xl"
          role="status"
          aria-live="polite"
        >
          {{ emotionNotice }}
        </p>
      </Transition>

      <div class="mt-4 grid gap-4 md:grid-cols-3 md:gap-0">
      <div class="grid min-w-0 grid-rows-[32px_28px] gap-2 md:pr-4 lg:pr-6">
        <label class="flex self-center items-center gap-1.5 text-xs font-semibold text-slate-500">
          <PhGauge :size="16" weight="duotone" class="shrink-0 text-studio" />
          <span class="shrink-0">속도</span>
          <input
            :value="block.speed"
            type="range"
            min="0.5"
            max="2"
            step="0.05"
            class="h-1.5 min-w-12 flex-1 cursor-pointer accent-studio"
            @input="setSpeed"
          >
          <output class="w-9 text-right font-mono text-[11px] font-bold text-slate-700">
            {{ block.speed.toFixed(2) }}x
          </output>
        </label>
        <div class="flex h-7 items-center justify-center gap-1.5" aria-label="속도 미세 조절 및 전체 적용">
          <button
            type="button"
            class="flex h-7 w-10 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-500 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio active:scale-95 disabled:cursor-not-allowed disabled:opacity-35"
            aria-label="속도 0.05배 낮추기"
            :disabled="block.speed <= 0.5"
            @click="adjustSpeed(-1)"
          ><PhCaretLeft :size="14" weight="bold" /></button>
          <button
            type="button"
            class="flex h-7 w-10 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-500 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio active:scale-95 disabled:cursor-not-allowed disabled:opacity-35"
            aria-label="속도 0.05배 높이기"
            :disabled="block.speed >= 2"
            @click="adjustSpeed(1)"
          ><PhCaretRight :size="14" weight="bold" /></button>
          <button
            type="button"
            class="apply-all-button h-7 whitespace-nowrap rounded-md border border-slate-200 bg-white px-2 text-slate-500 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-700 active:scale-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
            title="현재 속도 값을 모든 블록에 적용"
            aria-label="현재 속도 값을 모든 블록에 적용"
            @click="emit('applyAll', 'speed')"
          >모두 적용</button>
        </div>
      </div>

      <div class="grid min-w-0 grid-rows-[32px_28px] gap-2 border-t border-slate-100 pt-4 md:border-t-0 md:border-l md:pt-0 md:pr-4 md:pl-4 lg:px-6">
        <label
          class="flex self-center items-center gap-1.5 text-xs font-semibold text-slate-500"
          title="전체 재생과 전체 다운로드에서 이 블록이 끝난 뒤 다음 블록이 시작되기 전의 간격입니다."
        >
          <PhClock :size="16" weight="duotone" class="shrink-0 text-studio" />
          <span class="shrink-0">블록 뒤</span>
          <input
            :value="block.pauseMs"
            type="range"
            min="0"
            max="1500"
            step="100"
            class="h-1.5 min-w-12 flex-1 cursor-pointer accent-studio"
            @input="setPause"
          >
          <output class="w-11 text-right font-mono text-[11px] font-bold text-slate-700">
            {{ (block.pauseMs / 1000).toFixed(1) }}초
          </output>
        </label>
        <div class="flex h-7 items-center justify-center gap-1.5" aria-label="블록 뒤 쉼 미세 조절 및 전체 적용">
          <button
            type="button"
            class="flex h-7 w-10 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-500 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio active:scale-95 disabled:cursor-not-allowed disabled:opacity-35"
            aria-label="블록 뒤 쉼 0.1초 줄이기"
            :disabled="block.pauseMs <= 0"
            @click="adjustPause(-1)"
          ><PhCaretLeft :size="14" weight="bold" /></button>
          <button
            type="button"
            class="flex h-7 w-10 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-500 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio active:scale-95 disabled:cursor-not-allowed disabled:opacity-35"
            aria-label="블록 뒤 쉼 0.1초 늘리기"
            :disabled="block.pauseMs >= 1500"
            @click="adjustPause(1)"
          ><PhCaretRight :size="14" weight="bold" /></button>
          <button
            type="button"
            class="apply-all-button h-7 whitespace-nowrap rounded-md border border-slate-200 bg-white px-2 text-slate-500 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-700 active:scale-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
            title="현재 블록 뒤 쉼 값을 모든 블록에 적용"
            aria-label="현재 블록 뒤 쉼 값을 모든 블록에 적용"
            @click="emit('applyAll', 'pause')"
          >모두 적용</button>
        </div>
      </div>

      <div class="grid min-w-0 grid-rows-[32px_28px] gap-2 border-t border-slate-100 pt-4 md:border-t-0 md:border-l md:pt-0 md:pl-4 lg:pl-6">
        <label class="flex self-center items-center gap-1.5 text-xs font-semibold text-slate-500">
          <PhSpeakerHigh :size="16" weight="duotone" class="shrink-0 text-studio" />
          <span class="shrink-0">볼륨</span>
          <input
            :value="Math.round(block.volume * 100)"
            type="range"
            min="0"
            max="200"
            step="5"
            class="h-1.5 min-w-10 flex-1 cursor-pointer accent-studio"
            @input="setVolume"
          >
          <output class="w-9 text-right font-mono text-[11px] font-bold text-slate-700">
            {{ Math.round(block.volume * 100) }}%
          </output>
        </label>
        <div class="flex h-7 items-center justify-center gap-1.5" aria-label="볼륨 미세 조절 및 전체 적용">
          <button
            type="button"
            class="flex h-7 w-10 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-500 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio active:scale-95 disabled:cursor-not-allowed disabled:opacity-35"
            aria-label="볼륨 5% 낮추기"
            :disabled="block.volume <= 0"
            @click="adjustVolume(-1)"
          ><PhCaretLeft :size="14" weight="bold" /></button>
          <button
            type="button"
            class="flex h-7 w-10 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-500 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio active:scale-95 disabled:cursor-not-allowed disabled:opacity-35"
            aria-label="볼륨 5% 높이기"
            :disabled="block.volume >= 2"
            @click="adjustVolume(1)"
          ><PhCaretRight :size="14" weight="bold" /></button>
          <button
            type="button"
            class="apply-all-button h-7 whitespace-nowrap rounded-md border border-slate-200 bg-white px-2 text-slate-500 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-700 active:scale-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
            title="현재 볼륨 값을 모든 블록에 적용"
            aria-label="현재 볼륨 값을 모든 블록에 적용"
            @click="emit('applyAll', 'volume')"
          >모두 적용</button>
        </div>
      </div>

      </div>
    </div>

    <div v-if="block.error" class="flex items-start gap-2 px-5 pb-4 text-sm font-medium text-red-700" role="alert">
      <PhWaveform :size="17" class="mt-0.5 shrink-0" />
      {{ block.error }}
    </div>
  </article>
</template>

<style scoped>
.apply-all-button {
  font-size: 11px;
  font-weight: 500;
  line-height: 1;
}
</style>
