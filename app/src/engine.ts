import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

/** Messages the engine sends by itself. See docs/protocol.md. */
export interface EngineEvents {
  "item.started": { id: string };
  "item.stage": { id: string; stage: Stage };
  "item.progress": {
    id: string;
    fraction: number;
    tile: number;
    tiles: number;
    step: number;
    steps: number;
  };
  /** The tile being worked on, in source pixels. */
  "item.working": { id: string; x: number; y: number; width: number; height: number };
  "item.tile": { id: string; x: number; y: number; width: number; height: number; image: string };
  "item.notice": { id: string; text: string };
  "item.finished": {
    id: string;
    output: string;
    /** The result without blending, or null if it couldn't be kept. */
    master: string | null;
    blend: number;
    width: number;
    height: number;
    seconds: number;
  };
  "item.blended": { id: string; output: string; blend: number };
  "item.blend_failed": { id: string; error: string };
  "item.failed": { id: string; error: string };
  "item.cancelled": { id: string };
  "job.finished": { done: number; failed: number; cancelled: boolean };
  "job.failed": { error: string };
  "test.finished": { x: number; y: number; width: number; height: number; image: string };
  "test.failed": { error: string };
  "test.cancelled": Record<string, never>;
  "model.progress": { id: string; done: number; total: number | null };
  "model.ready": { id: string };
  "model.failed": { id: string; error: string };
  "model.cancelled": { id: string };
  /** Sent by the app itself when the engine stops without being asked to. */
  exit: { log: string };
}

export type Stage = "loading" | "upscaling" | "faces" | "saving";

export interface UpscaleSettings {
  model: string;
  scale: 2 | 3 | 4;
  device: "auto" | "cpu";
  precision: "auto" | "full";
  tile: number | null;
  restore_faces: boolean;
  face_strength: number;
  /** Share of the original in the saved image, 0 to 1. */
  blend: number;
  steps: number;
  guidance: number;
  noise_level: number;
  prompt: string;
  negative_prompt: string;
  seed: number | null;
  format: "png" | "jpg" | "webp";
  quality: number;
  keep_metadata: boolean;
}

export interface AppSettings {
  output_dir: string | null;
  theme: "system" | "light" | "dark";
  upscale: UpscaleSettings;
}

export interface ModelInfo {
  id: string;
  name: string;
  mode: "fast" | "best" | "face" | "test";
  description: string;
  license: string;
  homepage: string;
  size: number;
  installed: boolean;
  downloading: boolean;
}

export interface ScannedImage {
  path: string;
  name: string;
  width: number;
  height: number;
  bytes: number;
}

interface Calls {
  hello: [Record<string, never>, { version: string }];
  device: [Record<string, never>, { type: "cuda" | "mps" | "cpu"; name: string; memory: number }];
  "settings.get": [Record<string, never>, AppSettings];
  "settings.set": [AppSettings, AppSettings];
  "models.list": [Record<string, never>, ModelInfo[]];
  "models.download": [{ id: string }, null];
  "models.cancel": [{ id: string }, null];
  "models.remove": [{ id: string }, null];
  "files.scan": [
    { paths: string[] },
    { images: ScannedImage[]; skipped: { name: string; error: string }[] },
  ];
  "image.open": [{ path: string }, { width: number; height: number; image: string }];
  "image.view": [
    {
      path: string;
      x: number;
      y: number;
      width: number;
      height: number;
      out_width: number;
      out_height: number;
    },
    { image: string },
  ];
  "job.start": [
    { items: { id: string; path: string }[]; output_dir: string; settings: UpscaleSettings },
    null,
  ];
  "job.blend": [
    {
      items: { id: string; path: string; master: string }[];
      output_dir: string;
      settings: UpscaleSettings;
    },
    null,
  ];
  "job.test": [
    {
      path: string;
      x: number;
      y: number;
      width: number;
      height: number;
      settings: UpscaleSettings;
    },
    null,
  ];
  "job.pause": [Record<string, never>, null];
  "job.resume": [Record<string, never>, null];
  "job.cancel": [Record<string, never>, null];
}

/** What calls fail with when the engine ends before answering. */
export const ENGINE_STOPPED = "The engine stopped.";

type Pending = { resolve: (value: never) => void; reject: (error: Error) => void };
type Listener = (data: never) => void;

export interface Transport {
  send(line: string): Promise<void>;
}

/** Matches replies to requests and hands events to whoever listens. */
export class EngineClient {
  private nextId = 1;
  private pending = new Map<number, Pending>();
  private listeners = new Map<string, Set<Listener>>();

  constructor(private transport: Transport) {}

  call<M extends keyof Calls>(
    method: M,
    ...[params]: Calls[M][0] extends Record<string, never> ? [] : [Calls[M][0]]
  ): Promise<Calls[M][1]> {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.transport.send(JSON.stringify({ id, method, params: params ?? {} })).catch((error) => {
        this.pending.delete(id);
        reject(new Error(String(error)));
      });
    });
  }

  on<E extends keyof EngineEvents>(event: E, listener: (data: EngineEvents[E]) => void) {
    const set = this.listeners.get(event) ?? new Set();
    this.listeners.set(event, set);
    set.add(listener as Listener);
    return () => void set.delete(listener as Listener);
  }

  private emit(event: string, data: unknown) {
    for (const listener of [...(this.listeners.get(event) ?? [])]) listener(data as never);
  }

  receive(line: string) {
    const message = JSON.parse(line);
    if (message.event) {
      this.emit(message.event, message.data);
      return;
    }
    const pending = this.pending.get(message.id);
    this.pending.delete(message.id);
    if ("error" in message) pending?.reject(new Error(message.error));
    else pending?.resolve(message.result as never);
  }

  /** No replies will come any more. */
  abandon() {
    const waiting = [...this.pending.values()];
    this.pending.clear();
    for (const { reject } of waiting) reject(new Error(ENGINE_STOPPED));
  }

  ended(data: EngineEvents["exit"]) {
    this.abandon();
    this.emit("exit", data);
  }
}

export const engine = new EngineClient({ send: (line) => invoke("engine_send", { line }) });

let connected: Promise<unknown> | undefined;

export async function startEngine() {
  connected ??= Promise.all([
    listen<string>("engine", (e) => engine.receive(e.payload)),
    listen<EngineEvents["exit"]>("engine-exit", (e) => engine.ended(e.payload)),
  ]);
  await connected;
  await invoke("engine_start");
}

export async function killEngine() {
  await invoke("engine_kill");
  engine.abandon();
}
