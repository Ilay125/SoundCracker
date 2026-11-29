// Lossless WAV encoding: 32-bit IEEE float, mono, little-endian.
// The samples are written exactly as the browser delivered them.
//
// Layout (58-byte header):
//   RIFF <size> WAVE
//   fmt  <18>  format=3 (IEEE float), channels=1, rate, byteRate, blockAlign=4, bits=32, cbSize=0
//   fact <4>   number of sample frames   (required by the spec for non-PCM formats)
//   data <4n>  samples

export const WAV_HEADER_BYTES = 58;

function writeAscii(view, offset, text) {
  for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
}

/**
 * @param {Float32Array} samples mono samples
 * @param {number} sampleRate
 * @returns {ArrayBuffer}
 */
export function encodeWavFloat32(samples, sampleRate) {
  const dataBytes = samples.length * 4;
  const buffer = new ArrayBuffer(WAV_HEADER_BYTES + dataBytes);
  const view = new DataView(buffer);
  writeAscii(view, 0, 'RIFF');
  view.setUint32(4, WAV_HEADER_BYTES - 8 + dataBytes, true);
  writeAscii(view, 8, 'WAVE');
  writeAscii(view, 12, 'fmt ');
  view.setUint32(16, 18, true);
  view.setUint16(20, 3, true);                 // WAVE_FORMAT_IEEE_FLOAT
  view.setUint16(22, 1, true);                 // channels
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 4, true);    // byte rate
  view.setUint16(32, 4, true);                 // block align
  view.setUint16(34, 32, true);                // bits per sample
  view.setUint16(36, 0, true);                 // cbSize
  writeAscii(view, 38, 'fact');
  view.setUint32(42, 4, true);
  view.setUint32(46, samples.length, true);
  writeAscii(view, 50, 'data');
  view.setUint32(54, dataBytes, true);

  const littleEndian = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;
  if (littleEndian) {
    // Byte copy keeps every sample bit-exact. (The 58-byte header is not a
    // multiple of 4, so a Float32Array view cannot be laid over the body.)
    new Uint8Array(buffer, WAV_HEADER_BYTES).set(
      new Uint8Array(samples.buffer, samples.byteOffset, dataBytes));
  } else {
    for (let i = 0; i < samples.length; i += 1) {
      view.setFloat32(WAV_HEADER_BYTES + i * 4, samples[i], true);
    }
  }
  return buffer;
}

export async function sha256Hex(buffer) {
  if (!(window.crypto && window.crypto.subtle)) return null;   // not a secure context
  const digest = await window.crypto.subtle.digest('SHA-256', buffer);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}
