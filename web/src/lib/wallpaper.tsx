import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useSettings } from "./settings";

const DB_NAME = "orx-wallpaper";
const DB_VERSION = 1;
const STORE = "files";
const KEY = "current";
const MAX_BYTES = 25 * 1024 * 1024;
const ALLOWED_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];

interface StoredWallpaper {
  blob: Blob;
  name: string;
  type: string;
  updatedAt: number;
}

type Notify = (text: string, tone?: "ok" | "warn" | "bad" | "info") => void;

interface WallpaperValue {
  url: string | null;
  name: string | null;
  dim: number;
  upload: (file: File) => Promise<void>;
  remove: () => Promise<void>;
}

const WallpaperContext = createContext<WallpaperValue>({
  url: null,
  name: null,
  dim: 35,
  upload: async () => undefined,
  remove: async () => undefined,
});

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === "undefined") {
      reject(new Error("IndexedDB is not available in this browser"));
      return;
    }
    let request: IDBOpenDBRequest;
    try {
      request = indexedDB.open(DB_NAME, DB_VERSION);
    } catch (err) {
      reject(err instanceof Error ? err : new Error("Could not open local wallpaper storage"));
      return;
    }
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("Could not open local wallpaper storage"));
    request.onblocked = () => reject(new Error("Local wallpaper storage is blocked"));
  });
}

async function withStore<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await openDb();
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const request = run(tx.objectStore(STORE));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error ?? new Error("Local wallpaper storage failed"));
      tx.onabort = () => reject(tx.error ?? new Error("Local wallpaper storage transaction aborted"));
    });
  } finally {
    db.close();
  }
}

export function WallpaperProvider({ children, notify }: { children: ReactNode; notify?: Notify }) {
  const { ui } = useSettings();
  const [url, setUrl] = useState<string | null>(null);
  const [name, setName] = useState<string | null>(null);
  const urlRef = useRef<string | null>(null);

  const replaceUrl = useCallback((blob: Blob | null, nextName: string | null) => {
    if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    if (blob) {
      const nextUrl = URL.createObjectURL(blob);
      urlRef.current = nextUrl;
      setUrl(nextUrl);
      setName(nextName);
    } else {
      urlRef.current = null;
      setUrl(null);
      setName(null);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const stored = await withStore<StoredWallpaper | undefined>("readonly", (store) => store.get(KEY));
        if (!cancelled && stored?.blob) replaceUrl(stored.blob, stored.name ?? "Custom wallpaper");
      } catch {
        /* no stored wallpaper, or storage unavailable: keep the scene */
      }
    })();
    return () => {
      cancelled = true;
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = null;
    };
  }, [replaceUrl]);

  const upload = useCallback(
    async (file: File) => {
      if (!ALLOWED_TYPES.includes(file.type)) {
        notify?.("Unsupported image type. Use PNG, JPEG, WebP or GIF.", "warn");
        return;
      }
      if (file.size > MAX_BYTES) {
        notify?.("Wallpaper is too large. Use an image under 25 MB.", "warn");
        return;
      }
      try {
        const record: StoredWallpaper = { blob: file, name: file.name, type: file.type, updatedAt: Date.now() };
        await withStore("readwrite", (store) => store.put(record, KEY));
        replaceUrl(file, file.name);
        notify?.("Custom wallpaper applied.", "ok");
      } catch (err) {
        notify?.(
          `Could not store the wallpaper locally: ${err instanceof Error ? err.message : String(err)}`,
          "bad",
        );
      }
    },
    [notify, replaceUrl],
  );

  const remove = useCallback(async () => {
    try {
      await withStore("readwrite", (store) => store.delete(KEY));
    } catch (err) {
      notify?.(
        `Could not remove the stored wallpaper: ${err instanceof Error ? err.message : String(err)}`,
        "warn",
      );
      return;
    }
    replaceUrl(null, null);
    notify?.("Custom wallpaper removed.", "info");
  }, [notify, replaceUrl]);

  const value = useMemo<WallpaperValue>(
    () => ({ url, name, dim: Math.min(75, Math.max(0, ui.wallpaperDim ?? 35)), upload, remove }),
    [url, name, ui.wallpaperDim, upload, remove],
  );

  return <WallpaperContext.Provider value={value}>{children}</WallpaperContext.Provider>;
}

export function useWallpaper(): WallpaperValue {
  return useContext(WallpaperContext);
}
