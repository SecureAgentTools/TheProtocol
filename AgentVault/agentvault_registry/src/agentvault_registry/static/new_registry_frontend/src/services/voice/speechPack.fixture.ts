// V0677 77-M1: a speech pack of the shape SPEECH_PACK_ROUTE serves (77-M4 builds the route; this is its test double).
const sha = (c: string) => c.repeat(64)
export const PACK = {
  mode: 'device+frame',
  runtime: { path: '/speech/runtime/', entry: 'transformers.min.js', files: [
    { name: 'transformers.min.js', sha256: sha('a'), bytes: 900 },
    { name: 'ort-wasm-simd-threaded.jsep.wasm', sha256: sha('b'), bytes: 21_600 },
  ] },
  models: {
    tiny: { id: 'whisper-tiny', path: '/speech/models/whisper-tiny/', files: [
      { name: 'config.json', sha256: sha('c'), bytes: 2 },
      { name: 'onnx/encoder_model_quantized.onnx', sha256: sha('d'), bytes: 10_100 },
    ] },
  },
  frame: { available: true, registry_name: 'EU' },
}
