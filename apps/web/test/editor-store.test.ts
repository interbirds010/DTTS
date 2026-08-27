import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useEditorStore } from '../app/stores/editor'
import { useGenerationStore } from '../app/stores/generation'

describe('multi-project editor store', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('keeps each project intact while creating and switching projects', () => {
    const store = useEditorStore()
    const firstProjectId = store.activeProjectId
    store.setProjectTitle('첫 번째 오디오')
    store.updateBlock(store.blocks[0]!.id, { text: '첫 번째 프로젝트 문장' })

    store.createProject()
    const secondProjectId = store.activeProjectId
    expect(store.projects).toHaveLength(2)
    expect(store.projectTitle).toBe('새 오디오 스토리')
    expect(store.blocks).toHaveLength(1)
    expect(store.blocks[0]!.text).toBe('')

    store.setProjectTitle('두 번째 오디오')
    store.updateBlock(store.blocks[0]!.id, { text: '두 번째 프로젝트 문장' })
    store.switchProject(firstProjectId)
    expect(store.projectTitle).toBe('첫 번째 오디오')
    expect(store.blocks[0]!.text).toBe('첫 번째 프로젝트 문장')

    store.switchProject(secondProjectId)
    expect(store.projectTitle).toBe('두 번째 오디오')
    expect(store.blocks[0]!.text).toBe('두 번째 프로젝트 문장')
  })

  it('plays an existing full audio without regenerating it', async () => {
    const store = useEditorStore()
    store.finalAudioUrl = 'blob:existing-audio'
    const play = vi.spyOn(store, 'playFinal').mockResolvedValue(undefined)
    const render = vi.spyOn(store, 'renderAll').mockResolvedValue(undefined)

    await store.playAll()

    expect(play).toHaveBeenCalledOnce()
    expect(render).not.toHaveBeenCalled()
  })

  it('generates missing full audio before downloading it', async () => {
    const store = useEditorStore()
    const render = vi.spyOn(store, 'renderAll').mockImplementation(async () => {
      store.finalAudioUrl = 'blob:new-audio'
    })
    const download = vi.spyOn(store, 'downloadFinal').mockImplementation(() => undefined)

    await store.downloadAll()

    expect(render).toHaveBeenCalledWith('download')
    expect(download).toHaveBeenCalledOnce()
  })

  it('drops legacy reading-correction data and keeps the source text', () => {
    const store = useEditorStore()
    store.restoreWorkspace({
      activeProjectId: 'legacy-project',
      projects: [{
        id: 'legacy-project',
        title: '이전 프로젝트',
        createdAt: 1,
        updatedAt: 1,
        blocks: [{
          id: 'legacy-block',
          text: '화면에 보이는 원문',
          readingCorrectionEnabled: true,
          readingText: '예전에 저장된 보정문',
          voiceId: 'ari',
          quickVoiceId: 'supertonic-f1',
          emotionId: 'normal',
          speed: 1,
          volume: 1,
          pauseMs: 500,
        }],
      }],
    })

    expect(store.blocks[0]!.text).toBe('화면에 보이는 원문')
    expect(store.blocks[0]).not.toHaveProperty('emotionStrength')
    expect(store.blocks[0]).not.toHaveProperty('readingCorrectionEnabled')
    expect(store.blocks[0]).not.toHaveProperty('readingText')
    expect(store.workspaceSnapshot.projects[0]!.blocks[0]).not.toHaveProperty('readingText')
  })

  it('turns pasted non-empty lines into consecutive sentence blocks', () => {
    const store = useEditorStore()
    const first = store.blocks[0]!
    first.voiceId = 'jihoon'
    first.emotionId = 'angry'
    first.speed = 1.3

    store.replaceBlockWithLines(first.id, [
      '네가 이긴 것 같지?',
      '착각하지 마. 난 고통 같은 거 몰라.',
      '',
      '네가 나한테 얻어낼 수 있는 건 아무것도 없어.',
      '그러니까 네 마음대로 해봐.',
      '난 네가 재미없어지기 시작했거든.',
    ])

    expect(store.blocks.slice(0, 5).map(block => block.text)).toEqual([
      '네가 이긴 것 같지?',
      '착각하지 마. 난 고통 같은 거 몰라.',
      '네가 나한테 얻어낼 수 있는 건 아무것도 없어.',
      '그러니까 네 마음대로 해봐.',
      '난 네가 재미없어지기 시작했거든.',
    ])
    expect(store.blocks.slice(0, 5).every(block => block.voiceId === 'jihoon')).toBe(true)
    expect(store.blocks.slice(0, 5).every(block => block.emotionId === 'angry')).toBe(true)
    expect(store.blocks.slice(0, 5).every(block => block.speed === 1.3)).toBe(true)
  })

  it('normalizes personal voices when selecting a voice or changing emotion', () => {
    const store = useEditorStore()
    useGenerationStore().setMode('pc-high')
    const block = store.blocks[0]!
    store.updateBlock(block.id, { emotionId: 'happy' })
    expect(block.emotionId).toBe('happy')

    store.updateBlock(block.id, { voiceId: 'custom-my-voice' })
    expect(block.emotionId).toBe('normal')

    store.updateBlock(block.id, { emotionId: 'angry' })
    expect(block.emotionId).toBe('normal')
  })

  it('normalizes saved personal voice projects while restoring them', () => {
    const store = useEditorStore()
    store.restore({
      blocks: [{
        text: '예전에 저장된 개인 목소리 문장',
        voiceId: 'custom-saved-voice',
        emotionId: 'sad',
      }],
    })

    expect(store.blocks[0]!.voiceId).toBe('custom-saved-voice')
    expect(store.blocks[0]!.emotionId).toBe('normal')
  })

  it('normalizes all emotions in quick mode and rejects later emotion updates', () => {
    const store = useEditorStore()
    const generation = useGenerationStore()
    generation.setMode('pc-high')
    store.updateBlock(store.blocks[0]!.id, { emotionId: 'happy' })
    store.projects.push({
      id: 'inactive-project',
      title: '다른 프로젝트',
      blocks: [{ ...store.blocks[0]!, id: 'inactive-block', emotionId: 'angry' }],
      createdAt: 1,
      updatedAt: 1,
    })

    generation.setMode('quick')
    store.normalizeEmotionsForMode(generation.mode)
    store.updateBlock(store.blocks[0]!.id, { emotionId: 'sad' })

    expect(store.blocks.every(block => block.emotionId === 'normal')).toBe(true)
    expect(store.projects.every(project => project.blocks.every(block => block.emotionId === 'normal'))).toBe(true)
  })

  it('normalizes restored built-in emotions while quick generation is active', () => {
    const store = useEditorStore()
    useGenerationStore().setMode('quick')

    store.restore({
      blocks: [{
        text: '빠른 생성으로 복원한 문장',
        voiceId: 'ari',
        emotionId: 'happy',
      }],
    })

    expect(store.blocks[0]!.emotionId).toBe('normal')
  })

  it('normalizes stale emotion state before quick synthesis starts', async () => {
    const store = useEditorStore()
    const generation = useGenerationStore()
    generation.setMode('quick')
    const block = store.blocks[0]!
    block.emotionId = 'angry'
    vi.spyOn(generation, 'synthesizeQuick').mockRejectedValue(new Error('테스트 중단'))

    await store.previewBlock(block.id)

    expect(block.emotionId).toBe('normal')
    expect(generation.synthesizeQuick).toHaveBeenCalledOnce()
  })
})
