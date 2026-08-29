<script setup lang="ts">
import {
  PhArrowLeft,
  PhArrowSquareOut,
  PhBookOpenText,
  PhBrowser,
  PhCaretDown,
  PhCpu,
  PhFileText,
  PhMicrophone,
  PhScroll,
  PhWaveform,
  PhX,
} from '@phosphor-icons/vue'

interface NoticeSection {
  id: string
  title: string
  content: string
  license_files: string[]
}

interface LicenseFile {
  name: string
  content: string
}

interface LicenseResponse {
  app_version: string
  updated_at: string
  notice: string
  sections: NoticeSection[]
  license_files: LicenseFile[]
}

const { data, status, error, refresh } = await useFetch<LicenseResponse>('/api/third-party-licenses')
const selectedDocument = ref<{ title: string, content: string } | null>(null)
const documentDialog = ref<HTMLDialogElement | null>(null)
const showFullNotices = ref(false)

const primaryComponentDefinitions = [
  { sectionNumber: '1', name: 'Supertonic 3', purpose: '빠른 생성 및 DTTS Original Voice', icon: PhWaveform },
  { sectionNumber: '2', name: '국립국어원 한국어기초사전', purpose: '한국어 발음 데이터', icon: PhBookOpenText },
  { sectionNumber: '3', name: 'GPT-SoVITS', purpose: 'PC 고품질 음성 생성', icon: PhCpu },
  { sectionNumber: '4', name: 'Chatterbox Multilingual V3', purpose: '개인 목소리 생성 선택 엔진', icon: PhMicrophone },
  { sectionNumber: '5', name: 'ONNX Runtime Web', purpose: '브라우저 로컬 AI 실행', icon: PhBrowser },
]

const sectionLabels: Record<string, string> = {
  '1': 'Supertonic 3 · DTTS Original Voice',
  '2': '국립국어원 한국어기초사전',
  '3': 'GPT-SoVITS',
  '4': 'Chatterbox Multilingual V3 · Perth',
  '5': 'ONNX Runtime Web · 웹 구성요소',
  '6': '기타 Python 런타임 구성요소',
  '7': '현재 배포에 포함하지 않는 항목',
}

const productSections = computed(() => data.value?.sections.filter(section => /^\d+\./.test(section.title)) || [])
const licenseFilesByName = computed(() => new Map(data.value?.license_files.map(file => [file.name, file]) || []))
const primaryComponents = computed(() => primaryComponentDefinitions.map((definition) => {
  const section = productSections.value.find(candidate => candidate.title.startsWith(`${definition.sectionNumber}.`))
  return {
    ...definition,
    license: section ? extractNoticeField(section.content, ['Model license', 'License']) : '-',
  }
}))

function extractNoticeField(content: string, fieldNames: string[]): string {
  for (const line of content.split(/\r?\n/)) {
    for (const fieldName of fieldNames) {
      const prefix = `${fieldName}:`
      if (line.startsWith(prefix)) return line.slice(prefix.length).trim().replace(/,\s*dated\b.*$/i, '')
    }
  }
  return '-'
}

function displayTitle(section: NoticeSection): string {
  const number = section.title.match(/^(\d+)\./)?.[1]
  return number ? sectionLabels[number] || section.title : section.title
}

function openDocument(title: string, content: string) {
  selectedDocument.value = { title, content }
  nextTick(() => documentDialog.value?.showModal())
}

function openLicenseFile(name: string) {
  const file = licenseFilesByName.value.get(name)
  if (file) openDocument(file.name, file.content)
}

function closeDocument() {
  documentDialog.value?.close()
  selectedDocument.value = null
}

function toggleFullNotices() {
  showFullNotices.value = !showFullNotices.value
  if (showFullNotices.value) {
    nextTick(() => document.getElementById('full-license-notices')?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
  }
}

useHead({ title: '오픈소스 및 데이터 라이선스 · DTTS Studio' })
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

      <header class="mt-8 max-w-3xl">
        <div class="flex items-center gap-3">
          <span class="flex size-11 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-studio">
            <PhScroll :size="24" weight="duotone" />
          </span>
          <div>
            <p class="text-xs font-black tracking-wide text-studio">설정</p>
            <h1 class="break-keep text-3xl font-black tracking-tight text-ink sm:text-4xl">오픈소스 및 데이터 라이선스</h1>
          </div>
        </div>
        <p class="mt-4 max-w-2xl text-sm leading-6 font-medium text-slate-600 sm:text-base">
          DTTS는 여러 오픈소스 소프트웨어와 공개 데이터를 사용합니다.<br class="hidden sm:block">
          각 구성요소의 라이선스와 저작권 고지는 아래에서 확인할 수 있습니다.
        </p>
      </header>

      <SettingsNav />

      <div v-if="status === 'pending'" class="mt-8 rounded-2xl border border-slate-200 bg-white p-8 text-center text-sm font-bold text-slate-500" role="status">
        라이선스 고지를 불러오는 중입니다.
      </div>

      <div v-else-if="error" class="mt-8 rounded-2xl border border-red-200 bg-red-50 p-6" role="alert">
        <p class="text-sm font-black text-red-700">라이선스 고지를 불러오지 못했습니다.</p>
        <button type="button" class="mt-3 rounded-lg border border-red-200 bg-white px-3 py-2 text-xs font-black text-red-700" @click="refresh()">
          다시 불러오기
        </button>
      </div>

      <div v-else class="mt-8">
        <section aria-labelledby="primary-components-title">
          <h2 id="primary-components-title" class="text-sm font-black text-ink">주요 구성요소</h2>
          <ul class="mt-3 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
            <li
              v-for="(component, index) in primaryComponents"
              :key="component.sectionNumber"
              class="flex items-center gap-3 px-4 py-4 sm:px-5"
              :class="index ? 'border-t border-slate-100' : ''"
            >
              <span class="flex size-10 shrink-0 items-center justify-center rounded-xl bg-slate-50 text-studio">
                <component :is="component.icon" :size="21" weight="duotone" />
              </span>
              <div class="min-w-0 flex-1 sm:flex sm:items-center sm:justify-between sm:gap-4">
                <div class="min-w-0">
                  <h3 class="break-keep text-sm font-black text-ink sm:text-base">{{ component.name }}</h3>
                  <p class="mt-0.5 text-xs font-medium text-slate-500">{{ component.purpose }}</p>
                </div>
                <p class="mt-2 w-fit rounded-md bg-slate-100 px-2 py-1 text-[11px] font-black text-slate-600 sm:mt-0 sm:shrink-0">
                  {{ component.license }}
                </p>
              </div>
            </li>
          </ul>
        </section>

        <div class="mt-6 flex flex-col items-start gap-3 border-t border-slate-200 pt-6 sm:flex-row sm:items-center sm:justify-between">
          <p class="text-xs leading-5 font-medium text-slate-500">
            앱 버전 {{ data?.app_version || '-' }} · 고지 갱신일 {{ data?.updated_at || '-' }}
          </p>
          <button
            type="button"
            class="inline-flex min-h-10 w-full items-center justify-center gap-2 rounded-xl border border-slate-300 bg-white px-4 text-sm font-black text-slate-700 transition hover:border-studio/40 hover:bg-blue-50 hover:text-studio sm:w-auto"
            :aria-expanded="showFullNotices"
            aria-controls="full-license-notices"
            @click="toggleFullNotices"
          >
            <PhScroll :size="18" weight="bold" />
            {{ showFullNotices ? '전체 라이선스 닫기' : '전체 오픈소스 라이선스 보기' }}
            <PhCaretDown :size="16" weight="bold" class="transition" :class="showFullNotices ? 'rotate-180' : ''" />
          </button>
        </div>

        <section v-if="showFullNotices" id="full-license-notices" class="mt-10 scroll-mt-6 border-t border-slate-300 pt-8" aria-labelledby="full-license-notices-title">
          <header class="max-w-2xl">
            <p class="text-xs font-black tracking-wide text-studio">상세 고지</p>
            <h2 id="full-license-notices-title" class="mt-1 text-xl font-black text-ink sm:text-2xl">전체 오픈소스 라이선스</h2>
            <p class="mt-2 text-sm leading-6 font-medium text-slate-500">
              제공자, 가공 및 변경 사항, 전체 attribution과 원문을 확인할 수 있습니다.
            </p>
          </header>

          <div class="mt-5 grid gap-3">
            <details
              v-for="section in productSections"
              :key="section.id"
              class="group rounded-2xl border border-slate-200 bg-white"
            >
              <summary class="flex cursor-pointer list-none items-center gap-3 p-4 sm:p-5">
                <span class="flex size-9 shrink-0 items-center justify-center rounded-lg bg-slate-50 text-studio">
                  <PhFileText :size="19" weight="duotone" />
                </span>
                <span class="min-w-0 flex-1 text-sm font-black text-ink sm:text-base">{{ displayTitle(section) }}</span>
                <span class="text-xl font-medium text-slate-400 group-open:hidden" aria-hidden="true">+</span>
                <span class="hidden text-xl font-medium text-slate-400 group-open:inline" aria-hidden="true">−</span>
              </summary>

              <div class="border-t border-slate-100 px-4 pb-5 pt-4 sm:px-5">
                <pre class="whitespace-pre-wrap break-words font-sans text-xs leading-6 font-medium text-slate-600 sm:text-sm">{{ section.content }}</pre>
                <div v-if="section.license_files.length" class="mt-5 flex flex-wrap gap-2 border-t border-slate-100 pt-4">
                  <button
                    v-for="fileName in section.license_files"
                    :key="fileName"
                    type="button"
                    class="inline-flex min-h-9 max-w-full items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-left text-xs font-black text-slate-600 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio"
                    @click="openLicenseFile(fileName)"
                  >
                    <PhArrowSquareOut :size="16" weight="bold" class="shrink-0" />
                    <span class="break-all">{{ fileName }} 전문 보기</span>
                  </button>
                </div>
              </div>
            </details>

            <section class="rounded-2xl border border-slate-200 bg-white p-4 sm:p-5" aria-labelledby="all-license-files-title">
              <h3 id="all-license-files-title" class="text-sm font-black text-ink sm:text-base">라이선스 및 상세 고지 원문</h3>
              <p class="mt-1 text-xs leading-5 font-medium text-slate-500">Setup에도 포함되는 원본 파일을 수정 없이 표시합니다.</p>
              <div class="mt-4 flex flex-wrap gap-2">
                <button
                  type="button"
                  class="inline-flex min-h-9 max-w-full items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-3 text-left text-xs font-black text-studio"
                  @click="openDocument('THIRD_PARTY_NOTICES.txt', data?.notice || '')"
                >
                  <PhFileText :size="16" weight="bold" class="shrink-0" />
                  <span class="break-all">THIRD_PARTY_NOTICES.txt</span>
                </button>
                <button
                  v-for="file in data?.license_files"
                  :key="file.name"
                  type="button"
                  class="inline-flex min-h-9 max-w-full items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-left text-xs font-black text-slate-600 transition hover:border-studio/35 hover:bg-blue-50 hover:text-studio"
                  @click="openDocument(file.name, file.content)"
                >
                  <PhFileText :size="16" weight="bold" class="shrink-0" />
                  <span class="break-all">{{ file.name }}</span>
                </button>
              </div>
            </section>
          </div>
        </section>
      </div>
    </main>

    <dialog ref="documentDialog" class="m-auto h-[min(82dvh,760px)] w-[min(92vw,880px)] rounded-2xl border border-slate-200 bg-white p-0 shadow-2xl backdrop:bg-slate-950/45" @close="selectedDocument = null">
      <div v-if="selectedDocument" class="flex h-full flex-col">
        <header class="flex items-center justify-between gap-4 border-b border-slate-200 px-5 py-4">
          <h2 class="truncate text-sm font-black text-ink sm:text-base">{{ selectedDocument.title }}</h2>
          <button type="button" class="flex size-9 shrink-0 items-center justify-center rounded-lg text-slate-500 hover:bg-slate-100" aria-label="원문 닫기" @click="closeDocument">
            <PhX :size="20" weight="bold" />
          </button>
        </header>
        <pre class="studio-scrollbar min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words p-5 font-mono text-[11px] leading-5 text-slate-700 sm:p-6 sm:text-xs">{{ selectedDocument.content }}</pre>
      </div>
    </dialog>
  </div>
</template>
