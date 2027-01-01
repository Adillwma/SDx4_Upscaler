import type { EngineEvents, ScannedImage, Stage } from "./engine";
import type { Rect } from "./view";

export interface Item extends ScannedImage {
  id: string;
  status: "waiting" | "running" | "done" | "failed";
  stage?: Stage;
  fraction: number;
  detail?: { tile: number; tiles: number; step: number; steps: number };
  /** The tile being worked on. */
  working?: Rect;
  notice?: string;
  error?: string;
  result?: {
    path: string;
    master: string | null;
    blend: number;
    width: number;
    height: number;
    seconds: number;
  };
}

export interface Queue {
  items: Item[];
  selected: string | null;
}

export type Action =
  | { type: "add"; images: ScannedImage[] }
  | { type: "remove"; id: string }
  | { type: "clear" }
  | { type: "select"; id: string }
  | { type: "queue"; ids: string[] }
  | { type: "started"; data: EngineEvents["item.started"] }
  | { type: "stage"; data: EngineEvents["item.stage"] }
  | { type: "working"; data: EngineEvents["item.working"] }
  | { type: "progress"; data: EngineEvents["item.progress"] }
  | { type: "notice"; data: EngineEvents["item.notice"] }
  | { type: "finished"; data: EngineEvents["item.finished"] }
  | { type: "blended"; data: EngineEvents["item.blended"] }
  | { type: "failed"; data: EngineEvents["item.failed"] }
  | { type: "stopped" };

export const emptyQueue: Queue = { items: [], selected: null };

let counter = 0;

const fresh = { status: "waiting", fraction: 0 } as const;

function reset(item: Item): Item {
  const { id, path, name, width, height, bytes } = item;
  return { id, path, name, width, height, bytes, ...fresh };
}

export function reduce(queue: Queue, action: Action): Queue {
  const update = (id: string, change: (item: Item) => Item): Queue => ({
    ...queue,
    items: queue.items.map((item) => (item.id === id ? change(item) : item)),
  });

  switch (action.type) {
    case "add": {
      const known = new Set(queue.items.map((item) => item.path));
      const added: Item[] = [];
      for (const image of action.images) {
        if (known.has(image.path)) continue;
        known.add(image.path);
        added.push({ ...image, id: `image-${++counter}`, ...fresh });
      }
      return {
        items: [...queue.items, ...added],
        selected: queue.selected ?? added[0]?.id ?? null,
      };
    }
    case "remove": {
      const index = queue.items.findIndex((item) => item.id === action.id);
      if (index < 0) return queue;
      const items = queue.items.filter((item) => item.id !== action.id);
      const neighbour = items[Math.min(index, items.length - 1)]?.id ?? null;
      return { items, selected: queue.selected === action.id ? neighbour : queue.selected };
    }
    case "clear":
      return emptyQueue;
    case "select":
      return { ...queue, selected: action.id };
    case "queue":
      return {
        ...queue,
        items: queue.items.map((item) => (action.ids.includes(item.id) ? reset(item) : item)),
      };
    case "started":
      return {
        ...update(action.data.id, (item) => ({ ...reset(item), status: "running" })),
        selected: action.data.id,
      };
    case "stage":
      return update(action.data.id, (item) => ({
        ...item,
        stage: action.data.stage,
        working: undefined,
      }));
    case "working": {
      const { id, ...working } = action.data;
      return update(id, (item) => ({ ...item, working }));
    }
    case "progress": {
      const { id, fraction, ...detail } = action.data;
      return update(id, (item) => ({ ...item, fraction, detail }));
    }
    case "notice":
      return update(action.data.id, (item) => ({ ...item, notice: action.data.text }));
    case "finished": {
      const { id, output, ...size } = action.data;
      return update(id, (item) => ({
        ...item,
        status: "done",
        fraction: 1,
        stage: undefined,
        result: { path: output, ...size },
      }));
    }
    case "blended": {
      const { id, output, blend } = action.data;
      return update(id, (item) => ({
        ...item,
        result: item.result && { ...item.result, path: output, blend },
      }));
    }
    case "failed":
      return update(action.data.id, (item) => ({
        ...item,
        status: "failed",
        stage: undefined,
        error: action.data.error,
      }));
    case "stopped":
      return {
        ...queue,
        items: queue.items.map((item) => (item.status === "running" ? reset(item) : item)),
      };
  }
}

/** What the main button will process: everything unfinished, or else everything again. */
export function toProcess(items: Item[]): Item[] {
  const unfinished = items.filter((item) => item.status !== "done");
  return unfinished.length > 0 ? unfinished : items;
}
