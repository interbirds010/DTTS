import { performance } from "node:perf_hooks";

const SIZES = [10_000, 50_000, 100_000];
const LOOKUPS = 1_000_000;
const HANGUL_BASE = 0xac00;
const HANGUL_COUNT = 11_172;

function fourSyllables(index, offset = 0) {
  let value = index;
  let result = "";
  for (let position = 0; position < 4; position += 1) {
    const syllable = (value + offset + position * 997) % HANGUL_COUNT;
    result += String.fromCharCode(HANGUL_BASE + syllable);
    value = Math.floor(value / HANGUL_COUNT);
  }
  return result;
}

function buildObject(size) {
  const entries = {};
  for (let index = 0; index < size; index += 1) {
    entries[fourSyllables(index)] = fourSyllables(index, 37);
  }
  return entries;
}

function benchmark(size) {
  const source = buildObject(size);
  const compactJson = JSON.stringify(source);
  const prettyJson = JSON.stringify(source, null, 2);

  const parseStarted = performance.now();
  const parsed = JSON.parse(compactJson);
  const parseMs = performance.now() - parseStarted;

  const mapStarted = performance.now();
  const lookupMap = new Map(Object.entries(parsed));
  const mapBuildMs = performance.now() - mapStarted;
  const keys = [...lookupMap.keys()];

  let checksum = 0;
  for (let index = 0; index < 100_000; index += 1) {
    checksum += lookupMap.get(keys[(index * 97) % size]).length;
  }
  const lookupStarted = performance.now();
  for (let index = 0; index < LOOKUPS; index += 1) {
    checksum += lookupMap.get(keys[(index * 97) % size]).length;
  }
  const lookupMs = performance.now() - lookupStarted;

  return {
    entries: size,
    compactJsonBytes: Buffer.byteLength(compactJson, "utf8"),
    prettyJsonBytes: Buffer.byteLength(prettyJson, "utf8"),
    jsonParseMs: Number(parseMs.toFixed(3)),
    mapBuildMs: Number(mapBuildMs.toFixed(3)),
    lookupCount: LOOKUPS,
    lookupMs: Number(lookupMs.toFixed(3)),
    lookupsPerSecond: Math.round(LOOKUPS / (lookupMs / 1000)),
    checksum,
  };
}

const result = {
  node: process.version,
  platform: `${process.platform}/${process.arch}`,
  valueShape: "4-syllable Hangul word -> 4-syllable Hangul reading",
  runs: SIZES.map(benchmark),
};

process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
