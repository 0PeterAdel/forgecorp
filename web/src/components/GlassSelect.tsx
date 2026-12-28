import { useCallback, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import { Check, ChevronDown } from "lucide-react";

export interface GlassSelectOption {
  value: string;
  label: string;
  hint?: string;
}

interface Props {
  value: string;
  onChange: (value: string) => void;
  options: GlassSelectOption[];
  ariaLabel: string;
  variant?: "chip" | "input";
  minWidth?: number;
  maxHeight?: number;
  disabled?: boolean;
}

interface MenuPosition {
  left: number;
  top?: number;
  bottom?: number;
  width: number;
  maxHeight: number;
  up: boolean;
  rtl: boolean;
}

export function GlassSelect({
  value,
  onChange,
  options,
  ariaLabel,
  variant = "input",
  minWidth = 190,
  maxHeight = 280,
  disabled = false,
}: Props) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [pos, setPos] = useState<MenuPosition | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const baseId = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const listboxId = `glass-select-${baseId}`;

  const selectedLabel = options.find((option) => option.value === value)?.label ?? value;

  const updatePosition = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const rtl = getComputedStyle(trigger).direction === "rtl";
    const margin = 8;
    const gap = 6;
    const width = Math.min(Math.max(rect.width, minWidth), window.innerWidth - margin * 2);
    let left = rtl ? rect.right - width : rect.left;
    left = Math.max(margin, Math.min(left, window.innerWidth - width - margin));
    // A portal can escape a scrollable body, but must leave modal actions reachable.
    const modal = trigger.closest(".glass-modal");
    const header = modal?.querySelector(".glass-modal-head")?.getBoundingClientRect();
    const footer = modal?.querySelector(".glass-modal-foot")?.getBoundingClientRect();
    const floor = Math.min(window.innerHeight - margin, footer?.top ?? Infinity);
    const ceiling = Math.max(margin, header?.bottom ?? 0);
    const spaceBelow = floor - rect.bottom - gap;
    const spaceAbove = rect.top - ceiling - gap;
    const up = spaceBelow < Math.min(maxHeight, 200) && spaceAbove > spaceBelow;
    const available = Math.max(0, Math.min(maxHeight, up ? spaceAbove : spaceBelow));
    if (up) {
      setPos({ left, bottom: window.innerHeight - rect.top + gap, width, maxHeight: available, up, rtl });
    } else {
      setPos({ left, top: rect.bottom + gap, width, maxHeight: available, up, rtl });
    }
  }, [minWidth, maxHeight]);

  const openMenu = useCallback(() => {
    if (disabled) return;
    const current = options.findIndex((option) => option.value === value);
    setActiveIndex(current >= 0 ? current : 0);
    updatePosition();
    setOpen(true);
  }, [disabled, options, value, updatePosition]);

  const closeMenu = useCallback((refocus = false) => {
    setOpen(false);
    if (refocus) triggerRef.current?.focus();
  }, []);

  const choose = useCallback(
    (index: number) => {
      const option = options[index];
      if (option) onChange(option.value);
      closeMenu(true);
    },
    [options, onChange, closeMenu],
  );

  const move = useCallback(
    (delta: number) => {
      if (options.length === 0) return;
      setActiveIndex((prev) => (prev + delta + options.length) % options.length);
    },
    [options.length],
  );

  useEffect(() => {
    if (!open) return;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (triggerRef.current?.contains(target)) return;
      if (menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onScroll = (event: Event) => {
      if (menuRef.current?.contains(event.target as Node)) return;
      updatePosition();
    };
    const onResize = () => updatePosition();
    window.addEventListener("pointerdown", onDown, true);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("pointerdown", onDown, true);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
    };
  }, [open, updatePosition]);

  useEffect(() => {
    if (!open) return;
    const frame = window.requestAnimationFrame(() => {
      const node = menuRef.current?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`);
      node?.scrollIntoView({ block: "nearest" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [open, activeIndex]);

  const onKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    switch (event.key) {
      case "ArrowDown":
        event.preventDefault();
        if (open) move(1);
        else openMenu();
        break;
      case "ArrowUp":
        event.preventDefault();
        if (open) move(-1);
        else openMenu();
        break;
      case "Home":
        if (open) {
          event.preventDefault();
          setActiveIndex(0);
        }
        break;
      case "End":
        if (open) {
          event.preventDefault();
          setActiveIndex(Math.max(0, options.length - 1));
        }
        break;
      case "Enter":
        if (open) {
          event.preventDefault();
          choose(activeIndex);
        } else {
          event.preventDefault();
          openMenu();
        }
        break;
      case " ":
        if (open) {
          event.preventDefault();
          choose(activeIndex);
        }
        break;
      case "Escape":
        if (open) {
          event.preventDefault();
          event.stopPropagation();
          closeMenu(true);
        }
        break;
      case "Tab":
        if (open) setOpen(false);
        break;
      default:
        break;
    }
  };

  return (
    <div className={`glass-select ${variant} ${open ? "open" : ""}`}>
      <button
        ref={triggerRef}
        type="button"
        className="glass-select-trigger"
        role="combobox"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-activedescendant={open ? `${listboxId}-opt-${activeIndex}` : undefined}
        disabled={disabled}
        onClick={() => (open ? closeMenu() : openMenu())}
        onKeyDown={onKeyDown}
      >
        <span className="glass-select-value">{selectedLabel}</span>
        <ChevronDown size={12} strokeWidth={2} className={`chev glass-select-chev ${open ? "flip" : ""}`} aria-hidden="true" />
      </button>
      {typeof document !== "undefined" && createPortal(
        <AnimatePresence>
          {open && pos && (
            <motion.div
              ref={menuRef}
              id={listboxId}
              className="glass-strong glass-select-menu"
              role="listbox"
              aria-label={ariaLabel}
              dir={pos.rtl ? "rtl" : "ltr"}
              initial={{ opacity: 0, scale: 0.96, y: pos.up ? 6 : -6 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.97, y: pos.up ? 4 : -4, transition: { duration: 0.12 } }}
              transition={{ type: "spring", stiffness: 460, damping: 34 }}
              style={{
                left: pos.left,
                ...(pos.up ? { bottom: pos.bottom } : { top: pos.top }),
                width: pos.width,
                maxHeight: pos.maxHeight,
                transformOrigin: `${pos.up ? "bottom" : "top"} ${pos.rtl ? "right" : "left"}`,
              }}
            >
              {options.map((option, index) => {
                const selected = option.value === value;
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="option"
                    aria-selected={selected}
                    id={`${listboxId}-opt-${index}`}
                    data-index={index}
                    className={`glass-select-option ${index === activeIndex ? "active" : ""} ${selected ? "selected" : ""}`}
                    onMouseEnter={() => setActiveIndex(index)}
                    onClick={() => choose(index)}
                  >
                    <span className="glass-select-option-text">
                      <span className="glass-select-option-label">{option.label}</span>
                      {option.hint && <span className="glass-select-option-hint">{option.hint}</span>}
                    </span>
                    <Check size={13} strokeWidth={2.4} className="glass-select-check" aria-hidden="true" />
                  </button>
                );
              })}
              {options.length === 0 && <span className="glass-select-empty">No options</span>}
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </div>
  );
}
