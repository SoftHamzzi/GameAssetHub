import {t as $t, MessageError as $MessageError} from './i18n.js';
export function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a'); link.href = url; link.download = name;
  try { link.click(); }
  finally { setTimeout(() => URL.revokeObjectURL(url), 30_000); }
}

export async function downloadCanvasPNG(canvas, name) {
  const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
  if (!blob) throw new $MessageError($t('could_not_create_png'));
  downloadBlob(blob, name);
}

// Independent, temporary canvas: never change the displayed media or the Studio paint layer.
export function boundedCanvas(width, height) {
  if (!width || !height || Math.max(width, height) > 8192 || width * height > 16_777_216) {
    throw new $MessageError($t('capture_exceeds_the_maximum_size_8_192'));
  }
  const canvas = document.createElement('canvas'); canvas.width = width; canvas.height = height;
  return canvas;
}
