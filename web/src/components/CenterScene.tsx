import type { CSSProperties } from "react";
import { useSettings } from "../lib/settings";
import { useWallpaper } from "../lib/wallpaper";

const STARS = Array.from({ length: 96 }, (_, i) => ({
  x: (i * 197.3 + 41) % 1600,
  y: (i * 113.7 + 29) % 560,
  r: 0.7 + ((i * 7) % 10) / 6,
  dur: 3 + ((i * 0.37) % 4),
  delay: (i * 0.83) % 6,
}));

function CloudsScene() {
  return (
    <svg className="scene scene-clouds" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <radialGradient id="cl-moon" cx="50%" cy="18%" r="46%">
          <stop offset="0%" stopColor="#f0f8ff" stopOpacity="0.9" />
          <stop offset="16%" stopColor="#a8dcff" stopOpacity="0.5" />
          <stop offset="52%" stopColor="#5ea8ff" stopOpacity="0.18" />
          <stop offset="100%" stopColor="#7cc4ff" stopOpacity="0" />
        </radialGradient>
        <radialGradient id="cl-moon-disc" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#ffffff" stopOpacity="0.98" />
          <stop offset="42%" stopColor="#dcf1ff" stopOpacity="0.72" />
          <stop offset="100%" stopColor="#8fd0ff" stopOpacity="0" />
        </radialGradient>
        <radialGradient id="cl-haze" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#b4e2ff" stopOpacity="0.46" />
          <stop offset="100%" stopColor="#5ea8ff" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="cl-cloud-back" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#6aa0ea" stopOpacity="0.96" />
          <stop offset="100%" stopColor="#12274f" stopOpacity="0.98" />
        </linearGradient>
        <linearGradient id="cl-cloud-mid" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#7bb2f7" stopOpacity="0.98" />
          <stop offset="100%" stopColor="#132b58" stopOpacity="1" />
        </linearGradient>
        <linearGradient id="cl-cloud-front" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#4a7cc8" stopOpacity="1" />
          <stop offset="100%" stopColor="#06122a" />
        </linearGradient>
        <linearGradient id="cl-rim" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="#9bdcff" stopOpacity="0" />
          <stop offset="30%" stopColor="#f2faff" stopOpacity="1" />
          <stop offset="66%" stopColor="#b4e6ff" stopOpacity="0.9" />
          <stop offset="100%" stopColor="#9bdcff" stopOpacity="0" />
        </linearGradient>
      </defs>
      <rect width="1600" height="900" fill="url(#cl-moon)" className="atmo-pulse" />
      <circle cx="800" cy="150" r="58" fill="url(#cl-moon-disc)" className="atmo-pulse" />
      <ellipse cx="800" cy="580" rx="840" ry="170" fill="url(#cl-haze)" />
      <g className="stars">
        {STARS.map((star, index) => (
          <circle
            key={index}
            cx={star.x}
            cy={star.y}
            r={star.r}
            fill={index % 5 === 0 ? "#bfe6ff" : "#f2f8ff"}
            style={{ "--dur": `${star.dur}s`, "--delay": `${star.delay}s` } as CSSProperties}
          />
        ))}
      </g>
      <g className="cloud-band cloud-back">
        <path
          d="M-120,560 C40,506 150,466 260,480 C350,492 400,452 500,460 C610,469 660,514 760,504 C880,492 940,444 1060,460 C1180,476 1240,520 1350,504 C1460,488 1540,464 1720,494 L1720,900 L-120,900 Z"
          fill="url(#cl-cloud-back)"
        />
        <path
          d="M-120,560 C40,506 150,466 260,480 C350,492 400,452 500,460 C610,469 660,514 760,504 C880,492 940,444 1060,460 C1180,476 1240,520 1350,504 C1460,488 1540,464 1720,494"
          fill="none" stroke="url(#cl-rim)" strokeWidth="3.2"
        />
      </g>
      <g className="cloud-band cloud-mid">
        <path
          d="M-120,650 C60,608 190,558 330,582 C430,600 520,556 650,566 C780,576 850,616 990,608 C1130,600 1210,556 1340,572 C1470,588 1560,616 1720,592 L1720,900 L-120,900 Z"
          fill="url(#cl-cloud-mid)"
        />
        <path
          d="M-120,650 C60,608 190,558 330,582 C430,600 520,556 650,566 C780,576 850,616 990,608 C1130,600 1210,556 1340,572 C1470,588 1560,616 1720,592"
          fill="none" stroke="url(#cl-rim)" strokeWidth="3.4" opacity="0.98"
        />
      </g>
      <g className="cloud-band cloud-front">
        <path
          d="M-120,740 C80,700 240,688 420,710 C560,726 660,694 820,702 C980,710 1100,738 1260,722 C1400,708 1540,688 1720,712 L1720,900 L-120,900 Z"
          fill="url(#cl-cloud-front)"
        />
        <path
          d="M-120,740 C80,700 240,688 420,710 C560,726 660,694 820,702 C980,710 1100,738 1260,722 C1400,708 1540,688 1720,712"
          fill="none" stroke="url(#cl-rim)" strokeWidth="2.8" opacity="0.88"
        />
      </g>
    </svg>
  );
}

function OrbitalScene() {
  return (
    <svg className="scene scene-orbital" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <radialGradient id="orb-glow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="var(--accent-2)" stopOpacity="0.58" />
          <stop offset="42%" stopColor="var(--accent)" stopOpacity="0.24" />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
        </radialGradient>
        <radialGradient id="orb-core" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="var(--text)" stopOpacity="0.95" />
          <stop offset="38%" stopColor="var(--accent-2)" stopOpacity="0.72" />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="orb-ring" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="var(--accent-2)" stopOpacity="0.98" />
          <stop offset="50%" stopColor="var(--text)" stopOpacity="0.42" />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity="0.86" />
        </linearGradient>
        <linearGradient id="orb-arc" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="var(--accent)" stopOpacity="0" />
          <stop offset="28%" stopColor="var(--accent-2)" stopOpacity="0.78" />
          <stop offset="50%" stopColor="var(--text)" stopOpacity="0.9" />
          <stop offset="72%" stopColor="var(--accent-2)" stopOpacity="0.78" />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
        </linearGradient>
        <filter id="orb-blur" x="-20%" y="-40%" width="140%" height="180%">
          <feGaussianBlur stdDeviation="6" />
        </filter>
      </defs>

      <ellipse cx="800" cy="450" rx="500" ry="230" fill="url(#orb-glow)" className="atmo-pulse" />

      <g className="orbit-group orbit-spin-c">
        <g transform="rotate(-14 800 450)">
          <ellipse cx="800" cy="450" rx="540" ry="160" fill="none" stroke="url(#orb-ring)" strokeWidth="2.6" strokeDasharray="2 12" opacity="0.62" />
          <circle cx="1340" cy="450" r="6" fill="var(--accent-2)" opacity="0.9" />
        </g>
      </g>
      <g className="orbit-group orbit-spin-a">
        <g transform="rotate(-14 800 450)">
          <ellipse cx="800" cy="450" rx="400" ry="118" fill="none" stroke="url(#orb-ring)" strokeWidth="4" strokeDasharray="42 16 6 16" opacity="0.88" />
          <circle cx="1200" cy="450" r="8" fill="var(--text)" opacity="0.95" />
          <circle cx="400" cy="450" r="6" fill="var(--accent-2)" opacity="0.9" />
        </g>
      </g>
      <g className="orbit-group orbit-spin-b">
        <g transform="rotate(20 800 450)">
          <ellipse cx="800" cy="450" rx="250" ry="74" fill="none" stroke="url(#orb-ring)" strokeWidth="3.6" strokeDasharray="18 10 5 10" opacity="0.95" />
          <circle cx="1050" cy="450" r="7" fill="var(--accent-2)" opacity="0.95" />
          <circle cx="550" cy="450" r="5" fill="var(--text)" opacity="0.8" />
        </g>
      </g>
      <g className="orbit-group orbit-spin-a">
        <ellipse cx="800" cy="450" rx="138" ry="40" fill="none" stroke="var(--accent-2)" strokeOpacity="0.58" strokeWidth="2.4" />
        <circle cx="800" cy="450" r="62" fill="url(#orb-core)" />
        <circle cx="800" cy="450" r="14" fill="var(--text)" opacity="0.96" />
      </g>

      <path d="M260,560 Q800,330 1340,560" fill="none" stroke="url(#orb-arc)" strokeWidth="10" opacity="0.22" filter="url(#orb-blur)" />
      <path d="M260,560 Q800,330 1340,560" fill="none" stroke="url(#orb-arc)" strokeWidth="3" opacity="0.5" />
    </svg>
  );
}

function AuroraScene() {
  return (
    <svg className="scene scene-aurora" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <linearGradient id="au-ribbon" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="var(--accent)" stopOpacity="0" />
          <stop offset="24%" stopColor="var(--accent-2)" stopOpacity="0.72" />
          <stop offset="50%" stopColor="var(--text)" stopOpacity="0.86" />
          <stop offset="76%" stopColor="var(--accent-2)" stopOpacity="0.72" />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="au-band-1" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="var(--accent-2)" stopOpacity="0.34" />
          <stop offset="58%" stopColor="var(--accent)" stopOpacity="0.12" />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="au-band-2" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.22" />
          <stop offset="62%" stopColor="var(--accent-2)" stopOpacity="0.08" />
          <stop offset="100%" stopColor="var(--accent-2)" stopOpacity="0" />
        </linearGradient>
        <filter id="au-blur-band" x="-20%" y="-30%" width="140%" height="160%">
          <feGaussianBlur stdDeviation="18" />
        </filter>
        <filter id="au-blur-ribbon" x="-20%" y="-30%" width="140%" height="160%">
          <feGaussianBlur stdDeviation="4" />
        </filter>
      </defs>

      <g className="aurora-layer aurora-layer-1">
        <path
          d="M-120,180 C180,120 420,250 700,185 C960,120 1220,245 1500,180 C1620,155 1720,195 1820,170 L1820,470 L-120,470 Z"
          fill="url(#au-band-1)" filter="url(#au-blur-band)" opacity="0.9"
        />
      </g>
      <g className="aurora-layer aurora-layer-2">
        <path
          d="M-120,250 C200,190 460,320 740,255 C1020,190 1280,315 1560,250 C1680,225 1760,265 1820,240 L1820,540 L-120,540 Z"
          fill="url(#au-band-2)" filter="url(#au-blur-band)" opacity="0.62"
        />
      </g>

      <g className="aurora-layer aurora-layer-1">
        <path d="M-120,230 C180,170 420,290 700,220 C960,155 1220,275 1500,210 C1620,185 1720,230 1820,205" fill="none" stroke="url(#au-ribbon)" strokeWidth="3.4" strokeLinecap="round" filter="url(#au-blur-ribbon)" opacity="0.9" />
      </g>
      <g className="aurora-layer aurora-layer-2">
        <path d="M-120,300 C200,235 460,355 740,285 C1020,215 1280,335 1560,270 C1680,245 1760,285 1820,265" fill="none" stroke="url(#au-ribbon)" strokeWidth="2.2" strokeLinecap="round" opacity="0.62" />
      </g>
      <g className="aurora-layer aurora-layer-3">
        <path d="M-120,370 C220,305 480,425 760,355 C1040,285 1300,405 1580,340 C1700,315 1780,355 1820,335" fill="none" stroke="url(#au-ribbon)" strokeWidth="1.6" strokeLinecap="round" opacity="0.42" />
      </g>
    </svg>
  );
}

function DuskScene() {
  return (
    <div className="scene scene-dusk">
      <span className="dusk-sun" />
      <span className="dusk-haze" />
      <span className="dusk-horizon" />
    </div>
  );
}

function StarfieldScene() {
  return (
    <svg className="scene scene-starfield" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <radialGradient id="sf-nebula" cx="50%" cy="40%" r="60%">
          <stop offset="0%" stopColor="#c7d2fe" stopOpacity="0.22" />
          <stop offset="48%" stopColor="#60a5fa" stopOpacity="0.1" />
          <stop offset="100%" stopColor="#60a5fa" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="sf-band" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#e0e7ff" stopOpacity="0.06" />
          <stop offset="50%" stopColor="#f8fafc" stopOpacity="0.14" />
          <stop offset="100%" stopColor="#c7d2fe" stopOpacity="0.04" />
        </linearGradient>
      </defs>
      <rect width="1600" height="900" fill="url(#sf-nebula)" />
      <ellipse cx="800" cy="450" rx="980" ry="230" fill="url(#sf-band)" transform="rotate(-24 800 450)" />
      <g>
        {STARS.map((star, index) => (
          <circle
            key={index}
            cx={star.x}
            cy={star.y}
            r={Math.max(0.5, star.r * 0.82)}
            fill={index % 7 === 0 ? "#dbeafe" : index % 11 === 0 ? "#fde68a" : "#f8fafc"}
            opacity={0.5 + ((index * 13) % 50) / 100}
          />
        ))}
      </g>
    </svg>
  );
}

function MinimalScene() {
  return (
    <div className="scene scene-minimal">
      <span className="minimal-glow" />
      <span className="minimal-horizon" />
    </div>
  );
}

export function CenterScene() {
  const { ui } = useSettings();
  const { url: wallpaperUrl, dim } = useWallpaper();
  const hasWallpaper = Boolean(wallpaperUrl);
  return (
    <div
      className="center-scene"
      data-scene={ui.scene}
      data-wallpaper={hasWallpaper ? "on" : "off"}
      aria-hidden="true"
    >
      {hasWallpaper && (
        <div className="scene-wallpaper-layer">
          <img className="scene-wallpaper" src={wallpaperUrl ?? undefined} alt="" draggable={false} />
          <div className="scene-wallpaper-scrim" style={{ opacity: dim / 100 }} />
        </div>
      )}
      {!hasWallpaper && ui.scene === "clouds" && <CloudsScene />}
      {!hasWallpaper && ui.scene === "orbital" && <OrbitalScene />}
      {!hasWallpaper && ui.scene === "aurora" && <AuroraScene />}
      {!hasWallpaper && ui.scene === "dusk" && <DuskScene />}
      {!hasWallpaper && ui.scene === "starfield" && <StarfieldScene />}
      {!hasWallpaper && ui.scene === "minimal" && <MinimalScene />}
    </div>
  );
}
