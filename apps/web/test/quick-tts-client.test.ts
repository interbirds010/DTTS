import { createHash, webcrypto } from 'node:crypto'

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const supertonic = vi.hoisted(() => ({
  loadTextToSpeech: vi.fn(),
  loadVoiceStyle: vi.fn(),
  writeWavFile: vi.fn(() => new ArrayBuffer(48)),
}))

vi.mock('../app/utils/supertonic.js', () => supertonic)

import {
  prepareQuickTts,
  quickTtsContract,
  resetQuickTtsForTest,
  synthesizeQuickTts,
} from '../app/utils/quick-tts.client'

const voices = ['nari', 'nseoa', 'nyuna', 'njia', 'nminjun', 'njihoon', 'ndoyoon', 'nharam']
const emotions = ['normal', 'happy', 'sad', 'angry']

type RecipeOverrides = {
  pitch?: number[]
  energy?: number[]
  terminal?: number
  pre?: number
  post?: number
}

function styleJson(voiceId: string, emotion: string, overrides: RecipeOverrides = {}): string {
  return JSON.stringify({
    schema_version: 'dtts.original_voice_style.v1',
    asset_version: 'v1',
    voice_id: voiceId,
    emotion,
    model: {
      repo: 'Supertone/supertonic-3',
      id: 'supertonic-3',
      revision: quickTtsContract.approvedModelRevision,
    },
    style_ttl: { data: [[[0]]], dims: [1, 1, 1], type: 'float32' },
    style_dp: { data: [[[0]]], dims: [1, 1, 1], type: 'float32' },
    recipe: {
      ttl_weights: { F1: 1 },
      dp_weights: { F1: 1 },
      speed: {
        base_sentence_speeds: [1, 1],
        expanded_base_sentence_speeds: [1, 1],
        final_sentence_speeds: [0.9, 0.8],
        multipliers: [0.9, 0.8],
      },
      processing: { formant_ratio: 1, resonance_db: 0, low_db: 0, presence_db: 0, high_db: 0 },
      prosody: {
        pitch_contour_semitones: overrides.pitch ?? [0, 0],
        energy_curve_db: overrides.energy ?? [0, 0],
        terminal_energy_db: overrides.terminal ?? 0,
        compression_drive: 1,
        pre_silence_seconds: overrides.pre ?? 0,
        post_silence_seconds: overrides.post ?? 0,
        fade_in_seconds: 0,
        fade_out_seconds: 0,
        target_peak: 0.88,
      },
      sentence_pause: { samples: 2, milliseconds: 0.045, sample_rate: 44100, placement: 'between_complete_sentence_stems_only' },
      synthesis: {
        steps: 10,
        language: 'ko',
        internal_silence_duration: 0,
        complete_sentence_units: true,
        word_internal_splice: false,
        crossfade_samples: 0,
        dsp_order: 'per_sentence_before_pure_silence_join',
      },
    },
  })
}

function fixture(overrides: RecipeOverrides = {}) {
  const styleTexts = new Map<string, string>()
  const styles = voices.flatMap(voiceId => emotions.map((emotion) => {
    const path = `styles/${voiceId}/${emotion}.json`
    const text = styleJson(voiceId, emotion, overrides)
    styleTexts.set(path, text)
    return {
      voice_id: voiceId,
      emotion,
      path,
      sha256: createHash('sha256').update(text).digest('hex'),
      bytes: new TextEncoder().encode(text).byteLength,
    }
  }))
  const manifest = {
    schema_version: 'dtts.original_voices.v1',
    asset_version: 'v1',
    model: {
      repo: 'Supertone/supertonic-3',
      id: 'supertonic-3',
      revision: quickTtsContract.approvedModelRevision,
    },
    sample_rate: 44100,
    voices: voices.map(id => ({ id, display_name: id, gender: 'unknown', description: id })),
    emotions,
    styles,
    contains_audio: false,
    contains_external_voice_data: false,
  }
  return { manifest, styleTexts }
}

function pronunciationResponse(): Response {
  return new Response(JSON.stringify({
    schema_version: 'dtts.pronunciation.compact.v1',
    entries: [['국립', '궁닙'], ['자장면', '짜장면']],
  }))
}

describe('DTTS original quick TTS client', () => {
  beforeEach(() => {
    resetQuickTtsForTest()
    vi.clearAllMocks()
    vi.stubGlobal('crypto', webcrypto)
    vi.stubGlobal('navigator', { gpu: {} })
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:style')
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('loads the approved model and preloads 아리 normal once', async () => {
    const { manifest, styleTexts } = fixture()
    const fetchMock = vi.fn(async (input: string | URL | Request) => {
      const url = String(input)
      if (url === quickTtsContract.manifestUrl) return new Response(JSON.stringify(manifest))
      if (url === '/api/pronunciation-dictionary') return pronunciationResponse()
      const path = url.replace('/dtts-original-voices/v1/', '').split('?')[0]!
      return new Response(styleTexts.get(path), { status: styleTexts.has(path) ? 200 : 404 })
    })
    vi.stubGlobal('fetch', fetchMock)
    supertonic.loadTextToSpeech.mockResolvedValue({ textToSpeech: { sampleRate: 44100, call: vi.fn() } })
    supertonic.loadVoiceStyle.mockResolvedValue({ id: 'style' })

    await expect(prepareQuickTts()).resolves.toBe('webgpu')
    await expect(prepareQuickTts()).resolves.toBe('webgpu')

    expect(supertonic.loadTextToSpeech).toHaveBeenCalledOnce()
    expect(supertonic.loadTextToSpeech.mock.calls[0]![0]).toContain(quickTtsContract.approvedModelRevision)
    expect(supertonic.loadTextToSpeech.mock.calls[0]![1]).toMatchObject({ executionProviders: ['webgpu'] })
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/dtts-original-voices/v1/styles/nari/normal.json?v='),
      { cache: 'force-cache' },
    )
    expect(supertonic.loadVoiceStyle).toHaveBeenCalledOnce()
    expect(quickTtsContract.wasmThreads).toBe(1)
  })

  it('selects the requested emotion recipe and applies user speed relative to it', async () => {
    const { manifest, styleTexts } = fixture()
    vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request) => {
      const url = String(input)
      if (url === quickTtsContract.manifestUrl) return new Response(JSON.stringify(manifest))
      if (url === '/api/pronunciation-dictionary') return pronunciationResponse()
      const path = url.replace('/dtts-original-voices/v1/', '').split('?')[0]!
      return new Response(styleTexts.get(path), { status: styleTexts.has(path) ? 200 : 404 })
    }))
    const call = vi.fn().mockResolvedValue({ wav: [0.1, 0.2, 0.1, 0], duration: [4 / 44100] })
    supertonic.loadTextToSpeech.mockResolvedValue({ textToSpeech: { sampleRate: 44100, call } })
    supertonic.loadVoiceStyle.mockResolvedValue({ id: 'angry-style' })

    const result = await synthesizeQuickTts('국립이 좋습니다. 자장면을 먹습니다!', 1.25, 'dtts-nseoa', 'angry')

    expect(result.backend).toBe('webgpu')
    expect(result.audio.type).toBe('audio/wav')
    expect(call).toHaveBeenCalledTimes(2)
    expect(call.mock.calls[0]![4]).toBeCloseTo(0.9 * 1.25)
    expect(call.mock.calls[1]![4]).toBeCloseTo(0.8 * 1.25)
    expect(call.mock.calls[0]![1]).toBe('ko')
    expect(call.mock.calls[0]![3]).toBe(10)
    expect(call.mock.calls[0]![0]).toBe('궁닙이 좋습니다.')
    expect(call.mock.calls[1]![0]).toBe('짜장면을 먹습니다!')
    expect(fetch).toHaveBeenCalledWith(
      expect.stringContaining('/dtts-original-voices/v1/styles/nseoa/angry.json?v='),
      { cache: 'force-cache' },
    )
  })

  it('leaves non-dictionary loanwords unchanged', async () => {
    const { manifest, styleTexts } = fixture()
    vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request) => {
      const url = String(input)
      if (url === quickTtsContract.manifestUrl) return new Response(JSON.stringify(manifest))
      if (url === '/api/pronunciation-dictionary') return pronunciationResponse()
      const path = url.replace('/dtts-original-voices/v1/', '').split('?')[0]!
      return new Response(styleTexts.get(path), { status: styleTexts.has(path) ? 200 : 404 })
    }))
    const call = vi.fn().mockResolvedValue({ wav: [0.1, 0.2, 0.1, 0], duration: [4 / 44100] })
    supertonic.loadTextToSpeech.mockResolvedValue({ textToSpeech: { sampleRate: 44100, call } })
    supertonic.loadVoiceStyle.mockResolvedValue({ id: 'style' })

    await synthesizeQuickTts('키친타올 아직도 물 닦는데 쓰세요?', 1, 'dtts-nari', 'normal')

    expect(call).toHaveBeenCalledOnce()
    expect(call.mock.calls[0]![0]).toBe('키친타올 아직도 물 닦는데 쓰세요?')
  })

  it('retries one failed WebGPU synthesis with a cold WASM model', async () => {
    const { manifest, styleTexts } = fixture()
    vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request) => {
      const url = String(input)
      if (url === quickTtsContract.manifestUrl) return new Response(JSON.stringify(manifest))
      if (url === '/api/pronunciation-dictionary') return pronunciationResponse()
      const path = url.replace('/dtts-original-voices/v1/', '').split('?')[0]!
      return new Response(styleTexts.get(path), { status: styleTexts.has(path) ? 200 : 404 })
    }))
    const webgpuCall = vi.fn().mockRejectedValue(new Error('GPU device lost'))
    const wasmCall = vi.fn().mockResolvedValue({ wav: [0.1, 0.1, 0, 0], duration: [4 / 44100] })
    supertonic.loadTextToSpeech
      .mockResolvedValueOnce({ textToSpeech: { sampleRate: 44100, call: webgpuCall } })
      .mockResolvedValueOnce({ textToSpeech: { sampleRate: 44100, call: wasmCall } })
    supertonic.loadVoiceStyle.mockResolvedValue({ id: 'style' })

    const result = await synthesizeQuickTts('재시도합니다.', 1, 'dtts-nari', 'happy')

    expect(result.backend).toBe('wasm')
    expect(webgpuCall).toHaveBeenCalledOnce()
    expect(wasmCall).toHaveBeenCalledOnce()
    expect(supertonic.loadTextToSpeech.mock.calls.map(call => call[1])).toEqual([
      expect.objectContaining({ executionProviders: ['webgpu'] }),
      expect.objectContaining({ executionProviders: ['wasm'] }),
    ])
  })

  it('matches the approved RMS edge trim and applies the continuous pitch contour', async () => {
    const raw = Array.from({ length: 3000 }, (_, index) => (
      index >= 600 && index < 2400 ? Math.sin(index * 0.08) * 0.2 : 0
    ))
    const run = async (pitch: number[]) => {
      resetQuickTtsForTest()
      supertonic.loadTextToSpeech.mockReset()
      supertonic.loadVoiceStyle.mockReset()
      supertonic.writeWavFile.mockClear()
      const { manifest, styleTexts } = fixture({ pitch, pre: 0.01, post: 0.02 })
      vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request) => {
        const url = String(input)
        if (url === quickTtsContract.manifestUrl) return new Response(JSON.stringify(manifest))
        if (url === '/api/pronunciation-dictionary') return pronunciationResponse()
        const path = url.replace('/dtts-original-voices/v1/', '').split('?')[0]!
        return new Response(styleTexts.get(path), { status: styleTexts.has(path) ? 200 : 404 })
      }))
      supertonic.loadTextToSpeech.mockResolvedValue({
        textToSpeech: {
          sampleRate: 44100,
          call: vi.fn().mockResolvedValue({ wav: raw, duration: [raw.length / 44100] }),
        },
      })
      supertonic.loadVoiceStyle.mockResolvedValue({ id: 'style' })
      await synthesizeQuickTts('피치 컨투어를 확인합니다.', 1, 'dtts-nari', 'happy')
      return Float32Array.from(supertonic.writeWavFile.mock.calls[0]![0] as Float32Array)
    }

    const neutral = await run([0, 0])
    const contoured = await run([0.35, -0.35])

    // RMS trim 2165 samples + 전체 앞 10ms/뒤 20ms 무음을 각각 한 번만 더합니다.
    expect(neutral).toHaveLength(2165 + 441 + 882)
    expect(contoured).toHaveLength(neutral.length)
    expect(Array.from(contoured)).not.toEqual(Array.from(neutral))
  })

  it('does not apply exported terminal_energy_db a second time', async () => {
    const raw = Array.from({ length: 1800 }, (_, index) => Math.sin(index * 0.06) * 0.2)
    const run = async (terminal: number) => {
      resetQuickTtsForTest()
      supertonic.loadTextToSpeech.mockReset()
      supertonic.loadVoiceStyle.mockReset()
      supertonic.writeWavFile.mockClear()
      const { manifest, styleTexts } = fixture({ energy: [0, -6], terminal })
      vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request) => {
        const url = String(input)
        if (url === quickTtsContract.manifestUrl) return new Response(JSON.stringify(manifest))
        if (url === '/api/pronunciation-dictionary') return pronunciationResponse()
        const path = url.replace('/dtts-original-voices/v1/', '').split('?')[0]!
        return new Response(styleTexts.get(path), { status: styleTexts.has(path) ? 200 : 404 })
      }))
      supertonic.loadTextToSpeech.mockResolvedValue({
        textToSpeech: {
          sampleRate: 44100,
          call: vi.fn().mockResolvedValue({ wav: raw, duration: [raw.length / 44100] }),
        },
      })
      supertonic.loadVoiceStyle.mockResolvedValue({ id: 'style' })
      await synthesizeQuickTts('문장 끝 에너지를 확인합니다.', 1, 'dtts-nseoa', 'sad')
      return Array.from(supertonic.writeWavFile.mock.calls[0]![0] as Float32Array)
    }

    expect(await run(-18)).toEqual(await run(0))
  })
})
