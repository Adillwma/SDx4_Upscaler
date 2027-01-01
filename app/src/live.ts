import type { EngineEvents } from "./engine";

const MAX_SIDE = 1600;

/** Collects finished tiles of the running image on one canvas. */
export class LivePreview {
  readonly canvas = document.createElement("canvas");
  itemId: string | null = null;
  private ratio = 1;
  private turn = 0;

  start(itemId: string, width: number, height: number) {
    this.turn++;
    this.itemId = itemId;
    const side = Math.max(width, height);
    this.ratio = Math.min(MAX_SIDE / side, 4);
    this.canvas.width = Math.max(1, Math.round(width * this.ratio));
    this.canvas.height = Math.max(1, Math.round(height * this.ratio));
  }

  /** Starting over, for example with smaller tiles. */
  clear() {
    this.turn++;
    this.canvas.getContext("2d")?.clearRect(0, 0, this.canvas.width, this.canvas.height);
  }

  async add(tile: EngineEvents["item.tile"]) {
    if (tile.id !== this.itemId) return;
    const turn = this.turn;
    const image = new Image();
    image.src = tile.image;
    await image.decode();
    if (turn !== this.turn) return;
    const r = this.ratio;
    this.canvas
      .getContext("2d")
      ?.drawImage(image, tile.x * r, tile.y * r, tile.width * r, tile.height * r);
  }
}
