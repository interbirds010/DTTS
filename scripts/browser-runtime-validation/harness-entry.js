import {
  loadTextToSpeech,
  loadVoiceStyle,
  writeWavFile,
} from '../../apps/web/app/utils/supertonic.js'

const MODEL_BASE_URL = __DTTS_MODEL_BASE_URL__
const MODEL_REVISION = __DTTS_MODEL_REVISION__
const params = new URLSearchParams(location.search)
const providerSelect = document.querySelector('#provider')
const statusNode = document.querySelector('#status')
const progressNode = document.querySelector('#progress')
const resultsNode = document.querySelector('#results')
const statsNode = document.querySelector('#stats')
const logNode = document.querySelector('#log')
const smokeButton = document.querySelector('#smoke')
const qualityButton = document.querySelector('#quality')
const exportButton = document.querySelector('#export')
const reloadButton = document.querySelector('#reload')
providerSelect.value = params.get('provider') === 'webgpu' ? 'webgpu' : 'wasm'

let tts = null
let config = null
let initializedProvider = null
let report = null

function log(message) {
  logNode.textContent += `[${new Date().toLocaleTimeString()}] ${message}\n`
  logNode.scrollTop = logNode.scrollHeight
}

function memorySnapshot() {
  const memory = performance.memory
  return memory ? {
    used_js_heap_bytes: memory.usedJSHeapSize,
    total_js_heap_bytes: memory.totalJSHeapSize,
    js_heap_limit_bytes: memory.jsHeapSizeLimit,
  } : null
}

function runtimeSnapshot() {
  return {
    user_agent: navigator.userAgent,
    hardware_concurrency: navigator.hardwareConcurrency ?? null,
    device_memory_gb: navigator.deviceMemory ?? null,
    webgpu_exposed: 'gpu' in navigator,
    cross_origin_isolated: globalThis.crossOriginIsolated,
    performance_memory: memorySnapshot(),
  }
}

function resourceSnapshot() {
  return performance.getEntriesByType('resource')
    .filter(item => item.name.includes('supertonic-3') || item.name.includes('/styles/') || item.name.includes('onnxruntime'))
    .map(item => ({
      name: item.name,
      duration_ms: Number(item.duration.toFixed(2)),
      transfer_size: item.transferSize,
      encoded_body_size: item.encodedBodySize,
      decoded_body_size: item.decodedBodySize,
      cache_hint: item.transferSize === 0 ? 'cache-or-tao-hidden' : 'network',
    }))
}

async function initialize(provider) {
  if (tts) {
    if (initializedProvider !== provider) throw new Error('Provider 변경은 콜드 재실행 버튼으로 새로고침한 뒤 가능합니다.')
    return 0
  }
  if (provider === 'webgpu' && !('gpu' in navigator)) throw new Error('이 브라우저는 WebGPU를 노출하지 않습니다.')
  const started = performance.now()
  const load = loadTextToSpeech
  const loaded = await load(MODEL_BASE_URL, {
    executionProviders: [provider],
    graphOptimizationLevel: 'all',
  }, (name, current, total) => {
    statusNode.textContent = `모델 준비 ${name} ${current}/${total}`
  })
  tts = loaded.textToSpeech
  initializedProvider = provider
  return performance.now() - started
}

function fft(real, imag, inverse = false) {
  const n = real.length
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1
    for (; j & bit; bit >>= 1) j ^= bit
    j ^= bit
    if (i < j) {
      ;[real[i], real[j]] = [real[j], real[i]]
      ;[imag[i], imag[j]] = [imag[j], imag[i]]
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
        const uR = real[i + j]
        const uI = imag[i + j]
        const vR = real[i + j + length / 2] * wr - imag[i + j + length / 2] * wi
        const vI = real[i + j + length / 2] * wi + imag[i + j + length / 2] * wr
        real[i + j] = uR + vR
        imag[i + j] = uI + vI
        real[i + j + length / 2] = uR - vR
        imag[i + j + length / 2] = uI - vI
        const nextWr = wr * wlenR - wi * wlenI
        wi = wr * wlenI + wi * wlenR
        wr = nextWr
      }
    }
  }
  if (inverse) for (let i = 0; i < n; i++) { real[i] /= n; imag[i] /= n }
}

function interpolate(values, index) {
  const low = Math.max(0, Math.min(values.length - 1, Math.floor(index)))
  const high = Math.min(values.length - 1, low + 1)
  const weight = index - low
  return values[low] * (1 - weight) + values[high] * weight
}

function applyDsp(input, sampleRate, processing, energyDb, terminalDb) {
  let n = 1
  while (n < input.length) n <<= 1
  const real = new Float64Array(n)
  const imag = new Float64Array(n)
  real.set(input)
  fft(real, imag)
  const half = n >> 1
  const logMagnitude = new Float64Array(half + 1)
  for (let k = 0; k <= half; k++) logMagnitude[k] = Math.log(Math.max(1e-9, Math.hypot(real[k], imag[k])))
  const cepR = new Float64Array(n)
  const cepI = new Float64Array(n)
  for (let k = 0; k <= half; k++) cepR[k] = logMagnitude[k]
  for (let k = 1; k < half; k++) cepR[n - k] = logMagnitude[k]
  fft(cepR, cepI, true)
  const lifterSize = Math.min(80, Math.max(12, Math.floor(n / 200)))
  const envR = new Float64Array(n)
  const envI = new Float64Array(n)
  for (let k = 0; k < lifterSize; k++) envR[k] = cepR[k]
  for (let k = 1; k < lifterSize; k++) envR[n - k] = cepR[n - k]
  fft(envR, envI)
  const nyquist = sampleRate / 2
  const ratio = processing.formant_ratio
  for (let k = 0; k <= half; k++) {
    const frequency = k * sampleRate / n
    const warpedEnvelope = interpolate(envR.subarray(0, half + 1), k / ratio)
    const fine = logMagnitude[k] - envR[k]
    let gainDb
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
    const phase = Math.atan2(imag[k], real[k])
    real[k] = magnitude * Math.cos(phase)
    imag[k] = magnitude * Math.sin(phase)
    if (k > 0 && k < half) { real[n - k] = real[k]; imag[n - k] = -imag[k] }
  }
  fft(real, imag, true)
  const output = new Float32Array(input.length)
  const energyGain = 10 ** (energyDb / 20)
  const terminalFrames = Math.min(output.length, Math.max(1, Math.round(output.length * 0.18)))
  const terminalGain = 10 ** (terminalDb / 20)
  let peak = 0
  for (let i = 0; i < output.length; i++) {
    let gain = energyGain
    if (i >= output.length - terminalFrames) {
      const position = (i - (output.length - terminalFrames)) / Math.max(1, terminalFrames - 1)
      gain *= 1 + (terminalGain - 1) * position
    }
    output[i] = real[i] * gain
    peak = Math.max(peak, Math.abs(output[i]))
  }
  if (peak > 0.88) for (let i = 0; i < output.length; i++) output[i] *= 0.88 / peak
  return output
}

async function loadStyle(item) {
  const response = await fetch(item.relative_path, { cache: 'force-cache' })
  if (!response.ok) throw new Error(`스타일 로드 실패: ${item.relative_path}`)
  const json = await response.text()
  const blobUrl = URL.createObjectURL(new Blob([json], { type: 'application/json' }))
  try { return await loadVoiceStyle([blobUrl]) }
  finally { URL.revokeObjectURL(blobUrl) }
}

const texts = {
  short: '오늘도 좋은 하루예요.',
  normal: '안녕하세요. 오늘 준비한 이야기를 자연스럽고 또렷하게 들려드리겠습니다.',
  long: '긴 문장에서도 처음과 끝의 목소리가 같은 사람처럼 유지되는지 확인하기 위해, 발음과 호흡 그리고 문장 끝의 에너지를 차례로 살펴보겠습니다.',
  mixed: 'DTTS Studio에서 AI voice와 GPU, WebAssembly 상태를 함께 확인합니다.',
}

function casesFor(suite) {
  if (suite === 'quality-8x4') return config.styles.map(item => ({ ...item, text_kind: 'normal', text: texts.normal }))
  const picks = [
    ['nari', 'normal', 'short'],
    ['nyuna', 'happy', 'normal'],
    ['njihoon', 'sad', 'long'],
    ['nharam', 'angry', 'mixed'],
  ]
  return picks.map(([voice, emotion, kind]) => ({
    ...config.styles.find(item => item.voice_id === voice && item.emotion_id === emotion),
    text_kind: kind,
    text: texts[kind],
  }))
}

function renderStats() {
  const runtime = report?.runtime || runtimeSnapshot()
  const totalTransfer = report?.resources?.reduce((sum, item) => sum + (item.transfer_size || 0), 0) || 0
  statsNode.innerHTML = [
    ['Provider', report?.provider || providerSelect.value],
    ['Cold init', report ? `${report.cold_model_init_ms.toFixed(0)} ms` : '-'],
    ['논리 CPU', runtime.hardware_concurrency ?? '비공개'],
    ['Device memory', runtime.device_memory_gb ? `${runtime.device_memory_gb} GB` : '비공개'],
    ['JS heap', runtime.performance_memory ? `${(runtime.performance_memory.used_js_heap_bytes / 1048576).toFixed(1)} MiB` : '비공개'],
    ['관측 전송량', `${(totalTransfer / 1048576).toFixed(2)} MiB`],
    ['Model revision', MODEL_REVISION.slice(0, 12)],
  ].map(([label, value]) => `<div class="stat">${label}<b>${value}</b></div>`).join('')
}

async function run(suite) {
  smokeButton.disabled = qualityButton.disabled = true
  exportButton.disabled = true
  resultsNode.innerHTML = ''
  performance.clearResourceTimings()
  const provider = providerSelect.value
  report = {
    schema_version: 1,
    run_id: config.run_id,
    suite,
    provider,
    model_revision: MODEL_REVISION,
    started_at: new Date().toISOString(),
    runtime: runtimeSnapshot(),
    cold_model_init_ms: null,
    cases: [],
    resources: [],
  }
  try {
    statusNode.textContent = '모델을 준비하고 있습니다.'
    report.cold_model_init_ms = await initialize(provider)
    const cases = casesFor(suite)
    for (const [index, item] of cases.entries()) {
      statusNode.textContent = `${index + 1}/${cases.length} ${item.display_name} ${item.emotion_id}`
      progressNode.style.width = `${index / cases.length * 100}%`
      const beforeMemory = memorySnapshot()
      const started = performance.now()
      const styleStarted = performance.now()
      const style = await loadStyle(item)
      const styleLoadMs = performance.now() - styleStarted
      const synthesisStarted = performance.now()
      const generated = await tts.call(item.text, 'ko', style, 5, item.rhythm.speed, 0.2)
      const synthesisMs = performance.now() - synthesisStarted
      const rawLength = Math.floor(tts.sampleRate * generated.duration[0])
      const dspStarted = performance.now()
      const processed = applyDsp(
        generated.wav.slice(0, rawLength),
        tts.sampleRate,
        item.processing,
        item.energy_gain_db,
        item.terminal_gain_db,
      )
      const dspMs = performance.now() - dspStarted
      const wav = writeWavFile(processed, tts.sampleRate)
      const blob = new Blob([wav], { type: 'audio/wav' })
      const audioUrl = URL.createObjectURL(blob)
      const elapsed = performance.now() - started
      const duration = processed.length / tts.sampleRate
      const result = {
        voice_id: item.voice_id,
        display_name: item.display_name,
        emotion_id: item.emotion_id,
        text_kind: item.text_kind,
        text: item.text,
        style_load_ms: Number(styleLoadMs.toFixed(2)),
        synthesis_ms: Number(synthesisMs.toFixed(2)),
        dsp_ms: Number(dspMs.toFixed(2)),
        total_ms: Number(elapsed.toFixed(2)),
        audio_duration_seconds: Number(duration.toFixed(4)),
        realtime_factor: Number((elapsed / 1000 / duration).toFixed(4)),
        wav_bytes: blob.size,
        memory_before: beforeMemory,
        memory_after: memorySnapshot(),
      }
      report.cases.push(result)
      const row = document.createElement('div')
      row.className = 'result'
      row.innerHTML = `<div><b>${item.display_name}</b><br><span class="tag">${item.emotion_id}</span><span class="tag">${item.text_kind}</span></div><div class="muted">${item.text}<br>${elapsed.toFixed(0)}ms · ${duration.toFixed(2)}s · RTF ${result.realtime_factor} · DSP ${dspMs.toFixed(0)}ms</div>`
      const audio = document.createElement('audio')
      audio.controls = true
      audio.preload = 'metadata'
      audio.src = audioUrl
      row.append(audio)
      resultsNode.append(row)
      await new Promise(resolve => setTimeout(resolve, 0))
    }
    progressNode.style.width = '100%'
    statusNode.textContent = `${report.cases.length}개 생성 완료`
    report.completed_at = new Date().toISOString()
    report.resources = resourceSnapshot()
    report.runtime_after = runtimeSnapshot()
    exportButton.disabled = false
    log(`완료: ${suite}, ${provider}, ${report.cases.length}개`)
  }
  catch (error) {
    report.error = error instanceof Error ? error.message : String(error)
    statusNode.textContent = `실패: ${report.error}`
    log(`실패: ${report.error}`)
    exportButton.disabled = false
  }
  finally {
    smokeButton.disabled = qualityButton.disabled = false
    renderStats()
  }
}

smokeButton.addEventListener('click', () => run('smoke'))
qualityButton.addEventListener('click', () => run('quality-8x4'))
exportButton.addEventListener('click', () => {
  const blob = new Blob([`${JSON.stringify(report, null, 2)}\n`], { type: 'application/json' })
  const anchor = document.createElement('a')
  anchor.href = URL.createObjectURL(blob)
  anchor.download = `${config.run_id}-${report.provider}-${report.suite}-result.json`
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(anchor.href), 1000)
})
reloadButton.addEventListener('click', () => {
  location.href = `${location.pathname}?provider=${encodeURIComponent(providerSelect.value)}`
})
providerSelect.addEventListener('change', () => {
  if (tts) statusNode.textContent = 'Provider 변경 적용에는 콜드 재실행이 필요합니다.'
})

config = await fetch('./harness-config.json', { cache: 'no-store' }).then(response => response.json())
renderStats()
log(`준비: ${config.styles.length} styles, model ${MODEL_REVISION}`)
