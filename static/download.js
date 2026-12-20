export function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a'); link.href = url; link.download = name;
  try { link.click(); }
  finally { setTimeout(() => URL.revokeObjectURL(url), 30_000); }
}

export async function downloadCanvasPNG(canvas, name) {
  const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
  if (!blob) throw new Error('PNG를 만들 수 없습니다.');
  downloadBlob(blob, name);
}

// Independent, temporary canvas: never change the displayed media or the Studio paint layer.
export function boundedCanvas(width, height) {
  if (!width || !height || Math.max(width, height) > 8192 || width * height > 16_777_216) {
    throw new Error('캡처 크기가 제한(변 8,192 px / 약 1,678만 픽셀)을 넘습니다.');
  }
  const canvas = document.createElement('canvas'); canvas.width = width; canvas.height = height;
  return canvas;
}
