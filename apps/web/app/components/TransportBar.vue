<script setup lang="ts">
import {
  PhDownloadSimple,
  PhPause,
  PhPlay,
  PhSpinnerGap,
} from '@phosphor-icons/vue'

const props = defineProps<{
  sentenceCount: number
  characterCount: number
  estimatedSeconds: number
  rendering: boolean
  renderIntent: 'play' | 'download' | null
  downloadingSentences: boolean
  ready: boolean
  playing: boolean
  currentTime: number
  duration: number
  error: string | null
  quickStatus: 'idle' | 'cached' | 'loading' | 'ready' | 'error'
  quickProgress: number
  quickProgressLabel: string
}>()

const emit = defineEmits<{
  play: []
  stop: []
  download: []
  downloadSentences: []
  seek: [seconds: number]
}>()

function formatDuration(seconds: number): string {
  const minutes = Math.floor(seconds / 60)
  const rest = Math.round(seconds % 60)
  return `${minutes}:${String(rest).padStart(2, '0')}`
}

function formatPlaybackTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '0:00'
  const minutes = Math.floor(seconds / 60)
  const rest = Math.floor(seconds % 60)
  return `${minutes}:${String(rest).padStart(2, '0')}`
}

function seekAudio(event: Event) {
  emit('seek', Number((event.target as HTMLInputElement).value))
}

const seekProgress = computed(() => {
  if (!props.duration) return 0
  return Math.min(100, Math.max(0, props.currentTime / props.duration * 100))
})
</script>

<template>
  <div class="fixed inset-x-0 bottom-0 z-30 border-t border-slate-200 bg-white/96 px-4 py-3 shadow-[0_-12px_30px_rgba(52,66,96,0.08)] backdrop-blur sm:px-6 md:left-[214px]">
    <div class="mx-auto flex max-w-6xl flex-wrap items-center gap-3">
      <div class="hidden min-w-0 items-center gap-4 text-xs font-bold text-slate-500 sm:flex">
        <span>{{ sentenceCount }}문장</span>
        <span>{{ characterCount }}자</span>
        <span class="font-mono">예상 {{ formatDuration(estimatedSeconds) }}</span>
      </div>

      <p v-if="error" class="order-last w-full text-sm font-semibold text-red-700 sm:order-none sm:ml-2 sm:w-auto sm:flex-1" role="alert">
        {{ error }}
      </p>
      <p
        v-else-if="quickStatus === 'loading'"
        class="order-last w-full text-xs font-bold text-studio sm:order-none sm:ml-2 sm:w-auto sm:flex-1"
        role="status"
      >
        {{ quickProgressLabel }} · {{ quickProgress }}%
      </p>
      <div v-else class="hidden sm:block" />

      <div class="order-first flex min-w-[280px] flex-1 items-center gap-2.5 sm:order-none">
        <button
          type="button"
          class="flex size-10 shrink-0 items-center justify-center rounded-full border transition active:scale-[0.96] disabled:cursor-not-allowed disabled:opacity-45"
          :class="playing
            ? 'border-studio bg-studio text-white'
            : 'border-blue-200 bg-blue-50 text-studio hover:bg-blue-100'"
          :aria-label="playing ? '전체 오디오 일시정지' : '전체 오디오 재생'"
          :disabled="!playing && (rendering || downloadingSentences || !ready || sentenceCount === 0)"
          @click="playing ? emit('stop') : emit('play')"
        >
          <PhSpinnerGap v-if="rendering && renderIntent === 'play'" :size="19" weight="bold" class="animate-spin" />
          <PhPause v-else-if="playing" :size="18" weight="fill" />
          <PhPlay v-else :size="18" weight="fill" />
        </button>

        <input
          :value="currentTime"
          :max="duration || 0"
          type="range"
          min="0"
          step="0.05"
          class="h-1.5 min-w-0 flex-1 cursor-pointer appearance-none rounded-full bg-slate-200 accent-studio disabled:cursor-not-allowed disabled:opacity-60"
          :style="{ background: `linear-gradient(to right, #315fd6 ${seekProgress}%, #e2e8f0 ${seekProgress}%)` }"
          aria-label="전체 오디오 재생 위치"
          :disabled="!duration"
          @input="seekAudio"
        >
        <output class="shrink-0 font-mono text-xs font-bold tabular-nums text-slate-600">
          {{ formatPlaybackTime(currentTime) }}
          <span class="text-slate-400">/ {{ formatPlaybackTime(duration) }}</span>
        </output>
      </div>

      <button
        type="button"
        class="flex min-h-11 items-center justify-center gap-2 whitespace-nowrap rounded-xl border border-slate-300 bg-white px-4 text-sm font-black text-slate-700 transition hover:border-studio/40 hover:text-studio active:scale-[0.98] disabled:cursor-not-allowed disabled:border-slate-200 disabled:text-slate-400 sm:px-5"
        :disabled="rendering || downloadingSentences || !ready || sentenceCount === 0"
        @click="emit('download')"
      >
        <PhSpinnerGap v-if="rendering && renderIntent === 'download'" :size="19" weight="bold" class="animate-spin" />
        <PhDownloadSimple v-else :size="19" weight="bold" />
        {{ rendering && renderIntent === 'download' ? '전체 생성 중' : '전체 다운로드' }}
      </button>

      <button
        type="button"
        class="flex min-h-11 items-center justify-center gap-2 whitespace-nowrap rounded-xl border border-slate-300 bg-white px-4 text-sm font-black text-slate-700 transition hover:border-studio/40 hover:text-studio active:scale-[0.98] disabled:cursor-not-allowed disabled:border-slate-200 disabled:text-slate-400 sm:px-5"
        :disabled="rendering || downloadingSentences || !ready || sentenceCount === 0"
        @click="emit('downloadSentences')"
      >
        <PhSpinnerGap v-if="downloadingSentences" :size="19" weight="bold" class="animate-spin" />
        <PhDownloadSimple v-else :size="19" weight="bold" />
        {{ downloadingSentences ? '문장 생성 중' : '문장별 다운로드' }}
      </button>
    </div>
  </div>
</template>
