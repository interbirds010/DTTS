<script setup lang="ts">
import { PhInfo } from '@phosphor-icons/vue'
</script>

<template>
  <aside class="flex items-start gap-2.5 rounded-xl border border-slate-200 bg-white/70 px-4 py-3 text-xs leading-5 font-medium text-slate-500" aria-label="AI 학습 데이터 출처">
    <PhInfo :size="17" weight="duotone" class="mt-0.5 shrink-0 text-studio" />
    <p>
      본 서비스의 TTS 기능은 한국지능정보사회진흥원(NIA)의
      <a
        href="https://aihub.or.kr/intrcn/guid/usagepolicy.do?currMenu=151&amp;topMenu=105"
        target="_blank"
        rel="noopener noreferrer"
        class="font-bold text-slate-700 underline decoration-slate-300 underline-offset-2 transition hover:text-studio"
      >AI Hub에서 제공하는 데이터</a>를 활용하여 개발되었습니다.
    </p>
  </aside>
</template>
