import { engine } from "./engine";
import { duration, pixels } from "./format";
import { Icon } from "./icons";
import type { Item } from "./state";

interface Props {
  items: Item[];
  selected: string | null;
  busy: boolean;
  onSelect: (id: string) => void;
  onRemove: (id: string) => void;
  onClear: () => void;
  onAddFiles: () => void;
  onAddFolder: () => void;
}

const stages = {
  loading: "Loading the model",
  upscaling: "Upscaling",
  faces: "Restoring faces",
  saving: "Saving",
};

function describe(item: Item): string {
  switch (item.status) {
    case "waiting":
      return pixels(item.width, item.height);
    case "running": {
      if (item.stage && item.stage !== "upscaling") return stages[item.stage];
      const d = item.detail;
      if (!d) return "Starting";
      const step = d.steps > 1 ? `, step ${d.step} of ${d.steps}` : "";
      return `Tile ${d.tile} of ${d.tiles}${step}`;
    }
    case "done":
      return `${pixels(item.result!.width, item.result!.height)}, ${duration(item.result!.seconds)}`;
    case "failed":
      return item.error ?? "Failed";
  }
}

export function Queue(props: Props) {
  return (
    <aside className="queue" aria-label="Images">
      <div className="queue-head">
        <h2>Images</h2>
        {props.items.length > 0 && !props.busy && (
          <button type="button" className="quiet" onClick={props.onClear}>
            Clear
          </button>
        )}
      </div>
      <ul>
        {props.items.map((item) => (
          <li key={item.id} className={`${item.status}${item.id === props.selected ? " selected" : ""}`}>
            <button
              type="button"
              className="pick"
              aria-current={item.id === props.selected}
              onClick={() => props.onSelect(item.id)}
            >
              <span className="name" title={item.path}>
                {item.name}
              </span>
              <span className="about">
                {item.status === "done" && <Icon name="check" size={13} />}
                {item.status === "failed" && <Icon name="alert" size={13} />}
                {describe(item)}
              </span>
              {item.notice && <span className="about">{item.notice}</span>}
              {item.status === "running" && (
                <progress
                  value={item.fraction}
                  max={1}
                  aria-label={`${item.name}: ${Math.round(item.fraction * 100)}%`}
                />
              )}
            </button>
            {!props.busy && (
              <button
                type="button"
                className="remove"
                aria-label={`Remove ${item.name}`}
                onClick={() => props.onRemove(item.id)}
              >
                <Icon name="close" size={14} />
              </button>
            )}
          </li>
        ))}
      </ul>
      <div className="queue-add">
        <button type="button" onClick={props.onAddFiles} disabled={props.busy}>
          <Icon name="plus" /> Add images
        </button>
        <button type="button" onClick={props.onAddFolder} disabled={props.busy}>
          <Icon name="folder" /> Add a folder
        </button>
      </div>
    </aside>
  );
}

export const scan = (paths: string[]) => engine.call("files.scan", { paths });
