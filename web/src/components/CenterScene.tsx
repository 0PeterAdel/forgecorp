import type { CSSProperties } from "react";
import { useSettings } from "../lib/settings";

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
        <pattern id="cl-grid" width="80" height="80" patternUnits="userSpaceOnUse">
          <path d="M80 0H0V80" fill="none" stroke="#9cc8ff" strokeOpacity="0.22" strokeWidth="0.9" />
        </pattern>
        <radialGradient id="cl-grid-fade" cx="50%" cy="56%" r="54%">
          <stop offset="0%" stopColor="#fff" stopOpacity="0.9" />
          <stop offset="58%" stopColor="#fff" stopOpacity="0.28" />
          <stop offset="100%" stopColor="#fff" stopOpacity="0" />
        </radialGradient>
        <mask id="cl-grid-mask"><rect width="1600" height="900" fill="url(#cl-grid-fade)" /></mask>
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
      <rect width="1600" height="900" fill="url(#cl-grid)" mask="url(#cl-grid-mask)" />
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
  const floorLines = [532, 544, 560, 582, 612, 652, 706, 780, 882];
  const rayEnds = [-700, -420, -220, -60, 80, 210, 330, 440, 540, 630, 710, 800, 890, 970, 1060, 1160, 1270, 1390, 1520, 1680, 1880, 2300];
  return (
    <svg className="scene scene-orbital" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <radialGradient id="orb-glow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#a8e2ff" stopOpacity="0.68" />
          <stop offset="45%" stopColor="#3b82f6" stopOpacity="0.3" />
          <stop offset="100%" stopColor="#3b82f6" stopOpacity="0" />
        </radialGradient>
        <radialGradient id="orb-core" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#f4fbff" stopOpacity="1" />
          <stop offset="35%" stopColor="#7dd3fc" stopOpacity="0.7" />
          <stop offset="100%" stopColor="#38bdf8" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="orb-arc" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="#38bdf8" stopOpacity="0" />
          <stop offset="26%" stopColor="#7dd3fc" stopOpacity="0.9" />
          <stop offset="52%" stopColor="#ffffff" stopOpacity="1" />
          <stop offset="78%" stopColor="#7dd3fc" stopOpacity="0.9" />
          <stop offset="100%" stopColor="#38bdf8" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="orb-ring" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#c9edff" stopOpacity="0.98" />
          <stop offset="50%" stopColor="#e2e8f0" stopOpacity="0.5" />
          <stop offset="100%" stopColor="#818cf8" stopOpacity="0.85" />
        </linearGradient>
        <linearGradient id="orb-grid-mask-grad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#fff" stopOpacity="0" />
          <stop offset="45%" stopColor="#fff" stopOpacity="0.35" />
          <stop offset="100%" stopColor="#fff" stopOpacity="1" />
        </linearGradient>
        <mask id="orb-grid-mask"><rect x="0" y="510" width="1600" height="390" fill="url(#orb-grid-mask-grad)" /></mask>
        <filter id="orb-blur" x="-20%" y="-40%" width="140%" height="180%">
          <feGaussianBlur stdDeviation="7" />
        </filter>
      </defs>

      <ellipse cx="800" cy="440" rx="520" ry="250" fill="url(#orb-glow)" className="atmo-pulse" />

      <g mask="url(#orb-grid-mask)" className="orb-grid">
        {floorLines.map((y) => (
          <line key={y} x1="0" y1={y} x2="1600" y2={y} stroke="#8fc6ff" strokeOpacity="0.4" strokeWidth="2" />
        ))}
        {rayEnds.map((x) => (
          <line key={x} x1="800" y1="516" x2={x} y2="900" stroke="#8fc6ff" strokeOpacity="0.36" strokeWidth="2" />
        ))}
      </g>

      <g className="orbit-group orbit-spin-c">
        <g transform="rotate(-16 800 430)">
          <ellipse cx="800" cy="430" rx="560" ry="170" fill="none" stroke="url(#orb-ring)" strokeWidth="3.4" strokeDasharray="3 14" opacity="0.95" />
          <circle cx="1360" cy="430" r="8" fill="#f0faff" />
        </g>
      </g>
      <g className="orbit-group orbit-spin-a">
        <g transform="rotate(-16 800 430)">
          <ellipse cx="800" cy="430" rx="420" ry="124" fill="none" stroke="url(#orb-ring)" strokeWidth="5" strokeDasharray="46 18 8 18" />
          <circle cx="1220" cy="430" r="10" fill="#ffffff" />
          <circle cx="380" cy="430" r="7" fill="#9ce4ff" />
        </g>
      </g>
      <g className="orbit-group orbit-spin-b">
        <g transform="rotate(22 800 430)">
          <ellipse cx="800" cy="430" rx="268" ry="80" fill="none" stroke="url(#orb-ring)" strokeWidth="4.4" strokeDasharray="22 12 6 12" opacity="1" />
          <circle cx="1068" cy="430" r="8" fill="#f0faff" />
          <circle cx="532" cy="430" r="6" fill="#c7d2fe" />
        </g>
      </g>
      <g className="orbit-group orbit-spin-a">
        <ellipse cx="800" cy="430" rx="150" ry="44" fill="none" stroke="#a8e2ff" strokeOpacity="0.65" strokeWidth="3" />
        <circle cx="800" cy="430" r="72" fill="url(#orb-core)" />
        <circle cx="800" cy="430" r="16" fill="#ffffff" opacity="0.95" />
      </g>

      <path d="M220,520 Q800,318 1380,520" fill="none" stroke="url(#orb-arc)" strokeWidth="14" opacity="0.5" filter="url(#orb-blur)" />
      <path d="M220,520 Q800,318 1380,520" fill="none" stroke="url(#orb-arc)" strokeWidth="4" opacity="0.55" />
      <path d="M220,520 Q800,318 1380,520" fill="none" stroke="url(#orb-arc)" strokeWidth="2.2" />
      <line x1="0" y1="520" x2="1600" y2="520" stroke="url(#orb-arc)" strokeWidth="1.2" opacity="0.75" />
    </svg>
  );
}

function AuroraScene() {
  return (
    <svg className="scene scene-aurora" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <linearGradient id="au-emerald" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#5ef0bd" stopOpacity="0.85" />
          <stop offset="42%" stopColor="#2dd4bf" stopOpacity="0.42" />
          <stop offset="100%" stopColor="#34d399" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="au-cyan" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#5ccfff" stopOpacity="0.8" />
          <stop offset="46%" stopColor="#22d3ee" stopOpacity="0.38" />
          <stop offset="100%" stopColor="#38bdf8" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="au-indigo" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#9aa4ff" stopOpacity="0.72" />
          <stop offset="50%" stopColor="#6366f1" stopOpacity="0.34" />
          <stop offset="100%" stopColor="#6366f1" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="au-ribbon-1" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="#34d399" stopOpacity="0" />
          <stop offset="35%" stopColor="#a7f3d0" stopOpacity="0.85" />
          <stop offset="65%" stopColor="#7dd3fc" stopOpacity="0.8" />
          <stop offset="100%" stopColor="#a5b4fc" stopOpacity="0" />
        </linearGradient>
        <filter id="au-blur-a" x="-20%" y="-30%" width="140%" height="160%"><feGaussianBlur stdDeviation="20" /></filter>
        <filter id="au-blur-b" x="-20%" y="-30%" width="140%" height="160%"><feGaussianBlur stdDeviation="28" /></filter>
        <filter id="au-blur-c" x="-20%" y="-30%" width="140%" height="160%"><feGaussianBlur stdDeviation="36" /></filter>
      </defs>
      <g className="aurora-layer aurora-layer-1">
        <path
          d="M-200,170 C100,80 260,240 520,150 C760,70 940,230 1200,140 C1400,70 1560,150 1800,90 L1800,720 L-200,720 Z"
          fill="url(#au-emerald)" filter="url(#au-blur-a)"
        />
      </g>
      <g className="aurora-layer aurora-layer-2">
        <path
          d="M-200,300 C120,200 340,360 600,260 C860,170 1040,330 1300,240 C1500,175 1700,260 1800,220 L1800,780 L-200,780 Z"
          fill="url(#au-cyan)" filter="url(#au-blur-b)"
        />
      </g>
      <g className="aurora-layer aurora-layer-3">
        <path
          d="M-200,410 C200,330 420,470 700,390 C960,315 1180,450 1440,370 C1600,325 1720,380 1800,350 L1800,840 L-200,840 Z"
          fill="url(#au-indigo)" filter="url(#au-blur-c)"
        />
      </g>
      <g className="aurora-layer aurora-layer-1">
        <path
          d="M-100,210 C160,120 340,290 600,196 C850,106 1040,268 1290,178 C1470,112 1620,178 1780,128"
          fill="none" stroke="url(#au-ribbon-1)" strokeWidth="4" strokeLinecap="round" opacity="0.9" filter="url(#au-blur-a)"
        />
      </g>
      <g className="aurora-layer aurora-layer-2">
        <path
          d="M-100,340 C160,250 380,400 620,314 C880,222 1080,372 1320,288 C1500,226 1660,300 1780,264"
          fill="none" stroke="url(#au-ribbon-1)" strokeWidth="2.4" strokeLinecap="round" opacity="0.65"
        />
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
  return (
    <div className="center-scene" data-scene={ui.scene} aria-hidden="true">
      {ui.scene === "clouds" && <CloudsScene />}
      {ui.scene === "orbital" && <OrbitalScene />}
      {ui.scene === "aurora" && <AuroraScene />}
      {ui.scene === "minimal" && <MinimalScene />}
    </div>
  );
}
