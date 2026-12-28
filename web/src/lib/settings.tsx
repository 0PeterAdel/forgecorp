import { createContext, useContext, useLayoutEffect, useMemo, useState, type ReactNode } from "react";
import type { StaticSettings } from "../types";

const STORAGE_KEY = "forgecorp.ui.v1";
const DEFAULTS: StaticSettings = {
  blur: 20,
  accent: "ice",
  ambient: true,
  density: "comfortable",
  dir: "auto",
  scene: "clouds",
  wallpaperDim: 35,
};

const SCENE_KEYS: string[] = ["clouds", "orbital", "aurora", "dusk", "starfield", "minimal"];

interface SettingsValue {
  ui: StaticSettings;
  update: (patch: Partial<StaticSettings>) => void;
  reset: () => void;
}

const SettingsContext = createContext<SettingsValue>({
  ui: DEFAULTS,
  update: () => undefined,
  reset: () => undefined,
});

function load(): StaticSettings {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULTS;
    const parsed = JSON.parse(raw) as Partial<StaticSettings>;
    return {
      blur: typeof parsed.blur === "number" ? Math.min(36, Math.max(6, parsed.blur)) : DEFAULTS.blur,
      accent: ["ice", "ocean", "obsidian", "emerald"].includes(String(parsed.accent))
        ? (parsed.accent as StaticSettings["accent"])
        : DEFAULTS.accent,
      ambient: parsed.ambient !== false,
      density: parsed.density === "compact" ? "compact" : "comfortable",
      dir: ["auto", "ltr", "rtl"].includes(String(parsed.dir)) ? (parsed.dir as StaticSettings["dir"]) : "auto",
      scene: SCENE_KEYS.includes(String(parsed.scene))
        ? (parsed.scene as StaticSettings["scene"])
        : DEFAULTS.scene,
      wallpaperDim: typeof parsed.wallpaperDim === "number" ? Math.min(75, Math.max(0, parsed.wallpaperDim)) : DEFAULTS.wallpaperDim,
    };
  } catch {
    return DEFAULTS;
  }
}

export function SettingsProvider({ children }: { children: ReactNode }) {
  const [ui, setUi] = useState<StaticSettings>(() => load());

  useLayoutEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(ui));
    } catch {
      /* storage may be blocked */
    }
    const root = document.documentElement;
    root.dataset.accent = ui.accent;
    root.dataset.density = ui.density;
    root.dataset.ambient = ui.ambient ? "on" : "off";
    root.dataset.scene = ui.scene;
    root.dataset.reducedTransparency = ui.blur < 8 ? "true" : "false";
    if (ui.dir === "auto") root.removeAttribute("dir");
    else root.dir = ui.dir;
    root.style.setProperty("--glass-blur", `${ui.blur}px`);
  }, [ui]);

  const value = useMemo<SettingsValue>(
    () => ({
      ui,
      update: (patch) => setUi((prev) => ({ ...prev, ...patch })),
      reset: () => setUi(DEFAULTS),
    }),
    [ui],
  );
  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>;
}

export function useSettings(): SettingsValue {
  return useContext(SettingsContext);
}
