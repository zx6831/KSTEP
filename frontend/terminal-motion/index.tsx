import { useUserReducedMotion as useReducedMotion } from "./preferences";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { createRoot } from "react-dom/client";
import { animate, AnimatePresence, motion, MotionConfig, useMotionValue, useSpring } from "motion/react";

import { E_OUT, E_P4, E_IN, SPRING, layoutSpring } from "./tokens";
import { MotionExtras } from "./components";
import { installEffects } from "./effects";

const titles = new WeakMap<HTMLElement, string>();
function reveal(title: HTMLElement) {
  const label = title.textContent?.trim();
  if (!label || label === "—" || title.querySelector("[data-motion-character]")) return;
  const repeat = titles.get(title) === label;
  titles.set(title, label); title.dataset.motionRevealedText = label;
  const content = document.createDocumentFragment();
  Array.from(label).forEach((character, index) => {
    const clip = document.createElement("span"); clip.className = "motion-character-clip";
    const glyph = document.createElement("span"); glyph.dataset.motionCharacter = "true";
    glyph.textContent = character; clip.append(glyph); content.append(clip);
    if (!repeat) animate(glyph, { y: ["115%", "0%"] }, { duration: .85, delay: .05 + index * .024, ease: E_P4 });
  });
  title.replaceChildren(content);
}

function ThemeIcon() {
  const icon = document.querySelector<HTMLElement>("#themeToggle .theme-icon, #themeToggle .theme-label");
  const [mount, setMount] = useState<HTMLElement>();
  const [theme, setTheme] = useState(document.documentElement.dataset.theme);
  const reduced = useReducedMotion();
  useEffect(() => {
    const button = icon?.closest("#themeToggle");
    if (!button) return;
    const slot = document.createElement("span");
    slot.className = "terminal-theme-glyph";
    slot.setAttribute("aria-hidden", "true");
    button.prepend(slot);
    button.classList.add("terminal-theme-enhanced");
    setMount(slot);
    const root = document.documentElement;
    const changes = new MutationObserver(() => setTheme(root.dataset.theme));
    changes.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    setTheme(root.dataset.theme);
    return () => {
      changes.disconnect();
      button.classList.remove("terminal-theme-enhanced");
      slot.remove();
    };
  }, [icon]);
  if (!mount) return null;
  return createPortal(reduced ? (theme === "dark" ? "☀" : "☾") : (
    <AnimatePresence initial={false} mode="wait">
      <motion.span key={theme} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -8 }} transition={{ duration: .3, ease: E_OUT }}>
        {theme === "dark" ? "☀" : "☾"}
      </motion.span>
    </AnimatePresence>
  ), mount);
}

function MotionLayer() {
  const reduced = !!useReducedMotion();
  const x = useMotionValue(0), y = useMotionValue(0);
  const springX = useSpring(x, SPRING), springY = useSpring(y, SPRING);
  useEffect(() => {
    let pressedBackdrop: HTMLDialogElement | undefined;
    const backdrop = (event: MouseEvent) => {
      const target = event.target;
      if (!(target instanceof HTMLDialogElement) || !target.open || !target.matches("#workbenchDialog, #remoteManager")) return;
      const rect = target.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right ||
          event.clientY < rect.top || event.clientY > rect.bottom) return target;
    };
    const down = (event: PointerEvent) => { pressedBackdrop = backdrop(event); };
    const click = (event: MouseEvent) => {
      const target = backdrop(event);
      if (target && target === pressedBackdrop) target.close();
      pressedBackdrop = undefined;
    };
    document.addEventListener("pointerdown", down);
    document.addEventListener("click", click);
    return () => {
      document.removeEventListener("pointerdown", down);
      document.removeEventListener("click", click);
    };
  }, []);
  useEffect(() => {
    if (reduced) return;
    let current: HTMLButtonElement | null = null;
    let resting: HTMLButtonElement | null = null;
    let frame = 0, pointer: PointerEvent | null = null;
    const magneticSelector = ".trade-actions button, .editor-actions .primary, .account-create-btn, [data-motion-primary]";
    const apply = () => {
      const target = current || resting;
      if (!target) return;
      target.style.setProperty("--magnetic-x", springX.get() + "px");
      target.style.setProperty("--magnetic-y", springY.get() + "px");
      if (!current && Math.abs(springX.get()) < .02 && Math.abs(springY.get()) < .02) {
        resting = null;
        target.style.removeProperty("--magnetic-x");
        target.style.removeProperty("--magnetic-y");
      }
    };
    const reset = () => {
      resting = current || resting;
      current = null;
      x.set(0);
      y.set(0);
    };
    function update() {
      frame = 0;
      if (!pointer) return;
      const target = pointer.target instanceof Element ? pointer.target.closest<HTMLButtonElement>(magneticSelector) : null;
      if (!target || target.disabled || !target.isConnected || pointer.buttons) {
        reset();
        return;
      }
      if (current !== target) {
        (current || resting)?.style.removeProperty("--magnetic-x");
        (current || resting)?.style.removeProperty("--magnetic-y");
        springX.jump(0);
        springY.jump(0);
        current = target;
        resting = null;
      }
      const rect = target.getBoundingClientRect();
      x.set(Math.max(-5, Math.min(5, (pointer.clientX - rect.left - rect.width / 2 + springX.get()) * .25)));
      y.set(Math.max(-3, Math.min(3, (pointer.clientY - rect.top - rect.height / 2 + springY.get()) * .30)));
    }
    const move = (event: PointerEvent) => {
      if (event.pointerType !== "mouse") return;
      if (!current && !(event.target instanceof Element && event.target.closest(magneticSelector))) {
        pointer = null;
        return;
      }
      pointer = event;
      if (!frame) frame = requestAnimationFrame(update);
    };
    const stop = () => {
      cancelAnimationFrame(frame);
      frame = 0;
      pointer = null;
      reset();
    };
    const detachX = springX.on("change", apply), detachY = springY.on("change", apply);
    document.addEventListener("pointermove", move, { passive: true });
    document.documentElement.addEventListener("pointerleave", stop);
    window.addEventListener("blur", stop);
    document.addEventListener("pointerdown", stop, true);
    return () => {
      stop();
      detachX();
      detachY();
      resting?.style.removeProperty("--magnetic-x");
      resting?.style.removeProperty("--magnetic-y");
      document.removeEventListener("pointermove", move);
      document.documentElement.removeEventListener("pointerleave", stop);
      window.removeEventListener("blur", stop);
      document.removeEventListener("pointerdown", stop, true);
    };
  }, [reduced, springX, springY, x, y]);

  useEffect(() => {
    if (reduced) return;
    const ordinaryTitle = document.querySelector<HTMLElement>("[data-motion-title], h1, .pair-id strong");
    const titleWatch = ordinaryTitle && new MutationObserver(() => reveal(ordinaryTitle));
    if (ordinaryTitle && titleWatch) {
      reveal(ordinaryTitle); titleWatch.observe(ordinaryTitle, { childList: true, characterData: true, subtree: true });
    }
    let calendarAnimation: ReturnType<typeof animate> | undefined;
    let outgoing: HTMLElement | undefined;
    let exitAnimation: ReturnType<typeof animate> | undefined;
    const monthExit = (event: Event) => {
      const days = document.getElementById("days");
      if (!days) return;
      const { direction } = (event as CustomEvent<{ direction: number }>).detail;
      exitAnimation?.stop();
      outgoing?.remove();
      const snapshot = days.cloneNode(true) as HTMLElement;
      snapshot.removeAttribute("id");
      snapshot.setAttribute("aria-hidden", "true");
      snapshot.inert = true;
      snapshot.classList.add("terminal-calendar-exit");
      Object.assign(snapshot.style, { left: days.offsetLeft + "px", top: days.offsetTop + "px", width: days.offsetWidth + "px" });
      days.after(snapshot);
      outgoing = snapshot;
      exitAnimation = animate(snapshot, { opacity: [1, 0], x: [0, -days.clientWidth * .06 * direction] },
        { duration: .2, ease: E_IN, onComplete: () => snapshot.remove() });
    };
    const month = (event: Event) => {
      const days = document.getElementById("days");
      if (!days) return;
      const { direction } = (event as CustomEvent<{ direction: number }>).detail;
      calendarAnimation?.complete();
      calendarAnimation = animate(days, { opacity: [0, 1], x: [days.clientWidth * .06 * direction, 0] },
        { duration: .45, ease: E_OUT });
    };
    const date = (event: Event) => {
      const { date } = (event as CustomEvent<{ date: string }>).detail;
      const number = document.querySelector('[data-date="' + CSS.escape(date) + '"] .day-number');
      if (number) animate(number, { scale: [.7, 1] }, layoutSpring);
    };
    document.addEventListener("terminal-motion:month", month);
    document.addEventListener("terminal-motion:month-exit", monthExit);
    document.addEventListener("terminal-motion:date", date);
    return () => {
      titleWatch?.disconnect();
      calendarAnimation?.complete();
      exitAnimation?.stop();
      outgoing?.remove();
      document.removeEventListener("terminal-motion:month", month);
      document.removeEventListener("terminal-motion:month-exit", monthExit);
      document.removeEventListener("terminal-motion:date", date);
    };
  }, [reduced]);
  useEffect(() => installEffects(reduced), [reduced]);
  return <><ThemeIcon /><MotionExtras /></>;
}

const root = document.createElement("div");
root.hidden = true;
root.dataset.motionRoot = "true";
root.setAttribute("aria-hidden", "true");
document.body.append(root);
createRoot(root).render(<MotionConfig reducedMotion="user" transition={{ duration: .3, ease: E_IN }}><MotionLayer /></MotionConfig>);
