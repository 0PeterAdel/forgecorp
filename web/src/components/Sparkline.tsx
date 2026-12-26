import { useId } from "react";

interface Props {
  values: number[];
  height?: number;
  width?: number;
}

/** Gradient area sparkline inspired by evilcharts: smooth curve, soft fill, last-point marker. */
export function Sparkline({ values, height = 86, width = 300 }: Props) {
  const id = useId().replace(/:/g, "");
  const raw = values.length ? values : [0];
  const data = raw.length === 1 ? [raw[0], raw[0]] : raw;
  const max = Math.max(...data, 1);
  const min = Math.min(...data, 0);
  const span = Math.max(1, max - min);
  const padX = 6;
  const padY = 10;
  const innerW = width - padX * 2;
  const innerH = height - padY * 2;
  const points = data.map((value, index) => ({
    x: padX + (index / (data.length - 1)) * innerW,
    y: padY + innerH - ((value - min) / span) * innerH,
  }));

  let line = `M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)}`;
  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[i];
    const p1 = points[i + 1];
    const midX = (p0.x + p1.x) / 2;
    line += ` C ${midX.toFixed(2)} ${p0.y.toFixed(2)}, ${midX.toFixed(2)} ${p1.y.toFixed(2)}, ${p1.x.toFixed(2)} ${p1.y.toFixed(2)}`;
  }
  const area = `${line} L ${points[points.length - 1].x.toFixed(2)} ${height - 2} L ${points[0].x.toFixed(2)} ${height - 2} Z`;
  const last = points[points.length - 1];

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      width="100%"
      height={height}
      role="img"
      aria-label={`Activity sparkline, current ${raw[raw.length - 1]} active tasks`}
      className="sparkline"
    >
      <defs>
        <linearGradient id={`fill-${id}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.42" />
          <stop offset="55%" stopColor="var(--accent)" stopOpacity="0.12" />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
        </linearGradient>
        <linearGradient id={`stroke-${id}`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="var(--accent-2)" />
          <stop offset="100%" stopColor="var(--accent)" />
        </linearGradient>
        <linearGradient id={`guide-${id}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="rgba(255,255,255,0)" />
          <stop offset="100%" stopColor="rgba(255,255,255,0.22)" />
        </linearGradient>
      </defs>
      <rect x={padX} y={padY} width={innerW} height={innerH} rx="8" fill={`url(#guide-${id})`} opacity="0.35" />
      <path d={area} fill={`url(#fill-${id})`} />
      <path d={line} fill="none" stroke={`url(#stroke-${id})`} strokeWidth="2" strokeLinecap="round" />
      <circle cx={last.x} cy={last.y} r="4.5" fill="var(--accent)" opacity="0.25" />
      <circle cx={last.x} cy={last.y} r="2.4" fill="#FFFFFF" />
    </svg>
  );
}
