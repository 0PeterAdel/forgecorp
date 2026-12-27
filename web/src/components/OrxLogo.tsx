import { useId } from "react";
import { ORX_LOGO_PATHS, ORX_LOGO_VIEWBOX } from "./orxLogoPaths";

interface Props {
  className?: string;
  title?: string;
}

/**
 * Inline ORX wordmark. The gradient stops read CSS variables set by the active
 * accent palette (--logo-stop-1..4), so the logo follows the full theme identity.
 */
export function OrxLogo({ className = "", title = "ORX" }: Props) {
  const id = useId();
  const gradId = `orx-grad-${id.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const glowId = `orx-glow-${id.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  return (
    <svg
      className={`orx-logo ${className}`.trim()}
      viewBox={ORX_LOGO_VIEWBOX}
      width={827}
      height={319}
      fill="none"
      role="img"
      aria-label={title}
      focusable="false"
    >
      <defs>
        <linearGradient id={gradId} x1="0%" y1="50%" x2="100%" y2="50%">
          <stop offset="0%" stopColor="var(--logo-stop-1)" />
          <stop offset="20%" stopColor="var(--logo-stop-1)" />
          <stop offset="38%" stopColor="var(--logo-stop-2)" />
          <stop offset="58%" stopColor="var(--logo-stop-3)" />
          <stop offset="80%" stopColor="var(--logo-stop-3)" />
          <stop offset="100%" stopColor="var(--logo-stop-4)" />
        </linearGradient>
        <filter id={glowId} x="-6%" y="-12%" width="112%" height="124%" colorInterpolationFilters="sRGB">
          <feGaussianBlur stdDeviation="2.5" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      <g
        fill={`url(#${gradId})`}
        fillRule="evenodd"
        stroke="rgba(255,255,255,0.28)"
        strokeWidth="0.9"
        filter={`url(#${glowId})`}
      >
        {ORX_LOGO_PATHS.map((d, index) => (
          <path key={index} d={d} />
        ))}
      </g>
    </svg>
  );
}
