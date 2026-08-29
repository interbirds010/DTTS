import { defineStore } from 'pinia'

import type {
  EditorProject,
  EditorWorkspaceSnapshot,
  EmotionId,
  GenerationMode,
  QuickVoiceId,
  RenderRequest,
  StoryBlock,
  StoryBlockSetting,
  VoiceSummary,
} from '~~/shared/types/tts'
import { normalizeVoiceEmotion, normalizeVoiceSummaryEmotion } from '../../shared/utils/voice'
import { useGenerationStore } from './generation'

let blockSequence = 10
let projectSequence = 2
let activeAudio: HTMLAudioElement | null = null
let activeAudioBlockId: string | null = null
let activeAudioIsFinal = false
const previewCache = new Map<string, Blob>()
const previewCacheLimit = 30
const synthesisCacheVersion = 'prosody-v35-nari-f2-safe-style'
const availableQuickVoiceIds = new Set<QuickVoiceId>([
  'dtts-nari',
  'dtts-nseoa',
  'dtts-nyuna',
  'dtts-njia',
  'dtts-nminjun',
  'dtts-njihoon',
  'dtts-ndoyoon',
  'dtts-nharam',
])

function requireQuickVoice(block: StoryBlock): QuickVoiceId {
  if (availableQuickVoiceIds.has(block.quickVoiceId as QuickVoiceId)) {
    return block.quickVoiceId as QuickVoiceId
  }
  throw new Error(`이전에 사용한 빠른 생성 음성(${block.quickVoiceId})은 현재 사용할 수 없습니다. 목소리를 다시 선택해 주세요.`)
}

function requirePcVoice(block: StoryBlock, voices: VoiceSummary[]): void {
  if (voices.some(voice => voice.voice_id === block.voiceId)) return
  throw new Error(`이전에 사용한 PC 고품질 음성(${block.voiceId})은 현재 사용할 수 없습니다. 목소리를 다시 선택해 주세요.`)
}

async function waitForAudioReady(audio: HTMLAudioElement): Promise<void> {
  if (audio.readyState >= HTMLMediaElement.HAVE_FUTURE_DATA) return
  await new Promise<void>((resolve) => {
    const timeout = window.setTimeout(finish, 3000)
    function finish() {
      window.clearTimeout(timeout)
      audio.removeEventListener('canplay', finish)
      audio.removeEventListener('error', finish)
      resolve()
    }
    audio.addEventListener('canplay', finish, { once: true })
    audio.addEventListener('error', finish, { once: true })
    audio.load()
  })
}

function previewCacheKey(block: StoryBlock, mode: GenerationMode): string {
  return JSON.stringify([
    synthesisCacheVersion,
    mode,
    block.text.trim(),
    mode === 'quick' ? block.quickVoiceId : block.voiceId,
    block.emotionId,
    block.speed,
  ])
}

function getCachedPreview(key: string): Blob | undefined {
  const cached = previewCache.get(key)
  if (!cached) return undefined
  previewCache.delete(key)
  previewCache.set(key, cached)
  return cached
}

function setCachedPreview(key: string, audio: Blob) {
  previewCache.delete(key)
  previewCache.set(key, audio)
  while (previewCache.size > previewCacheLimit) {
    const oldest = previewCache.keys().next().value
    if (typeof oldest !== 'string') break
    previewCache.delete(oldest)
  }
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function safeFilename(value: string, fallback: string): string {
  const safe = value
    .replace(/[<>:"/\\|?*\u0000-\u001F]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[.!?…]+$/g, '')
    .slice(0, 40)
  return safe || fallback
}

function createBlock(id: string, text = '', source?: StoryBlock): StoryBlock {
  const voiceId = source?.voiceId || 'nari'
  return {
    id,
    text,
    voiceId,
    quickVoiceId: source?.quickVoiceId || 'dtts-nari',
    emotionId: normalizeVoiceEmotion(voiceId, source?.emotionId || 'normal'),
    speed: source?.speed || 1,
    volume: source?.volume ?? 1,
    pauseMs: source?.pauseMs ?? 500,
    status: 'idle',
    downloading: false,
    error: null,
    audioUrl: null,
    audioCurrentTime: 0,
    audioDuration: 0,
  }
}

async function playPreparedBlock(block: StoryBlock, startAt = 0): Promise<void> {
  if (!block.audioUrl) return
  const audioElement = new Audio(block.audioUrl)
  activeAudio = audioElement
  activeAudioBlockId = block.id
  activeAudioIsFinal = false
  audioElement.preload = 'auto'
  await waitForAudioReady(audioElement)
  block.audioDuration = Number.isFinite(audioElement.duration) ? audioElement.duration : 0
  audioElement.currentTime = startAt < block.audioDuration ? Math.max(0, startAt) : 0
  block.audioCurrentTime = audioElement.currentTime
  block.status = 'playing'
  audioElement.ontimeupdate = () => {
    block.audioCurrentTime = audioElement.currentTime
    if (Number.isFinite(audioElement.duration)) block.audioDuration = audioElement.duration
  }
  audioElement.onended = () => {
    block.status = 'idle'
    block.audioCurrentTime = 0
    activeAudio = null
    activeAudioBlockId = null
    activeAudioIsFinal = false
  }
  await audioElement.play()
}

function cleanBlock(block: StoryBlock): StoryBlock {
  return {
    id: block.id,
    text: block.text,
    voiceId: block.voiceId,
    quickVoiceId: block.quickVoiceId,
    emotionId: normalizeVoiceEmotion(block.voiceId, block.emotionId),
    speed: block.speed,
    volume: block.volume,
    pauseMs: block.pauseMs,
    status: 'idle',
    downloading: false,
    error: null,
    audioUrl: null,
    audioCurrentTime: 0,
    audioDuration: 0,
  }
}

function initialBlocks(): StoryBlock[] {
  return [
    createBlock('block-1', '안녕하세요. 오늘은 기분 좋은 소식을 전해드릴게요.'),
    createBlock('block-2', '드디어 기다리던 순간이 찾아왔어요!'),
    { ...createBlock('block-3', '문장마다 목소리의 감정과 속도를 세밀하게 조절해 보세요.'), pauseMs: 0 },
  ]
}

function projectSnapshot(id: string, title: string, blocks: StoryBlock[], createdAt: number, updatedAt: number): EditorProject {
  return {
    id,
    title,
    blocks: blocks.map(cleanBlock),
    createdAt,
    updatedAt,
  }
}

function restoreBlocks(value: unknown, prefix: string): StoryBlock[] {
  if (!Array.isArray(value)) return []
  return value.slice(0, 100).flatMap((candidate, index): StoryBlock[] => {
    if (!candidate || typeof candidate !== 'object') return []
    const item = candidate as Partial<StoryBlock>
    if (typeof item.text !== 'string' || typeof item.voiceId !== 'string') return []
    const block = createBlock(`${prefix}-${index}-${blockSequence++}`, item.text.slice(0, 500))
    block.voiceId = item.voiceId
    block.quickVoiceId = typeof item.quickVoiceId === 'string' && item.quickVoiceId
      ? item.quickVoiceId
      : 'dtts-nari'
    if (['normal', 'happy', 'sad', 'angry'].includes(item.emotionId || '')) {
      block.emotionId = item.emotionId as EmotionId
    }
    block.emotionId = normalizeVoiceEmotion(block.voiceId, block.emotionId)
    if (typeof item.speed === 'number') block.speed = Math.min(2, Math.max(0.5, item.speed))
    if (typeof item.volume === 'number') block.volume = Math.min(2, Math.max(0, item.volume))
    if (typeof item.pauseMs === 'number') block.pauseMs = Math.min(5000, Math.max(0, item.pauseMs))
    return [block]
  })
}

function errorMessage(error: unknown): string {
  if (error && typeof error === 'object') {
    const candidate = error as {
      data?: { statusMessage?: string, message?: string }
      message?: string
    }
    return candidate.data?.statusMessage || candidate.data?.message || candidate.message
      || '요청을 처리하지 못했습니다.'
  }
  return '요청을 처리하지 못했습니다.'
}

export const useEditorStore = defineStore('editor', {
  state: () => {
    const blocks = initialBlocks()
    return {
      activeProjectId: 'project-1',
      projectTitle: '새 오디오 스토리',
      blocks,
      projects: [projectSnapshot('project-1', '새 오디오 스토리', blocks, 0, 0)] as EditorProject[],
    voices: [] as VoiceSummary[],
    voicesLoading: false,
    voicesError: null as string | null,
    rendering: false,
    renderIntent: null as 'play' | 'download' | null,
    renderError: null as string | null,
    downloadingSentences: false,
    finalAudioUrl: null as string | null,
    finalFilename: 'dtts-story.wav',
    playingFinal: false,
    finalAudioCurrentTime: 0,
    finalAudioDuration: 0,
    }
  },

  getters: {
    characterCount: state => state.blocks.reduce((total, block) => total + block.text.length, 0),
    populatedBlocks: state => state.blocks.filter(block => block.text.trim().length > 0),
    projectList: state => state.projects.map(project => ({
      id: project.id,
      title: project.id === state.activeProjectId ? state.projectTitle : project.title,
      updatedAt: project.updatedAt,
    })),
    workspaceSnapshot(state): EditorWorkspaceSnapshot {
      const now = Date.now()
      return {
        activeProjectId: state.activeProjectId,
        projects: state.projects.map(project => project.id === state.activeProjectId
          ? projectSnapshot(project.id, state.projectTitle, state.blocks, project.createdAt, now)
          : projectSnapshot(project.id, project.title, project.blocks, project.createdAt, project.updatedAt)),
      }
    },
    estimatedSeconds(): number {
      return this.populatedBlocks.reduce((total, block) => {
        const speech = Math.max(1, block.text.trim().length / (5.2 * block.speed))
        return total + speech + block.pauseMs / 1000
      }, 0)
    },
  },

  actions: {
    setProjectTitle(title: string) {
      this.projectTitle = title.slice(0, 80)
    },

    captureActiveProject() {
      const index = this.projects.findIndex(project => project.id === this.activeProjectId)
      if (index < 0) return
      const current = this.projects[index]!
      this.projects[index] = projectSnapshot(
        current.id,
        this.projectTitle,
        this.blocks,
        current.createdAt,
        Date.now(),
      )
    },

    clearFinalAudio() {
      this.stopPlayback()
      if (this.finalAudioUrl) URL.revokeObjectURL(this.finalAudioUrl)
      this.finalAudioUrl = null
      this.finalFilename = 'dtts-story.wav'
      this.finalAudioCurrentTime = 0
      this.finalAudioDuration = 0
      this.renderError = null
    },

    normalizeEmotionsForMode(mode: GenerationMode) {
      if (mode !== 'pc-high') return
      let changed = false
      for (const block of this.blocks) {
        const emotion = normalizeVoiceSummaryEmotion(
          this.voices.find(voice => voice.voice_id === block.voiceId),
          normalizeVoiceEmotion(block.voiceId, block.emotionId),
        )
        if (emotion === block.emotionId) continue
        block.emotionId = emotion
        if (block.audioUrl) {
          URL.revokeObjectURL(block.audioUrl)
          block.audioUrl = null
          block.audioCurrentTime = 0
          block.audioDuration = 0
        }
        changed = true
      }
      for (const project of this.projects) {
        for (const block of project.blocks) {
          block.emotionId = normalizeVoiceEmotion(block.voiceId, block.emotionId)
          block.emotionId = normalizeVoiceSummaryEmotion(
            this.voices.find(voice => voice.voice_id === block.voiceId),
            block.emotionId,
          )
        }
      }
      if (changed && this.finalAudioUrl) this.clearFinalAudio()
    },

    createProject() {
      this.captureActiveProject()
      this.clearFinalAudio()
      const now = Date.now()
      const id = `project-${now}-${projectSequence++}`
      const blocks = [createBlock(`block-${now}-${blockSequence++}`)]
      this.projects.push(projectSnapshot(id, '새 오디오 스토리', blocks, now, now))
      this.activeProjectId = id
      this.projectTitle = '새 오디오 스토리'
      this.blocks = blocks
    },

    switchProject(id: string) {
      if (id === this.activeProjectId) return
      this.captureActiveProject()
      const project = this.projects.find(item => item.id === id)
      if (!project) return
      this.clearFinalAudio()
      this.activeProjectId = project.id
      this.projectTitle = project.title
      this.blocks = project.blocks.map(cleanBlock)
    },

    async loadVoices() {
      this.voicesLoading = true
      this.voicesError = null
      try {
        this.voices = await $fetch<VoiceSummary[]>('/api/voices')
        for (const block of this.blocks) {
          const voice = this.voices.find(item => item.voice_id === block.voiceId)
          block.emotionId = normalizeVoiceSummaryEmotion(voice, block.emotionId)
        }
      }
      catch (error) {
        this.voicesError = errorMessage(error)
      }
      finally {
        this.voicesLoading = false
      }
    },

    updateBlock(id: string, patch: Partial<StoryBlock>) {
      const block = this.blocks.find(item => item.id === id)
      if (!block) return
      const normalizedPatch = { ...patch }
      if (normalizedPatch.voiceId !== undefined || normalizedPatch.emotionId !== undefined) {
        const voiceId = normalizedPatch.voiceId ?? block.voiceId
        const voice = this.voices.find(item => item.voice_id === voiceId)
        normalizedPatch.emotionId = normalizeVoiceSummaryEmotion(
          voice,
          normalizeVoiceEmotion(voiceId, normalizedPatch.emotionId ?? block.emotionId),
        )
      }
      const sentenceAudioChanged = normalizedPatch.text !== undefined || normalizedPatch.voiceId !== undefined
        || normalizedPatch.quickVoiceId !== undefined
        || normalizedPatch.emotionId !== undefined || normalizedPatch.speed !== undefined || normalizedPatch.volume !== undefined
      const finalAudioChanged = sentenceAudioChanged || normalizedPatch.pauseMs !== undefined
      if (block.audioUrl && sentenceAudioChanged) {
        URL.revokeObjectURL(block.audioUrl)
        block.audioUrl = null
        block.audioCurrentTime = 0
        block.audioDuration = 0
      }
      if (this.finalAudioUrl && finalAudioChanged) this.clearFinalAudio()
      Object.assign(block, normalizedPatch, { error: null })
    },

    applyBlockSettingToAll(sourceId: string, setting: StoryBlockSetting) {
      const source = this.blocks.find(block => block.id === sourceId)
      if (!source) return

      const generation = useGenerationStore()
      let finalAudioChanged = false
      for (const block of this.blocks) {
        let sentenceAudioChanged = false
        if (setting === 'voice') {
          if (generation.mode === 'quick') {
            if (block.quickVoiceId === source.quickVoiceId) continue
            block.quickVoiceId = source.quickVoiceId
          }
          else {
            const voice = this.voices.find(item => item.voice_id === source.voiceId)
            const emotionId = normalizeVoiceSummaryEmotion(
              voice,
              normalizeVoiceEmotion(source.voiceId, block.emotionId),
            )
            if (block.voiceId === source.voiceId && block.emotionId === emotionId) continue
            block.voiceId = source.voiceId
            block.emotionId = emotionId
          }
          sentenceAudioChanged = true
        }
        else if (setting === 'emotion') {
          const emotionId = generation.mode === 'quick'
            ? source.emotionId
            : normalizeVoiceSummaryEmotion(
                this.voices.find(item => item.voice_id === block.voiceId),
                normalizeVoiceEmotion(block.voiceId, source.emotionId),
              )
          if (block.emotionId === emotionId) continue
          block.emotionId = emotionId
          sentenceAudioChanged = true
        }
        else if (setting === 'speed') {
          if (block.speed === source.speed) continue
          block.speed = source.speed
          sentenceAudioChanged = true
        }
        else if (setting === 'volume') {
          if (block.volume === source.volume) continue
          block.volume = source.volume
          sentenceAudioChanged = true
        }
        else {
          if (block.pauseMs === source.pauseMs) continue
          block.pauseMs = source.pauseMs
        }

        if (sentenceAudioChanged && block.audioUrl) {
          URL.revokeObjectURL(block.audioUrl)
          block.audioUrl = null
          block.audioCurrentTime = 0
          block.audioDuration = 0
        }
        block.error = null
        finalAudioChanged = true
      }
      if (finalAudioChanged && this.finalAudioUrl) this.clearFinalAudio()
    },

    splitBlock(id: string, before: string, after: string): string {
      const index = this.blocks.findIndex(block => block.id === id)
      if (index < 0) return ''
      const source = this.blocks[index]!
      source.text = before
      const newId = `block-${Date.now()}-${blockSequence++}`
      this.blocks.splice(index + 1, 0, createBlock(newId, after, source))
      return newId
    },

    replaceBlockWithLines(id: string, lines: string[]): string {
      const index = this.blocks.findIndex(block => block.id === id)
      const values = lines.map(line => line.trim()).filter(Boolean).slice(0, 100)
      if (index < 0 || values.length === 0) return ''

      this.stopPlayback()
      const source = this.blocks[index]!
      if (source.audioUrl) URL.revokeObjectURL(source.audioUrl)
      source.text = values[0]!.slice(0, 500)
      source.audioUrl = null
      source.audioCurrentTime = 0
      source.audioDuration = 0
      source.status = 'idle'
      source.error = null

      const inserted = values.slice(1).map((text) => {
        return createBlock(`block-${Date.now()}-${blockSequence++}`, text.slice(0, 500), source)
      })
      this.blocks.splice(index + 1, 0, ...inserted)
      if (this.finalAudioUrl) this.clearFinalAudio()
      return inserted.at(-1)?.id || source.id
    },

    addBlock(afterId?: string): string {
      const index = afterId ? this.blocks.findIndex(block => block.id === afterId) : this.blocks.length - 1
      const source = index >= 0 ? this.blocks[index] : undefined
      const newId = `block-${Date.now()}-${blockSequence++}`
      this.blocks.splice(index + 1, 0, createBlock(newId, '', source))
      return newId
    },

    removeBlock(id: string) {
      const index = this.blocks.findIndex(block => block.id === id)
      if (index < 0) return
      const block = this.blocks[index]!
      if (block.audioUrl) URL.revokeObjectURL(block.audioUrl)
      if (this.blocks.length === 1) {
        Object.assign(block, createBlock(block.id))
      }
      else {
        this.blocks.splice(index, 1)
      }
    },

    async previewBlock(id: string) {
      const block = this.blocks.find(item => item.id === id)
      if (!block || !block.text.trim()) return
      const resumeAt = block.audioCurrentTime
      this.stopPlayback()
      const generation = useGenerationStore()
      try {
        if (generation.mode === 'quick') requireQuickVoice(block)
        else requirePcVoice(block, this.voices)
      }
      catch (error) {
        block.status = 'error'
        block.error = errorMessage(error)
        return
      }
      if (block.audioUrl) {
        try {
          await playPreparedBlock(block, resumeAt)
        }
        catch (error) {
          block.status = 'error'
          block.error = errorMessage(error)
          activeAudio = null
          activeAudioBlockId = null
        }
        return
      }
      block.status = 'generating'
      block.error = null
      try {
        this.normalizeEmotionsForMode(generation.mode)
        const cacheKey = previewCacheKey(block, generation.mode)
        let audio = getCachedPreview(cacheKey)
        if (!audio) {
          audio = generation.mode === 'quick'
            ? await generation.synthesizeQuick(block.text.trim(), block.speed, requireQuickVoice(block), block.emotionId)
            : await (async () => {
                requirePcVoice(block, this.voices)
                return $fetch<Blob>('/api/audio/sentence', {
                method: 'POST',
                body: {
                  text: block.text.trim(),
                  voiceId: block.voiceId,
                  emotionId: block.emotionId,
                  speed: block.speed,
                  volume: 1,
                },
                responseType: 'blob',
              })
              })()
          setCachedPreview(cacheKey, audio)
        }
        const { applyQuickVolume } = await import('../utils/quick-audio.client')
        const playbackAudio = await applyQuickVolume(audio, block.volume)
        if (block.audioUrl) URL.revokeObjectURL(block.audioUrl)
        block.audioUrl = URL.createObjectURL(playbackAudio)
        block.audioCurrentTime = 0
        block.audioDuration = 0
        await playPreparedBlock(block)
      }
      catch (error) {
        block.status = 'error'
        block.error = errorMessage(error)
        activeAudio = null
        activeAudioBlockId = null
      }
    },

    seekBlock(id: string, seconds: number) {
      const block = this.blocks.find(item => item.id === id)
      if (!block || !Number.isFinite(seconds)) return
      const duration = block.audioDuration || 0
      block.audioCurrentTime = Math.min(duration, Math.max(0, seconds))
      if (activeAudio && activeAudioBlockId === id) {
        activeAudio.currentTime = block.audioCurrentTime
      }
    },

    pauseBlock(id: string) {
      const block = this.blocks.find(item => item.id === id)
      if (!block) return
      if (activeAudio && activeAudioBlockId === id) {
        activeAudio.pause()
        block.audioCurrentTime = activeAudio.currentTime
        activeAudio = null
        activeAudioBlockId = null
      }
      if (block.status === 'playing') block.status = 'idle'
    },

    async downloadBlock(id: string) {
      const block = this.blocks.find(item => item.id === id)
      if (!block || !block.text.trim() || block.downloading) return
      block.downloading = true
      block.error = null
      try {
        const generation = useGenerationStore()
        this.normalizeEmotionsForMode(generation.mode)
        const audio = generation.mode === 'quick'
          ? await generation.synthesizeQuick(block.text.trim(), block.speed, requireQuickVoice(block), block.emotionId)
              .then(async (result) => {
                const { applyQuickVolume } = await import('../utils/quick-audio.client')
                return applyQuickVolume(result, block.volume)
              })
          : await (async () => {
              requirePcVoice(block, this.voices)
              return $fetch<Blob>('/api/audio/sentence-download', {
              method: 'POST',
              body: {
                text: block.text.trim(),
                voiceId: block.voiceId,
                emotionId: block.emotionId,
                speed: block.speed,
                volume: block.volume,
              },
              responseType: 'blob',
            })
            })()
        const index = this.blocks.indexOf(block) + 1
        const label = safeFilename(block.text, `sentence-${index}`)
        downloadBlob(audio, `${String(index).padStart(2, '0')}-${label}.wav`)
      }
      catch (error) {
        block.error = errorMessage(error)
      }
      finally {
        block.downloading = false
      }
    },

    stopPlayback() {
      if (activeAudio) {
        activeAudio.pause()
        activeAudio.currentTime = 0
        activeAudio = null
      }
      if (activeAudioIsFinal) {
        this.finalAudioCurrentTime = 0
        activeAudioIsFinal = false
      }
      if (activeAudioBlockId) {
        const activeBlock = this.blocks.find(block => block.id === activeAudioBlockId)
        if (activeBlock) activeBlock.audioCurrentTime = 0
        activeAudioBlockId = null
      }
      this.playingFinal = false
      for (const block of this.blocks) {
        if (block.status === 'playing') block.status = 'idle'
      }
    },

    async renderAll(intent: 'play' | 'download' = 'play') {
      if (this.rendering) return
      const blocks = this.populatedBlocks
      if (blocks.length === 0) {
        this.renderError = '오디오로 만들 문장을 입력해 주세요.'
        return
      }
      this.stopPlayback()
      this.rendering = true
      this.renderIntent = intent
      this.renderError = null
      try {
        const generation = useGenerationStore()
        this.normalizeEmotionsForMode(generation.mode)
        if (generation.mode === 'quick') {
          for (const block of blocks) requireQuickVoice(block)
          const { mergeQuickWavs } = await import('../utils/quick-audio.client')
          const generated: Array<{ audio: Blob, pauseMs: number, volume: number }> = []
          for (const block of blocks) {
            generated.push({
              audio: await generation.synthesizeQuick(block.text.trim(), block.speed, requireQuickVoice(block), block.emotionId),
              pauseMs: block.pauseMs,
              volume: block.volume,
            })
          }
          if (this.finalAudioUrl) URL.revokeObjectURL(this.finalAudioUrl)
          this.finalAudioUrl = URL.createObjectURL(await mergeQuickWavs(generated))
          this.finalFilename = `${this.projectTitle.trim() || 'dtts-story'}-quick.wav`
          this.finalAudioCurrentTime = 0
          this.finalAudioDuration = 0
          if (intent === 'play') await this.playFinal()
          return
        }
        for (const block of blocks) requirePcVoice(block, this.voices)
        const body: RenderRequest = {
          blocks: blocks.map(block => ({
            text: block.text.trim(),
            voiceId: block.voiceId,
            emotionId: block.emotionId,
            speed: block.speed,
            volume: block.volume,
            pauseMs: block.pauseMs,
          })),
        }
        const response = await fetch('/api/audio/render', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        })
        if (!response.ok) {
          const detail = await response.json().catch(() => null) as { statusMessage?: string } | null
          throw new Error(detail?.statusMessage || '전체 오디오 생성에 실패했습니다.')
        }
        if (this.finalAudioUrl) URL.revokeObjectURL(this.finalAudioUrl)
        this.finalAudioUrl = URL.createObjectURL(await response.blob())
        this.finalFilename = `${this.projectTitle.trim() || 'dtts-story'}.wav`
        this.finalAudioCurrentTime = 0
        this.finalAudioDuration = 0
        if (intent === 'play') await this.playFinal()
      }
      catch (error) {
        this.renderError = errorMessage(error)
      }
      finally {
        this.rendering = false
        this.renderIntent = null
      }
    },

    async playAll() {
      if (this.playingFinal) {
        this.stopPlayback()
        return
      }
      if (this.finalAudioUrl) {
        await this.playFinal()
        return
      }
      await this.renderAll('play')
    },

    async downloadAll() {
      const generation = useGenerationStore()
      try {
        for (const block of this.populatedBlocks) {
          if (generation.mode === 'quick') requireQuickVoice(block)
          else requirePcVoice(block, this.voices)
        }
      }
      catch (error) {
        this.renderError = errorMessage(error)
        return
      }
      if (!this.finalAudioUrl) await this.renderAll('download')
      if (this.finalAudioUrl) this.downloadFinal()
    },

    async downloadSentences() {
      const blocks = this.populatedBlocks
      if (blocks.length === 0 || this.downloadingSentences) return
      this.downloadingSentences = true
      this.renderError = null
      try {
        const generation = useGenerationStore()
        this.normalizeEmotionsForMode(generation.mode)
        if (generation.mode === 'quick') {
          for (const block of blocks) requireQuickVoice(block)
          const { createQuickZip } = await import('../utils/quick-audio.client')
          const entries: Array<{ name: string, audio: Blob }> = []
          for (const [index, block] of blocks.entries()) {
            const label = safeFilename(block.text, `sentence-${index + 1}`)
            entries.push({
              name: `${String(index + 1).padStart(2, '0')}-${label}.wav`,
              audio: await generation.synthesizeQuick(block.text.trim(), block.speed, requireQuickVoice(block), block.emotionId)
                .then(async (result) => {
                  const { applyQuickVolume } = await import('../utils/quick-audio.client')
                  return applyQuickVolume(result, block.volume)
                }),
            })
          }
          const title = safeFilename(this.projectTitle, 'dtts-story')
          downloadBlob(await createQuickZip(entries), `${title}-빠른생성-문장별.zip`)
          return
        }
        for (const block of blocks) requirePcVoice(block, this.voices)
        const body: RenderRequest = {
          blocks: blocks.map(block => ({
            text: block.text.trim(),
            voiceId: block.voiceId,
            emotionId: block.emotionId,
            speed: block.speed,
            volume: block.volume,
            pauseMs: block.pauseMs,
          })),
        }
        const response = await fetch('/api/audio/sentences', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        })
        if (!response.ok) {
          const detail = await response.json().catch(() => null) as { statusMessage?: string } | null
          throw new Error(detail?.statusMessage || '문장별 다운로드 생성에 실패했습니다.')
        }
        const title = safeFilename(this.projectTitle, 'dtts-story')
        downloadBlob(await response.blob(), `${title}-문장별.zip`)
      }
      catch (error) {
        this.renderError = errorMessage(error)
      }
      finally {
        this.downloadingSentences = false
      }
    },

    async playFinal() {
      if (!this.finalAudioUrl) return
      const resumeAt = this.finalAudioCurrentTime
      this.stopPlayback()
      const audioElement = new Audio(this.finalAudioUrl)
      activeAudio = audioElement
      activeAudioIsFinal = true
      audioElement.preload = 'auto'
      await waitForAudioReady(audioElement)
      this.finalAudioDuration = Number.isFinite(audioElement.duration) ? audioElement.duration : 0
      audioElement.currentTime = resumeAt < this.finalAudioDuration ? Math.max(0, resumeAt) : 0
      this.finalAudioCurrentTime = audioElement.currentTime
      this.playingFinal = true
      audioElement.ontimeupdate = () => {
        this.finalAudioCurrentTime = audioElement.currentTime
        if (Number.isFinite(audioElement.duration)) this.finalAudioDuration = audioElement.duration
      }
      audioElement.onended = () => {
        this.playingFinal = false
        this.finalAudioCurrentTime = 0
        activeAudio = null
        activeAudioIsFinal = false
      }
      await audioElement.play()
    },

    pauseFinal() {
      if (activeAudio && activeAudioIsFinal) {
        activeAudio.pause()
        this.finalAudioCurrentTime = activeAudio.currentTime
        activeAudio = null
        activeAudioIsFinal = false
      }
      this.playingFinal = false
    },

    seekFinal(seconds: number) {
      if (!Number.isFinite(seconds)) return
      this.finalAudioCurrentTime = Math.min(
        this.finalAudioDuration,
        Math.max(0, seconds),
      )
      if (activeAudio && activeAudioIsFinal) {
        activeAudio.currentTime = this.finalAudioCurrentTime
      }
    },

    downloadFinal() {
      if (!this.finalAudioUrl) return
      const anchor = document.createElement('a')
      anchor.href = this.finalAudioUrl
      anchor.download = this.finalFilename
      anchor.click()
    },

    restoreWorkspace(snapshot: unknown) {
      if (!snapshot || typeof snapshot !== 'object') return
      const source = snapshot as Partial<EditorWorkspaceSnapshot>
      if (!Array.isArray(source.projects)) return

      const restoredProjects = source.projects.slice(0, 50).flatMap((candidate, index): EditorProject[] => {
        if (!candidate || typeof candidate !== 'object') return []
        const item = candidate as Partial<EditorProject>
        const id = typeof item.id === 'string' && item.id ? item.id : `restored-project-${index}`
        const title = typeof item.title === 'string' && item.title.trim()
          ? item.title.slice(0, 80)
          : '새 오디오 스토리'
        const blocks = restoreBlocks(item.blocks, `${id}-block`)
        if (blocks.length === 0) blocks.push(createBlock(`${id}-empty-${blockSequence++}`))
        const createdAt = typeof item.createdAt === 'number' ? item.createdAt : Date.now()
        const updatedAt = typeof item.updatedAt === 'number' ? item.updatedAt : createdAt
        return [projectSnapshot(id, title, blocks, createdAt, updatedAt)]
      })

      if (restoredProjects.length === 0) return
      const requestedId = typeof source.activeProjectId === 'string' ? source.activeProjectId : ''
      const active = restoredProjects.find(project => project.id === requestedId) || restoredProjects[0]!
      this.projects = restoredProjects
      this.activeProjectId = active.id
      this.projectTitle = active.title
      this.blocks = active.blocks.map(cleanBlock)
      this.normalizeEmotionsForMode(useGenerationStore().mode)
    },

    restore(snapshot: { projectTitle?: unknown, blocks?: unknown }) {
      if (typeof snapshot.projectTitle === 'string') this.projectTitle = snapshot.projectTitle.slice(0, 80)
      const restored = restoreBlocks(snapshot.blocks, 'legacy-block')
      if (restored.length > 0) this.blocks = restored
      this.normalizeEmotionsForMode(useGenerationStore().mode)
      this.captureActiveProject()
    },
  },
})
