/** Pan and zoom maths for the viewer. Everything is in source image pixels. */

export interface Size {
  width: number;
  height: number;
}

export interface View {
  /** Screen pixels per source pixel. */
  zoom: number;
  /** Screen position of the image's top left corner. */
  x: number;
  y: number;
}

export interface Rect extends Size {
  x: number;
  y: number;
}

const MARGIN = 24;

export function fit(image: Size, box: Size): View {
  const zoom = Math.min(
    (box.width - MARGIN * 2) / image.width,
    (box.height - MARGIN * 2) / image.height,
    8,
  );
  return centre(image, box, Math.max(zoom, 0.001));
}

export function centre(image: Size, box: Size, zoom: number): View {
  return {
    zoom,
    x: (box.width - image.width * zoom) / 2,
    y: (box.height - image.height * zoom) / 2,
  };
}

/** Zoom while keeping the point under the cursor where it is. */
export function zoomAt(view: View, factor: number, at: { x: number; y: number }, min: number): View {
  const zoom = Math.min(Math.max(view.zoom * factor, min), 32);
  const ratio = zoom / view.zoom;
  return { zoom, x: at.x - (at.x - view.x) * ratio, y: at.y - (at.y - view.y) * ratio };
}

/** Keep the image on screen, centred on an axis where it is smaller than the box. */
export function clamp(view: View, image: Size, box: Size): View {
  const axis = (position: number, size: number, room: number) =>
    size <= room
      ? (room - size) / 2
      : Math.min(MARGIN, Math.max(room - size - MARGIN, position));
  return {
    zoom: view.zoom,
    x: axis(view.x, image.width * view.zoom, box.width),
    y: axis(view.y, image.height * view.zoom, box.height),
  };
}

/** The part of the image that is on screen, or null when none is. */
export function visible(view: View, image: Size, box: Size): Rect | null {
  const x0 = Math.max(0, -view.x / view.zoom);
  const y0 = Math.max(0, -view.y / view.zoom);
  const x1 = Math.min(image.width, (box.width - view.x) / view.zoom);
  const y1 = Math.min(image.height, (box.height - view.y) / view.zoom);
  return x1 > x0 && y1 > y0 ? { x: x0, y: y0, width: x1 - x0, height: y1 - y0 } : null;
}

/** A square to try, centred on a point and kept inside the image. */
export function testArea(image: Size, at: { x: number; y: number }, side: number): Rect {
  const width = Math.min(side, image.width);
  const height = Math.min(side, image.height);
  return {
    x: Math.round(Math.min(Math.max(at.x - width / 2, 0), image.width - width)),
    y: Math.round(Math.min(Math.max(at.y - height / 2, 0), image.height - height)),
    width,
    height,
  };
}
