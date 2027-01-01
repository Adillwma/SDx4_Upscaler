import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { engine } from "./engine";
import { Icon } from "./icons";
import type { LivePreview } from "./live";
import type { Item } from "./state";
import { centre, clamp, fit, testArea, visible, zoomAt, type Rect, type View } from "./view";

const TEST_SIDE = 128;
const PROXY_SIDE = 1600;

export interface TestResult extends Rect {
  itemId: string;
  image: string;
}

interface Props {
  item: Item;
  scale: number;
  /** Share of the original to show mixed into the result. */
  blend: number;
  live: LivePreview;
  test: TestResult | null;
  testing: Rect | null;
  paused: boolean;
  canTest: boolean;
  onTest: (area: Rect) => void;
  onError: (message: string) => void;
}

interface Detail extends Rect {
  image: string;
}

/** Loads the preview of an image file, and sharper parts of it once zoomed in. */
function useImage(path: string | undefined, onError: (message: string) => void) {
  const [proxy, setProxy] = useState<{ path: string; image: string } | null>(null);
  useEffect(() => {
    if (!path) return;
    let current = true;
    engine
      .call("image.open", { path })
      .then((r) => current && setProxy({ path, image: r.image }))
      .catch((e: Error) => current && onError(e.message));
    return () => void (current = false);
  }, [path, onError]);
  return proxy && proxy.path === path ? proxy.image : null;
}

function useDetail(
  path: string | undefined,
  size: { width: number; height: number } | undefined,
  area: Rect | null,
  screenZoom: number,
  factor: number,
) {
  const [detail, setDetail] = useState<(Detail & { path: string }) | null>(null);
  // The preview is already sharp until its pixels are larger than the screen's.
  const needed = size && screenZoom / factor > Math.min(1, PROXY_SIDE / Math.max(size.width, size.height));
  const key = needed && area ? [area.x, area.y, area.width, area.height].join() : "";
  useEffect(() => {
    if (!path || !key || !area) return;
    let current = true;
    const timer = setTimeout(() => {
      const ratio = Math.min(1, 4096 / (Math.max(area.width, area.height) * screenZoom));
      engine
        .call("image.view", {
          path,
          x: area.x * factor,
          y: area.y * factor,
          width: area.width * factor,
          height: area.height * factor,
          out_width: Math.max(1, Math.round(area.width * screenZoom * ratio)),
          out_height: Math.max(1, Math.round(area.height * screenZoom * ratio)),
        })
        .then((r) => current && setDetail({ ...area, path, image: r.image }))
        .catch(() => {}); // the preview stays visible
    }, 140);
    return () => {
      current = false;
      clearTimeout(timer);
    };
    // `key` stands for `area`.
  }, [path, key, screenZoom, factor]);
  return key && detail?.path === path ? detail : null;
}

export function Viewer(props: Props) {
  const { item, live, test, testing, onTest, onError } = props;
  const box = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState({ width: 0, height: 0 });
  const [view, setView] = useState<View>({ zoom: 1, x: 0, y: 0 });
  const [fitted, setFitted] = useState(true);
  const [split, setSplit] = useState(0.5);
  const [choosing, setChoosing] = useState(false);
  const [pointer, setPointer] = useState<{ x: number; y: number } | null>(null);
  const drag = useRef<{ x: number; y: number; view: View } | null>(null);

  useLayoutEffect(() => {
    const element = box.current!;
    const measure = () => setRoom({ width: element.clientWidth, height: element.clientHeight });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const image = { width: item.width, height: item.height };
  useLayoutEffect(() => setFitted(true), [item.id]);
  useLayoutEffect(() => {
    if (!room.width) return;
    setView((v) => (fitted ? fit(image, room) : clamp(v, image, room)));
  }, [room.width, room.height, fitted, item.id, item.width, item.height]);

  const change = useCallback(
    (next: (v: View) => View) => {
      setFitted(false);
      setView((v) => clamp(next(v), image, room));
    },
    [image.width, image.height, room.width, room.height],
  );
  const minimum = Math.min(1, fit(image, room).zoom);

  // React attaches wheel listeners as passive, which can't stop the page scrolling.
  useEffect(() => {
    const element = box.current!;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const bounds = element.getBoundingClientRect();
      const at = { x: e.clientX - bounds.left, y: e.clientY - bounds.top };
      const delta = e.deltaMode === 1 ? e.deltaY * 20 : e.deltaY;
      change((v) => zoomAt(v, Math.exp(-delta * 0.002), at, minimum));
    };
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  }, [change, minimum]);

  const running = item.status === "running" && live.itemId === item.id;
  const result = item.status === "done" ? item.result : undefined;
  // Prefer the unblended result: the blend is then shown by fading it.
  const shown = result && (result.master ?? result.path);
  const opacity = result && !result.master ? 1 : 1 - props.blend;
  const ownTest = !running && !result && test?.itemId === item.id ? test : null;
  const comparing = !!result || !!ownTest;
  const factor = result ? result.width / item.width : props.scale;

  const area = room.width ? visible(view, image, room) : null;
  const screenZoom = view.zoom * devicePixelRatio;
  const before = useImage(item.path, onError);
  const after = useImage(shown, onError);
  const beforeDetail = useDetail(item.path, image, area, screenZoom, 1);
  const afterDetail = useDetail(shown, result, area, screenZoom, factor);

  const place = (r: Rect) => ({
    left: view.x + r.x * view.zoom,
    top: view.y + r.y * view.zoom,
    width: r.width * view.zoom,
    height: r.height * view.zoom,
  });
  const whole = place({ x: 0, y: 0, ...image });

  // The divider runs across what is being compared and stays on screen.
  const range = ownTest ? place(ownTest) : whole;
  const left = Math.max(range.left, 0);
  const right = Math.min(range.left + range.width, room.width);
  const divider = left + (right - left) * split;
  const moveDivider = (e: ReactPointerEvent) => {
    const x = e.clientX - box.current!.getBoundingClientRect().left;
    if (right > left) setSplit(Math.min(1, Math.max(0, (x - left) / (right - left))));
  };
  const dividerKeys = (e: ReactKeyboardEvent) => {
    const step = { ArrowLeft: -0.05, ArrowRight: 0.05, Home: -1, End: 1 }[e.key];
    if (step === undefined) return;
    e.preventDefault();
    setSplit((s) => Math.min(1, Math.max(0, s + step)));
  };

  const toImage = (p: { x: number; y: number }) => ({
    x: (p.x - view.x) / view.zoom,
    y: (p.y - view.y) / view.zoom,
  });
  const position = (e: ReactPointerEvent) => {
    const bounds = box.current!.getBoundingClientRect();
    return { x: e.clientX - bounds.left, y: e.clientY - bounds.top };
  };
  const picking = choosing && props.canTest;
  const candidate = picking && pointer ? testArea(image, toImage(pointer), TEST_SIDE) : null;

  const pick = (rect: Rect) => {
    setChoosing(false);
    setSplit(0.5);
    onTest(rect);
  };

  const keys = (e: ReactKeyboardEvent) => {
    if (e.target !== e.currentTarget) return;
    const move = { ArrowLeft: [60, 0], ArrowRight: [-60, 0], ArrowUp: [0, 60], ArrowDown: [0, -60] }[
      e.key
    ];
    const middle = { x: room.width / 2, y: room.height / 2 };
    if (move) change((v) => ({ ...v, x: v.x + move[0], y: v.y + move[1] }));
    else if (e.key === "+" || e.key === "=") change((v) => zoomAt(v, 1.25, middle, minimum));
    else if (e.key === "-") change((v) => zoomAt(v, 0.8, middle, minimum));
    else if (e.key === "0") setFitted(true);
    else if (e.key === "Enter" && picking) pick(testArea(image, toImage(middle), TEST_SIDE));
    else if (e.key === "Escape") setChoosing(false);
    else return;
    e.preventDefault();
  };

  const actualZoom = factor / devicePixelRatio;
  return (
    <section className="viewer" aria-label="Preview">
      <div
        ref={box}
        className={`stage${picking ? " picking" : ""}`}
        tabIndex={0}
        role="group"
        aria-label={`${item.name}. Use plus and minus to zoom, arrow keys to move, 0 to fit.`}
        onKeyDown={keys}
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          if (picking) return pick(testArea(image, toImage(position(e)), TEST_SIDE));
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { x: e.clientX, y: e.clientY, view };
        }}
        onPointerMove={(e) => {
          if (picking) setPointer(position(e));
          const start = drag.current;
          if (start)
            change(() => ({
              zoom: start.view.zoom,
              x: start.view.x + e.clientX - start.x,
              y: start.view.y + e.clientY - start.y,
            }));
        }}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
        onPointerLeave={() => setPointer(null)}
      >
        <div className="paper" style={whole} />
        {before && <img className="layer" src={before} style={whole} alt="" draggable={false} />}
        {beforeDetail && (
          <img
            className="layer"
            src={beforeDetail.image}
            style={place(beforeDetail)}
            alt=""
            draggable={false}
          />
        )}

        {running && <LiveLayer live={live} style={{ ...whole, opacity }} />}

        {comparing && (
          <div className="after" style={{ clipPath: `inset(0 0 0 ${divider}px)`, opacity }}>
            {result && <div className="paper" style={whole} />}
            {result && after && (
              <img className="layer" src={after} style={whole} alt="" draggable={false} />
            )}
            {afterDetail && (
              <img
                className="layer"
                src={afterDetail.image}
                style={place(afterDetail)}
                alt=""
                draggable={false}
              />
            )}
            {ownTest && (
              <img
                className="layer"
                src={ownTest.image}
                style={place(ownTest)}
                alt=""
                draggable={false}
              />
            )}
          </div>
        )}

        {ownTest && <div className="frame" style={place(ownTest)} />}
        {running && item.working && (
          <Scan image={image} area={item.working} paused={props.paused} style={whole} />
        )}
        {testing && <Scan image={image} area={testing} paused={false} style={whole} />}
        {candidate && <div className="frame" style={place(candidate)} />}

        {comparing && right > left && (
          <div
            className="divider"
            style={{
              left: divider,
              top: Math.max(0, range.top),
              height:
                Math.min(room.height, range.top + range.height) - Math.max(0, range.top),
            }}
            role="slider"
            tabIndex={0}
            aria-label="Compare before and after"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(split * 100)}
            aria-valuetext={`${Math.round(split * 100)}% before`}
            onKeyDown={dividerKeys}
            onPointerDown={(e) => {
              e.stopPropagation();
              e.currentTarget.setPointerCapture(e.pointerId);
            }}
            onPointerMove={(e) => {
              if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                e.stopPropagation();
                moveDivider(e);
              }
            }}
          >
            <span className="grip">
              <Icon name="handle" size={18} />
            </span>
          </div>
        )}
        {comparing && (
          <>
            <span className="tag before">Before</span>
            <span className="tag afterwards">After</span>
          </>
        )}
      </div>

      <div className="toolbar">
        <button
          type="button"
          className={picking ? "on" : ""}
          aria-pressed={picking}
          disabled={!props.canTest}
          onClick={() => {
            setChoosing(!picking);
            if (!picking) {
              if (view.zoom < 1) change(() => centre(image, room, 1));
              box.current?.focus();
            }
          }}
        >
          <Icon name="target" />
          {picking ? "Click the part to try" : "Try on an area"}
        </button>
        <span className="spring" />
        <button type="button" aria-pressed={fitted} onClick={() => setFitted(true)}>
          Fit
        </button>
        <button
          type="button"
          title="One pixel of the result per screen pixel"
          onClick={() => {
            const middle = { x: room.width / 2, y: room.height / 2 };
            change((v) => zoomAt(v, actualZoom / v.zoom, middle, minimum));
          }}
        >
          Actual size
        </button>
        <span className="zoom">
          {Math.round((view.zoom / actualZoom) * 100)}%
        </span>
      </div>
    </section>
  );
}

/**
 * Marks the region being worked on. The region is set in percentages of the
 * image, so it glides from tile to tile but sticks to the image while panning.
 */
function Scan(props: {
  image: { width: number; height: number };
  area: Rect;
  paused: boolean;
  style: React.CSSProperties;
}) {
  const { image, area } = props;
  const percent = (part: number, all: number) => `${(part / all) * 100}%`;
  return (
    <div className="layer" style={props.style} aria-hidden="true">
      <div
        className={`scan${props.paused ? " paused" : ""}`}
        style={{
          left: percent(area.x, image.width),
          top: percent(area.y, image.height),
          width: percent(area.width, image.width),
          height: percent(area.height, image.height),
        }}
      >
        <div className="scan-inside">
          <div className="scan-grid" />
          <div className="scan-beam" />
        </div>
        <i />
        <i />
        <i />
        <i />
      </div>
    </div>
  );
}

function LiveLayer({ live, style }: { live: LivePreview; style: React.CSSProperties }) {
  const holder = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    holder.current!.append(live.canvas);
  }, [live]);
  return <div ref={holder} className="layer live" style={style} />;
}
