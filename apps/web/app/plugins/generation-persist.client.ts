export default defineNuxtPlugin((nuxtApp) => {
  const store = useGenerationStore()
  const storageKey = 'dtts-generation-mode-v1'
  const quickDownloadedKey = 'dtts-quick-model-downloaded-v1'

  nuxtApp.hook('app:mounted', () => {
    store.restoreMode(localStorage.getItem(storageKey))
    store.restoreQuickDownloaded(localStorage.getItem(quickDownloadedKey))

    // 다운로드된 모델은 페이지 진입 시 캐시에서 바로 실행 준비를 시작합니다.
    if (store.mode === 'quick' && store.quickDownloaded) {
      void store.prepareQuickEngine().catch(() => undefined)
    }

    store.$subscribe((_mutation, state) => {
      localStorage.setItem(storageKey, state.mode)
      localStorage.setItem(quickDownloadedKey, String(state.quickDownloaded))
    })
  })
})
