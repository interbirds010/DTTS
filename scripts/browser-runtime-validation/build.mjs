import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { build } from '../../apps/web/node_modules/esbuild/lib/main.js'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const runId = process.argv[2] || 'supertonic-dtts-v1-20260828'
const output = path.join(root, 'storage/original-voices/browser-runtime-validations', runId)
const styleOutput = path.join(output, 'styles')
const revision = '724fb5abbf5502583fb520898d45929e62f02c0b'
const modelBaseUrl = `https://huggingface.co/Supertone/supertonic-3/resolve/${revision}/onnx`
const styleBaseUrl = `https://huggingface.co/Supertone/supertonic-3/resolve/${revision}/voice_styles`
const sourceManifestPath = path.join(
  root,
  'storage/original-voices/emotion-candidates/final-8voices-emotions-v1-20260828/manifest.json',
)

function flatten(value) {
  return Array.isArray(value) ? value.flat(Infinity).map(Number) : []
}

function reshape(values, dims) {
  let offset = 0
  function visit(depth) {
    const size = dims[depth]
    if (depth === dims.length - 1) {
      const row = values.slice(offset, offset + size)
      offset += size
      return row
    }
    return Array.from({ length: size }, () => visit(depth + 1))
  }
  return visit(0)
}

function blend(styles, weights, key) {
  const names = Object.keys(weights)
  const template = styles[names[0]][key]
  const arrays = names.map(name => flatten(styles[name][key].data))
  const result = arrays[0].map((_, index) => names.reduce(
    (sum, name, weightIndex) => sum + arrays[weightIndex][index] * weights[name],
    0,
  ))
  if (result.some(value => !Number.isFinite(value))) {
    throw new Error(`${key} style blend에 유효하지 않은 값이 있습니다.`)
  }
  return {
    data: reshape(result, template.dims),
    dims: template.dims,
    type: 'float32',
  }
}

async function fetchJson(url) {
  const response = await fetch(url)
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`)
  return response.json()
}

async function remoteSize(url) {
  const response = await fetch(url, { method: 'HEAD', redirect: 'follow' })
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`)
  const length = Number(response.headers.get('content-length'))
  if (Number.isFinite(length) && length > 0) return length
  const fallback = await fetch(url)
  if (!fallback.ok) throw new Error(`${url}: HTTP ${fallback.status}`)
  return (await fallback.arrayBuffer()).byteLength
}

function sha256(data) {
  return createHash('sha256').update(data).digest('hex')
}

await mkdir(styleOutput, { recursive: true })
const sourceManifestBytes = await readFile(sourceManifestPath)
const sourceManifest = JSON.parse(sourceManifestBytes.toString('utf8'))
const presetNames = new Set()
for (const artifact of sourceManifest.artifacts) {
  Object.keys(artifact.identity_parameters.ttl_weights).forEach(name => presetNames.add(name))
  Object.keys(artifact.identity_parameters.dp_weights).forEach(name => presetNames.add(name))
}
const presetStyles = {}
for (const preset of [...presetNames].sort()) {
  presetStyles[preset] = await fetchJson(`${styleBaseUrl}/${preset}.json`)
}

const exported = []
for (const artifact of sourceManifest.artifacts) {
  const identity = artifact.identity_parameters
  const payload = {
    style_ttl: blend(presetStyles, identity.ttl_weights, 'style_ttl'),
    style_dp: blend(presetStyles, identity.dp_weights, 'style_dp'),
    metadata: {
      voice_id: artifact.voice_id,
      display_name: artifact.display_name,
      emotion_id: artifact.emotion_id,
      candidate_id: artifact.candidate_id,
      source_model_revision: revision,
      ttl_weights: identity.ttl_weights,
      dp_weights: identity.dp_weights,
      processing: identity.processing,
      emotion_parameters: artifact.emotion_parameters,
    },
  }
  const relativePath = `${artifact.voice_id}/${artifact.emotion_id}.json`
  const destination = path.join(styleOutput, relativePath)
  await mkdir(path.dirname(destination), { recursive: true })
  const bytes = Buffer.from(`${JSON.stringify(payload)}\n`)
  await writeFile(destination, bytes)
  exported.push({
    voice_id: artifact.voice_id,
    display_name: artifact.display_name,
    emotion_id: artifact.emotion_id,
    relative_path: `styles/${relativePath}`,
    bytes: bytes.length,
    sha256: sha256(bytes),
    processing: identity.processing,
    rhythm: artifact.emotion_parameters.rhythm,
    energy_gain_db: artifact.emotion_parameters.energy_gain_db,
    terminal_gain_db: artifact.emotion_parameters.terminal_gain_db,
  })
}

const modelAssets = []
for (const name of [
  'vector_estimator.onnx',
  'vocoder.onnx',
  'text_encoder.onnx',
  'duration_predictor.onnx',
  'unicode_indexer.json',
  'tts.json',
]) {
  const url = `${modelBaseUrl}/${name}`
  modelAssets.push({ name, url, bytes: await remoteSize(url) })
}

const voiceCount = new Set(exported.map(item => item.voice_id)).size
const emotionCount = new Set(exported.map(item => item.emotion_id)).size
if (exported.length !== 32 || voiceCount !== 8 || emotionCount !== 4) {
  throw new Error(`8명×4감정 export가 아닙니다: ${voiceCount}명, ${emotionCount}감정, ${exported.length}개`)
}

const harnessConfig = {
  schema_version: 1,
  run_id: runId,
  generated_at: new Date().toISOString(),
  model: {
    repo: 'Supertone/supertonic-3',
    revision,
    base_url: modelBaseUrl,
    execution_provider_default: 'wasm',
    wasm_threads: 1,
    assets: modelAssets,
    known_asset_bytes: modelAssets.reduce((sum, item) => sum + (item.bytes || 0), 0),
  },
  source_manifest: {
    path: path.relative(root, sourceManifestPath).replaceAll('\\', '/'),
    sha256: sha256(sourceManifestBytes),
  },
  styles: exported,
}
await writeFile(path.join(output, 'harness-config.json'), `${JSON.stringify(harnessConfig, null, 2)}\n`)

await build({
  entryPoints: [path.join(root, 'scripts/browser-runtime-validation/harness-entry.js')],
  outfile: path.join(output, 'harness.js'),
  bundle: true,
  format: 'esm',
  platform: 'browser',
  target: ['chrome120'],
  minify: false,
  sourcemap: true,
  define: {
    __DTTS_MODEL_BASE_URL__: JSON.stringify(modelBaseUrl),
    __DTTS_MODEL_REVISION__: JSON.stringify(revision),
  },
})

const html = `<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DTTS Supertonic 브라우저 검증</title>
<style>
:root{color-scheme:dark;font-family:Inter,"Noto Sans KR",system-ui,sans-serif;background:#0b1020;color:#eef2ff}body{margin:0}.wrap{max-width:1180px;margin:auto;padding:28px 20px 80px}h1{font-size:28px;margin:0}.muted{color:#9aa8c7;line-height:1.65}.panel{margin-top:18px;padding:18px;border:1px solid #273354;border-radius:16px;background:#11182b}.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center}button,select{border:1px solid #3c4d78;border-radius:10px;background:#1b2744;color:#fff;padding:10px 14px;font-weight:700}button.primary{background:#315fd6;border-color:#527cff}button:disabled{opacity:.45}.statgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px}.stat{padding:12px;border-radius:10px;background:#18223a}.stat b{display:block;margin-top:4px;color:#8fb2ff}.bar{height:8px;background:#202c49;border-radius:8px;overflow:hidden}.bar i{display:block;height:100%;background:#527cff;width:0}.result{display:grid;grid-template-columns:minmax(170px,.7fr) minmax(260px,1.5fr) minmax(260px,1fr);gap:12px;align-items:center;padding:12px 0;border-top:1px solid #25304e}.tag{display:inline-block;padding:3px 7px;margin-right:5px;border-radius:6px;background:#263659;color:#adc5ff;font-size:11px}audio{width:100%}pre{white-space:pre-wrap;max-height:260px;overflow:auto;font-size:12px;color:#a9b8d8}@media(max-width:760px){.result{grid-template-columns:1fr}}
</style></head><body><main class="wrap">
<h1>DTTS Supertonic 브라우저 런타임 검증</h1>
<p class="muted">제품 코드와 분리된 검증 전용 페이지입니다. 기본값은 WASM 단일 스레드이며, 승인 revision과 export된 8명×4감정 스타일만 사용합니다.</p>
<section class="panel"><div class="controls"><label>Provider <select id="provider"><option value="wasm">WASM (1 thread)</option><option value="webgpu">WebGPU</option></select></label><button id="smoke" class="primary">대표 4개 자동 실행</button><button id="quality">8명 × 4감정 실행</button><button id="export" disabled>결과 JSON 다운로드</button><button id="reload">콜드 재실행</button></div><p id="status" class="muted">실행 대기</p><div class="bar"><i id="progress"></i></div></section>
<section class="panel"><div id="stats" class="statgrid"></div></section>
<section class="panel"><h2>생성 결과</h2><div id="results"></div></section>
<section class="panel"><h2>로그</h2><pre id="log"></pre></section>
</main><script type="module" src="./harness.js"></script></body></html>`
await writeFile(path.join(output, 'index.html'), html)

console.log(JSON.stringify({ output, styles: exported.length, modelBaseUrl }, null, 2))
