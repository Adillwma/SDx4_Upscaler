const paths = {
  plus: "M12 5v14M5 12h14",
  folder: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  close: "M6 6l12 12M18 6L6 18",
  check: "M5 12.5l4.5 4.5L19 7.5",
  alert: "M12 8v5M12 16.5v.01M10.3 4.3L2.8 17.5A2 2 0 0 0 4.5 20.5h15a2 2 0 0 0 1.7-3L13.7 4.3a2 2 0 0 0-3.4 0z",
  pause: "M9 6v12M15 6v12",
  play: "M8 5.5v13l10-6.5z",
  handle: "M9 7l-5 5 5 5M15 7l5 5-5 5",
  target: "M4 9V5a1 1 0 0 1 1-1h4M15 4h4a1 1 0 0 1 1 1v4M20 15v4a1 1 0 0 1-1 1h-4M9 20H5a1 1 0 0 1-1-1v-4",
  chevron: "M8 10l4 4 4-4",
};

export function Icon({ name, size = 16 }: { name: keyof typeof paths; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[name]} />
    </svg>
  );
}

/** The three bars of the SDx4 logo. */
export function Logo({ size = 48 }: { size?: number }) {
  return (
    <svg width={size} height={size * 0.56} viewBox="0 0 100 56" aria-hidden="true">
      <g strokeWidth="14" strokeLinecap="round">
        <path d="M10 10v36" stroke="#5ce1e6" />
        <path d="M34 42l21-25" stroke="#ffde59" />
        <path d="M62 32h28" stroke="#ff8ad1" />
      </g>
    </svg>
  );
}
