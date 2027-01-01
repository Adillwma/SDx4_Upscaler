/**
 * Runs the built interface in a browser against the real engine process. Only
 * the thin Tauri layer (dialogs, process control) is replaced.
 */
import { spawn, type ChildProcess } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { test as base, type Page } from "@playwright/test";

const venv = resolve(import.meta.dirname, "../../engine/.venv");
const python = [join(venv, "bin/python"), join(venv, "Scripts/python.exe")].find(existsSync);

export class Desk {
  readonly folder = mkdtempSync(join(tmpdir(), "sdx4-e2e-"));
  /** What the next file or folder dialog returns. */
  chosen: string | string[] | null = null;
  opened: string[] = [];
  process: ChildProcess | null = null;
  starts = 0;
  /** Requests that never reach the engine, to act out a hang. */
  swallow = new Set<string>();

  hasPicturesFolder = true;

  constructor(private page: Page) {}

  path(name: string) {
    return join(this.folder, name);
  }

  saveSettings(settings: object) {
    mkdirSync(this.path("config"), { recursive: true });
    writeFileSync(this.path("config/settings.json"), JSON.stringify(settings));
  }

  /** Draws test pictures with the engine's own Python. */
  async pictures(...sizes: [name: string, width: number, height: number][]) {
    const code = `
import sys, json, numpy as np
from PIL import Image
for name, w, h in json.loads(sys.argv[1]):
    y, x = np.mgrid[0:h, 0:w]
    a = np.stack([x * 255 // w, y * 255 // h, ((x // 16 + y // 16) % 2) * 160], 2)
    Image.fromarray(a.astype(np.uint8)).save(name)`;
    const files = sizes.map(([name, w, h]) => [this.path(name), w, h]);
    const child = spawn(python!, ["-c", code, JSON.stringify(files)], { stdio: "inherit" });
    await new Promise<void>((done, fail) =>
      child.on("exit", (status) => (status ? fail(new Error("drawing failed")) : done())),
    );
    return files.map(([path]) => path as string);
  }

  private emit(event: string, payload: unknown) {
    return this.page
      .evaluate(([e, p]) => (window as any).__emit(e, p), [event, payload] as const)
      .catch(() => {});
  }

  drop(paths: string[]) {
    return this.emit("tauri://drag-drop", { paths, position: { x: 0, y: 0 } });
  }

  askToClose() {
    return this.emit("tauri://close-requested", null);
  }

  private start() {
    if (this.process) return;
    this.starts++;
    const child = spawn(python!, ["-m", "sdx4", "serve"], {
      env: {
        ...process.env,
        SDX4_CACHE_DIR: this.path("cache"),
        SDX4_CONFIG_DIR: this.path("config"),
        SDX4_MODELS_DIR: process.env.SDX4_MODELS_DIR ?? this.path("models"),
      },
    });
    this.process = child;
    let log = "";
    child.stderr.on("data", (data) => (log = (log + data).slice(-2000)));
    createInterface({ input: child.stdout }).on("line", (line) => {
      if (this.process === child) void this.emit("engine", line);
    });
    child.on("exit", () => {
      if (this.process !== child) return;
      this.process = null;
      void this.emit("engine-exit", { log });
    });
  }

  stop() {
    const child = this.process;
    this.process = null;
    child?.kill("SIGKILL");
  }

  private async invoke(command: string, args: any): Promise<unknown> {
    switch (command) {
      case "setup_status":
        return { installed: true, update: false, can_install: false };
      case "engine_start":
        return this.start();
      case "engine_send":
        if (!this.process) throw new Error("The engine isn't running.");
        if (!this.swallow.has(JSON.parse(args.line).method))
          this.process.stdin!.write(args.line + "\n");
        return;
      case "engine_kill":
        return this.stop();
      case "plugin:dialog|open":
        return this.chosen;
      case "plugin:path|resolve_directory":
        if (args.directory === 6 && !this.hasPicturesFolder) throw new Error("unknown path");
        return this.folder;
      case "plugin:path|join":
        return join(...(args.paths as [string]));
      case "plugin:app|version":
        return "2.0.0-beta.3";
      case "plugin:opener|reveal_item_in_dir":
        return void this.opened.push(...[args.paths ?? args.path].flat());
      case "plugin:window|destroy":
        return void this.opened.push("destroyed");
      default:
        return null;
    }
  }

  async launch() {
    await this.page.exposeFunction("__invoke", async (command: string, args: any) => {
      try {
        return { value: await this.invoke(command, args) };
      } catch (error) {
        return { error: (error as Error).message };
      }
    });
    await this.page.addInitScript(() => {
      const w = window as any;
      const callbacks = new Map<number, (data: unknown) => void>();
      const handlers = new Map<number, string>();
      let next = 1;
      w.__emit = (event: string, payload: unknown) => {
        for (const [id, name] of handlers)
          if (name === event) callbacks.get(id)?.({ event, id, payload });
      };
      w.__TAURI_EVENT_PLUGIN_INTERNALS__ = {
        unregisterListener: (_: string, id: number) => handlers.delete(id),
      };
      w.__TAURI_INTERNALS__ = {
        metadata: {
          currentWindow: { label: "main" },
          currentWebview: { label: "main", windowLabel: "main" },
        },
        transformCallback(callback: (data: unknown) => void) {
          callbacks.set(next, callback);
          return next++;
        },
        unregisterCallback: (id: number) => callbacks.delete(id),
        async invoke(command: string, args: any) {
          if (command === "plugin:event|listen") {
            handlers.set(args.handler, args.event);
            return args.handler;
          }
          if (command === "plugin:event|unlisten") return void handlers.delete(args.eventId);
          const reply = await w.__invoke(command, JSON.parse(JSON.stringify(args ?? {})));
          if (reply.error) throw reply.error;
          return reply.value;
        },
      };
    });
    await this.page.goto("/");
    await this.page.getByRole("heading", { name: "Drop images or a folder here" }).waitFor();
  }
}

export const test = base.extend<{ desk: Desk }>({
  desk: async ({ page }, use) => {
    const desk = new Desk(page);
    await use(desk);
    desk.stop();
    rmSync(desk.folder, { recursive: true, force: true });
  },
});

export { expect } from "@playwright/test";
