import type { EmotionId, QuickVoiceId } from '~~/shared/types/tts'

import {
  loadTextToSpeech,
  loadVoiceStyle,
  writeWavFile,
} from './supertonic.js'
import {
  loadPronunciationDictionary,
  normalizeQuickTtsPronunciation,
  resetPronunciationDictionaryForTest,
} from './pronunciation.client'

const APPROVED_MODEL_REVISION = '724fb5abbf5502583fb520898d45929e62f02c0b'
const ASSET_BASE_URL = '/dtts-original-voices/v1'
const MANIFEST_URL = `${ASSET_BASE_URL}/manifest.json`
const EMOTIONS: EmotionId[] = ['normal', 'happy', 'sad', 'angry']
const RAW_VOICE_IDS = ['nari', 'nseoa', 'nyuna', 'njia', 'nminjun', 'njihoon', 'ndoyoon', 'nharam'] as const

type Backend = 'webgpu' | 'wasm'
type RawVoiceId = typeof RAW_VOICE_IDS[number]

type SupertonicTts = {
  sampleRate: number
  call: (
    text: string,
    lang: string,
    style: unknown,
    totalStep: number,
    speed: number,
    silenceDuration: number,
    progressCallback?: (step: number, total: number) => void,
  ) => Promise<{ wav: number[], duration: number[] }>
}

type ManifestStyle = {
  voice_id: RawVoiceId
  emotion: EmotionId
  path: string
  sha256: string
  bytes: number
}

type OriginalVoiceManifest = {
  schema_version: string
  asset_version: string
  model: { repo: string, id: string, revision: string }
  sample_rate: number
  voices: Array<{ id: RawVoiceId, display_name: string, gender: string, description: string }>
  emotions: EmotionId[]
  styles: ManifestStyle[]
  contains_audio: false
  contains_external_voice_data: false
}

type VoiceRecipe = {
  ttl_weights: Record<string, number>
  dp_weights: Record<string, number>
  speed: {
    base_sentence_speeds: number[]
    expanded_base_sentence_speeds: number[]
    final_sentence_speeds: number[]
    multipliers: number[]
  }
  processing: {
    formant_ratio: number
    resonance_db: number
    low_db: number
    presence_db: number
    high_db: number
  }
  prosody: {
    pitch_contour_semitones: number[]
    energy_curve_db: number[]
    terminal_energy_db: number
    compression_drive: number
    pre_silence_seconds: number
    post_silence_seconds: number
    fade_in_seconds: number
    fade_out_seconds: number
    target_peak: number
  }
  sentence_pause: {
    samples: number | number[]
    milliseconds: number | number[]
    sample_rate: number
    placement: string
  }
  synthesis: {
    steps: number
    language: string
    internal_silence_duration: number
    complete_sentence_units: boolean
    word_internal_splice: boolean
    crossfade_samples: number
    dsp_order: string
  }
}

type VoiceStyleAsset = {
  schema_version: string
  asset_version: string
  voice_id: RawVoiceId
  emotion: EmotionId
  model: { repo: string, id: string, revision: string }
  style_ttl: { data: unknown[], dims: number[], type: string }
  style_dp: { data: unknown[], dims: number[], type: string }
  recipe: VoiceRecipe
}

type CachedStyle = {
  style: unknown
  recipe: VoiceRecipe
}

export interface QuickTtsProgress {
  stage: 'model' | 'voice' | 'synthesis'
  current: number
  total: number
  label: string
}

export interface QuickTtsResult {
  audio: Blob
  backend: Backend
}

let manifestPromise: Promise<OriginalVoiceManifest> | null = null
let tts: SupertonicTts | null = null
let backend: Backend = 'wasm'
let initialization: Promise<void> | null = null
let synthesisTail: Promise<void> = Promise.resolve()
const voiceStyles = new Map<string, CachedStyle>()

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function rawVoiceId(voiceId: QuickVoiceId): RawVoiceId {
  const raw = voiceId.replace(/^dtts-/, '')
  if (!RAW_VOICE_IDS.includes(raw as RawVoiceId)) throw new Error(`지원하지 않는 빠른 음성입니다: ${voiceId}`)
  return raw as RawVoiceId
}

function validateManifest(value: unknown): OriginalVoiceManifest {
  const manifest = asRecord(value)
  const model = asRecord(manifest?.model)
  if (!manifest
    || manifest.schema_version !== 'dtts.original_voices.v1'
    || manifest.asset_version !== 'v1'
    || model?.repo !== 'Supertone/supertonic-3'
    || model.id !== 'supertonic-3'
    || model?.revision !== APPROVED_MODEL_REVISION
    || manifest.sample_rate !== 44100
    || manifest.contains_audio !== false
    || manifest.contains_external_voice_data !== false
    || !Array.isArray(manifest.voices)
    || !Array.isArray(manifest.emotions)
    || !Array.isArray(manifest.styles)) {
    throw new Error('DTTS 오리지널 음성 manifest가 승인된 계약과 다릅니다.')
  }

  const voiceIds = manifest.voices.map((voice) => asRecord(voice)?.id)
  const emotions = manifest.emotions
  if (voiceIds.length !== RAW_VOICE_IDS.length
    || !RAW_VOICE_IDS.every(id => voiceIds.includes(id))
    || emotions.length !== EMOTIONS.length
    || !EMOTIONS.every(id => emotions.includes(id))) {
    throw new Error('DTTS 오리지널 음성 또는 감정 목록이 불완전합니다.')
  }

  const slotKeys = new Set<string>()
  for (const item of manifest.styles) {
    const style = asRecord(item)
    const voiceId = style?.voice_id
    const emotion = style?.emotion
    if (!RAW_VOICE_IDS.includes(voiceId as RawVoiceId)
      || !EMOTIONS.includes(emotion as EmotionId)
      || typeof style?.path !== 'string'
      || style.path !== `styles/${voiceId}/${emotion}.json`
      || typeof style.sha256 !== 'string'
      || !/^[a-f0-9]{64}$/.test(style.sha256)
      || !isFiniteNumber(style.bytes)
      || style.bytes <= 0) {
      throw new Error('DTTS 오리지널 스타일 목록에 잘못된 항목이 있습니다.')
    }
    slotKeys.add(`${voiceId}:${emotion}`)
  }
  if (manifest.styles.length !== RAW_VOICE_IDS.length * EMOTIONS.length
    || slotKeys.size !== manifest.styles.length) {
    throw new Error('DTTS 오리지널 스타일 32개가 모두 고유하게 등록되어야 합니다.')
  }

  return value as OriginalVoiceManifest
}

async function loadManifest(): Promise<OriginalVoiceManifest> {
  if (!manifestPromise) {
    manifestPromise = fetch(MANIFEST_URL, { cache: 'no-cache' })
      .then(async (response) => {
        if (!response.ok) throw new Error(`DTTS 오리지널 음성 목록을 불러오지 못했습니다. (${response.status})`)
        return validateManifest(await response.json())
      })
      .catch((error) => {
        manifestPromise = null
        throw error
      })
  }
  return manifestPromise
}

function modelBaseUrl(manifest: OriginalVoiceManifest): string {
  return `https://huggingface.co/${manifest.model.repo}/resolve/${APPROVED_MODEL_REVISION}/onnx`
}

async function initialize(
  onProgress?: (progress: QuickTtsProgress) => void,
  forceWasm = false,
): Promise<void> {
  const requestedBackend: Backend = !forceWasm && typeof navigator !== 'undefined' && 'gpu' in navigator
    ? 'webgpu'
    : 'wasm'
  if (tts && (!forceWasm || backend === 'wasm')) return
  if (initialization) {
    await initialization
    if (!forceWasm || backend === 'wasm') return
  }

  const manifest = await loadManifest()
  const loadWith = async (provider: Backend) => {
    const load = loadTextToSpeech as unknown as (
      path: string,
      options: Record<string, unknown>,
      progress: (modelName: string, current: number, total: number) => void,
    ) => Promise<{ textToSpeech: unknown }>
    const result = await load(modelBaseUrl(manifest), {
      executionProviders: [provider],
      graphOptimizationLevel: 'all',
    }, (modelName, current, total) => {
      onProgress?.({ stage: 'model', current, total, label: modelName })
    })
    tts = result.textToSpeech as SupertonicTts
    backend = provider
  }

  initialization = (async () => {
    if (requestedBackend === 'webgpu') {
      try {
        await loadWith('webgpu')
        return
      }
      catch (error) {
        console.warn('WebGPU 빠른 생성 초기화에 실패해 WebAssembly 1스레드로 전환합니다.', error)
        tts = null
      }
    }
    await loadWith('wasm')
  })().catch((error) => {
    tts = null
    initialization = null
    throw error
  })
  await initialization
}

function validateStyleAsset(value: unknown, item: ManifestStyle): VoiceStyleAsset {
  const asset = asRecord(value)
  const model = asRecord(asset?.model)
  const ttl = asRecord(asset?.style_ttl)
  const dp = asRecord(asset?.style_dp)
  const recipe = asRecord(asset?.recipe)
  const processing = asRecord(recipe?.processing)
  const prosody = asRecord(recipe?.prosody)
  const pause = asRecord(recipe?.sentence_pause)
  const synthesis = asRecord(recipe?.synthesis)
  const speed = asRecord(recipe?.speed)
  const speedValues = speed?.final_sentence_speeds
  const speedKeys = ['base_sentence_speeds', 'expanded_base_sentence_speeds', 'final_sentence_speeds', 'multipliers']

  const processingNumbers = ['formant_ratio', 'resonance_db', 'low_db', 'presence_db', 'high_db']
  const prosodyNumbers = ['terminal_energy_db', 'compression_drive', 'pre_silence_seconds', 'post_silence_seconds', 'fade_in_seconds', 'fade_out_seconds', 'target_peak']
  if (!asset
    || asset.schema_version !== 'dtts.original_voice_style.v1'
    || asset.asset_version !== 'v1'
    || asset.voice_id !== item.voice_id
    || asset.emotion !== item.emotion
    || model?.repo !== 'Supertone/supertonic-3'
    || model.id !== 'supertonic-3'
    || model?.revision !== APPROVED_MODEL_REVISION
    || ttl?.type !== 'float32'
    || dp?.type !== 'float32'
    || !Array.isArray(ttl.data)
    || !Array.isArray(dp.data)
    || !Array.isArray(ttl.dims)
    || !Array.isArray(dp.dims)
    || !recipe
    || !asRecord(recipe.ttl_weights)
    || !Object.values(recipe.ttl_weights as Record<string, unknown>).every(isFiniteNumber)
    || !asRecord(recipe.dp_weights)
    || !Object.values(recipe.dp_weights as Record<string, unknown>).every(isFiniteNumber)
    || !processingNumbers.every(key => isFiniteNumber(processing?.[key]))
    || !prosodyNumbers.every(key => isFiniteNumber(prosody?.[key]))
    || !Array.isArray(prosody?.energy_curve_db)
    || !(prosody.energy_curve_db as unknown[]).every(isFiniteNumber)
    || !Array.isArray(prosody.pitch_contour_semitones)
    || !(prosody.pitch_contour_semitones as unknown[]).every(isFiniteNumber)
    || !speedKeys.every(key => Array.isArray(speed?.[key]) && (speed[key] as unknown[]).every(isFiniteNumber))
    || !Array.isArray(speedValues)
    || (speedValues as unknown[]).length === 0
    || !pause
    || !(isFiniteNumber(pause.samples) || (Array.isArray(pause.samples) && pause.samples.every(isFiniteNumber)))
    || pause.sample_rate !== 44100
    || pause.placement !== 'between_complete_sentence_stems_only'
    || synthesis?.complete_sentence_units !== true
    || synthesis.word_internal_splice !== false
    || synthesis.crossfade_samples !== 0
    || synthesis.dsp_order !== 'per_sentence_before_pure_silence_join'
    || !isFiniteNumber(synthesis.steps)
    || typeof synthesis.language !== 'string'
    || !isFiniteNumber(synthesis.internal_silence_duration)) {
    throw new Error(`DTTS 오리지널 스타일 계약이 올바르지 않습니다: ${item.voice_id}/${item.emotion}`)
  }
  return value as VoiceStyleAsset
}

async function sha256Hex(buffer: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', buffer)
  return Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('')
}

async function getVoiceStyle(
  voiceId: QuickVoiceId,
  emotion: EmotionId,
  onProgress?: (progress: QuickTtsProgress) => void,
): Promise<CachedStyle> {
  const key = `${voiceId}:${emotion}`
  const cached = voiceStyles.get(key)
  if (cached) return cached

  const manifest = await loadManifest()
  const rawId = rawVoiceId(voiceId)
  const item = manifest.styles.find(style => style.voice_id === rawId && style.emotion === emotion)
  if (!item) throw new Error(`DTTS 오리지널 스타일이 없습니다: ${rawId}/${emotion}`)
  onProgress?.({ stage: 'voice', current: 1, total: 1, label: `${rawId}/${emotion}` })

  const response = await fetch(`${ASSET_BASE_URL}/${item.path}?v=${item.sha256}`, { cache: 'force-cache' })
  if (!response.ok) throw new Error(`DTTS 오리지널 스타일을 불러오지 못했습니다. (${response.status})`)
  const buffer = await response.arrayBuffer()
  if (buffer.byteLength !== item.bytes || await sha256Hex(buffer) !== item.sha256) {
    throw new Error(`DTTS 오리지널 스타일 무결성 검증에 실패했습니다: ${rawId}/${emotion}`)
  }
  const text = new TextDecoder().decode(buffer)
  const asset = validateStyleAsset(JSON.parse(text), item)
  const blobUrl = URL.createObjectURL(new Blob([text], { type: 'application/json' }))
  try {
    const style = await loadVoiceStyle([blobUrl])
    const result = { style, recipe: asset.recipe }
    voiceStyles.set(key, result)
    return result
  }
  finally {
    URL.revokeObjectURL(blobUrl)
  }
}

function splitCompleteSentences(text: string): string[] {
  const normalized = text.replace(/\r\n?/g, '\n').trim()
  if (!normalized) return []
  const matches = normalized.match(/[^.!?。！？]+(?:[.!?。！？]+|$)/gu) ?? []
  return matches.map(unit => unit.replace(/\s+/g, ' ').trim()).filter(Boolean)
}

function fft(real: Float64Array, imag: Float64Array, inverse = false): void {
  const n = real.length
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1
    for (; j & bit; bit >>= 1) j ^= bit
    j ^= bit
    if (i < j) {
      const realValue = real[i]!
      const imagValue = imag[i]!
      real[i] = real[j]!
      imag[i] = imag[j]!
      real[j] = realValue
      imag[j] = imagValue
    }
  }
  for (let length = 2; length <= n; length <<= 1) {
    const angle = (inverse ? 2 : -2) * Math.PI / length
    const wlenR = Math.cos(angle)
    const wlenI = Math.sin(angle)
    for (let i = 0; i < n; i += length) {
      let wr = 1
      let wi = 0
      for (let j = 0; j < length / 2; j++) {
        const upper = i + j
        const lower = upper + length / 2
        const uR = real[upper]!
        const uI = imag[upper]!
        const vR = real[lower]! * wr - imag[lower]! * wi
        const vI = real[lower]! * wi + imag[lower]! * wr
        real[upper] = uR + vR
        imag[upper] = uI + vI
        real[lower] = uR - vR
        imag[lower] = uI - vI
        const nextWr = wr * wlenR - wi * wlenI
        wi = wr * wlenI + wi * wlenR
        wr = nextWr
      }
    }
  }
  if (inverse) {
    for (let i = 0; i < n; i++) {
      real[i] = real[i]! / n
      imag[i] = imag[i]! / n
    }
  }
}

function interpolate(values: ArrayLike<number>, index: number): number {
  const low = Math.max(0, Math.min(values.length - 1, Math.floor(index)))
  const high = Math.min(values.length - 1, low + 1)
  const weight = index - low
  return values[low]! * (1 - weight) + values[high]! * weight
}

function applyDsp(input: Float32Array, sampleRate: number, recipe: VoiceRecipe): Float32Array {
  if (input.length === 0) return input
  let n = 1
  while (n < input.length) n <<= 1
  const real = new Float64Array(n)
  const imag = new Float64Array(n)
  real.set(input)
  fft(real, imag)
  const half = n >> 1
  const logMagnitude = new Float64Array(half + 1)
  for (let k = 0; k <= half; k++) logMagnitude[k] = Math.log(Math.max(1e-9, Math.hypot(real[k]!, imag[k]!)))
  const cepR = new Float64Array(n)
  const cepI = new Float64Array(n)
  for (let k = 0; k <= half; k++) cepR[k] = logMagnitude[k]!
  for (let k = 1; k < half; k++) cepR[n - k] = logMagnitude[k]!
  fft(cepR, cepI, true)
  const lifterSize = Math.min(80, Math.max(12, Math.floor(n / 200)))
  const envR = new Float64Array(n)
  const envI = new Float64Array(n)
  for (let k = 0; k < lifterSize; k++) envR[k] = cepR[k]!
  for (let k = 1; k < lifterSize; k++) envR[n - k] = cepR[n - k]!
  fft(envR, envI)
  const processing = recipe.processing
  const nyquist = sampleRate / 2
  const ratio = processing.formant_ratio
  for (let k = 0; k <= half; k++) {
    const frequency = k * sampleRate / n
    const warpedEnvelope = interpolate(envR.subarray(0, half + 1), k / ratio)
    const fine = logMagnitude[k]! - envR[k]!
    let gainDb: number
    if (frequency <= 180) gainDb = processing.low_db
    else if (frequency <= 2500) gainDb = processing.low_db + (processing.presence_db - processing.low_db) * (frequency - 180) / 2320
    else if (frequency <= Math.min(8000, nyquist)) gainDb = processing.presence_db + (processing.high_db - processing.presence_db) * (frequency - 2500) / Math.max(1, Math.min(8000, nyquist) - 2500)
    else gainDb = processing.high_db
    for (const center of [500, 1500, 2500]) {
      const shifted = center * ratio
      const width = Math.max(90, shifted * 0.16)
      gainDb += processing.resonance_db * Math.exp(-0.5 * ((frequency - shifted) / width) ** 2)
    }
    const magnitude = Math.exp(fine + warpedEnvelope) * 10 ** (gainDb / 20)
    const phase = Math.atan2(imag[k]!, real[k]!)
    real[k] = magnitude * Math.cos(phase)
    imag[k] = magnitude * Math.sin(phase)
    if (k > 0 && k < half) {
      real[n - k] = real[k]!
      imag[n - k] = -imag[k]!
    }
  }
  fft(real, imag, true)

  const output = new Float32Array(input.length)
  const energyCurve = recipe.prosody.energy_curve_db.length > 0 ? recipe.prosody.energy_curve_db : [0]
  const compressionDrive = Math.max(0.01, recipe.prosody.compression_drive)
  let processingPeak = 0
  for (let i = 0; i < output.length; i++) processingPeak = Math.max(processingPeak, Math.abs(real[i]!))
  const processingScale = processingPeak > 1e-8 ? 0.8 / processingPeak : 1
  const compressionNorm = compressionDrive > 1 ? Math.tanh(compressionDrive) : 1
  for (let i = 0; i < output.length; i++) {
    const position = i / Math.max(1, output.length - 1)
    const gain = 10 ** (interpolate(energyCurve, position * (energyCurve.length - 1)) / 20)
    const processed = real[i]! * processingScale
    const compressed = compressionDrive > 1 && processingPeak > 1e-8
      ? Math.tanh(processed / 0.8 * compressionDrive) / compressionNorm * 0.8
      : processed
    output[i] = compressed * gain
  }
  applyFade(output, Math.round(recipe.prosody.fade_in_seconds * sampleRate), true)
  applyFade(output, Math.round(recipe.prosody.fade_out_seconds * sampleRate), false)
  let peak = 0
  for (const sample of output) peak = Math.max(peak, Math.abs(sample))
  const targetPeak = Math.min(1, Math.max(0.05, recipe.prosody.target_peak))
  if (peak > targetPeak) {
    for (let i = 0; i < output.length; i++) output[i] = output[i]! * targetPeak / peak
  }
  return output
}

function trimEdgeSilence(input: Float32Array, sampleRate: number): Float32Array {
  const frame = Math.max(1, Math.round(sampleRate * 0.005))
  if (input.length < frame) return input
  const rms: number[] = []
  let maximumRms = 0
  for (let start = 0; start + frame <= input.length; start += frame) {
    let energy = 0
    for (let index = start; index < start + frame; index++) energy += input[index]! ** 2
    const value = Math.sqrt(energy / frame)
    rms.push(value)
    maximumRms = Math.max(maximumRms, value)
  }
  const threshold = Math.max(0.0015, maximumRms * 0.015)
  const firstActive = rms.findIndex(value => value > threshold)
  if (firstActive < 0) return input
  let lastActive = rms.length - 1
  while (lastActive >= 0 && rms[lastActive]! <= threshold) lastActive--
  const keep = Math.round(sampleRate * 0.002)
  const start = Math.max(0, firstActive * frame - keep)
  const end = Math.min(input.length, (lastActive + 1) * frame + keep)
  return input.slice(start, end)
}

function continuousPitchContour(input: Float32Array, semitones: number[]): Float32Array {
  if (input.length < 2 || semitones.length === 0 || semitones.every(value => value === 0)) return input
  const smooth = new Float64Array(input.length)
  for (let index = 0; index < smooth.length; index++) {
    const contourIndex = index / Math.max(1, smooth.length - 1) * Math.max(0, semitones.length - 1)
    smooth[index] = interpolate(semitones, contourIndex)
  }
  const smoothed = new Float64Array(smooth.length)
  const halfWindow = 400
  let windowSum = 0
  for (let index = 0; index <= Math.min(smooth.length - 1, halfWindow); index++) windowSum += smooth[index]!
  for (let index = 0; index < smooth.length; index++) {
    smoothed[index] = windowSum / 801
    const leaving = index - halfWindow
    const entering = index + halfWindow + 1
    if (leaving >= 0) windowSum -= smooth[leaving]!
    if (entering < smooth.length) windowSum += smooth[entering]!
  }
  const positions = new Float64Array(input.length)
  let cumulative = 0
  for (let index = 0; index < positions.length; index++) {
    cumulative += 2 ** (smoothed[index]! / 12)
    positions[index] = cumulative
  }
  const origin = positions[0]!
  const span = positions.at(-1)! - origin
  const scale = span > 0 ? (input.length - 1) / span : 1
  const output = new Float32Array(input.length)
  for (let index = 0; index < output.length; index++) {
    const position = (positions[index]! - origin) * scale
    output[index] = interpolate(input, position)
  }
  return output
}

function applyFade(samples: Float32Array, frameCount: number, fadeIn: boolean): void {
  const count = Math.min(samples.length, Math.max(0, frameCount))
  for (let i = 0; i < count; i++) {
    const factor = count <= 1 ? 1 : i / (count - 1)
    const index = fadeIn ? i : samples.length - 1 - i
    samples[index] = samples[index]! * factor
  }
}

function pauseSamples(recipe: VoiceRecipe, unitIndex: number): number {
  const samples = recipe.sentence_pause.samples
  if (Array.isArray(samples)) return Math.max(0, Math.round(samples[Math.min(unitIndex, samples.length - 1)] ?? 0))
  return Math.max(0, Math.round(samples))
}

function joinUnits(units: Float32Array[], sampleRate: number, recipe: VoiceRecipe): Float32Array {
  const pre = Math.max(0, Math.round(recipe.prosody.pre_silence_seconds * sampleRate))
  const post = Math.max(0, Math.round(recipe.prosody.post_silence_seconds * sampleRate))
  let total = pre + post + units.reduce((sum, unit) => sum + unit.length, 0)
  for (let i = 0; i < units.length - 1; i++) total += pauseSamples(recipe, i)
  const joined = new Float32Array(total)
  let offset = pre
  units.forEach((unit, index) => {
    joined.set(unit, offset)
    offset += unit.length
    if (index < units.length - 1) offset += pauseSamples(recipe, index)
  })
  return joined
}

async function callWithRuntimeFallback(
  call: (activeTts: SupertonicTts) => Promise<{ wav: number[], duration: number[] }>,
  onProgress?: (progress: QuickTtsProgress) => void,
): Promise<{ result: { wav: number[], duration: number[] }, activeTts: SupertonicTts }> {
  await initialize(onProgress)
  if (!tts) throw new Error('빠른 음성 모델을 초기화하지 못했습니다.')
  try {
    return { result: await call(tts), activeTts: tts }
  }
  catch (error) {
    if (backend !== 'webgpu') throw error
    console.warn('WebGPU 음성 생성에 실패해 WebAssembly 1스레드로 한 번 재시도합니다.', error)
    tts = null
    initialization = null
    await initialize(onProgress, true)
    if (!tts) throw new Error('WebAssembly 빠른 음성 모델을 초기화하지 못했습니다.')
    return { result: await call(tts), activeTts: tts }
  }
}

function enqueueSynthesis<T>(work: () => Promise<T>): Promise<T> {
  const result = synthesisTail.then(work, work)
  synthesisTail = result.then(() => undefined, () => undefined)
  return result
}

export async function prepareQuickTts(onProgress?: (progress: QuickTtsProgress) => void): Promise<Backend> {
  await Promise.all([initialize(onProgress), loadPronunciationDictionary()])
  await getVoiceStyle('dtts-nari', 'normal', onProgress)
  return backend
}

export async function synthesizeQuickTts(
  text: string,
  speed: number,
  voiceId: QuickVoiceId,
  emotion: EmotionId,
  onProgress?: (progress: QuickTtsProgress) => void,
): Promise<QuickTtsResult> {
  return enqueueSynthesis(async () => {
    const pronunciationAdjustedText = await normalizeQuickTtsPronunciation(text)
    const units = splitCompleteSentences(pronunciationAdjustedText)
    if (units.length === 0) throw new Error('음성으로 만들 문장을 입력해 주세요.')
    const { style, recipe } = await getVoiceStyle(voiceId, emotion, onProgress)
    const userSpeed = Number.isFinite(speed) ? Math.min(2, Math.max(0.5, speed)) : 1
    const rendered: Float32Array[] = []
    let activeSampleRate = 44100

    for (let index = 0; index < units.length; index++) {
      const approvedSpeeds = recipe.speed.final_sentence_speeds
      const approvedSpeed = approvedSpeeds[Math.min(index, approvedSpeeds.length - 1)]!
      const { result, activeTts } = await callWithRuntimeFallback(currentTts => currentTts.call(
        units[index]!,
        recipe.synthesis.language,
        style,
        recipe.synthesis.steps,
        approvedSpeed * userSpeed,
        recipe.synthesis.internal_silence_duration,
        (step, total) => onProgress?.({
          stage: 'synthesis',
          current: index * total + step,
          total: units.length * total,
          label: `음성 생성 ${index + 1}/${units.length}`,
        }),
      ), onProgress)
      activeSampleRate = activeTts.sampleRate
      const duration = Math.max(0, result.duration[0] ?? 0)
      const wavLength = Math.min(result.wav.length, Math.floor(activeSampleRate * duration))
      const trimmed = trimEdgeSilence(Float32Array.from(result.wav.slice(0, wavLength)), activeSampleRate)
      const pitched = continuousPitchContour(trimmed, recipe.prosody.pitch_contour_semitones)
      rendered.push(applyDsp(pitched, activeSampleRate, recipe))
    }

    const wav = joinUnits(rendered, activeSampleRate, recipe)
    const wavBuffer = writeWavFile(wav, activeSampleRate)
    return {
      audio: new Blob([wavBuffer], { type: 'audio/wav' }),
      backend,
    }
  })
}

export function resetQuickTtsForTest(): void {
  manifestPromise = null
  tts = null
  backend = 'wasm'
  initialization = null
  synthesisTail = Promise.resolve()
  voiceStyles.clear()
  resetPronunciationDictionaryForTest()
}

export const quickTtsContract = {
  manifestUrl: MANIFEST_URL,
  approvedModelRevision: APPROVED_MODEL_REVISION,
  wasmThreads: 1,
} as const
