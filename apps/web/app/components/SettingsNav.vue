<script setup lang="ts">
import { PhScroll, PhWaveform } from '@phosphor-icons/vue'

const route = useRoute()

const items = [
  { to: '/settings/voice-engine', label: '음성 생성', icon: PhWaveform },
  { to: '/settings/licenses', label: '오픈소스 및 데이터 라이선스', icon: PhScroll },
]
</script>

<template>
  <nav aria-label="설정 메뉴" class="mt-6 flex gap-1 overflow-x-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-sm">
    <NuxtLink
      v-for="item in items"
      :key="item.to"
      :to="item.to"
      class="flex h-10 shrink-0 items-center gap-2 rounded-lg px-3 text-xs font-black transition sm:px-4 sm:text-sm"
      :class="route.path === item.to
        ? 'bg-blue-50 text-studio'
        : 'text-slate-500 hover:bg-slate-50 hover:text-slate-700'"
      :aria-current="route.path === item.to ? 'page' : undefined"
    >
      <component :is="item.icon" :size="18" weight="bold" />
      {{ item.label }}
    </NuxtLink>
  </nav>
</template>
