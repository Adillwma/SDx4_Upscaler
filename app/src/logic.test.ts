import { describe, expect, it, vi } from "vitest";
import { EngineClient, type ScannedImage } from "./engine";
import { duration, fileSize, isNewer } from "./format";
import { emptyQueue, reduce, toProcess } from "./state";
import { clamp, fit, testArea, visible, zoomAt } from "./view";

const image = (path: string): ScannedImage => ({
  path,
  name: path,
  width: 100,
  height: 50,
  bytes: 1,
});

describe("queue", () => {
  const filled = () => reduce(emptyQueue, { type: "add", images: ["a", "b", "c"].map(image) });

  it("ignores files that are already listed", () => {
    const queue = reduce(filled(), { type: "add", images: [image("b"), image("d"), image("d")] });
    expect(queue.items.map((i) => i.path)).toEqual(["a", "b", "c", "d"]);
  });

  it("removes exactly the chosen item and selects its neighbour", () => {
    let queue = filled();
    const [a, b, c] = queue.items.map((i) => i.id);
    queue = reduce(reduce(queue, { type: "select", id: b }), { type: "remove", id: b });
    expect(queue.items.map((i) => i.id)).toEqual([a, c]);
    expect(queue.selected).toBe(c);
  });

  it("returns a stopped image to waiting and keeps finished ones", () => {
    let queue = filled();
    const [a, b] = queue.items.map((i) => i.id);
    const finished = { id: a, output: "/out/a.png", master: null, blend: 0, width: 400, height: 200, seconds: 3 };
    queue = reduce(queue, { type: "finished", data: finished });
    queue = reduce(queue, { type: "started", data: { id: b } });
    queue = reduce(queue, { type: "stopped" });
    expect(queue.items.map((i) => i.status)).toEqual(["done", "waiting", "waiting"]);
    expect(toProcess(queue.items)).toHaveLength(2);
  });
});

describe("viewer", () => {
  const box = { width: 800, height: 600 };
  const photo = { width: 4000, height: 2000 };

  it("fits the whole image", () => {
    expect(visible(fit(photo, box), photo, box)).toEqual({ x: 0, y: 0, ...photo });
  });

  it("zooms around the cursor", () => {
    const view = fit(photo, box);
    const at = { x: 300, y: 310 };
    const next = zoomAt(view, 3, at, 0.01);
    expect((at.x - next.x) / next.zoom).toBeCloseTo((at.x - view.x) / view.zoom);
  });

  it("never lets the image leave the screen", () => {
    const view = clamp({ zoom: 1, x: 99999, y: -99999 }, photo, box);
    expect(visible(view, photo, box)).not.toBeNull();
  });

  it("keeps the test area inside the image", () => {
    expect(testArea(photo, { x: 3999, y: 0 }, 128)).toEqual({
      x: 3872,
      y: 0,
      width: 128,
      height: 128,
    });
    expect(testArea({ width: 50, height: 60 }, { x: 1, y: 1 }, 128).width).toBe(50);
  });
});

describe("engine client", () => {
  it("matches replies, reports errors and fails pending calls when the engine ends", async () => {
    const sent: { id: number }[] = [];
    const client = new EngineClient({ send: async (line) => void sent.push(JSON.parse(line)) });
    const [first, second, third] = [
      client.call("hello"),
      client.call("models.list"),
      client.call("job.pause"),
    ];
    client.receive(JSON.stringify({ id: sent[1].id, error: "no" }));
    client.receive(JSON.stringify({ id: sent[0].id, result: { version: "2" } }));
    await expect(first).resolves.toEqual({ version: "2" });
    await expect(second).rejects.toThrow("no");
    const exit = vi.fn();
    client.on("exit", exit);
    client.ended({ log: "" });
    await expect(third).rejects.toThrow("stopped");
    expect(exit).toHaveBeenCalledOnce();
  });
});

describe("format", () => {
  it("compares versions", () => {
    expect(isNewer("v2.0.0", "2.0.0-beta.1")).toBe(true);
    expect(isNewer("2.0.0-beta.10", "2.0.0-beta.9")).toBe(true);
    expect(isNewer("v1.10.0", "1.9.9")).toBe(true);
    expect(isNewer("0.9.1", "2.0.0-beta.1")).toBe(false);
    expect(isNewer("2.0.0", "2.0.0")).toBe(false);
  });

  it("writes sizes and times people can read", () => {
    expect(fileSize(3_500_000_000)).toBe("3.5 GB");
    expect(fileSize(4_885_111)).toBe("4.9 MB");
    expect(duration(3720)).toBe("1 h 2 min");
  });
});
