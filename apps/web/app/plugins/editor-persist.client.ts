export default defineNuxtPlugin((nuxtApp) => {
  const store = useEditorStore()
  const storageKey = 'dtts-editor-workspace-v2'
  const legacyStorageKey = 'dtts-editor-v1'

  // 서버가 렌더링한 초기 화면의 hydration이 끝난 뒤 로컬 초안을 복원한다.
  nuxtApp.hook('app:mounted', () => {
    const saved = localStorage.getItem(storageKey)
    if (saved) {
      try {
        store.restoreWorkspace(JSON.parse(saved) as unknown)
      }
      catch {
        localStorage.removeItem(storageKey)
      }
    }
    else {
      const legacy = localStorage.getItem(legacyStorageKey)
      if (legacy) {
        try {
          store.restore(JSON.parse(legacy) as { projectTitle?: unknown, blocks?: unknown })
        }
        catch {
          localStorage.removeItem(legacyStorageKey)
        }
      }
    }

    const save = () => {
      localStorage.setItem(storageKey, JSON.stringify(store.workspaceSnapshot))
    }
    save()

    let timer: ReturnType<typeof setTimeout> | undefined
    store.$subscribe(() => {
      clearTimeout(timer)
      timer = setTimeout(save, 250)
    })
  })
})
