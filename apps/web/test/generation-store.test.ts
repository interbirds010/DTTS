import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useGenerationStore } from '../app/stores/generation'

describe('generation preference store', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.unstubAllGlobals()
  })

  it('uses quick generation by default', () => {
    const store = useGenerationStore()

    expect(store.mode).toBe('quick')
    expect(store.modeLabel).toBe('빠른 생성')
    expect(store.quickVoices).toHaveLength(8)
    expect(store.quickVoices.map(voice => voice.display_name)).toEqual([
      '아리', '서아', '유나', '지아', '민준', '지훈', '도윤', '하람',
    ])
    expect(store.quickVoices.every(voice => voice.configured_emotions.length === 4)).toBe(true)
    expect(store.canGenerate).toBe(true)
    expect(store.quickDownloaded).toBe(false)
  })

  it('restores only a supported generation mode', () => {
    const store = useGenerationStore()

    store.restoreMode('pc-high')
    expect(store.mode).toBe('pc-high')
    expect(store.modeLabel).toBe('PC 고품질')

    store.restoreMode('unknown')
    expect(store.mode).toBe('quick')
  })

  it('restores a downloaded browser model without pretending it is initialized', () => {
    const store = useGenerationStore()

    store.restoreQuickDownloaded('true')

    expect(store.quickDownloaded).toBe(true)
    expect(store.quickStatus).toBe('cached')
    expect(store.quickProgressLabel).toBe('다운로드 완료')
  })

  it('loads the optional Chatterbox installation status', async () => {
    const fetch = vi.fn().mockResolvedValue({
      engine: 'chatterbox-multilingual-v3',
      display_name: 'Chatterbox Multilingual V3',
      state: 'available',
      installed: false,
      installable: true,
      progress: 0,
      stage_label: '설치할 수 있습니다.',
      estimated_download_gb: 6.5,
      required_free_disk_gb: 12,
      free_disk_gb: 40,
      minimum_vram_gb: 5.5,
      gpu_name: 'NVIDIA GPU',
      gpu_vram_gb: 6,
      blockers: [],
      requires_engine_switch: true,
      error: null,
    })
    vi.stubGlobal('$fetch', fetch)
    const store = useGenerationStore()

    await store.checkChatterbox()

    expect(fetch).toHaveBeenCalledWith('/api/optional-engines/chatterbox')
    expect(store.chatterboxStatus?.installable).toBe(true)
  })

  it('starts Chatterbox installation only once while a job is running', async () => {
    const fetch = vi.fn().mockResolvedValue({ state: 'installing' })
    vi.stubGlobal('$fetch', fetch)
    const store = useGenerationStore()

    await store.installChatterbox()
    await store.installChatterbox()

    expect(fetch).toHaveBeenCalledOnce()
    expect(fetch).toHaveBeenCalledWith('/api/optional-engines/chatterbox/install', { method: 'POST' })
  })
})
