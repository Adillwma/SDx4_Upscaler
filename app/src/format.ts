export function fileSize(bytes: number): string {
  if (bytes < 1e6) return `${Math.max(1, Math.round(bytes / 1e3))} KB`;
  if (bytes < 1e9) return `${(bytes / 1e6).toFixed(bytes < 1e7 ? 1 : 0)} MB`;
  return `${(bytes / 1e9).toFixed(1)} GB`;
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

export const pixels = (width: number, height: number) => `${width} × ${height}`;

/** Compares "2.0.0-beta.1" style versions: true when `a` is newer than `b`. */
export function isNewer(a: string, b: string): boolean {
  const parse = (version: string) => {
    const [core, pre] = version.replace(/^v/, "").split("+")[0].split(/-(.*)/);
    return { core: core.split(".").map(Number), pre: pre ? pre.split(".") : null };
  };
  const [x, y] = [parse(a), parse(b)];
  for (let i = 0; i < 3; i++) {
    const difference = (x.core[i] ?? 0) - (y.core[i] ?? 0);
    if (difference) return difference > 0;
  }
  if (!x.pre || !y.pre) return !x.pre && !!y.pre;
  for (let i = 0; i < Math.max(x.pre.length, y.pre.length); i++) {
    const [p, q] = [x.pre[i], y.pre[i]];
    if (p === undefined || q === undefined) return q === undefined;
    if (p === q) continue;
    const numbers = [Number(p), Number(q)];
    if (numbers.some(Number.isNaN)) return p > q;
    return numbers[0] > numbers[1];
  }
  return false;
}
