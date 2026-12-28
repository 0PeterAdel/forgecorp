import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { AudioLines, House, LayoutDashboard, ListTodo, X } from "lucide-react";
import {
  approveCard,
  compileBoardroomSprint,
  compileMeeting,
  controlTask,
  createTask,
  createThread,
  deleteThread,
  getApproval,
  getApprovals,
  getBoardroomParticipants,
  getBoardroomSettings,
  getFleet,
  getModels,
  getPlaybooks,
  getRoles,
  getSettings,
  getTasks,
  getTelemetry,
  getThread,
  getVoiceStack,
  listThreads,
  patchBoardroomSettings,
  patchThread,
  prunePlaybookRule,
  rejectCard,
  saveRolesConfig,
  saveSettings,
  sendChat,
} from "./api";
import type {
  ApprovalCard,
  BackendSettings,
  BoardroomCoordinatorInfo,
  BoardroomDecision,
  BoardroomParticipant,
  BoardroomSettings,
  Channel,
  DrawerTab,
  FeedEntry,
  FleetInfo,
  Mode,
  ModelsResponse,
  PersonaInfo,
  PlaybooksResponse,
  RoleInfo,
  SettingsResponse,
  TaskItem,
  Telemetry,
  ThreadFull,
  ThreadMessage,
  ThreadSummary,
  ViewKey,
  VoiceStackResponse,
} from "./types";
import { nowStamp, titleFromText, uid } from "./lib/format";
import { HomeCanvas } from "./components/HomeCanvas";
import { Composer } from "./components/Composer";
import { Conversation } from "./components/Conversation";
import { BoardroomStage } from "./components/BoardroomStage";
import { BoardView } from "./components/BoardView";
import { WorktreesView } from "./components/WorktreesView";
import { ProvidersView } from "./components/ProvidersView";
import { IntegrationsView } from "./components/IntegrationsView";
import { EmployeesView } from "./components/EmployeesView";
import { TopTabs } from "./components/TopTabs";
import { LeftRail } from "./components/LeftRail";
import { RightDrawer } from "./components/RightDrawer";
import { CenterScene } from "./components/CenterScene";
import { WallpaperProvider } from "./lib/wallpaper";
import { BoardroomVoiceEngine } from "./components/boardroom/voiceEngine";

interface Toast {
  id: string;
  text: string;
  tone: "ok" | "warn" | "bad" | "info";
}

const DEFAULT_BACKEND_SETTINGS: BackendSettings = {
  auto_launch: false,
  default_mode: "direct",
  default_role: "all",
  workspace_label: "Local Workspace",
};

function decodeB64(input: string): Uint8Array<ArrayBuffer> {
  const binary = atob(input);
  const buffer = new ArrayBuffer(binary.length);
  const bytes = new Uint8Array(buffer);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

function pcm16ToWav(pcm: Uint8Array<ArrayBuffer>, sampleRate: number): Blob {
  const buffer = new ArrayBuffer(44 + pcm.length);
  const view = new DataView(buffer);
  const write = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
  };
  write(0, "RIFF");
  view.setUint32(4, 36 + pcm.length, true);
  write(8, "WAVE");
  write(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  write(36, "data");
  view.setUint32(40, pcm.length, true);
  new Uint8Array(buffer, 44).set(pcm);
  return new Blob([buffer], { type: "audio/wav" });
}

function toSummary(thread: ThreadFull | ThreadSummary): ThreadSummary {
  const full = thread as ThreadFull;
  return {
    id: thread.id,
    title: thread.title,
    kind: thread.kind,
    mode: thread.mode,
    role: thread.role,
    created_at: thread.created_at,
    updated_at: thread.updated_at,
    message_count: Array.isArray(full.messages) ? full.messages.length : thread.message_count,
  };
}

const SAVED_CHANNEL_KEY = "forgecorp.channel.v1";

/** True when two polled snapshots match, ignoring volatile server timestamps. */
function sameSnapshot(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  try {
    const clean = (value: unknown) =>
      JSON.stringify(value, (key, v) => (key === "timestamp" ? undefined : v));
    return clean(a) === clean(b);
  } catch {
    return false;
  }
}

export default function App() {
  const [view, setViewState] = useState<ViewKey>("home");
  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ThreadMessage[]>([]);
  const [roles, setRoles] = useState<RoleInfo[]>([]);
  const [models, setModels] = useState<ModelsResponse | null>(null);
  const [selectedChannel, setSelectedChannelState] = useState<Channel | null>(null);
  const [mode, setModeState] = useState<Mode>("direct");
  const [targetRole, setTargetRoleState] = useState("all");
  const [detail, setDetailState] = useState<"concise" | "detailed">("concise");
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);
  const [fleet, setFleet] = useState<FleetInfo | null>(null);
  const [fleetLoading, setFleetLoading] = useState(false);
  const [playbooks, setPlaybooks] = useState<PlaybooksResponse | null>(null);
  const [settings, setSettings] = useState<BackendSettings>(DEFAULT_BACKEND_SETTINGS);
  const [settingsInfo, setSettingsInfo] = useState<SettingsResponse | null>(null);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [approvals, setApprovals] = useState<ApprovalCard[]>([]);
  const [feed, setFeed] = useState<FeedEntry[]>([]);
  const [connected, setConnected] = useState({ events: false, boardroom: false });
  const [personas, setPersonas] = useState<PersonaInfo[]>([]);
  const [boardroomParticipants, setBoardroomParticipants] = useState<BoardroomParticipant[]>([]);
  const [boardroomCoordinator, setBoardroomCoordinator] = useState<BoardroomCoordinatorInfo | null>(null);
  const [boardroomDecisions, setBoardroomDecisions] = useState<BoardroomDecision[]>([]);
  const [boardroomSettings, setBoardroomSettings] = useState<BoardroomSettings | null>(null);
  const [boardroomMode, setBoardroomMode] = useState("floor-control");
  const [voiceStack, setVoiceStack] = useState<VoiceStackResponse | null>(null);
  const [speaking, setSpeaking] = useState<string | null>(null);
  const [captionText, setCaptionText] = useState("");
  const [ttsMuted, setTtsMuted] = useState(false);
  const [sttLang, setSttLang] = useState("en-US");
  const [compilingSprint, setCompilingSprint] = useState(false);
  const [sending, setSending] = useState(false);
  const [recording, setRecording] = useState(false);
  const [endingMeeting, setEndingMeeting] = useState(false);
  const [meetingNote, setMeetingNote] = useState<string | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(() => (typeof window !== "undefined" ? window.innerWidth > 1180 : true));
  const [drawerTab, setDrawerTab] = useState<DrawerTab>("overview");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [isMobile, setIsMobile] = useState(() => (typeof window !== "undefined" ? window.innerWidth <= 1180 : false));
  const [prefill, setPrefill] = useState<{ text: string; seq: number; append?: boolean } | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);

  const messagesRef = useRef<ThreadMessage[]>([]);
  const activeThreadIdRef = useRef<string | null>(null);
  const threadsRef = useRef<ThreadSummary[]>([]);
  const viewRef = useRef<ViewKey>("home");
  const modeRef = useRef<Mode>("direct");
  const targetRoleRef = useRef("all");
  const detailRef = useRef<"concise" | "detailed">("concise");
  const selectedChannelRef = useRef<Channel | null>(null);
  const closingRef = useRef(false);
  const eventsWsRef = useRef<WebSocket | null>(null);
  const boardroomWsRef = useRef<WebSocket | null>(null);
  const eventsReconnectRef = useRef<number | null>(null);
  const boardroomReconnectRef = useRef<number | null>(null);
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const audioQueueRef = useRef<Array<{ blob: Blob; persona: string }>>([]);
  const audioElRef = useRef<HTMLAudioElement | null>(null);
  const playingRef = useRef(false);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const recordingRef = useRef(false);
  const sendingRef = useRef(false);
  const ttsMutedRef = useRef(false);
  const voiceEngineRef = useRef<BoardroomVoiceEngine | null>(null);
  const handleSendRef = useRef<(text: string, attachment?: { name: string; text: string }) => Promise<void>>(async () => undefined);

  const setView = (next: ViewKey) => {
    viewRef.current = next;
    setViewState(next);
  };
  const setMode = (next: Mode) => {
    modeRef.current = next;
    setModeState(next);
  };
  const setTargetRole = (next: string) => {
    targetRoleRef.current = next;
    setTargetRoleState(next);
  };
  const setDetail = (next: "concise" | "detailed") => {
    detailRef.current = next;
    setDetailState(next);
  };
  const setSelectedChannel = (next: Channel | null) => {
    selectedChannelRef.current = next;
    setSelectedChannelState(next);
    if (next) {
      try {
        localStorage.setItem(SAVED_CHANNEL_KEY, JSON.stringify(next));
      } catch {
        /* storage may be blocked */
      }
    }
  };

  function toast(text: string, tone: Toast["tone"] = "info") {
    const id = uid("toast");
    setToasts((prev) => [...prev.slice(-3), { id, text, tone }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 4200);
  }

  function pushFeed(entry: Omit<FeedEntry, "id" | "ts"> & { ts?: string }) {
    setFeed((prev) => [
      ...prev.slice(-160),
      { id: uid("feed"), ts: entry.ts ?? nowStamp(), tone: entry.tone, text: entry.text },
    ]);
  }

  /* ------------------------------------------------------------ data loads */
  async function refreshTelemetry() {
    try {
      const data = await getTelemetry();
      setTelemetry((prev) => (prev && sameSnapshot(prev, data) ? prev : data));
    } catch {
      /* keep last snapshot */
    }
  }

  async function refreshFleet(force = true) {
    setFleetLoading(true);
    try {
      const data = await getFleet(force);
      setFleet((prev) => (prev && sameSnapshot(prev, data) ? prev : data));
      if (force) void refreshTelemetry();
    } catch (err) {
      toast(`Fleet refresh failed: ${err instanceof Error ? err.message : String(err)}`, "warn");
    } finally {
      setFleetLoading(false);
    }
  }

  async function refreshPlaybooks() {
    try {
      setPlaybooks(await getPlaybooks());
    } catch {
      /* keep last */
    }
  }

  async function refreshBoard() {
    try {
      const [taskData, approvalData] = await Promise.all([getTasks(), getApprovals()]);
      const nextTasks = taskData.tasks ?? [];
      const nextApprovals = approvalData.cards ?? [];
      setTasks((prev) => (sameSnapshot(prev, nextTasks) ? prev : nextTasks));
      setApprovals((prev) => (sameSnapshot(prev, nextApprovals) ? prev : nextApprovals));
    } catch {
      /* keep last */
    }
  }

  async function loadRoles() {
    try {
      const data = await getRoles();
      setRoles(data.roles ?? []);
    } catch {
      /* config may be absent */
    }
  }

  async function loadModels(force = false) {
    try {
      const data = await getModels(force);
      setModels(data);
      if (!selectedChannelRef.current && data.channels?.length) {
        setSelectedChannel(data.default_channel ?? data.channels[0]);
      }
    } catch (err) {
      toast(`Model list failed: ${err instanceof Error ? err.message : String(err)}`, "warn");
    }
  }

  async function loadSettings() {
    try {
      const data = await getSettings();
      setSettingsInfo(data);
      setSettings(data.settings);
    } catch {
      /* defaults remain */
    }
  }

  /* -------------------------------------------------------------- messages */
  function commitMessages(threadId: string, next: ThreadMessage[], title?: string) {
    messagesRef.current = next;
    setMessages(next);
    const payload: { messages: ThreadMessage[]; title?: string } = { messages: next };
    if (title) {
      payload.title = title;
      const updated = threadsRef.current
        .map((thread) => (thread.id === threadId ? { ...thread, title, updated_at: new Date().toISOString() } : thread))
        .sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1));
      threadsRef.current = updated;
      setThreads(updated);
    } else {
      const updated = threadsRef.current
        .map((thread) => (thread.id === threadId ? { ...thread, updated_at: new Date().toISOString() } : thread))
        .sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1));
      threadsRef.current = updated;
      setThreads(updated);
    }
    void patchThread(threadId, payload).catch(() => undefined);
  }

  function updateActiveMessages(updater: (prev: ThreadMessage[]) => ThreadMessage[]) {
    const threadId = activeThreadIdRef.current;
    if (!threadId) return;
    const next = updater(messagesRef.current);
    if (next === messagesRef.current) return;
    commitMessages(threadId, next);
  }

  function clearPendingReply(reason?: string) {
    updateActiveMessages((prev) =>
      prev.map((item) =>
        item.pending
          ? {
              ...item,
              pending: false,
              text: reason ?? item.text,
              error: reason ? undefined : item.error,
            }
          : item,
      ),
    );
    sendingRef.current = false;
    setSending(false);
  }

  /* --------------------------------------------------------------- threads */
  function resetThreadState() {
    activeThreadIdRef.current = null;
    setActiveThreadId(null);
    messagesRef.current = [];
    setMessages([]);
    setMeetingNote(null);
    setView("home");
    setMode("direct");
  }

  async function openThread(id: string) {
    try {
      const thread = await getThread(id);
      activeThreadIdRef.current = thread.id;
      setActiveThreadId(thread.id);
      let msgs = thread.messages ?? [];
      if (msgs.some((item) => item.card)) {
        try {
          const { cards } = await getApprovals();
          const byId = new Map(cards.map((card) => [card.card_id, card]));
          msgs = msgs.map((item) => {
            if (!item.card) return item;
            const fresh = byId.get(item.card.card_id);
            return fresh ? { ...item, card: fresh } : item;
          });
        } catch {
          /* keep stored cards */
        }
      }
      messagesRef.current = msgs;
      setMessages(msgs);
      const isBoardroom = thread.kind === "boardroom";
      const nextMode: Mode = isBoardroom ? "boardroom" : (["direct", "sprint", "boardroom"].includes(thread.mode) ? (thread.mode as Mode) : "direct");
      setMode(nextMode);
      setTargetRole(thread.role || "all");
      setMeetingNote(null);
      setView(isBoardroom ? "boardroom" : "home");
    } catch (err) {
      toast(`Could not open thread: ${err instanceof Error ? err.message : String(err)}`, "warn");
      resetThreadState();
    }
  }

  async function newThread(kind: "chat" | "boardroom" = "chat", nextMode?: Mode, role?: string): Promise<ThreadFull | null> {
    try {
      const resolvedMode = nextMode ?? (kind === "boardroom" ? "boardroom" : "direct");
      const resolvedRole = role ?? (kind === "boardroom" ? "all" : targetRoleRef.current);
      const thread = await createThread({
        title: kind === "boardroom" ? "Boardroom meeting" : "New thread",
        kind,
        mode: resolvedMode,
        role: resolvedRole,
      });
      const summary = toSummary(thread);
      const next = [summary, ...threadsRef.current.filter((item) => item.id !== thread.id)];
      threadsRef.current = next;
      setThreads(next);
      activeThreadIdRef.current = thread.id;
      setActiveThreadId(thread.id);
      messagesRef.current = [];
      setMessages([]);
      setMeetingNote(null);
      setMode(resolvedMode);
      setView(kind === "boardroom" ? "boardroom" : "home");
      if (kind === "boardroom") {
        const ws = boardroomWsRef.current;
        if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "reset" }));
      }
      return thread;
    } catch (err) {
      toast(`Could not create thread: ${err instanceof Error ? err.message : String(err)}`, "bad");
      return null;
    }
  }

  async function ensureThread(kind: "chat" | "boardroom", effectiveMode: Mode): Promise<boolean> {
    const existingId = activeThreadIdRef.current;
    if (existingId) {
      const current = threadsRef.current.find((item) => item.id === existingId);
      if (current && current.kind !== kind) {
        try {
          await patchThread(existingId, { kind, mode: effectiveMode, role: targetRoleRef.current });
          const next = threadsRef.current.map((item) => (item.id === existingId ? { ...item, kind, mode: effectiveMode, role: targetRoleRef.current } : item));
          threadsRef.current = next;
          setThreads(next);
        } catch {
          /* keep current kind */
        }
      }
      return true;
    }
    const thread = await newThread(kind, effectiveMode, targetRoleRef.current);
    if (!thread) return false;
    setView(kind === "boardroom" ? "boardroom" : "home");
    return true;
  }

  async function closeThread(id: string) {
    try {
      await deleteThread(id);
    } catch {
      /* already gone */
    }
    const remaining = threadsRef.current.filter((item) => item.id !== id);
    threadsRef.current = remaining;
    setThreads(remaining);
    if (activeThreadIdRef.current === id) {
      if (remaining.length) {
        await openThread(remaining[0].id);
      } else {
        resetThreadState();
      }
    }
  }

  function openHome() {
    const active = threadsRef.current.find((item) => item.id === activeThreadIdRef.current);
    if (active && active.kind !== "boardroom") {
      setView("home");
      return;
    }
    const latestChat = threadsRef.current.find((item) => item.kind !== "boardroom");
    if (latestChat) {
      void openThread(latestChat.id);
    } else {
      void newThread("chat", "direct");
    }
  }

  function openBoardroom() {
    const active = threadsRef.current.find((item) => item.id === activeThreadIdRef.current);
    if (active && active.kind === "boardroom") {
      setMode("boardroom");
      setView("boardroom");
      return;
    }
    const existing = threadsRef.current.find((item) => item.kind === "boardroom");
    if (existing) {
      void openThread(existing.id);
    } else {
      void newThread("boardroom", "boardroom");
    }
  }

  /* --------------------------------------------------------------- sending */
  function buildPrompt(text: string, attachment?: { name: string; text: string }): string {
    let prompt = text;
    if (detailRef.current === "concise") prompt = `Be concise. ${prompt}`;
    if (targetRoleRef.current !== "all") {
      const role = roles.find((item) => item.name === targetRoleRef.current);
      if (role) {
        const pattern = new RegExp(`@?${role.name}\\b`, "i");
        if (!pattern.test(prompt)) prompt = `${role.display_name} ${prompt}`;
      }
    }
    if (attachment) {
      prompt += `\n\nAttached file "${attachment.name}":\n${attachment.text.slice(0, 8000)}`;
    }
    return prompt;
  }

  async function handleSend(rawText: string, attachment?: { name: string; text: string }) {
    const text = rawText.trim();
    if (!text || sendingRef.current) return;
    const effectiveMode = modeRef.current;
    const kind: "chat" | "boardroom" = effectiveMode === "boardroom" ? "boardroom" : "chat";
    if (effectiveMode === "boardroom") setView("boardroom");
    const ready = await ensureThread(kind, effectiveMode);
    if (!ready) return;
    const threadId = activeThreadIdRef.current;
    if (!threadId) return;

    const prev = messagesRef.current;
    const first = prev.length === 0;
    const title = first ? titleFromText(text) : undefined;
    const human: ThreadMessage = {
      id: uid("h"),
      role: "human",
      text,
      ts: nowStamp(),
      ...(attachment ? { attachment: attachment.name } : {}),
    };
    const next = [...prev, human];
    const history = prev
      .filter((item) => !item.card && !item.pending && item.role !== "system")
      .slice(-8)
      .map((item) => ({ role: item.role === "assistant" ? "assistant" : "user", text: item.text }));
    const prompt = buildPrompt(text, attachment);
    const pendingId = uid("p");
    const speaker = targetRoleRef.current === "all" ? "cto" : targetRoleRef.current;
    sendingRef.current = true;
    setSending(true);

    if (effectiveMode === "boardroom") {
      const ws = boardroomWsRef.current;
      if (!ws || ws.readyState !== WebSocket.OPEN) {
        commitMessages(threadId, next, title);
        sendingRef.current = false;
        setSending(false);
        toast("Boardroom socket is not connected yet. Retry in a moment.", "warn");
        return;
      }
      const pendingMsg: ThreadMessage = {
        id: pendingId,
        role: "assistant",
        persona: speaker,
        text: "Routing through the floor coordinator…",
        ts: nowStamp(),
        pending: true,
        events: [`floor coordinator · target ${speaker}`],
      };
      commitMessages(threadId, [...next, pendingMsg], title);
      ws.send(JSON.stringify({ type: "text", text: prompt }));
      return;
    }

    const pendingMsg: ThreadMessage = {
      id: pendingId,
      role: "assistant",
      persona: speaker,
      text: effectiveMode === "sprint" ? "Compiling a sprint contract from your request…" : "Thinking on the selected channel…",
      ts: nowStamp(),
      pending: true,
    };
    commitMessages(threadId, [...next, pendingMsg], title);

    try {
      if (effectiveMode === "sprint") {
        const response = await compileMeeting({
          transcript: `Human: ${prompt}`,
          title: titleFromText(text),
        });
        const cardMsg: ThreadMessage = {
          id: uid("card"),
          role: "assistant",
          persona: "cto",
          text: "",
          ts: nowStamp(),
          card: response.card,
        };
        updateActiveMessages((list) => list.filter((item) => item.id !== pendingId).concat(cardMsg));
        toast(
          response.auto_launched
            ? `Auto-launched sprint with ${response.tasks.length} tasks.`
            : `Sprint compiled with ${response.card.plan?.tasks?.length ?? 0} tasks. Approve it to launch.`,
          "ok",
        );
        void refreshBoard();
        void refreshTelemetry();
        void refreshPlaybooks();
      } else {
        const roleName = targetRoleRef.current === "all" ? "cto" : targetRoleRef.current;
        const channel = selectedChannelRef.current;
        const response = await sendChat({
          text: prompt,
          role: roleName,
          model: channel?.model,
          harness: channel?.harness,
          history,
        });
        updateActiveMessages((list) =>
          list.map((item) =>
            item.id === pendingId
              ? {
                  id: pendingId,
                  role: "assistant",
                  persona: response.reply.persona,
                  text: response.reply.text,
                  ts: nowStamp(),
                  source: response.source,
                  model: response.model ?? channel?.model ?? undefined,
                  harness: response.harness ?? channel?.harness ?? undefined,
                  latency_ms: response.latency_ms,
                  error: response.error,
                }
              : item,
          ),
        );
        void refreshTelemetry();
        void refreshBoard();
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      updateActiveMessages((list) =>
        list.map((item) =>
          item.id === pendingId
            ? {
                id: pendingId,
                role: "assistant",
                persona: speaker,
                text: "The request failed before a reply arrived.",
                ts: nowStamp(),
                error: message,
              }
            : item,
        ),
      );
      toast(message, "bad");
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  }
  handleSendRef.current = handleSend;

  /* ------------------------------------------------------------- approvals */
  async function handleApprove(cardId: string) {
    try {
      const result = await approveCard(cardId, "human");
      let fresh: ApprovalCard | null = null;
      try {
        fresh = await getApproval(cardId);
      } catch {
        /* keep previous card */
      }
      if (fresh) {
        setApprovals((prev) => prev.map((card) => (card.card_id === cardId ? fresh as ApprovalCard : card)));
        updateActiveMessages((list) =>
          list.map((item) => (item.card?.card_id === cardId ? { ...item, card: fresh as ApprovalCard } : item)),
        );
      }
      toast(result.launched ? `Approved · launched ${result.tasks.length} tasks` : `Approved · ${result.tasks?.length ?? 0} tasks queued`, "ok");
      void refreshBoard();
      void refreshTelemetry();
    } catch (err) {
      toast(`Approval failed: ${err instanceof Error ? err.message : String(err)}`, "bad");
      throw err;
    }
  }

  async function handleReject(cardId: string) {
    try {
      await rejectCard(cardId, "human");
      let fresh: ApprovalCard | null = null;
      try {
        fresh = await getApproval(cardId);
      } catch {
        /* keep previous */
      }
      if (fresh) {
        setApprovals((prev) => prev.map((card) => (card.card_id === cardId ? fresh as ApprovalCard : card)));
        updateActiveMessages((list) =>
          list.map((item) => (item.card?.card_id === cardId ? { ...item, card: fresh as ApprovalCard } : item)),
        );
      }
      toast("Sprint contract rejected.", "info");
      void refreshBoard();
    } catch (err) {
      toast(`Reject failed: ${err instanceof Error ? err.message : String(err)}`, "bad");
      throw err;
    }
  }

  async function handleCreateTask(payload: Record<string, unknown>) {
    await createTask(payload);
    toast(`Task ${String(payload.id ?? "")} created.`, "ok");
    await refreshBoard();
    void refreshTelemetry();
  }

  async function handleControlTask(taskId: string, action: "pause" | "retry" | "cancel") {
    try {
      await controlTask(taskId, action);
      toast(`${taskId}: ${action} applied.`, "ok");
      await refreshBoard();
      void refreshTelemetry();
    } catch (err) {
      toast(`${taskId}: ${err instanceof Error ? err.message : String(err)}`, "warn");
      throw err;
    }
  }

  async function handlePruneRule(role: string, ruleId: number) {
    try {
      await prunePlaybookRule(role, ruleId);
      toast(`Rule ${ruleId} pruned from @${role} playbook.`, "ok");
      await refreshPlaybooks();
    } catch (err) {
      toast(`Prune failed: ${err instanceof Error ? err.message : String(err)}`, "warn");
    }
  }

  async function handleSaveRoles(updates: Record<string, { preferred_harness?: string; preferred_tier?: string; model?: string }>) {
    if (Object.keys(updates).length === 0) return;
    const result = await saveRolesConfig(updates);
    setRoles(result.roles);
    toast("Roles saved to config/roles.yaml.", "ok");
    void loadModels(false);
  }

  async function handleSaveSettings(patch: Partial<BackendSettings>) {
    const result = await saveSettings(patch);
    setSettings(result.settings);
    setSettingsInfo((prev) => (prev ? { ...prev, settings: result.settings } : prev));
    toast("Settings saved.", "ok");
  }

  function toggleAutoLaunch() {
    const next = !settings.auto_launch;
    setSettings((prev) => ({ ...prev, auto_launch: next }));
    void saveSettings({ auto_launch: next })
      .then((result) => setSettings(result.settings))
      .catch((err) => {
        setSettings((prev) => ({ ...prev, auto_launch: !next }));
        toast(`Could not update launch mode: ${err instanceof Error ? err.message : String(err)}`, "warn");
      });
  }

  /* ----------------------------------------------------------- WS: events */
  function connectEvents() {
    if (eventsWsRef.current && eventsWsRef.current.readyState <= 1) return;
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${scheme}://${window.location.host}/ws/events`);
    eventsWsRef.current = ws;
    ws.onopen = () => {
      setConnected((prev) => ({ ...prev, events: true }));
      pushFeed({ tone: "ok", text: "websocket /ws/events connected" });
    };
    ws.onclose = () => {
      eventsWsRef.current = null;
      setConnected((prev) => ({ ...prev, events: false }));
      if (closingRef.current) return;
      if (eventsReconnectRef.current) window.clearTimeout(eventsReconnectRef.current);
      eventsReconnectRef.current = window.setTimeout(connectEvents, 2500);
    };
    ws.onerror = () => {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    };
    ws.onmessage = (event) => {
      let data: Record<string, unknown>;
      try {
        data = JSON.parse(event.data as string) as Record<string, unknown>;
      } catch {
        return;
      }
      if (data.type === "hello") {
        const board = (data.board ?? {}) as { tasks_total?: number };
        pushFeed({ tone: "info", text: `connected · ${board.tasks_total ?? 0} tasks · v${String(data.version ?? "")}` });
        void refreshBoard();
        void refreshTelemetry();
      } else if (data.type === "audit") {
        const action = String(data.action ?? "");
        const tone: FeedEntry["tone"] = /fail|needs_human|rejected|error|cooldown/.test(action)
          ? "warn"
          : /done|approved|success/.test(action)
            ? "ok"
            : "info";
        pushFeed({ tone, text: `${action} ${String(data.target ?? "")}`.trim() });
        if (/^(task\.|meeting\.|approval\.|ace\.)/.test(action)) {
          void refreshBoard();
          void refreshTelemetry();
        }
        if (/^ace\./.test(action)) void refreshPlaybooks();
      } else if (data.type === "approval_card" || data.type === "task.created" || data.type === "task.status") {
        void refreshBoard();
        void refreshTelemetry();
      } else if (data.type === "meeting.approved" || data.type === "meeting.rejected") {
        void refreshBoard();
        void refreshTelemetry();
      }
    };
  }

  /* -------------------------------------------------------- audio playback */
  function playNextAudio() {
    if (playingRef.current) return;
    const next = audioQueueRef.current.shift();
    if (!next) {
      setSpeaking(null);
      return;
    }
    playingRef.current = true;
    setSpeaking(next.persona);
    const url = URL.createObjectURL(next.blob);
    const audio = new Audio(url);
    audioElRef.current = audio;
    const finish = () => {
      URL.revokeObjectURL(url);
      audioElRef.current = null;
      playingRef.current = false;
      playNextAudio();
    };
    audio.onended = finish;
    audio.onerror = finish;
    void audio.play().catch(finish);
  }

  function enqueueAudio(payload: Record<string, unknown>) {
    if (typeof payload.audio !== "string" || !payload.audio) return;
    try {
      const mime = String(payload.mime ?? "");
      const bytes = decodeB64(payload.audio);
      const blob = mime.includes("wav")
        ? new Blob([bytes], { type: "audio/wav" })
        : pcm16ToWav(bytes, Number(payload.sample_rate) || 24000);
      audioQueueRef.current.push({ blob, persona: String(payload.persona ?? "cto") });
      playNextAudio();
    } catch (err) {
      toast(`Audio playback failed: ${err instanceof Error ? err.message : String(err)}`, "warn");
    }
  }

  function stopAudioPlayback() {
    audioQueueRef.current = [];
    playingRef.current = false;
    if (audioElRef.current) {
      audioElRef.current.pause();
      audioElRef.current = null;
    }
    voiceEngineRef.current?.interrupt();
    setSpeaking(null);
    setCaptionText("");
  }

  async function refreshBoardroomParticipants() {
    try {
      const data = await getBoardroomParticipants();
      setBoardroomParticipants((prev) => (sameSnapshot(prev, data.participants) ? prev : data.participants));
      setBoardroomCoordinator((prev) => (sameSnapshot(prev, data.coordinator) ? prev : data.coordinator));
      if (data.decisions?.length) {
        setBoardroomDecisions((prev) => (sameSnapshot(prev, data.decisions) ? prev : data.decisions));
      }
    } catch {
      /* keep last snapshot */
    }
  }

  async function loadBoardroomSettings() {
    try {
      const data = await getBoardroomSettings();
      setBoardroomSettings(data.settings);
      if (data.settings.stt_language) setSttLang(data.settings.stt_language);
      const muted = data.settings.tts_enabled === false;
      setTtsMuted(muted);
      ttsMutedRef.current = muted;
      voiceEngineRef.current?.setMuted(muted);
    } catch {
      /* defaults remain */
    }
  }

  /* ------------------------------------------------------- WS: boardroom */
  function connectBoardroom() {
    if (boardroomWsRef.current && boardroomWsRef.current.readyState <= 1) return;
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${scheme}://${window.location.host}/ws/boardroom`);
    boardroomWsRef.current = ws;
    ws.onopen = () => {
      setConnected((prev) => ({ ...prev, boardroom: true }));
    };
    ws.onclose = () => {
      boardroomWsRef.current = null;
      setConnected((prev) => ({ ...prev, boardroom: false }));
      if (closingRef.current) return;
      if (boardroomReconnectRef.current) window.clearTimeout(boardroomReconnectRef.current);
      boardroomReconnectRef.current = window.setTimeout(connectBoardroom, 2500);
    };
    ws.onerror = () => {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    };
    ws.onmessage = (event) => {
      let data: Record<string, unknown>;
      try {
        data = JSON.parse(event.data as string) as Record<string, unknown>;
      } catch {
        return;
      }
      if (data.type === "boardroom.hello") {
        setPersonas((data.personas as PersonaInfo[]) ?? []);
        if (Array.isArray(data.participants)) {
          setBoardroomParticipants(data.participants as BoardroomParticipant[]);
        }
        if (Array.isArray(data.decisions)) {
          setBoardroomDecisions(data.decisions as BoardroomDecision[]);
        }
        setBoardroomMode(String(data.mode ?? "floor-control"));
        setConnected((prev) => ({ ...prev, boardroom: true }));
      } else if (data.type === "boardroom.event") {
        const kind = String(data.kind ?? "");
        const info = (data.data ?? {}) as Record<string, unknown>;
        if (kind === "ingress.transcript") {
          return;
        }
        if (kind === "participant.state") {
          const persona = String(info.persona ?? "");
          const nextState = String(info.status ?? "idle");
          if (persona) {
            setBoardroomParticipants((prev) =>
              prev.map((item) =>
                item.name === persona ? { ...item, status: nextState, muted: Boolean(info.muted ?? item.muted) } : item,
              ),
            );
          }
          return;
        }
        if (kind === "boardroom.decision") {
          const dec = info.decision as BoardroomDecision | undefined;
          if (dec?.id) {
            setBoardroomDecisions((prev) =>
              prev.some((item) => item.id === dec.id || item.title.toLowerCase() === dec.title.toLowerCase())
                ? prev
                : [...prev, dec],
            );
          }
          return;
        }
        if (kind === "coordinator.replies") {
          const names = (info.personas as string[] | undefined) ?? [];
          const routedVia = String(info.routed_via ?? "coordinator");
          if (names.length) {
            setBoardroomParticipants((prev) =>
              prev.map((item) =>
                names.includes(item.name) ? { ...item, routed_via: routedVia } : item,
              ),
            );
            updateActiveMessages((list) =>
              list.map((item) =>
                item.pending
                  ? {
                      ...item,
                      routed_via: routedVia,
                      events: [...(item.events ?? []), `${routedVia} → ${names.join(", ")}`],
                    }
                  : item,
              ),
            );
          }
          return;
        }
        if (kind === "tts.start") {
          const persona = String(info.persona ?? "cto");
          const text = String(info.text ?? "").trim();
          const routedVia = String(info.routed_via ?? "");
          const provSlug = String(info.provider_slug ?? "");
          const modelId = String(info.model_id ?? "");
          const latencyMs = Number(info.latency_ms ?? 0);
          if (!text) return;
          if (provSlug || modelId || latencyMs > 0) {
            setBoardroomParticipants((prev) =>
              prev.map((item) =>
                item.name === persona
                  ? {
                      ...item,
                      status: info.muted ? "muted" : "speaking",
                      provider_slug: provSlug || item.provider_slug,
                      model_id: modelId || item.model_id,
                      latency_ms: latencyMs > 0 ? latencyMs : item.latency_ms,
                      routed_via: routedVia || item.routed_via,
                    }
                  : item,
              ),
            );
          }
          updateActiveMessages((list) => {
            const index = [...list].reverse().findIndex((item) => item.pending);
            if (index !== -1) {
              const realIndex = list.length - 1 - index;
              return list.map((item, idx) =>
                idx === realIndex
                  ? {
                      ...item,
                      pending: false,
                      persona,
                      text,
                      ts: nowStamp(),
                      source: routedVia === "direct_mention" ? "direct_mention" : "router",
                      routed_via: routedVia || undefined,
                      provider_slug: provSlug || undefined,
                      model: modelId || undefined,
                      latency_ms: latencyMs > 0 ? latencyMs : undefined,
                      events: [...(item.events ?? []), `tts.start · ${persona}`],
                    }
                  : item,
              );
            }
            return [
              ...list,
              {
                id: uid("r"),
                role: "assistant" as const,
                persona,
                text,
                ts: nowStamp(),
                source: routedVia === "direct_mention" ? "direct_mention" : "router",
                routed_via: routedVia || undefined,
                provider_slug: provSlug || undefined,
                model: modelId || undefined,
                latency_ms: latencyMs > 0 ? latencyMs : undefined,
                events: [`tts.start · ${persona}`],
              },
            ];
          });
          sendingRef.current = false;
          setSending(false);
          setSpeaking(persona);
          setCaptionText(text.slice(0, 180));
          if (!ttsMutedRef.current && !info.muted) {
            voiceEngineRef.current?.speak(persona, text);
          }
          return;
        }
        if (kind === "tts.end") {
          setSpeaking(null);
          return;
        }
        if (kind === "room.reset") {
          setBoardroomDecisions([]);
          setCaptionText("");
          return;
        }
        if (kind === "tts.error") {
          pushFeed({ tone: "warn", text: `tts: ${String(info.error ?? "unavailable")}` });
          return;
        }
        if (kind === "barge_in" || kind === "state.idle") {
          setSpeaking(null);
          if (sendingRef.current) {
            const stillPending = messagesRef.current.some((item) => item.pending);
            if (stillPending) {
              clearPendingReply("No reply was returned for that turn.");
            } else {
              sendingRef.current = false;
              setSending(false);
            }
          }
          return;
        }
        if (kind === "gemini.turn_complete") {
          setSpeaking(null);
          return;
        }
        return;
      } else if (data.type === "boardroom.transcript") {
        const speaker = String(data.speaker ?? "cto");
        const text = String(data.text ?? "").trim();
        if (!text) return;
        const human = speaker === "human";
        updateActiveMessages((list) => [
          ...list,
          {
            id: uid("t"),
            role: human ? "human" : "assistant",
            persona: human ? undefined : speaker,
            text,
            ts: nowStamp(),
          },
        ]);
      } else if (data.type === "tts.audio") {
        enqueueAudio(data);
      } else if (data.type === "boardroom.sprint") {
        const card = data.card as ApprovalCard | undefined;
        setEndingMeeting(false);
        if (!card) return;
        const taskCount = card.plan?.tasks?.length ?? 0;
        updateActiveMessages((list) => [
          ...list.filter((item) => !item.pending),
          {
            id: uid("card"),
            role: "assistant",
            persona: "cto",
            text: "",
            ts: nowStamp(),
            card,
          },
        ]);
        sendingRef.current = false;
        setSending(false);
        setMeetingNote(
          data.auto_launched
            ? `Sprint ${card.card_id} auto-launched with ${taskCount} tasks.`
            : `Sprint ${card.card_id} compiled with ${taskCount} tasks. Approve the card below to launch.`,
        );
        toast(data.auto_launched ? "Sprint auto-launched." : "Sprint contract compiled.", "ok");
        void refreshBoard();
        void refreshTelemetry();
        void refreshPlaybooks();
      } else if (data.type === "boardroom.error") {
        const error = String(data.error ?? "Boardroom error");
        setMeetingNote(error);
        setEndingMeeting(false);
        if (sendingRef.current) clearPendingReply(error);
        toast(error, "bad");
      }
    };
  }

  /* ------------------------------------------------------- voice recording */
  async function toggleRecording() {
    if (recordingRef.current) {
      if (recorderRef.current) {
        try {
          recorderRef.current.stop();
        } catch {
          /* ignore */
        }
      } else {
        voiceEngineRef.current?.stopListening();
      }
      return;
    }
    // Instant barge-in before opening the mic.
    stopAudioPlayback();
    const ws = boardroomWsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "barge_in" }));

    // Prefer instant Web Speech API STT when available in the Boardroom.
    const engine = voiceEngineRef.current;
    if (viewRef.current === "boardroom" && engine?.supportsSpeechRecognition()) {
      const started = engine.startListening(
        sttLang,
        (interim) => setCaptionText(interim),
        (finalText) => {
          setCaptionText(finalText);
          void handleSendRef.current(finalText);
        },
        (msg) => toast(msg, "warn"),
      );
      if (started) return;
    }

    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      toast("This browser does not support microphone recording. Type your message instead.", "warn");
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      toast("Microphone permission denied. Type your message instead.", "warn");
      return;
    }
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"].find((item) =>
      MediaRecorder.isTypeSupported(item),
    );
    const recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    const chunks: Blob[] = [];
    recorderRef.current = recorder;
    mediaStreamRef.current = stream;
    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) chunks.push(event.data);
    };
    recorder.onstop = async () => {
      mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
      recorderRef.current = null;
      recordingRef.current = false;
      setRecording(false);
      const blob = new Blob(chunks, { type: mime?.split(";")[0] ?? "audio/webm" });
      if (blob.size < 300) return;
      try {
        const response = await fetch("/api/voice/transcribe", {
          method: "POST",
          headers: { "Content-Type": mime?.split(";")[0] ?? "audio/webm" },
          body: blob,
        });
        if (!response.ok) {
          let detail = `HTTP ${response.status}`;
          try {
            const body = await response.json();
            if (typeof body?.detail === "string") detail = body.detail;
          } catch {
            /* ignore */
          }
          throw new Error(detail);
        }
        const result = (await response.json()) as { text?: string };
        const text = (result.text ?? "").trim();
        if (!text) {
          toast("No speech detected.", "info");
          return;
        }
        await handleSendRef.current(text);
      } catch (err) {
        toast(`Voice transcription: ${err instanceof Error ? err.message : String(err)}`, "warn");
      }
    };
    recorder.start();
    recordingRef.current = true;
    setRecording(true);
    toast("Recording… tap the microphone again to transcribe and send.", "info");
  }

  /* ---------------------------------------------------------- boardroom UI */
  function toggleTts() {
    const next = !ttsMutedRef.current;
    ttsMutedRef.current = next;
    setTtsMuted(next);
    voiceEngineRef.current?.setMuted(next);
    void patchBoardroomSettings({ tts_enabled: !next }).then((r) => setBoardroomSettings(r.settings)).catch(() => undefined);
  }

  function toggleSttLang() {
    const next = sttLang.startsWith("ar") ? "en-US" : "ar-EG";
    setSttLang(next);
    void patchBoardroomSettings({ stt_language: next }).then((r) => setBoardroomSettings(r.settings)).catch(() => undefined);
    toast(next.startsWith("ar") ? "Voice recognition set to Arabic (ar-EG)." : "Voice recognition set to English (en-US).", "info");
  }

  async function handleUpdateCoordinator(provider: string) {
    try {
      const res = await patchBoardroomSettings({ floor_coordinator_provider: provider });
      setBoardroomSettings(res.settings);
      toast(provider ? `Floor coordinator pinned to ${provider}.` : "Floor coordinator set to Auto Fast-Lane.", "ok");
    } catch (err) {
      toast(`Coordinator update failed: ${err instanceof Error ? err.message : String(err)}`, "warn");
    }
  }

  async function handleCompileSprintFromBoardroom() {
    if (compilingSprint) return;
    setCompilingSprint(true);
    try {
      const res = await compileBoardroomSprint({
        messages: messagesRef.current,
        decisions: boardroomDecisions,
      });
      if (res.decisions?.length) setBoardroomDecisions(res.decisions);
      updateActiveMessages((list) => [
        ...list.filter((item) => !item.pending),
        {
          id: uid("card"),
          role: "assistant",
          persona: "cto",
          text: "",
          ts: nowStamp(),
          card: res.card,
        },
      ]);
      toast(
        res.auto_launched
          ? `Sprint ${res.card.card_id} auto-launched (${res.tasks.length} tasks).`
          : `Sprint ${res.card.card_id} compiled (${res.card.plan?.tasks?.length ?? 0} tasks).`,
        "ok",
      );
      void refreshBoard();
      void refreshTelemetry();
    } catch (err) {
      toast(err instanceof Error ? err.message : String(err), "warn");
    } finally {
      setCompilingSprint(false);
    }
  }

  function interrupt() {
    stopAudioPlayback();
    const ws = boardroomWsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "barge_in" }));
    voiceEngineRef.current?.stopListening();
    if (recordingRef.current && recorderRef.current) {
      try {
        recorderRef.current.stop();
      } catch {
        /* ignore */
      }
    }
  }

  function endMeeting() {
    if (!activeThreadIdRef.current) {
      toast("Start a boardroom thread and speak or type first.", "warn");
      return;
    }
    const ws = boardroomWsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      toast("Boardroom socket is not connected yet.", "warn");
      return;
    }
    setEndingMeeting(true);
    setMeetingNote("Compiling a sprint contract from this boardroom transcript…");
    ws.send(JSON.stringify({ type: "end_meeting" }));
  }

  function mentionRole(name: string) {
    setTargetRole(name);
    setPrefill({ text: `@${name} `, seq: Date.now(), append: true });
  }

  function toggleMuteParticipant(name: string, muted: boolean) {
    setBoardroomParticipants((prev) =>
      prev.map((item) =>
        item.name === name ? { ...item, muted, status: muted ? "muted" : "idle" } : item,
      ),
    );
    const ws = boardroomWsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: muted ? "mute_participant" : "unmute_participant", persona: name }));
    }
  }

  /* ----------------------------------------------------------- quick action */
  function quickAction(key: "standup" | "feature" | "diffs" | "fleet") {
    if (key === "diffs") {
      setView("worktrees");
      return;
    }
    if (key === "fleet") {
      setDrawerTab("tokens");
      setDrawerOpen(true);
      void refreshFleet(true);
      return;
    }
    if (key === "standup") {
      if (messagesRef.current.length > 0 || viewRef.current !== "boardroom") {
        void newThread("boardroom", "boardroom").then(() => {
          setPrefill({ text: "CTO run a quick daily standup for the active sprint.", seq: Date.now() });
        });
      } else {
        setMode("boardroom");
        setView("boardroom");
        setPrefill({ text: "CTO run a quick daily standup for the active sprint.", seq: Date.now() });
      }
      return;
    }
    if (messagesRef.current.length > 0 || viewRef.current !== "home") {
      void newThread("chat", "sprint").then(() => {
        setPrefill({
          text: "CTO design the feature. Backend build the API. Frontend build the UI. QA test everything.",
          seq: Date.now(),
        });
      });
    } else {
      setMode("sprint");
      setPrefill({
        text: "CTO design the feature. Backend build the API. Frontend build the UI. QA test everything.",
        seq: Date.now(),
      });
    }
  }

  /* --------------------------------------------------------------- effects */
  useEffect(() => {
    closingRef.current = false;
    const engine = new BoardroomVoiceEngine({
      onSpeakState: (persona, caption) => {
        setSpeaking(persona);
        if (caption) setCaptionText(caption);
      },
      onListeningChange: (isListening) => {
        recordingRef.current = isListening;
        setRecording(isListening);
      },
    });
    voiceEngineRef.current = engine;
    try {
      const saved = localStorage.getItem(SAVED_CHANNEL_KEY);
      if (saved) {
        const parsed = JSON.parse(saved) as Channel;
        if (parsed && typeof parsed.model === "string") {
          selectedChannelRef.current = parsed;
          setSelectedChannelState(parsed);
        }
      }
    } catch {
      /* ignore stored channel */
    }

    void (async () => {
      await Promise.allSettled([
        loadRoles(),
        loadModels(false),
        loadSettings(),
        refreshBoard(),
        refreshTelemetry(),
        refreshFleet(false),
        refreshPlaybooks(),
        refreshBoardroomParticipants(),
        loadBoardroomSettings(),
        getVoiceStack().then((data) => {
          setVoiceStack(data);
          if (data.personas?.length) setPersonas((prev) => (prev.length ? prev : data.personas));
        }),
      ]);
      try {
        const data = await listThreads();
        const list = data.threads ?? [];
        threadsRef.current = list;
        setThreads(list);
        if (list.length) await openThread(list[0].id);
      } catch {
        /* start in the empty home state */
      }
    })();

    connectEvents();
    connectBoardroom();
    const telemetryTimer = window.setInterval(() => {
      void refreshTelemetry();
    }, 8000);
    const onResize = () => {
      setIsMobile(window.innerWidth <= 1180);
      if (window.innerWidth <= 768) setDrawerOpen(false);
      else setMobileNavOpen(false);
    };
    window.addEventListener("resize", onResize);
    return () => {
      closingRef.current = true;
      window.clearInterval(telemetryTimer);
      window.removeEventListener("resize", onResize);
      if (eventsReconnectRef.current) window.clearTimeout(eventsReconnectRef.current);
      if (boardroomReconnectRef.current) window.clearTimeout(boardroomReconnectRef.current);
      eventsWsRef.current?.close();
      boardroomWsRef.current?.close();
      mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
      voiceEngineRef.current?.destroy();
      stopAudioPlayback();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Changing panels must not inherit an RTL scroll offset or a previous transcript position.
  useLayoutEffect(() => {
    canvasRef.current?.scrollTo({ left: 0, top: 0, behavior: "instant" });
  }, [view]);

  useEffect(() => {
    if (view !== "home") return;
    const el = canvasRef.current;
    if (!el) return;
    const last = messages[messages.length - 1];
    if (!last) return;
    if (last.role === "human" || last.pending || last.card) {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    }
  }, [messages, view]);

  const workspaceLabel = settings.workspace_label || "Local Workspace";
  const workspacePath = settingsInfo?.workspace ?? "";
  const profile = settingsInfo?.profile ?? telemetry?.profile ?? "minimal-vps";
  const activeThread = threads.find((item) => item.id === activeThreadId);

  const composer = (
    <Composer
      workspaceLabel={workspaceLabel}
      workspacePath={workspacePath}
      mode={mode}
      onModeChange={setMode}
      targetRole={targetRole}
      onTargetRoleChange={setTargetRole}
      roles={roles}
      participants={boardroomParticipants}
      detail={detail}
      onDetailChange={setDetail}
      models={models}
      selectedChannel={selectedChannel}
      onSelectChannel={setSelectedChannel}
      autoLaunch={settings.auto_launch}
      onToggleAutoLaunch={toggleAutoLaunch}
      sending={sending}
      onSend={(text, attachment) => void handleSend(text, attachment)}
      recording={recording}
      onToggleMic={() => void toggleRecording()}
      prefill={prefill}
      inputRef={inputRef}
    />
  );

  const isEmptyHome = view === "home" && messages.length === 0;

  return (
    <WallpaperProvider notify={(text, tone) => toast(text, tone)}>
      <>
      <div className="app-shell">
        <div className="desktop-rail">
          <LeftRail
            view={view}
            profile={profile}
            onSelect={(next) => {
              if (next === "boardroom") openBoardroom();
              else if (next === "board") setView("board");
              else setView(next);
            }}
            onNewThread={() => void newThread("chat", "direct")}
            onOpenCustomize={() => { setDrawerTab("customize"); setDrawerOpen(true); }}
          />
        </div>

        <main className="glass center-panel">
          <CenterScene />
          <TopTabs
            threads={threads}
            activeThreadId={activeThreadId}
            onSelect={(id) => void openThread(id)}
            onNew={() => void newThread("chat", "direct")}
            onClose={(id) => void closeThread(id)}
            workspaceLabel={workspaceLabel}
            profile={profile}
            drawerOpen={drawerOpen}
            onToggleDrawer={() => setDrawerOpen((open) => !open)}
            onOpenMobileNav={() => setMobileNavOpen(true)}
          />

          <div className={`canvas-body ${isEmptyHome ? "is-home" : ""} ${view === "boardroom" ? "is-boardroom" : ""}`} ref={canvasRef}>
            {isEmptyHome ? (
              <HomeCanvas
                composer={composer}
                servicesOnline={telemetry?.services_online ?? 0}
                servicesTotal={telemetry?.services_total ?? 0}
                modelsCount={telemetry?.models_count ?? models?.models_count ?? 0}
                live={connected.events}
                onQuickAction={quickAction}
              />
            ) : (
              <motion.div
                key={`${view}-${activeThreadId ?? "draft"}`}
                className="view-anim"
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
              >
                {view === "home" && (
                  <>
                    {activeThread && (
                      <div className="thread-head">
                        <p className="eyebrow">{mode === "sprint" ? "Autonomous sprint" : "Direct chat"} · {activeThread.title}</p>
                      </div>
                    )}
                    <Conversation messages={messages} onApprove={handleApprove} onReject={handleReject} />
                  </>
                )}
                {view === "boardroom" && (
                  <BoardroomStage
                    personas={personas}
                    roles={roles}
                    participants={boardroomParticipants}
                    coordinator={boardroomCoordinator}
                    decisions={boardroomDecisions}
                    boardroomSettings={boardroomSettings}
                    messages={messages}
                    speaking={speaking}
                    captionText={captionText}
                    busy={sending}
                    activeRole={targetRole}
                    mode={voiceStack?.stack?.mode ?? boardroomMode}
                    ttsEngine={voiceStack?.tts_engine ?? "tts"}
                    ttsMuted={ttsMuted}
                    sttLang={sttLang}
                    recording={recording}
                    connected={connected.boardroom}
                    ending={endingMeeting}
                    compilingSprint={compilingSprint}
                    note={meetingNote}
                    prefill={prefill}
                    onSend={(text) => void handleSend(text)}
                    onToggleRecord={() => void toggleRecording()}
                    onToggleSttLang={toggleSttLang}
                    onToggleTts={toggleTts}
                    onInterrupt={interrupt}
                    onEndMeeting={endMeeting}
                    onCompileSprint={() => void handleCompileSprintFromBoardroom()}
                    onUpdateCoordinator={(prov) => void handleUpdateCoordinator(prov)}
                    onReset={() => void newThread("boardroom", "boardroom")}
                    onMentionRole={mentionRole}
                    onToggleMuteParticipant={toggleMuteParticipant}
                    onStarter={(prompt) => void handleSend(prompt)}
                  >
                    <Conversation
                      messages={messages}
                      onApprove={handleApprove}
                      onReject={handleReject}
                      highlightDecisions
                    />
                  </BoardroomStage>
                )}
                {view === "employees" && (
                  <EmployeesView onEmployeesChanged={() => void refreshBoardroomParticipants()} />
                )}
                {view === "board" && (
                  <BoardView
                    tasks={tasks}
                    approvals={approvals}
                    feed={feed}
                    connected={connected.events}
                    onApprove={handleApprove}
                    onReject={handleReject}
                    onCreateTask={handleCreateTask}
                    onControlTask={handleControlTask}
                    onRefresh={() => { void refreshBoard(); void refreshTelemetry(); }}
                    roles={roles}
                  />
                )}
                {view === "worktrees" && <WorktreesView />}
                {view === "providers" && <ProvidersView />}
                {view === "integrations" && <IntegrationsView />}
              </motion.div>
            )}
          </div>

          {view === "home" && !isEmptyHome && (
            <div className="composer-dock">{composer}</div>
          )}
        </main>

        <RightDrawer
          open={drawerOpen}
          tab={drawerTab}
          onTabChange={setDrawerTab}
          onClose={() => setDrawerOpen(false)}
          isMobile={isMobile}
          telemetry={telemetry}
          fleet={fleet}
          models={models}
          selectedChannel={selectedChannel}
          messages={messages}
          roles={roles}
          playbooks={playbooks}
          settings={settings}
          settingsInfo={settingsInfo}
          fleetLoading={fleetLoading}
          onRefreshFleet={() => void refreshFleet(true)}
          onRefreshPlaybooks={() => void refreshPlaybooks()}
          onPruneRule={handlePruneRule}
          onSaveRoles={handleSaveRoles}
          onSaveSettings={handleSaveSettings}
        />
      </div>

      {/* mobile drawer backdrop */}
      <AnimatePresence>
        {drawerOpen && isMobile && (
          <motion.button
            type="button"
            className="sheet-backdrop"
            aria-label="Close dashboard"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            onClick={() => setDrawerOpen(false)}
          />
        )}
      </AnimatePresence>

      {/* mobile navigation sheet */}
      <AnimatePresence>
        {mobileNavOpen && (
          <>
            <motion.button
              type="button"
              className="sheet-backdrop"
              aria-label="Close navigation"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.2 }}
              onClick={() => setMobileNavOpen(false)}
            />
            <motion.div
              className="mobile-nav-sheet"
              initial={{ x: document.documentElement.dir === "rtl" ? "104%" : "-104%" }}
              animate={{ x: 0 }}
              exit={{ x: document.documentElement.dir === "rtl" ? "104%" : "-104%" }}
              transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
            >
              <div className="mobile-sheet-inner glass-strong">
                <div className="mobile-sheet-head">
                  <span className="eyebrow">Navigate</span>
                  <button type="button" className="icon-btn" aria-label="Close navigation" onClick={() => setMobileNavOpen(false)}>
                    <X size={17} strokeWidth={2} />
                  </button>
                </div>
                <LeftRail
                  view={view}
                  profile={profile}
                  onSelect={(next) => {
                    if (next === "boardroom") openBoardroom();
                    else setView(next);
                  }}
                  onNewThread={() => void newThread("chat", "direct")}
                  onOpenCustomize={() => { setDrawerTab("customize"); setDrawerOpen(true); }}
                  onNavigate={() => setMobileNavOpen(false)}
                />
              </div>
            </motion.div>
          </>
        )}
      </AnimatePresence>

      <nav className="mobile-bottom-nav glass" aria-label="Primary mobile navigation">
        <button type="button" className={`bottom-btn ${view === "home" ? "active" : ""}`} onClick={openHome}>
          <House size={18} strokeWidth={1.9} />
          <span>Home</span>
        </button>
        <button type="button" className={`bottom-btn ${view === "boardroom" ? "active" : ""}`} onClick={openBoardroom}>
          <AudioLines size={18} strokeWidth={1.9} />
          <span>Meet</span>
        </button>
        <button type="button" className={`bottom-btn ${view === "board" ? "active" : ""}`} onClick={() => setView("board")}>
          <ListTodo size={18} strokeWidth={1.9} />
          <span>Board</span>
        </button>
        <button type="button" className="bottom-btn" onClick={() => { setDrawerTab("overview"); setDrawerOpen(true); }}>
          <LayoutDashboard size={18} strokeWidth={1.9} />
          <span>Dashboard</span>
        </button>
      </nav>

      <div className="toast-stack" aria-live="polite">
        <AnimatePresence>
          {toasts.map((item) => (
            <motion.div
              key={item.id}
              className={`glass-strong toast ${item.tone}`}
              initial={{ opacity: 0, y: 12, scale: 0.97 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 6, scale: 0.98, transition: { duration: 0.15 } }}
              transition={{ type: "spring", stiffness: 420, damping: 32 }}
            >
              {item.text}
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
      </>
    </WallpaperProvider>
  );
}

