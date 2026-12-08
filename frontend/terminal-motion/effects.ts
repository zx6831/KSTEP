import { animate } from "motion/react";
import { E_OUT, E_IN, E_P4, layoutSpring } from "./tokens";

export function installEffects(reduced: boolean) {
  const animations = new Map<ReturnType<typeof animate>, Element>(), disposers = new Map<HTMLElement, Set<() => void>>(), ghosts = new Set<HTMLElement>();
  const register = (element: HTMLElement, cleanup: () => void) => {
    if (!disposers.has(element)) disposers.set(element, new Set());
    disposers.get(element)!.add(cleanup);
    return () => { disposers.get(element)?.delete(cleanup); if (!disposers.get(element)?.size) disposers.delete(element); };
  };
  const initialized = new WeakSet<HTMLElement>(), entries = new WeakSet<Element>(), counters = new WeakMap<HTMLElement, { value: number; stop(): void }>();
  const run = (element: Element, values: Parameters<typeof animate>[1], options: object) => {
    const animation = animate(element, values as never, options); animations.set(animation,element);
    void animation.then(() => animations.delete(animation)); return animation;
  };
  function dialog(element: HTMLDialogElement) {
    if (element.matches(".motion-appearance")) return;
    let opened = element.open;
    const enter = () => {
      // Keep the native top-layer/backdrop stationary; fade only existing content.
      if (!reduced) [...element.children].forEach(child => run(child, { opacity: [.82, 1] }, { duration: .16, ease: E_OUT }));
      queueMicrotask(() => {
        if (!element.open) return;
        element.querySelector<HTMLElement>("input:not(:disabled):not([type=hidden]),select:not(:disabled),textarea:not(:disabled)")?.focus({ preventScroll: true });
      });
    };
    const observer = new MutationObserver(() => { if (element.open && !opened) enter(); opened = element.open; });
    observer.observe(element, { attributes: true, attributeFilter: ["open"] });
    if (element.open) enter();
    register(element, () => observer.disconnect());
  }
  function popup(element: HTMLElement, kind: "menu" | "toast" | "notification") {
    let visible = false, last = "", original: HTMLElement | null = null;
    const usesShowClass = kind === "toast" && !element.hidden && !(element.textContent || "").trim();
    const observe = () => {
      const content = (element.textContent || "").trim();
      const now = !element.hidden
        && getComputedStyle(element).display !== "none"
        && (kind !== "toast" || (content.length > 0 && (!usesShowClass || element.classList.contains("show"))));
      if (!now && kind === "toast" && element.style.opacity) {
        element.style.opacity = "";
      }
      if (now && (!visible || content !== last)) {
        if (!reduced) {
          run(element, { opacity: [.82, 1] }, { duration: .16, ease: E_OUT });
          if (kind !== "toast") [...element.querySelectorAll<HTMLElement>("button,[role=menuitem],[data-notification]")].forEach((item, index) =>
            run(item, { opacity: [0, 1], x: [kind === "notification" ? 10 : 8, 0] }, { duration: kind === "notification" ? .3 : .25, delay: kind === "notification" ? .04 + index * .04 : index * .03, ease: E_OUT }));
        }
        original = element.cloneNode(true) as HTMLElement;
        const box = element.getBoundingClientRect(); Object.assign(original.style, { position: "fixed", left: box.left + "px", top: box.top + "px", width: box.width + "px", height: box.height + "px" });
      } else if (!now && visible && original && !reduced) {
        // The live node is already hidden: preserve only a non-interactive exit image.
        original.removeAttribute("id"); original.hidden = false; original.inert = true; original.setAttribute("aria-hidden", "true");
        original.classList.add("motion-exit-ghost"); original.style.display = "block"; original.style.opacity = "1"; original.style.transform = "none";
        original.querySelectorAll("[id]").forEach(n => n.removeAttribute("id"));
        document.body.append(original); const copy = original; ghosts.add(copy);
        const a = run(copy, { opacity: [1, 0] }, { duration: .12, ease: E_IN });
        void a.then(() => { copy.remove(); ghosts.delete(copy); }); original = null;
      }
      visible = now; last = content;
    };
    const observer = new MutationObserver(observe); observer.observe(element, { attributes: true, childList: true, subtree: true, attributeFilter: ["hidden", "class"] });
    observe(); register(element, () => observer.disconnect());
  }
  function numeric(element: HTMLElement) {
    const label = (element.textContent || "").trim();
    if (/^\d{4}[-/]\d{1,2}[-/]\d{1,2}/.test(label)) return;
    const match = label.match(/^([+−-]?)([\d,]+(?:\.\d+)?)(.*)$/);
    if (!match) return;
    const value = Number((match[1] === "−" ? "-" : match[1]) + match[2].replaceAll(",", ""));
    const prior = counters.get(element); if (prior?.value === value) return;
    prior?.stop();
    if (reduced || !Number.isFinite(value)) { element.classList.remove("motion-counted"); return; }
    const color = element.classList.contains("motion-counted") ? element.style.getPropertyValue("--motion-number-color") : getComputedStyle(element).color;
    element.style.setProperty("--motion-number-color", color); element.classList.add("motion-counted");
    const digits = match[2].split(".")[1]?.length || 0;
    const control = animate(prior?.value || 0, value, { duration: 1.4, delay: prior ? 0 : .4, ease: E_OUT,
      onUpdate: current => { element.dataset.motionNumberDisplay = (match[1] === "+" && current >= 0 ? "+" : "") + current.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }) + match[3]; },
      onComplete: () => { element.classList.remove("motion-counted"); element.removeAttribute("data-motion-number-display"); } });
        let release = () => {};
    const stop = () => { control.stop(); element.classList.remove("motion-counted"); element.removeAttribute("data-motion-number-display"); release(); };
    counters.set(element, { value, stop }); release = register(element, stop);
    void control.then(release);
  }
  function enhance(node: HTMLElement) {
    if (node.matches("[data-motion-root],.motion-exit-ghost,.motion-page-exit") || node.closest(".motion-exit-ghost,.motion-page-exit")) return;
    if (!initialized.has(node)) {
      initialized.add(node);
      if (node.matches(".chart-tooltip")) {
        let showing = false;
        const observe = () => {
          const visible = getComputedStyle(node).display !== "none" && !node.hidden;
          if (visible && !showing && !reduced) run(node, { opacity: [0, 1], scale: [.8, 1] }, { ...layoutSpring, delay: .95 });
          showing = visible;
        };
        const tooltip = new MutationObserver(observe); tooltip.observe(node, { attributes: true, attributeFilter: ["style", "hidden"] });
        register(node, () => tooltip.disconnect()); observe();
      }
      if (node instanceof HTMLDialogElement) dialog(node);
      if (node.matches("#modeMenu,.month-menu,[data-motion-menu]")) popup(node, "menu");
      if (node.matches("#toast,.toast")) popup(node, "toast");
      if (node.matches("[data-notification-panel]")) popup(node, "notification");
      if (node.matches(".metric-card,.inventory-card,[data-motion-card]")) node.dataset.motionCard = "true";
    }
    // Only completed research/statistic numbers. Never animate prices, live P&L or order fields.
    if (node.matches(".metric-card .metric-value,[data-motion-number]:not([data-live])")) numeric(node);
    if (!entries.has(node) && !reduced && !node.closest("[hidden]") && node.getClientRects().length) {
      if (node.matches("[data-motion-enter],main [data-enter],.metric-card,.inventory-card,.page-head>p")) {
        entries.add(node);
        const index = [...node.parentElement!.children].indexOf(node);
        run(node, { opacity: [.82, 1] }, { duration: .16, delay: Math.min(index, 8) * .025, ease: E_OUT });
      }
      if (node.matches(".strategy-card,.account-choice,[data-motion-list-item]")) {
        entries.add(node); const index = [...node.parentElement!.children].indexOf(node);
        run(node, { opacity: [0, 1], x: [18, 0] }, { duration: .55, delay: .55 + index * .045, ease: E_OUT });
      }
      if (node.matches("[data-motion-bar]") && node.dataset.motionBarEnter !== "false") {
        entries.add(node); const index = [...node.parentElement!.querySelectorAll("[data-motion-bar]")].indexOf(node);
        run(node, { y: ["101%", "0%"], opacity: [0, 1] }, { duration: 1, delay: .55 + Math.min(index, 12) * .07, ease: E_OUT });
      }
    }
  }
  const selector = ".chart-tooltip,dialog,#modeMenu,#toast,.toast,.month-menu,[data-notification-panel],[data-motion-menu],.metric-card,.inventory-card,[data-motion-card],.metric-card .metric-value,[data-motion-number],[data-motion-enter],main [data-enter],.strategy-card,.account-choice,[data-motion-list-item],[data-motion-bar]";
  document.querySelectorAll<HTMLElement>(selector).forEach(enhance);
  let frame = 0; const pending = new Set<HTMLElement>();
  const flush = () => { frame = 0; pending.forEach(node => { enhance(node); node.querySelectorAll<HTMLElement>(selector).forEach(enhance); }); pending.clear(); };
  const ignoredTargets = ".motion-exit-ghost,.motion-page-exit,[data-motion-root],.book-list,.data-table,.symbol-table,#symbolList,svg,#candleChart,#miniChart,#orderForm,.account-block,#remoteInstances,.ohlc,.ticker";
  const changes = new MutationObserver(records => {
    let removed = false;
    for (const record of records) {
      if (record.target instanceof Element && record.target.closest(ignoredTargets)) continue;
      removed ||= record.removedNodes.length > 0;
      if (record.target instanceof HTMLElement && record.target.matches(".metric-value,[data-motion-number]")) pending.add(record.target);
      for (const node of record.addedNodes) if ((node instanceof HTMLElement || node instanceof SVGElement) && !node.closest(".motion-exit-ghost,.motion-page-exit,[data-motion-root],.book-list,.data-table") &&
        (node.matches(selector) || node.querySelector(selector))) pending.add(node as HTMLElement);
    }
    if (removed) {
      animations.forEach((node,animation) => { if (!node.isConnected) { animation.stop(); animations.delete(animation); } });
      disposers.forEach((cleanups,node) => { if (!node.isConnected) { [...cleanups].forEach(cleanup => cleanup()); disposers.delete(node); } });
    }
    if (pending.size && !frame) frame = requestAnimationFrame(flush);
  });
  changes.observe(document.body, { childList: true, subtree: true });
  const theming = new MutationObserver(() => document.querySelectorAll<HTMLElement>(".motion-counted").forEach(node => {
    node.classList.remove("motion-counted"); node.style.setProperty("--motion-number-color", getComputedStyle(node).color); node.classList.add("motion-counted");
  }));
  theming.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-accent"] });
  return () => { changes.disconnect(); theming.disconnect(); cancelAnimationFrame(frame); disposers.forEach(cleanups => [...cleanups].forEach(dispose => dispose())); disposers.clear(); animations.forEach((node,animation) => animation.complete()); animations.clear(); ghosts.forEach(node => node.remove()); };
}
