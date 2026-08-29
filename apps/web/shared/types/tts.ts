export type EmotionId = 'normal' | 'happy' | 'sad' | 'angry'
export type GenerationMode = 'quick' | 'pc-high'
export type VoiceEngine = 'gpt-sovits' | 'chatterbox-multilingual-v3'
export const quickVoiceIds = [
  'dtts-nari',
  'dtts-nseoa',
  'dtts-nyuna',
  'dtts-njia',
  'dtts-nminjun',
  'dtts-njihoon',
  'dtts-ndoyoon',
  'dtts-nharam',
] as const

export type QuickVoiceId = typeof quickVoiceIds[number]

export function isQuickVoiceId(value: unknown): value is QuickVoiceId {
  return typeof value === 'string' && (quickVoiceIds as readonly string[]).includes(value)
}

export interface VoiceSummary {
  voice_id: string
  display_name: string
  description: string
  language: string
  gender: string | null
  tags: string[]
  configured_emotions: EmotionId[]
  missing_emotions: EmotionId[]
  is_custom?: boolean
  created_at?: string | null
  training_kind?: string | null
  quality_verified?: boolean | null
  quality_score?: number | null
  pronunciation_score?: number | null
  speaker_similarity?: number | null
  engine?: VoiceEngine
}

export type VoiceTrainingStatus = 'recording' | 'queued' | 'validating_recordings' | 'preparing' | 'training_sovits' | 'training_gpt' | 'validating_model' | 'registering' | 'pending_review' | 'ready' | 'failed'

export interface VoiceTrainingClip {
  index: number
  prompt_text: string
  duration_seconds: number | null
  recorded: boolean
  quality_status: 'unchecked' | 'checking' | 'ready' | 'retry'
  quality_message: string | null
  recognized_text: string | null
  quality_score: number | null
}

export interface VoiceTrainingSessionCreate {
  display_name: string
  consent_confirmed: boolean
  engine: VoiceEngine
}

export interface VoiceTrainingSession {
  session_id: string
  display_name: string
  status: VoiceTrainingStatus
  stage_label: string
  progress: number
  clips: VoiceTrainingClip[]
  total_duration_seconds: number
  minimum_duration_seconds: number
  created_at: string
  updated_at: string
  voice_id: string | null
  error: string | null
  pronunciation_score: number | null
  speaker_similarity: number | null
  speaker_similarity_threshold: number | null
  manual_review_required: boolean
  review_warning: string | null
  engine?: VoiceEngine
}

export interface CustomVoiceResult {
  voice: VoiceSummary
  duration_seconds: number
  storage: 'local'
}

export interface CustomVoiceUpdate {
  display_name: string
}

export interface StoryBlock {
  id: string
  text: string
  voiceId: string
  quickVoiceId: string
  emotionId: EmotionId
  speed: number
  volume: number
  pauseMs: number
  status: 'idle' | 'generating' | 'playing' | 'error'
  downloading: boolean
  error: string | null
  audioUrl: string | null
  audioCurrentTime: number
  audioDuration: number
}

export type StoryBlockSetting = 'voice' | 'emotion' | 'speed' | 'pause' | 'volume'

export interface EditorProject {
  id: string
  title: string
  blocks: StoryBlock[]
  createdAt: number
  updatedAt: number
}

export interface EditorWorkspaceSnapshot {
  activeProjectId: string
  projects: EditorProject[]
}

export interface SentenceRequest {
  text: string
  voiceId: string
  emotionId: EmotionId
  speed: number
  volume: number
}

export interface RenderBlock extends SentenceRequest {
  pauseMs: number
}

export interface RenderRequest {
  blocks: RenderBlock[]
}

export interface EngineStatus {
  ready: boolean
  engine_ready: boolean
  prompts_ready: boolean
  default_voice_id: string
  available_voices: string[]
}

export type OptionalEngineInstallState = 'blocked' | 'available' | 'installing' | 'installed' | 'failed'

export interface ChatterboxInstallStatus {
  engine: 'chatterbox-multilingual-v3'
  display_name: string
  state: OptionalEngineInstallState
  installed: boolean
  installable: boolean
  progress: number
  stage_label: string
  estimated_download_gb: number
  required_free_disk_gb: number
  free_disk_gb: number
  minimum_vram_gb: number
  gpu_name: string | null
  gpu_vram_gb: number | null
  blockers: string[]
  requires_engine_switch: boolean
  error: string | null
}
