import { useUserReducedMotion as useReducedMotion } from "./preferences";
﻿import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, animate, motion } from "motion/react";
import { E_OUT, E_INOUT, layoutSpring } from "./tokens";


const groups = ".open-close,.close-sizing,.side-title[role=tablist],.bottom-tabs[role=tablist],.detail-tabs,.pnl-segment,.mode-switches,.topnav .navlinks";

export function SharedSelection({ group, index }: { group: HTMLElement; index: number }) {
  const reduced = useReducedMotion();
  const [box, setBox] = useState<{ left: number; top: number; width: number; height: number }>();
  const pill = group.matches(".open-close,.close-sizing,.pnl-segment,.mode-switches");
  useLayoutEffect(() => {
    group.dataset.motionSelection = pill ? "pill" : "line";
    let frame = 0;
    function update() {
      frame = 0;
      if (!group.isConnected || group.hidden || !group.offsetParent) return;
      const active = group.querySelector<HTMLElement>(":scope > button.active,:scope > [aria-selected=true],:scope > [aria-current=page]");
      if (!active) return;
      const width = active.offsetWidth;
      if (!width) return;
      const height = group.clientHeight;
      const next = { left: active.offsetLeft, top: pill ? 3 : height - 3,
        width: pill ? width : Math.min(width, 28), height: pill ? height - 6 : 3 };
      setBox(old => old && Object.keys(next).every(key => old[key as keyof typeof old] === next[key as keyof typeof next]) ? old : next);
    }
    const schedule = () => { if (!frame) frame = requestAnimationFrame(update); };
    const changes = new MutationObserver(schedule);
    changes.observe(group, { attributes: true, subtree: true, attributeFilter: ["class", "aria-selected", "aria-current"] });
    const size = new ResizeObserver(schedule); size.observe(group); schedule();
    return () => { changes.disconnect(); size.disconnect(); cancelAnimationFrame(frame); delete group.dataset.motionSelection; };
  }, [group, pill]);
  return box ? createPortal(<motion.i aria-hidden="true" className="terminal-motion-marker" layout={!reduced}
    layoutId={`terminal-selection-${index}`} style={box} transition={reduced ? { duration: 0 } : pill ? layoutSpring : { duration: .5, ease: E_INOUT }} />, group) : null;
}

const accents = { forest: ["Forest", "#1d7347"], ocean: ["Ocean", "#1f4fa8"], teal: ["Teal", "#0f766e"], ember: ["Ember", "#b1491d"] } as const;
type Accent = keyof typeof accents;
function applyAccent(accent: Accent) {
  const root = document.documentElement; root.dataset.accent = accent;
  root.style.setProperty("--accent", accents[accent][1]);
  root.style.setProperty("--nav-accent", "var(--accent)");
  root.style.setProperty("--motion-accent-soft", "color-mix(in srgb, var(--accent) 13%, var(--bg))");
  root.style.setProperty("--motion-accent-ink", "color-mix(in srgb, var(--accent) 82%, var(--ink))");
}
function theme(value: string) {
  const remote = (window as unknown as { PaperRemote?: { setTheme(value: string): void } }).PaperRemote;
  if (remote) remote.setTheme(value);
  else { document.documentElement.dataset.theme = value; localStorage.setItem("paperTheme", value); }
}
function radioKeys(event: React.KeyboardEvent, selector: string) {
  if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
  const nodes = [...event.currentTarget.querySelectorAll<HTMLButtonElement>(selector)];
  const index = nodes.indexOf(document.activeElement as HTMLButtonElement);
  const next = event.key === "Home" ? 0 : event.key === "End" ? nodes.length - 1 :
    (index + (["ArrowRight", "ArrowDown"].includes(event.key) ? 1 : -1) + nodes.length) % nodes.length;
  event.preventDefault(); nodes[next]?.focus(); nodes[next]?.click();
}
function Appearance({ close, opener }: { close(): void; opener: HTMLElement }) {
  const ref = useRef<HTMLDialogElement>(null), timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const reduced = useReducedMotion();
  const [selectedTheme, setTheme] = useState(document.documentElement.dataset.theme || "light");
  const [accent, setAccent] = useState<Accent>((document.documentElement.dataset.accent as Accent) || "teal");
  const [saved, setSaved] = useState(false), [error, setError] = useState("");
  useLayoutEffect(() => {
    ref.current?.showModal();
    ref.current?.querySelector<HTMLButtonElement>("[aria-checked=true]")?.focus();
    return () => { clearTimeout(timer.current); ref.current?.close(); queueMicrotask(() => { if (opener.isConnected) opener.focus({ preventScroll: true }); }); };
  }, [opener]);
  const save = () => {
    try {
      localStorage.setItem("terminalAccent", accent); localStorage.setItem("paperTheme", selectedTheme);
      setError(""); setSaved(true); clearTimeout(timer.current); timer.current = setTimeout(() => setSaved(false), 1600);
    } catch { setError("无法保存外观设置，请检查浏览器存储权限。"); }
  };
  return createPortal(<dialog ref={ref} className="motion-appearance" aria-labelledby="motion-appearance-title"
    onClose={close} onCancel={event => { event.preventDefault(); close(); }}
    onClick={event => { const box = event.currentTarget.getBoundingClientRect(); if (event.target === event.currentTarget &&
      (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom)) close(); }}>
    <motion.div className="motion-appearance-content" initial={reduced ? false : { opacity: .82 }} animate={{ opacity: 1 }}
      exit={{ opacity: .82, transition: { duration: reduced ? 0 : .12 } }} transition={{ duration: reduced ? 0 : .16, ease: E_OUT }}>
    <header><h2 id="motion-appearance-title">外观</h2><button type="button" className="motion-round" aria-label="关闭外观设置" onClick={close}>×</button></header>
    <p>选择明暗模式与界面强调色。</p>
    <div role="radiogroup" aria-label="明暗模式" className="motion-theme-choices" onKeyDown={event => radioKeys(event, "[role=radio]")}>
      {[["light", "☀", "日间"], ["dark", "☾", "夜间"]].map(([value, icon, label]) => <button type="button" role="radio"
        key={value} aria-checked={selectedTheme === value} tabIndex={selectedTheme === value ? 0 : -1}
        onClick={() => { theme(value); setTheme(value); setSaved(false); }}><span aria-hidden="true">{icon}</span>{label}</button>)}
    </div>
    <h3>强调色</h3><div role="radiogroup" aria-label="强调色" className="motion-accent-choices" onKeyDown={event => radioKeys(event, "[role=radio]")}>
      {(Object.keys(accents) as Accent[]).map(value => <button type="button" role="radio" key={value}
        aria-checked={accent === value} tabIndex={accent === value ? 0 : -1}
        onClick={() => { applyAccent(value); setAccent(value); setSaved(false); }}>
        <i aria-hidden="true" style={{ background: accents[value][1] }} />{accents[value][0]}{accent === value && <span aria-hidden="true">✓</span>}</button>)}
    </div>
    <p className="motion-preference-note">动效遵循系统的“减少动态效果”设置。</p><p role="status" className="motion-error">{error}</p>
    <motion.button type="button" className="motion-primary appearance-save" data-motion-primary aria-label={saved ? "已保存" : "保存外观"}
      onClick={save} whileTap={reduced ? undefined : { scale: .97 }}>
      <AnimatePresence initial={false} mode="wait"><motion.span key={String(saved)} initial={{ opacity: reduced ? 1 : 0, y: reduced ? 0 : 14 }}
        animate={{ opacity: 1, y: 0 }} exit={{ opacity: reduced ? 1 : 0, y: reduced ? 0 : -14 }} transition={{ duration: reduced ? 0 : .3, ease: E_OUT }}>
        {saved ? "✓ 已保存" : "保存外观"}</motion.span></AnimatePresence>
    </motion.button>
    </motion.div>
  </dialog>, document.body);
}

function Gauge({ host }: { host: HTMLElement }) {
  const reduced = !!useReducedMotion();
  const [value, setValue] = useState(0), [label, setLabel] = useState("");
  const [display, setDisplay] = useState(0); const previous = useRef(0), first = useRef(true);
  useEffect(() => {
    const update = () => {
      const number = Number(host.dataset.value);
      if (!Number.isFinite(number)) return;
      const actual = Math.max(0, Math.min(100, number)); setValue(actual); setLabel(host.dataset.status || "");
      host.setAttribute("role", "progressbar"); host.setAttribute("aria-valuemin", "0"); host.setAttribute("aria-valuemax", "100");
      host.setAttribute("aria-valuenow", String(actual)); host.setAttribute("aria-label", host.dataset.status || `触发进度 ${actual.toFixed(1)}%`);
    };
    const observer = new MutationObserver(update); observer.observe(host, { attributes: true, attributeFilter: ["data-value", "data-status"] }); update();
    return () => observer.disconnect();
  }, [host]);
  useEffect(() => {
    if (reduced) { setDisplay(value); previous.current = value; return; }
    const control = animate(previous.current, value, { duration: 1.4, delay: first.current ? .4 : 0, ease: E_OUT,
      onUpdate: setDisplay }); first.current = false; previous.current = value;
    return () => control.stop();
  }, [value, reduced]);
  return createPortal(<div className="motion-gauge" aria-hidden="true"><svg viewBox="0 0 44 44">
    <circle className="gauge-track" cx="22" cy="22" r="18" fill="none" strokeWidth="3" />
    <motion.circle className="gauge-value" cx="22" cy="22" r="18" fill="none" strokeWidth="3" strokeLinecap="round"
      style={{ rotate: -90, transformOrigin: "22px 22px" }} initial={reduced ? false : { pathLength: 0 }}
      animate={{ pathLength: value / 100 }} transition={{ duration: reduced ? 0 : 1.3, ease: E_OUT }} />
  </svg><span>{label || `${display.toFixed(1)}%`}</span></div>, host);
}

export function MotionExtras() {
  const reduced = !!useReducedMotion();
  const [gauges, setGauges] = useState<HTMLElement[]>([]);
  const [found, setFound] = useState<HTMLElement[]>([]), [appearance, setAppearance] = useState<HTMLElement | null>(null);
  useEffect(() => {
    let scheduled = 0;
    const scan = () => {
      scheduled = 0; const next = [...document.querySelectorAll<HTMLElement>(groups)];
      const nextGauges = [...document.querySelectorAll<HTMLElement>("[data-motion-gauge]")];
      setGauges(old => old.length === nextGauges.length && old.every((node,index) => node === nextGauges[index]) ? old : nextGauges);
      setFound(old => old.length === next.length && old.every((node, index) => node === next[index]) ? old : next);
    };
    const ignoredTargets = "svg,.book-list,.data-table,.symbol-table,#symbolList,#candleChart,#miniChart,#orderForm,.account-block,#remoteInstances,.ohlc,.ticker,[data-motion-root]";
    const observer = new MutationObserver(changes => {
      if (changes.some(change => !(change.target instanceof Element && change.target.closest(ignoredTargets)) &&
        [...change.addedNodes,...change.removedNodes].some(node => node instanceof HTMLElement &&
        !node.closest("svg,.book-list,.data-table,[data-motion-root]") && (node.matches("dialog,[role=tablist],[data-motion-gauge]") || node.querySelector("dialog,[role=tablist],[data-motion-gauge]"))))) {
        if (!scheduled) scheduled = requestAnimationFrame(scan);
      }
    });
    observer.observe(document.body, { childList: true, subtree: true }); scan();
    document.documentElement.dataset.motionReady = "1";
    document.documentElement.dataset.motionSurface = document.querySelector(".app") ? "workbench" : "document";
    try { const accent = localStorage.getItem("terminalAccent"); if (accent && accent in accents) applyAccent(accent as Accent); } catch { /* Private storage can be unavailable. */ }
    const anchor = document.getElementById("themeToggle") || document.getElementById("appMenu");
    const button = document.createElement("button"); button.type = "button"; button.id = "motionAppearance";
    button.className = "motion-round motion-appearance-trigger"; button.setAttribute("aria-label", "外观设置"); button.title = "外观设置"; button.textContent = "⚙";
    anchor?.after(button);
    const open = () => setAppearance(button); button.addEventListener("click", open);
    return () => { observer.disconnect(); cancelAnimationFrame(scheduled); button.removeEventListener("click", open); button.remove(); delete document.documentElement.dataset.motionReady; };
  }, []);
  useEffect(() => {
    let oldTab = document.getElementById("bottomPanels")?.dataset.tab;
    let active: ReturnType<typeof animate> | undefined;
    const changed = () => {
      const tab = document.getElementById("bottomPanels")?.dataset.tab;
      if (tab === oldTab) return;
      oldTab = tab;
      active?.complete();
      const target = document.querySelector<HTMLElement>("#bottomPanels [data-panel]:not([hidden])");
      if (target && !reduced) active = animate(target, { opacity: [.82, 1] }, { duration: .16, ease: E_OUT });
    };
    const observer = new MutationObserver(changed);
    const panels = document.getElementById("bottomPanels"); if (panels) observer.observe(panels, { attributes: true, attributeFilter: ["data-tab"] });
    return () => { observer.disconnect(); active?.complete(); };
  }, [reduced]);
  return <>{gauges.map((host,index) => <Gauge key={index} host={host} />)}{found.filter(node => node.isConnected).map((group, index) => <SharedSelection key={index} group={group} index={index} />)}
    <AnimatePresence>{appearance && <Appearance key="appearance" opener={appearance} close={() => setAppearance(null)} />}</AnimatePresence>
  </>;
}
