import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useEditorStore } from '../app/stores/editor'
import { useGenerationStore } from '../app/stores/generation'

describe('multi-project editor store', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.unstubAllGlobals()
  })

  it('uses the first DTTS Original voice only for newly created blocks', () => {
    const store = useEditorStore()

    expect(store.blocks[0]!.voiceId).toBe('nari')
    expect(store.blocks[0]!.quickVoiceId).toBe('dtts-nari')
  })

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
          voiceId: 'nari',
          quickVoiceId: 'supertonic-f1',
          emotionId: 'normal',
          speed: 1,
          volume: 1,
          pauseMs: 500,
        }],
      }],
    })

    expect(store.blocks[0]!.text).toBe('화면에 보이는 원문')
    expect(store.blocks[0]!.quickVoiceId).toBe('supertonic-f1')
    expect(store.blocks[0]).not.toHaveProperty('emotionStrength')
    expect(store.blocks[0]).not.toHaveProperty('readingCorrectionEnabled')
    expect(store.blocks[0]).not.toHaveProperty('readingText')
    expect(store.workspaceSnapshot.projects[0]!.blocks[0]).not.toHaveProperty('readingText')
  })

  it('preserves an unavailable PC voice when the current voice catalog loads', async () => {
    const store = useEditorStore()
    store.blocks[0]!.voiceId = 'removed-legacy-voice'
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue([{
      voice_id: 'nari',
      display_name: '아리',
      description: '',
      language: 'ko',
      gender: 'female',
      tags: ['dtts-original'],
      configured_emotions: ['normal', 'happy', 'sad', 'angry'],
      missing_emotions: [],
    }]))

    await store.loadVoices()

    expect(store.blocks[0]!.voiceId).toBe('removed-legacy-voice')
  })

  it('normalizes a normal-only original voice from registry capabilities', async () => {
    const store = useEditorStore()
    store.blocks[0]!.voiceId = 'ntaeo'
    store.blocks[0]!.emotionId = 'angry'
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue([{
      voice_id: 'ntaeo',
      display_name: '태오',
      description: '밝은 남성 음성',
      language: 'ko',
      gender: 'male',
      tags: ['dtts-original', 'PC 고품질 전용'],
      configured_emotions: ['normal'],
      missing_emotions: ['happy', 'sad', 'angry'],
      engine: 'chatterbox-multilingual-v3',
    }]))

    await store.loadVoices()

    expect(store.blocks[0]!.emotionId).toBe('normal')
    expect(useGenerationStore().quickVoices.some(voice => voice.voice_id === 'ntaeo')).toBe(false)
  })

  it('blocks preview generation for an unavailable legacy quick voice', async () => {
    const store = useEditorStore()
    const generation = useGenerationStore()
    generation.setMode('quick')
    store.blocks[0]!.quickVoiceId = 'supertonic-f1'
    const synthesize = vi.spyOn(generation, 'synthesizeQuick')

    await store.previewBlock(store.blocks[0]!.id)

    expect(synthesize).not.toHaveBeenCalled()
    expect(store.blocks[0]!.error).toContain('현재 사용할 수 없습니다')
  })

  it('blocks sentence download for an unavailable PC voice', async () => {
    const store = useEditorStore()
    useGenerationStore().setMode('pc-high')
    store.voices = [{
      voice_id: 'nari',
      display_name: '아리',
      description: '',
      language: 'ko',
      gender: 'female',
      tags: ['dtts-original'],
      configured_emotions: ['normal', 'happy', 'sad', 'angry'],
      missing_emotions: [],
    }]
    store.blocks[0]!.voiceId = 'removed-legacy-voice'
    const fetch = vi.fn()
    vi.stubGlobal('$fetch', fetch)

    await store.downloadBlock(store.blocks[0]!.id)

    expect(fetch).not.toHaveBeenCalled()
    expect(store.blocks[0]!.error).toContain('현재 사용할 수 없습니다')
  })

  it('blocks full generation when any quick voice is unavailable', async () => {
    const store = useEditorStore()
    const generation = useGenerationStore()
    generation.setMode('quick')
    store.blocks.at(-1)!.quickVoiceId = 'supertonic-f1'
    const synthesize = vi.spyOn(generation, 'synthesizeQuick')

    await store.renderAll('download')

    expect(synthesize).not.toHaveBeenCalled()
    expect(store.finalAudioUrl).toBeNull()
    expect(store.renderError).toContain('현재 사용할 수 없습니다')
  })

  it('turns pasted non-empty lines into consecutive sentence blocks', () => {
    const store = useEditorStore()
    const first = store.blocks[0]!
    first.voiceId = 'njihoon'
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
    expect(store.blocks.slice(0, 5).every(block => block.voiceId === 'njihoon')).toBe(true)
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

  it('applies the current PC voice to every block and normalizes personal voice emotions', () => {
    const store = useEditorStore()
    useGenerationStore().setMode('pc-high')
    const source = store.blocks[0]!
    const target = store.blocks[1]!
    source.voiceId = 'custom-my-voice'
    source.emotionId = 'angry'
    target.voiceId = 'njihoon'
    target.emotionId = 'happy'
    source.audioUrl = 'blob:source'
    target.audioUrl = 'blob:target'
    store.finalAudioUrl = 'blob:final'
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined)

    store.applyBlockSettingToAll(source.id, 'voice')

    expect(store.blocks.every(block => block.voiceId === 'custom-my-voice')).toBe(true)
    expect(store.blocks.every(block => block.emotionId === 'normal')).toBe(true)
    expect(store.blocks.every(block => block.audioUrl === null)).toBe(true)
    expect(store.finalAudioUrl).toBeNull()
    expect(revoke).toHaveBeenCalledWith('blob:source')
    expect(revoke).toHaveBeenCalledWith('blob:target')
    expect(revoke).toHaveBeenCalledWith('blob:final')
  })

  it('applies only the quick voice while quick generation is active', () => {
    const store = useEditorStore()
    useGenerationStore().setMode('quick')
    const source = store.blocks[0]!
    const target = store.blocks[1]!
    source.quickVoiceId = 'dtts-njia'
    target.quickVoiceId = 'dtts-nari'
    target.voiceId = 'njihoon'

    store.applyBlockSettingToAll(source.id, 'voice')

    expect(store.blocks.every(block => block.quickVoiceId === 'dtts-njia')).toBe(true)
    expect(target.voiceId).toBe('njihoon')
  })

  it('normalizes the applied emotion against each target voice', () => {
    const store = useEditorStore()
    useGenerationStore().setMode('pc-high')
    const source = store.blocks[0]!
    const builtInTarget = store.blocks[1]!
    const customTarget = store.blocks[2]!
    source.emotionId = 'happy'
    builtInTarget.voiceId = 'njihoon'
    builtInTarget.emotionId = 'normal'
    customTarget.voiceId = 'custom-my-voice'
    customTarget.emotionId = 'sad'

    store.applyBlockSettingToAll(source.id, 'emotion')

    expect(source.emotionId).toBe('happy')
    expect(builtInTarget.emotionId).toBe('happy')
    expect(customTarget.emotionId).toBe('normal')
  })

  it('applies emotions to every quick voice regardless of the dormant PC voice', () => {
    const store = useEditorStore()
    useGenerationStore().setMode('quick')
    const source = store.blocks[0]!
    const target = store.blocks[1]!
    source.emotionId = 'happy'
    target.voiceId = 'custom-my-voice'
    target.emotionId = 'normal'

    store.applyBlockSettingToAll(source.id, 'emotion')

    expect(store.blocks.every(block => block.emotionId === 'happy')).toBe(true)
  })

  it('keeps sentence audio when applying only the block pause and clears full audio', () => {
    const store = useEditorStore()
    const source = store.blocks[0]!
    source.pauseMs = 900
    store.blocks[1]!.pauseMs = 200
    source.audioUrl = 'blob:source'
    store.blocks[1]!.audioUrl = 'blob:target'
    store.finalAudioUrl = 'blob:final'
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined)
    revoke.mockClear()

    store.applyBlockSettingToAll(source.id, 'pause')

    expect(store.blocks.every(block => block.pauseMs === 900)).toBe(true)
    expect(source.audioUrl).toBe('blob:source')
    expect(store.blocks[1]!.audioUrl).toBe('blob:target')
    expect(store.finalAudioUrl).toBeNull()
    expect(revoke).toHaveBeenCalledTimes(1)
    expect(revoke).toHaveBeenCalledWith('blob:final')
  })

  it('applies speed and volume to all blocks and invalidates affected audio', () => {
    const store = useEditorStore()
    const source = store.blocks[0]!
    source.speed = 1.35
    source.volume = 1.2
    store.blocks[1]!.speed = 0.9
    store.blocks[1]!.volume = 0.8
    store.blocks[1]!.audioUrl = 'blob:target'
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined)

    store.applyBlockSettingToAll(source.id, 'speed')
    store.blocks[1]!.audioUrl = 'blob:target-volume'
    store.applyBlockSettingToAll(source.id, 'volume')

    expect(store.blocks.every(block => block.speed === 1.35)).toBe(true)
    expect(store.blocks.every(block => block.volume === 1.2)).toBe(true)
    expect(store.blocks[1]!.audioUrl).toBeNull()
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

  it('preserves all emotions in quick mode', () => {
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

    expect(store.blocks[0]!.emotionId).toBe('sad')
    expect(store.projects.find(project => project.id === 'inactive-project')!.blocks[0]!.emotionId).toBe('angry')
  })

  it('preserves restored built-in emotions while quick generation is active', () => {
    const store = useEditorStore()
    useGenerationStore().setMode('quick')

    store.restore({
      blocks: [{
        text: '빠른 생성으로 복원한 문장',
        voiceId: 'nari',
        emotionId: 'happy',
      }],
    })

    expect(store.blocks[0]!.emotionId).toBe('happy')
  })

  it('restores the personal voice normal-only rule when returning to PC high quality', () => {
    const store = useEditorStore()
    const generation = useGenerationStore()
    const block = store.blocks[0]!
    block.voiceId = 'custom-my-voice'
    block.emotionId = 'angry'

    generation.setMode('pc-high')
    store.normalizeEmotionsForMode(generation.mode)

    expect(block.emotionId).toBe('normal')
  })

  it('passes the selected emotion to quick synthesis', async () => {
    const store = useEditorStore()
    const generation = useGenerationStore()
    generation.setMode('quick')
    const block = store.blocks[0]!
    block.emotionId = 'angry'
    vi.spyOn(generation, 'synthesizeQuick').mockRejectedValue(new Error('테스트 중단'))

    await store.previewBlock(block.id)

    expect(block.emotionId).toBe('angry')
    expect(generation.synthesizeQuick).toHaveBeenCalledWith(
      block.text.trim(),
      block.speed,
      block.quickVoiceId,
      'angry',
    )
  })
})
