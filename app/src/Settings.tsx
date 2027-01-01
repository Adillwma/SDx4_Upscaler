import { useId, type ReactNode } from "react";
import type { AppSettings, ModelInfo, UpscaleSettings } from "./engine";
import { fileSize } from "./format";
import { Icon } from "./icons";

export type Downloads = Record<string, { done: number; total: number }>;

export interface ModelActions {
  download: (id: string) => void;
  cancel: (id: string) => void;
}

interface Props extends ModelActions {
  settings: AppSettings;
  models: ModelInfo[];
  downloads: Downloads;
  device: { type: string; name: string } | null;
  outputDir: string;
  disabled: boolean;
  onChange: (change: Partial<UpscaleSettings>) => void;
  onChooseOutput: () => void;
  onOpenApp: () => void;
}

export function DownloadCard({
  model,
  progress,
  download,
  cancel,
}: { model: ModelInfo; progress?: { done: number; total: number } } & ModelActions) {
  if (progress)
    return (
      <div className="card">
        <span>
          Downloading {model.name}: {fileSize(progress.done)} of {fileSize(progress.total)}
        </span>
        <progress
          value={progress.done}
          max={progress.total || 1}
          aria-label={`Downloading ${model.name}`}
        />
        <button type="button" onClick={() => cancel(model.id)}>
          Cancel download
        </button>
      </div>
    );
  return (
    <div className="card">
      <span>
        {model.name} needs a one-time download of {fileSize(model.size)}. Licence: {model.license}.
      </span>
      <button type="button" onClick={() => download(model.id)}>
        Download
      </button>
    </div>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  );
}

function Slider(props: {
  label: string;
  hint?: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  show?: (value: number) => string;
  onChange: (value: number) => void;
}) {
  const text = props.show?.(props.value) ?? String(props.value);
  return (
    <label className="field">
      <span>
        {props.label} <span className="value">{text}</span>
      </span>
      <input
        type="range"
        min={props.min}
        max={props.max}
        step={props.step ?? 1}
        value={props.value}
        aria-valuetext={text}
        onChange={(e) => props.onChange(Number(e.target.value))}
      />
      {props.hint && <small>{props.hint}</small>}
    </label>
  );
}

export function Choice<T extends string | number>(props: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
}) {
  const name = useId();
  return (
    <fieldset className="choice">
      <legend>{props.label}</legend>
      <div>
        {props.options.map((o) => (
          <label key={o.value}>
            <input
              type="radio"
              name={name}
              checked={o.value === props.value}
              onChange={() => props.onChange(o.value)}
            />
            <span>{o.label}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function Check(props: { label: string; checked: boolean; onChange: (checked: boolean) => void }) {
  return (
    <label className="check">
      <input
        type="checkbox"
        checked={props.checked}
        onChange={(e) => props.onChange(e.target.checked)}
      />
      <span>{props.label}</span>
    </label>
  );
}

export function Settings(props: Props) {
  const { models, downloads, onChange } = props;
  const s = props.settings.upscale;
  const model = models.find((m) => m.id === s.model);
  const face = models.find((m) => m.mode === "face");
  const fast = models.filter((m) => m.mode === "fast");
  const best = models.find((m) => m.mode === "best");
  const diffusion = model?.mode === "best";
  const actions = { download: props.download, cancel: props.cancel };

  return (
    <fieldset className="settings" disabled={props.disabled} aria-label="Settings">
      <Choice
        label="Quality"
        value={diffusion ? "best" : "fast"}
        options={[
          { value: "best", label: "Best" },
          { value: "fast", label: "Fast" },
        ]}
        onChange={(mode) => {
          const next = mode === "best" ? best : (fast.find((m) => m.installed) ?? fast[0]);
          if (next) onChange({ model: next.id });
        }}
      />
      {diffusion ? (
        <p className="explain">
          Stable Diffusion x4 invents realistic detail.
          {props.device?.type === "cpu" &&
            " No supported graphics card was found, so it will be very slow on this computer. Try it on an area first, or use Fast."}
        </p>
      ) : (
        <Field label="Model" hint={model?.description}>
          <select value={s.model} onChange={(e) => onChange({ model: e.target.value })}>
            {fast.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </select>
        </Field>
      )}
      {model && !model.installed && (
        <DownloadCard model={model} progress={downloads[model.id]} {...actions} />
      )}

      <Choice
        label="Enlarge"
        value={s.scale}
        options={[2, 3, 4].map((n) => ({ value: n as 2 | 3 | 4, label: `${n}×` }))}
        onChange={(scale) => onChange({ scale })}
      />

      <div className="group">
        <Check
          label="Restore faces"
          checked={s.restore_faces}
          onChange={(restore_faces) => onChange({ restore_faces })}
        />
        {s.restore_faces && face && !face.installed && (
          <DownloadCard model={face} progress={downloads[face.id]} {...actions} />
        )}
        {s.restore_faces && face?.installed && (
          <Slider
            label="Strength"
            hint="Lower stays closer to the person's real features."
            value={s.face_strength}
            min={0}
            max={1}
            step={0.05}
            show={(v) => `${Math.round(v * 100)}%`}
            onChange={(face_strength) => onChange({ face_strength })}
          />
        )}
      </div>

      <div className="group">
        <Slider
          label="Blend with original"
          hint="Mixes the original back in for a more natural look. You can still change it after upscaling."
          value={s.blend}
          min={0}
          max={1}
          step={0.05}
          show={(v) => `${Math.round(v * 100)}%`}
          onChange={(blend) => onChange({ blend })}
        />
      </div>

      <div className="group">
        <Choice
          label="Save as"
          value={s.format}
          options={[
            { value: "png", label: "PNG" },
            { value: "jpg", label: "JPG" },
            { value: "webp", label: "WebP" },
          ]}
          onChange={(format) => onChange({ format })}
        />
        {s.format !== "png" && (
          <Slider
            label="File quality"
            value={s.quality}
            min={50}
            max={100}
            onChange={(quality) => onChange({ quality })}
          />
        )}
        <div className="field">
          <span id="folder-label">Save in</span>
          <button
            type="button"
            className="folder"
            title={props.outputDir}
            aria-describedby="folder-label"
            onClick={props.onChooseOutput}
          >
            <Icon name="folder" />
            <span className="path">
              <bdi>{props.outputDir}</bdi>
            </span>
          </button>
        </div>
      </div>

      {diffusion && (
        <details>
          <summary>
            Stable Diffusion options <Icon name="chevron" />
          </summary>
          <Slider
            label="Steps"
            hint="More steps take longer and usually look better."
            value={s.steps}
            min={4}
            max={100}
            onChange={(steps) => onChange({ steps })}
          />
          <Slider
            label="Invented detail"
            hint="Higher suits noisy or heavily compressed pictures, but strays further from them."
            value={s.noise_level}
            min={0}
            max={100}
            onChange={(noise_level) => onChange({ noise_level })}
          />
          <Slider
            label="Prompt strength"
            hint={
              s.guidance > 1
                ? "Takes twice as long while the prompts are on."
                : "Off. Raise it above 1 to use the prompts."
            }
            value={s.guidance}
            min={0}
            max={15}
            step={0.5}
            onChange={(guidance) => onChange({ guidance })}
          />
          {s.guidance > 1 && (
            <>
              <Field label="Describe the picture">
                <textarea
                  rows={2}
                  maxLength={2000}
                  value={s.prompt}
                  onChange={(e) => onChange({ prompt: e.target.value })}
                />
              </Field>
              <Field label="Steer away from">
                <textarea
                  rows={2}
                  maxLength={2000}
                  value={s.negative_prompt}
                  onChange={(e) => onChange({ negative_prompt: e.target.value })}
                />
              </Field>
            </>
          )}
          <Field label="Seed" hint="The same seed and settings give the same result.">
            <input
              type="number"
              min={0}
              max={4294967295}
              placeholder="Random"
              value={s.seed ?? ""}
              onChange={(e) => {
                const value = Math.floor(Number(e.target.value));
                if (e.target.value === "") onChange({ seed: null });
                else if (value >= 0 && value <= 4294967295) onChange({ seed: value });
              }}
            />
          </Field>
        </details>
      )}

      <details>
        <summary>
          Advanced <Icon name="chevron" />
        </summary>
        <Field
          label="Tile size"
          hint="Large images are processed in overlapping tiles. Automatic fits them to the free memory."
        >
          <select
            value={s.tile ?? ""}
            onChange={(e) => onChange({ tile: e.target.value ? Number(e.target.value) : null })}
          >
            <option value="">Automatic</option>
            {[64, 128, 192, 256, 384, 512, 768].map((n) => (
              <option key={n} value={n}>
                {n} pixels
              </option>
            ))}
          </select>
        </Field>
        <Check
          label="Keep camera details and location"
          checked={s.keep_metadata}
          onChange={(keep_metadata) => onChange({ keep_metadata })}
        />
        <Check
          label="Full precision (slower, uses more memory)"
          checked={s.precision === "full"}
          onChange={(full) => onChange({ precision: full ? "full" : "auto" })}
        />
        <Check
          label="Don't use the graphics card"
          checked={s.device === "cpu"}
          onChange={(cpu) => onChange({ device: cpu ? "cpu" : "auto" })}
        />
      </details>
      <button type="button" className="quiet flush" onClick={props.onOpenApp}>
        App settings and models
      </button>
    </fieldset>
  );
}
