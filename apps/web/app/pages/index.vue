<script setup lang="ts">
import { PhInfo, PhPlus, PhSpinnerGap, PhWaveform } from '@phosphor-icons/vue'

import type { StoryBlock } from '~~/shared/types/tts'

const store = useEditorStore()
const generation = useGenerationStore()
const {
  blocks,
  voices,
  voicesLoading,
  voicesError,
  rendering,
  renderIntent,
  downloadingSentences,
  renderError,
  playingFinal,
  finalAudioCurrentTime,
  finalAudioDuration,
} = storeToRefs(store)

const waitingForQuickPlayback = computed(() => {
  if (generation.mode !== 'quick' || generation.quickStatus !== 'loading') return false
  const waitingForFullPlayback = rendering.value && renderIntent.value === 'play'
  const waitingForSentencePlayback = blocks.value.some(block => block.status === 'generating')
  return waitingForFullPlayback || waitingForSentencePlayback
})

function focusBlock(id: string) {
  nextTick(() => {
    document.getElementById(`block-text-${id}`)?.focus()
  })
}

function splitBlock(block: StoryBlock, payload: { before: string, after: string }) {
  focusBlock(store.splitBlock(block.id, payload.before, payload.after))
}

function pasteLines(block: StoryBlock, lines: string[]) {
  focusBlock(store.replaceBlockWithLines(block.id, lines))
}

function addBlock(afterId?: string) {
  focusBlock(store.addBlock(afterId))
}

function updateProjectTitle(event: Event) {
  store.setProjectTitle((event.target as HTMLInputElement).value)
}

watch(
  () => generation.mode,
  mode => store.normalizeEmotionsForMode(mode),
  { immediate: true },
)

onMounted(async () => {
  await Promise.all([store.loadVoices(), generation.checkEngine()])
})
</script>

<template>
  <div class="min-h-[100dvh] bg-canvas">
    <Transition
      enter-active-class="transition duration-200 ease-out"
      enter-from-class="opacity-0"
      leave-active-class="transition duration-150 ease-in"
      leave-to-class="opacity-0"
    >
      <div
        v-if="waitingForQuickPlayback"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/50 px-5 backdrop-blur-[2px]"
        role="status"
        aria-live="polite"
      >
        <div class="flex w-fit max-w-[calc(100vw-2rem)] flex-col items-center rounded-2xl border border-white/15 bg-slate-950/90 px-8 py-7 text-center text-white shadow-2xl sm:px-10">
          <PhSpinnerGap :size="32" weight="bold" class="animate-spin text-blue-300" />
          <p class="mt-4 text-base font-black">모델 준비 중입니다.</p>
          <p class="mt-1.5 break-keep text-sm leading-6 font-semibold text-slate-300 sm:whitespace-nowrap">
            페이지 최초 접속 또는 새로고침 후 준비 과정에서 지연이 발생 중입니다.
          </p>
          <p class="mt-1 text-sm font-semibold text-slate-300">완료되면 자동으로 플레이됩니다.</p>
        </div>
      </div>
    </Transition>

    <EditorHeader
      :ready="generation.engineReady"
      :checked="generation.engineChecked"
      :mode="generation.mode"
      :quick-status="generation.quickStatus"
    />

    <div class="grid min-h-[calc(100dvh-64px)] md:grid-cols-[214px_minmax(0,1fr)]">
      <aside class="hidden border-r border-slate-200 bg-[#edf0f4] px-4 py-6 md:block">
        <div class="sticky top-22">
          <p class="px-2 text-xs font-black text-slate-500">프로젝트</p>
          <button
            type="button"
            class="mt-3 flex w-full items-center justify-center gap-2 rounded-xl border border-studio/25 bg-blue-50 px-3 py-2.5 text-sm font-black text-studio transition hover:border-studio/45 hover:bg-blue-100 active:scale-[0.98]"
            @click="store.createProject()"
          >
            <PhPlus :size="17" weight="bold" />
            새 오디오 추가
          </button>

          <div class="mt-3 space-y-1.5" aria-label="오디오 프로젝트 목록">
            <button
              v-for="project in store.projectList"
              :key="project.id"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left text-sm font-bold transition active:scale-[0.98]"
              :class="project.id === store.activeProjectId
                ? 'bg-white text-ink shadow-[0_5px_18px_rgba(52,66,96,0.08)] ring-1 ring-slate-200'
                : 'text-slate-500 hover:bg-white/70 hover:text-slate-800'"
              :aria-current="project.id === store.activeProjectId ? 'page' : undefined"
              @click="store.switchProject(project.id)"
            >
              <span
                class="flex size-8 shrink-0 items-center justify-center rounded-lg"
                :class="project.id === store.activeProjectId ? 'bg-blue-50 text-studio' : 'bg-slate-200/70 text-slate-500'"
              >
                <PhWaveform :size="18" weight="bold" />
              </span>
              <span class="min-w-0 flex-1 truncate">{{ project.title || '제목 없는 오디오' }}</span>
            </button>
          </div>

          <div class="mt-8 px-2">
            <p class="text-xs font-black text-slate-500">편집 안내</p>
            <div class="mt-3 space-y-2.5 text-xs leading-5 font-medium text-slate-500">
              <p>Enter를 누르면 문장이 새 블록으로 나뉩니다.</p>
              <p>Shift+Enter는 같은 블록 안에서 줄을 바꿉니다.</p>
              <p>Ctrl+Shift+V는 여러 줄을 한 블록에 붙여넣습니다.</p>
              <p>블록 뒤 시간은 전체 재생에서 다음 블록 전 간격입니다.</p>
              <p>설정과 문장은 이 기기에 자동 저장됩니다.</p>
            </div>
          </div>
        </div>
      </aside>

      <main class="min-w-0">
        <div class="studio-scrollbar mx-auto max-w-5xl px-4 pb-40 pt-7 sm:px-6 sm:pb-32 sm:pt-10 lg:px-10 lg:pb-28">
          <section class="mb-7 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
            <div class="min-w-0 flex-1">
              <label for="project-title" class="mb-1.5 block px-3 text-xs font-black text-slate-500">
                프로젝트 제목
              </label>
              <input
                id="project-title"
                :value="store.projectTitle"
                maxlength="80"
                class="w-full cursor-text rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-2xl font-black tracking-tight text-ink shadow-[0_3px_12px_rgba(52,66,96,0.05)] outline-none transition hover:border-studio/35 focus:border-studio/55 focus:ring-3 focus:ring-blue-100 placeholder:text-slate-400 sm:text-3xl"
                placeholder="프로젝트 제목"
                @input="updateProjectTitle"
              >
              <p class="mt-2 px-3 text-sm font-medium text-slate-500">
                문장마다 캐릭터와 감정을 고르고 자연스러운 흐름을 만드세요.
              </p>
            </div>

            <button
              type="button"
              class="flex h-10 shrink-0 items-center justify-center gap-2 self-start rounded-xl border border-slate-300 bg-white px-4 text-sm font-bold text-slate-700 transition hover:border-studio/40 hover:text-studio active:scale-[0.98] sm:self-auto"
              @click="addBlock()"
            >
              <PhPlus :size="17" weight="bold" />
              문장 추가
            </button>
          </section>

          <div
            v-if="generation.mode === 'pc-high' && voicesLoading"
            class="mb-5 h-12 animate-pulse rounded-xl bg-slate-200"
            aria-label="캐릭터 목록 불러오는 중"
          />
          <div
            v-else-if="generation.mode === 'pc-high' && voicesError"
            class="mb-5 flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm font-semibold text-red-700"
            role="alert"
          >
            <PhInfo :size="18" class="mt-0.5 shrink-0" />
            {{ voicesError }} AI 서버를 실행한 뒤 새로고침해 주세요.
          </div>

          <section class="space-y-3.5" aria-label="문장 편집기">
            <StoryBlock
              v-for="(block, index) in blocks"
              :key="block.id"
              :block="block"
              :index="index"
              :voices="generation.mode === 'quick' ? generation.quickVoices : voices"
              :generation-mode="generation.mode"
              @update="store.updateBlock(block.id, $event)"
              @apply-all="store.applyBlockSettingToAll(block.id, $event)"
              @split="splitBlock(block, $event)"
              @paste-lines="pasteLines(block, $event)"
              @remove="store.removeBlock(block.id)"
              @preview="store.previewBlock(block.id)"
              @download="store.downloadBlock(block.id)"
              @stop="store.pauseBlock(block.id)"
              @seek="store.seekBlock(block.id, $event)"
            />
          </section>

          <button
            type="button"
            class="mt-4 flex w-full items-center justify-center gap-2 rounded-2xl border border-dashed border-slate-300 bg-white/45 py-4 text-sm font-bold text-slate-500 transition hover:border-studio/45 hover:bg-blue-50/60 hover:text-studio active:scale-[0.995]"
            @click="addBlock(blocks.at(-1)?.id)"
          >
            <PhPlus :size="18" weight="bold" />
            새 문장 블록
          </button>

        </div>

        <TransportBar
          :sentence-count="store.populatedBlocks.length"
          :character-count="store.characterCount"
          :estimated-seconds="store.estimatedSeconds"
          :rendering="rendering"
          :render-intent="renderIntent"
          :downloading-sentences="downloadingSentences"
          :ready="generation.canGenerate"
          :playing="playingFinal"
          :current-time="finalAudioCurrentTime"
          :duration="finalAudioDuration"
          :error="renderError"
          :quick-status="generation.quickStatus"
          :quick-progress="generation.quickProgress"
          :quick-progress-label="generation.quickProgressLabel"
          @play="store.playAll()"
          @stop="store.pauseFinal()"
          @seek="store.seekFinal($event)"
          @download="store.downloadAll()"
          @download-sentences="store.downloadSentences()"
        />
      </main>
    </div>
  </div>
</template>
