<script setup lang="ts">
import { PhCheckCircle, PhCloudSlash, PhLightning, PhSlidersHorizontal, PhSpinnerGap, PhWaveform } from '@phosphor-icons/vue'

import type { GenerationMode } from '~~/shared/types/tts'

defineProps<{
  ready: boolean
  checked: boolean
  mode: GenerationMode
  quickStatus: 'idle' | 'cached' | 'loading' | 'ready' | 'error'
}>()
</script>

<template>
  <header class="sticky top-0 z-30 flex h-16 items-center border-b border-slate-200 bg-white/95 px-4 backdrop-blur sm:px-6">
    <div class="flex min-w-0 items-center gap-3">
      <div class="flex size-9 shrink-0 items-center justify-center rounded-xl bg-studio text-white shadow-[0_6px_18px_rgba(49,95,214,0.24)]">
        <PhWaveform :size="22" weight="bold" />
      </div>
      <div class="min-w-0">
        <p class="truncate text-sm font-black tracking-tight text-ink">DTTS Studio</p>
        <p class="hidden text-[11px] font-semibold text-slate-400 sm:block">로컬 AI 보이스 에디터</p>
      </div>
    </div>

    <div class="ml-auto flex items-center gap-2">
      <NuxtLink
        to="/settings/voice-engine"
        class="hidden items-center gap-2 rounded-xl border px-3 py-2 text-xs font-bold transition hover:border-studio/40 hover:shadow-sm active:scale-[0.98] sm:flex"
        :class="mode === 'quick'
          ? 'border-blue-200 bg-blue-50 text-studio'
          : ready
          ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
          : 'border-slate-200 bg-slate-50 text-slate-500'"
        aria-live="polite"
        aria-label="빠른 생성 상태 확인 및 설정 열기"
      >
        <PhSpinnerGap v-if="mode === 'quick' && quickStatus === 'loading'" :size="17" weight="bold" class="animate-spin" />
        <PhCheckCircle v-else-if="mode === 'quick' && quickStatus === 'ready'" :size="17" weight="fill" />
        <PhLightning v-else-if="mode === 'quick'" :size="17" weight="fill" />
        <PhCheckCircle v-else-if="ready" :size="17" weight="fill" />
        <PhCloudSlash v-else :size="17" />
        {{ mode === 'quick'
          ? quickStatus === 'loading' ? '빠른 생성 준비 중…' : quickStatus === 'ready' ? '빠른 생성 준비 완료' : quickStatus === 'cached' ? '빠른 모델 다운로드 완료' : '빠른 모델 다운로드 필요'
          : !checked ? '엔진 확인 중' : ready ? '로컬 GPU 연결됨' : 'AI 엔진 연결 필요' }}
      </NuxtLink>

      <NuxtLink
        to="/settings/voice-engine"
        class="flex h-10 items-center gap-2 whitespace-nowrap rounded-xl border border-slate-200 bg-white px-3 text-xs font-black text-slate-700 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio active:scale-[0.98] sm:px-4"
        aria-label="음성 생성 설정 열기"
      >
        <PhSlidersHorizontal :size="18" weight="bold" />
        <span class="hidden sm:inline">설정</span>
      </NuxtLink>
    </div>
  </header>
</template>
