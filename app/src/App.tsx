import { getVersion } from "@tauri-apps/api/app";
import { invoke } from "@tauri-apps/api/core";
import { homeDir, join, pictureDir } from "@tauri-apps/api/path";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { open } from "@tauri-apps/plugin-dialog";
import { openUrl, revealItemInDir } from "@tauri-apps/plugin-opener";
import { useCallback, useEffect, useReducer, useRef, useState, type ReactNode } from "react";
import {
  ENGINE_STOPPED,
  engine,
  killEngine,
  startEngine,
  type AppSettings,
  type ModelInfo,
  type UpscaleSettings,
} from "./engine";
import { duration, fileSize, isNewer } from "./format";
import { Icon, Logo } from "./icons";
import { LivePreview } from "./live";
import { Queue, scan } from "./Queue";
import { Choice, DownloadCard, Settings, type Downloads } from "./Settings";
import { Setup, type SetupStatus } from "./Setup";
import { emptyQueue, reduce, toProcess, type Item } from "./state";
import { Viewer, type TestResult } from "./Viewer";
import type { Rect } from "./view";

const RELEASES = "https://github.com/Adillwma/SDx4_Upscaler/releases";
const LATEST = "https://api.github.com/repos/Adillwma/SDx4_Upscaler/releases/latest";
const EXTENSIONS = ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "gif"];
/** How long cancelling may take before the engine is stopped by force. */
const CANCEL_PATIENCE = 8000;

type Job = "idle" | "blending" | "running" | "paused" | "stopping" | "testing";
type Device = { type: string; name: string };

const live = new LivePreview();

export function App() {
  const [setup, setSetup] = useState<SetupStatus | null>(null);
  useEffect(() => void invoke<SetupStatus>("setup_status").then(setSetup), []);
  if (!setup) return null;
  if (!setup.installed)
    return <Setup status={setup} onDone={() => setSetup({ ...setup, installed: true })} />;
  return <Main />;
}

function Main() {
  const [queue, dispatch] = useReducer(reduce, emptyQueue);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [defaultFolder, setDefaultFolder] = useState("");
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [downloads, setDownloads] = useState<Downloads>({});
  const [device, setDevice] = useState<Device | null>(null);
  const [job, setJob] = useState<Job>("idle");
  const [testArea, setTestArea] = useState<Rect | null>(null);
  const [test, setTest] = useState<TestResult | null>(null);
  const [message, setMessage] = useState<{ text: string; log?: string } | null>(null);
  const [crashed, setCrashed] = useState(false);
  const [dialog, setDialog] = useState<"app" | "quit" | null>(null);
  const [dropping, setDropping] = useState(false);

  const imageStarted = useRef(0);
  const pausedAt = useRef(0);
  const jobRef = useRef(job);
  jobRef.current = job;
  const items = useRef(queue.items);
  items.current = queue.items;
  const testItem = useRef("");

  const fail = useCallback((text: string, log?: string) => {
    // The exit event explains this better, and includes the engine's log.
    if (text !== ENGINE_STOPPED) setMessage({ text, log });
  }, []);
  const refreshModels = useCallback(
    () =>
      engine
        .call("models.list")
        .then(setModels)
        .catch((e: Error) => fail(e.message)),
    [fail],
  );

  const connect = useCallback(async () => {
    try {
      await startEngine();
      setCrashed(false);
      engine.call("device").then(setDevice, () => {});
      setSettings(await engine.call("settings.get"));
      await refreshModels();
    } catch (e) {
      setCrashed(true);
      fail(e instanceof Error ? e.message : String(e));
    }
  }, [fail, refreshModels]);

  useEffect(() => {
    void connect();
    void pictureDir()
      .catch(homeDir) // some Linux systems have no pictures folder
      .then((folder) => join(folder, "Upscaled"))
      .then(setDefaultFolder);
  }, [connect]);

  // What the engine reports
  useEffect(() => {
    const idle = () => setJob("idle");
    const dropDownload = (id: string) =>
      setDownloads(({ [id]: _, ...rest }) => {
        void _;
        return rest;
      });
    const endTest = () => {
      setTestArea(null);
      idle();
    };
    const off = [
      engine.on("item.started", (data) => {
        const item = items.current.find((i) => i.id === data.id);
        if (item) live.start(item.id, item.width, item.height);
        dispatch({ type: "started", data });
      }),
      engine.on("item.stage", (data) => {
        // Loading the model and pausing would spoil the estimate.
        if (data.stage === "upscaling") imageStarted.current = Date.now();
        dispatch({ type: "stage", data });
      }),
      engine.on("item.working", (data) => dispatch({ type: "working", data })),
      engine.on("item.progress", (data) => dispatch({ type: "progress", data })),
      engine.on("item.tile", (data) => void live.add(data).catch(() => {})),
      engine.on("item.notice", (data) => {
        live.clear();
        dispatch({ type: "notice", data });
      }),
      engine.on("item.finished", (data) => dispatch({ type: "finished", data })),
      engine.on("item.blended", (data) => dispatch({ type: "blended", data })),
      engine.on("item.blend_failed", ({ error }) => fail(error)),
      engine.on("item.failed", (data) => dispatch({ type: "failed", data })),
      engine.on("job.finished", () => {
        dispatch({ type: "stopped" });
        idle();
      }),
      engine.on("job.failed", ({ error }) => {
        dispatch({ type: "stopped" });
        endTest();
        fail(error);
      }),
      engine.on("test.finished", (data) => {
        setTest({ ...data, itemId: testItem.current });
        endTest();
      }),
      engine.on("test.failed", ({ error }) => {
        endTest();
        fail(error);
      }),
      engine.on("test.cancelled", endTest),
      engine.on("model.progress", ({ id, done, total }) =>
        setDownloads((d) => ({ ...d, [id]: { done, total: total ?? 0 } })),
      ),
      engine.on("model.ready", ({ id }) => {
        dropDownload(id);
        void refreshModels();
      }),
      engine.on("model.cancelled", ({ id }) => dropDownload(id)),
      engine.on("model.failed", ({ id, error }) => {
        dropDownload(id);
        fail(error);
      }),
      engine.on("exit", ({ log }) => {
        dispatch({ type: "stopped" });
        endTest();
        setDownloads({});
        setCrashed(true);
        fail("The engine stopped unexpectedly. Finished images are safe.", log);
      }),
    ];
    return () => off.forEach((f) => f());
  }, [fail, refreshModels]);

  // Save settings shortly after the last change
  const loaded = useRef<AppSettings | null>(null);
  useEffect(() => {
    if (!settings) return;
    if (!loaded.current || crashed) {
      loaded.current = settings;
      return;
    }
    if (loaded.current === settings) return;
    const timer = setTimeout(() => {
      loaded.current = settings;
      engine.call("settings.set", settings).catch((e: Error) => fail(e.message));
    }, 400);
    return () => clearTimeout(timer);
  }, [settings, crashed, fail]);

  const theme = settings?.theme ?? "system";
  useEffect(() => {
    if (theme === "system") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme;
    void getCurrentWindow().setTheme(theme === "system" ? null : theme);
  }, [theme]);

  // Adding images
  const add = useCallback(
    async (paths: string[]) => {
      if (!paths.length) return;
      try {
        const { images, skipped } = await scan(paths);
        dispatch({ type: "add", images });
        if (skipped.length)
          fail(
            skipped.length === 1
              ? skipped[0].error
              : `${skipped.length} files were skipped because they can't be read as images.`,
          );
        else if (!images.length) fail("There are no images in that folder.");
      } catch (e) {
        fail((e as Error).message);
      }
    },
    [fail],
  );
  const addFiles = async () => {
    const chosen = await open({
      multiple: true,
      title: "Add images",
      filters: [{ name: "Images", extensions: EXTENSIONS }],
    });
    if (chosen) void add(chosen);
  };
  const addFolder = async () => {
    const chosen = await open({ directory: true, title: "Add a folder of images" });
    if (chosen) void add([chosen]);
  };
  useEffect(() => {
    const stop = getCurrentWebview().onDragDropEvent(({ payload }) => {
      const free = jobRef.current === "idle";
      if (payload.type === "enter") setDropping(free);
      else if (payload.type === "leave") setDropping(false);
      else if (payload.type === "drop") {
        setDropping(false);
        if (free) void add(payload.paths);
      }
    });
    return () => void stop.then((f) => f());
  }, [add]);

  useEffect(() => {
    const stop = getCurrentWindow().onCloseRequested((event) => {
      if (jobRef.current === "idle") return;
      event.preventDefault();
      setDialog("quit");
    });
    return () => void stop.then((f) => f());
  }, []);

  // Cancelling asks nicely first, then restarts the engine.
  useEffect(() => {
    if (job !== "stopping") return;
    const timer = setTimeout(async () => {
      await killEngine();
      dispatch({ type: "stopped" });
      setTestArea(null);
      setDownloads({});
      setJob("idle");
      await connect();
    }, CANCEL_PATIENCE);
    return () => clearTimeout(timer);
  }, [job, connect]);

  if (!settings)
    return (
      <main className="setup">
        <Logo size={72} />
        {message ? (
          <>
            <div className="card problem" role="alert">
              {message.text}
              {message.log && <pre>{message.log}</pre>}
            </div>
            <button type="button" className="primary" onClick={() => (setMessage(null), connect())}>
              Start the engine again
            </button>
          </>
        ) : (
          <p role="status">Starting the engine</p>
        )}
      </main>
    );

  const upscale = settings.upscale;
  const change = (part: Partial<UpscaleSettings>) => {
    setSettings((s) => s && { ...s, upscale: { ...s.upscale, ...part } });
    // The blend and the file type don't change what the model produced.
    if (Object.keys(part).some((key) => !["blend", "format", "quality"].includes(key))) setTest(null);
  };
  const outputDir = settings.output_dir ?? defaultFolder;
  const model = models.find((m) => m.id === upscale.model);
  const face = models.find((m) => m.mode === "face");
  const ready = !!model?.installed && (!upscale.restore_faces || !!face?.installed) && !crashed;
  const busy = job !== "idle";
  const pending = toProcess(queue.items);
  const selected = queue.items.find((i) => i.id === queue.selected);

  const start = async () => {
    setMessage(null);
    dispatch({ type: "queue", ids: pending.map((i) => i.id) });
    setJob("running");
    try {
      await engine.call("job.start", {
        items: pending.map(({ id, path }) => ({ id, path })),
        output_dir: outputDir,
        settings: upscale,
      });
    } catch (e) {
      setJob("idle");
      fail((e as Error).message);
    }
  };
  const saveBlend = async (chosen: Item[]) => {
    setMessage(null);
    setJob("blending");
    try {
      await engine.call("job.blend", {
        items: chosen.map(({ id, path, result }) => ({ id, path, master: result!.master! })),
        output_dir: outputDir,
        settings: upscale,
      });
    } catch (e) {
      setJob("idle");
      fail((e as Error).message);
    }
  };
  const tryArea = async (area: Rect) => {
    if (!selected) return;
    setMessage(null);
    testItem.current = selected.id;
    setTest(null);
    setTestArea(area);
    setJob("testing");
    try {
      await engine.call("job.test", { path: selected.path, ...area, settings: upscale });
    } catch (e) {
      setTestArea(null);
      setJob("idle");
      fail((e as Error).message);
    }
  };
  const signal = (name: "job.pause" | "job.resume" | "job.cancel", next: Job) => {
    if (name === "job.pause") pausedAt.current = Date.now();
    if (name === "job.resume") imageStarted.current += Date.now() - pausedAt.current;
    setJob(next);
    engine.call(name).catch((e: Error) => fail(e.message));
  };
  const modelActions = {
    download: (id: string) => {
      const size = models.find((m) => m.id === id)?.size ?? 0;
      setDownloads((d) => ({ ...d, [id]: { done: 0, total: size } }));
      engine.call("models.download", { id }).catch((e: Error) => fail(e.message));
    },
    cancel: (id: string) => void engine.call("models.cancel", { id }),
  };

  const active = queue.items.find((i) => i.status === "running");
  const finished = queue.items.filter((i) => i.status === "done");
  // Finished images whose saved file doesn't have the blend that is shown.
  const unsaved = finished.filter((i) => i.result!.master && i.result!.blend !== upscale.blend);
  const selectedUnsaved = unsaved.find((i) => i.id === queue.selected);
  const count = pending.length === 1 ? "1 image" : `${pending.length} images`;

  return (
    <div className="app">
      <Queue
        items={queue.items}
        selected={queue.selected}
        busy={busy}
        onSelect={(id) => dispatch({ type: "select", id })}
        onRemove={(id) => dispatch({ type: "remove", id })}
        onClear={() => dispatch({ type: "clear" })}
        onAddFiles={addFiles}
        onAddFolder={addFolder}
      />

      <main className="centre">
        {message && (
          <div className="message" role="alert">
            <Icon name="alert" />
            <div>
              {message.text}
              {message.log && (
                <details>
                  <summary>Details</summary>
                  <pre>{message.log}</pre>
                </details>
              )}
            </div>
            {crashed && (
              <button type="button" onClick={() => (setMessage(null), connect())}>
                Start the engine again
              </button>
            )}
            <button type="button" className="quiet" aria-label="Dismiss" onClick={() => setMessage(null)}>
              <Icon name="close" />
            </button>
          </div>
        )}
        {selected ? (
          <Viewer
            item={selected}
            scale={upscale.scale}
            blend={upscale.blend}
            live={live}
            test={test}
            paused={job === "paused"}
            testing={job === "testing" && testItem.current === selected.id ? testArea : null}
            canTest={!busy && ready}
            onTest={tryArea}
            onError={fail}
          />
        ) : (
          <div className="empty">
            <Logo size={72} />
            <h1>Drop images or a folder here</h1>
            <p>PNG, JPG, WebP, TIFF, BMP and GIF. Nothing leaves this computer.</p>
            <button type="button" className="primary" onClick={addFiles}>
              Add images
            </button>
          </div>
        )}
        {dropping && <div className="drop">Drop to add</div>}
      </main>

      <aside className="panel">
        <Settings
          settings={settings}
          models={models}
          downloads={downloads}
          device={device}
          outputDir={outputDir}
          disabled={busy}
          onChange={change}
          onChooseOutput={async () => {
            const chosen = await open({ directory: true, title: "Save results in" });
            if (chosen) setSettings((s) => s && { ...s, output_dir: chosen });
          }}
          onOpenApp={() => setDialog("app")}
          {...modelActions}
        />
        <div className="run">
          {job === "idle" ? (
            <>
              {selectedUnsaved && (
                <button type="button" className="strong" onClick={() => saveBlend([selectedUnsaved])}>
                  Save this blend
                </button>
              )}
              {unsaved.length > 1 && (
                <button type="button" onClick={() => saveBlend(unsaved)}>
                  Save blend for all {unsaved.length} images
                </button>
              )}
              {finished.length > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    revealItemInDir(
                      (selected?.result ?? finished[finished.length - 1].result!).path,
                    ).catch((e) => fail(String(e)))
                  }
                >
                  Show in folder
                </button>
              )}
              <button
                type="button"
                className="primary"
                disabled={!ready || !queue.items.length}
                onClick={start}
              >
                {!queue.items.length
                  ? "Upscale"
                  : finished.length === queue.items.length
                    ? `Upscale ${count} again`
                    : `Upscale ${count}`}
              </button>
            </>
          ) : (
            <>
              <p role="status">
                {job === "stopping"
                  ? "Stopping"
                  : job === "paused"
                    ? "Paused"
                    : job === "blending"
                      ? "Saving the blend"
                      : job === "testing"
                      ? "Trying the area"
                      : progressText(pending, active, imageStarted.current)}
              </p>
              <div className="pair">
                {(job === "running" || job === "paused") && (
                  <button
                    type="button"
                    onClick={() =>
                      job === "paused"
                        ? signal("job.resume", "running")
                        : signal("job.pause", "paused")
                    }
                  >
                    <Icon name={job === "paused" ? "play" : "pause"} />
                    {job === "paused" ? "Resume" : "Pause"}
                  </button>
                )}
                <button
                  type="button"
                  disabled={job === "stopping"}
                  onClick={() => signal("job.cancel", "stopping")}
                >
                  Cancel
                </button>
              </div>
            </>
          )}
        </div>
      </aside>

      {dialog === "quit" && (
        <Modal title="Stop upscaling and quit?" onClose={() => setDialog(null)}>
          <p>The image in progress will be lost. Finished images are already saved.</p>
          <div className="pair">
            <button type="button" onClick={() => setDialog(null)}>
              Keep going
            </button>
            <button
              type="button"
              className="primary"
              onClick={() => void getCurrentWindow().destroy()}
            >
              Stop and quit
            </button>
          </div>
        </Modal>
      )}
      {dialog === "app" && (
        <Modal title="App settings" onClose={() => setDialog(null)}>
          <Choice
            label="Appearance"
            value={settings.theme}
            options={[
              { value: "system", label: "System" },
              { value: "light", label: "Light" },
              { value: "dark", label: "Dark" },
            ]}
            onChange={(value) => setSettings((s) => s && { ...s, theme: value })}
          />
          <h3>Models</h3>
          <ul className="models">
            {models
              .filter((m) => m.mode !== "test")
              .map((m) => (
                <li key={m.id}>
                  {m.installed ? (
                    <div className="card row">
                      <span>
                        <strong>{m.name}</strong> {fileSize(m.size)}. {m.description}
                      </span>
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`Remove ${m.name}`}
                        onClick={() =>
                          engine
                            .call("models.remove", { id: m.id })
                            .then(refreshModels)
                            .catch((e: Error) => fail(e.message))
                        }
                      >
                        Remove
                      </button>
                    </div>
                  ) : (
                    <DownloadCard model={m} progress={downloads[m.id]} {...modelActions} />
                  )}
                </li>
              ))}
          </ul>
          <About device={device} />
        </Modal>
      )}
    </div>
  );
}

function progressText(items: Item[], active: Item | undefined, since: number): string {
  const left = items.filter((i) => i.status === "waiting").length;
  const more = left === 0 ? "" : left === 1 ? ", 1 more image" : `, ${left} more images`;
  if (!active) return "Starting";
  const seconds = (Date.now() - since) / 1000;
  const done = active.fraction;
  const time =
    done >= 0.05 && done < 1 && seconds > 5
      ? `, about ${duration((seconds / done) * (1 - done))} left for this image`
      : "";
  return `${Math.round(done * 100)}%${time}${more}`;
}

function About({ device }: { device: Device | null }) {
  const [version, setVersion] = useState("");
  const [status, setStatus] = useState<{ text: string; url?: string } | null>(null);
  useEffect(() => void getVersion().then(setVersion), []);

  const check = async () => {
    setStatus({ text: "Checking" });
    try {
      const reply = await fetch(LATEST, { headers: { Accept: "application/vnd.github+json" } });
      if (reply.status === 404) return setStatus({ text: "No releases have been published yet." });
      if (!reply.ok) throw new Error();
      const latest: { tag_name: string; html_url: string } = await reply.json();
      setStatus(
        isNewer(latest.tag_name, version)
          ? { text: `${latest.tag_name} is available.`, url: latest.html_url }
          : { text: "You have the latest version." },
      );
    } catch {
      setStatus({ text: "Couldn't check for updates. Check your internet connection." });
    }
  };
  return (
    <footer className="about-app">
      <span>
        Version {version}
        {device && `, running on ${device.name}`}
      </span>
      <button type="button" onClick={check}>
        Check for updates
      </button>
      <span role="status">{status?.text}</span>
      {status?.url && (
        <button
          type="button"
          onClick={() =>
            void openUrl(status.url!.startsWith(RELEASES) ? status.url! : RELEASES)
          }
        >
          Open the download page
        </button>
      )}
    </footer>
  );
}

function Modal(props: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = ref.current!;
    if (!element.open) element.showModal();
  }, []);
  return (
    <dialog ref={ref} aria-label={props.title} onClose={props.onClose}>
      <header>
        <h2>{props.title}</h2>
        <button type="button" className="quiet" aria-label="Close" onClick={props.onClose}>
          <Icon name="close" />
        </button>
      </header>
      {props.children}
    </dialog>
  );
}
