/* Constant-thickness (5px) proximity-revealed overlay scrollbars.
 * - Hidden at rest (0px layout impact).
 * - Dimly revealed when pointer approaches edge or while scrolling.
 * - Gently brighter on direct hover/drag, keeping thickness unchanged.
 */
(function () {
  'use strict';
  if (typeof document === 'undefined' || window.__kstepOverlayScrollbar) return;
  window.__kstepOverlayScrollbar = true;

  const PROXIMITY = 48;
  const IDLE_MS = 800;
  const MIN_THUMB = 28;
  const EDGE_INSET = 3;
  const HIT_SIZE = 13;
  const POINTER_TARGET_TTL = 250;

  const docEl = () => document.scrollingElement || document.documentElement;
  const isDoc = el => !el || el === document || el === window || el === document.documentElement || el === document.body || el === docEl();

  function canScroll(el, axis) {
    if (!el || el.nodeType !== 1) return false;
    if (el.matches?.('.bottom-tabs, [data-no-scrollbar]')) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return false;
    if (axis === 'y') {
      if (el.scrollHeight <= el.clientHeight + 1) return false;
      if (isDoc(el)) return cs.overflowY !== 'hidden' && cs.overflowY !== 'clip';
      return cs.overflowY === 'auto' || cs.overflowY === 'scroll' || cs.overflowY === 'overlay';
    }
    if (el.scrollWidth <= el.clientWidth + 1) return false;
    if (isDoc(el)) return cs.overflowX !== 'hidden' && cs.overflowX !== 'clip';
    return cs.overflowX === 'auto' || cs.overflowX === 'scroll' || cs.overflowX === 'overlay';
  }

  function findScrollable(start, axis) {
    let node = start && start.nodeType === 1 ? start : null;
    while (node && node !== document.documentElement) {
      if (canScroll(node, axis)) return node;
      node = node.parentElement;
    }
    const root = docEl();
    return canScroll(root, axis) ? root : null;
  }

  function hostFor(target) {
    const dlg = target && !isDoc(target) && target.closest ? target.closest('dialog[open]') : null;
    return dlg || document.body || document.documentElement;
  }

  function boundsOf(target) {
    if (isDoc(target)) {
      const vw = window.innerWidth, vh = window.innerHeight;
      return { left: 0, top: 0, right: vw, bottom: vh, width: vw, height: vh };
    }
    const r = target.getBoundingClientRect();
    const left = Math.max(0, r.left + target.clientLeft);
    const top = Math.max(0, r.top + target.clientTop);
    const right = Math.min(window.innerWidth, r.left + target.clientLeft + target.clientWidth);
    const bottom = Math.min(window.innerHeight, r.top + target.clientTop + target.clientHeight);
    return { left, top, right, bottom, width: Math.max(0, right - left), height: Math.max(0, bottom - top) };
  }

  function makeController(axis) {
    const bar = document.createElement('div');
    bar.className = 'kstep-sb';
    bar.dataset.axis = axis;
    bar.dataset.motionRoot = 'true';
    bar.setAttribute('aria-hidden', 'true');

    const ctrl = {
      axis,
      bar,
      target: null,
      near: false,
      hover: false,
      scrolling: false,
      drag: null,
      hideTimer: 0,
      lastMetrics: null,
    };

    function mountFor(target) {
      const host = hostFor(target);
      if (host && bar.parentElement !== host) host.appendChild(bar);
    }

    function applyState() {
      if (!ctrl.target || !ctrl.lastMetrics) {
        bar.dataset.state = '';
        return;
      }
      if (ctrl.drag || ctrl.hover) bar.dataset.state = 'hover';
      else if (ctrl.near || ctrl.scrolling) bar.dataset.state = 'near';
      else bar.dataset.state = '';
    }

    function layout(target) {
      if (!target || !canScroll(target, axis)) {
        ctrl.lastMetrics = null;
        bar.dataset.state = '';
        return false;
      }
      const rect = boundsOf(target);
      const isY = axis === 'y';
      const viewSize = isY ? rect.height : rect.width;
      const scrollSize = isY ? target.scrollHeight : target.scrollWidth;
      const maxScroll = Math.max(1, (isY ? target.scrollHeight - target.clientHeight : target.scrollWidth - target.clientWidth));
      const scrollPos = isDoc(target) ? (isY ? window.scrollY : window.scrollX) : (isY ? target.scrollTop : target.scrollLeft);
      const trackLen = viewSize - EDGE_INSET * 2;
      if (trackLen < MIN_THUMB) {
        ctrl.lastMetrics = null;
        bar.dataset.state = '';
        return false;
      }
      const thumbLen = Math.min(trackLen, Math.max(MIN_THUMB, Math.round((viewSize / scrollSize) * trackLen)));
      const travel = Math.max(0, trackLen - thumbLen);
      const offset = Math.round(Math.min(1, Math.max(0, scrollPos / maxScroll)) * travel);
      mountFor(target);
      if (isY) {
        const x = Math.round(rect.right - HIT_SIZE);
        const y = Math.round(rect.top + EDGE_INSET + offset);
        bar.style.height = thumbLen + 'px';
        bar.style.width = '';
        bar.style.transform = `translate3d(${x}px,${y}px,0)`;
      } else {
        const x = Math.round(rect.left + EDGE_INSET + offset);
        const y = Math.round(rect.bottom - HIT_SIZE);
        bar.style.width = thumbLen + 'px';
        bar.style.height = '';
        bar.style.transform = `translate3d(${x}px,${y}px,0)`;
      }
      ctrl.target = target;
      ctrl.lastMetrics = { maxScroll, travel, rect };
      return true;
    }

    function pulseScroll(target) {
      if (!layout(target)) return;
      ctrl.scrolling = true;
      applyState();
      clearTimeout(ctrl.hideTimer);
      ctrl.hideTimer = setTimeout(() => {
        ctrl.scrolling = false;
        applyState();
      }, IDLE_MS);
    }

    function updatePointer(clientX, clientY, rawTarget, candidate) {
      if (ctrl.drag) return;
      if (rawTarget === bar) {
        ctrl.hover = true;
        if (ctrl.target) layout(ctrl.target);
        applyState();
        return;
      }
      if (!candidate) {
        ctrl.near = false;
        if (!ctrl.hover) applyState();
        return;
      }
      const rect = boundsOf(candidate);
      const isY = axis === 'y';
      const insideSpan = isY
        ? clientY >= rect.top - 4 && clientY <= rect.bottom + 4
        : clientX >= rect.left - 4 && clientX <= rect.right + 4;
      const dist = isY ? rect.right - clientX : rect.bottom - clientY;
      const isNear = insideSpan && dist >= -6 && dist <= PROXIMITY;
      if (isNear) {
        ctrl.near = true;
        layout(candidate);
      } else {
        ctrl.near = false;
        if (ctrl.target === candidate && ctrl.scrolling) layout(candidate);
      }
      applyState();
    }

    bar.addEventListener('pointerenter', () => {
      ctrl.hover = true;
      if (ctrl.target) layout(ctrl.target);
      applyState();
    });
    bar.addEventListener('pointerleave', () => {
      ctrl.hover = false;
      if (!ctrl.drag) applyState();
    });
    bar.addEventListener('pointerdown', e => {
      if (e.button !== 0 || !ctrl.target || !ctrl.lastMetrics) return;
      e.preventDefault();
      e.stopPropagation();
      const target = ctrl.target;
      const startPos = isDoc(target)
        ? (axis === 'y' ? window.scrollY : window.scrollX)
        : (axis === 'y' ? target.scrollTop : target.scrollLeft);
      ctrl.drag = {
        pointerId: e.pointerId,
        target,
        startCoord: axis === 'y' ? e.clientY : e.clientX,
        startPos,
      };
      try { bar.setPointerCapture(e.pointerId); } catch {}
      applyState();
    });
    bar.addEventListener('pointermove', e => {
      if (!ctrl.drag || e.pointerId !== ctrl.drag.pointerId) return;
      const { target, startCoord, startPos } = ctrl.drag;
      if (!layout(target) || !ctrl.lastMetrics) return;
      const { maxScroll, travel } = ctrl.lastMetrics;
      if (travel <= 0) return;
      const delta = (axis === 'y' ? e.clientY : e.clientX) - startCoord;
      const next = Math.max(0, Math.min(maxScroll, startPos + (delta / travel) * maxScroll));
      if (isDoc(target)) {
        if (axis === 'y') window.scrollTo(window.scrollX, next);
        else window.scrollTo(next, window.scrollY);
      } else {
        if (axis === 'y') target.scrollTop = next;
        else target.scrollLeft = next;
      }
      layout(target);
    });
    const endDrag = e => {
      if (!ctrl.drag || (e && e.pointerId !== ctrl.drag.pointerId)) return;
      const id = ctrl.drag.pointerId;
      ctrl.drag = null;
      try { bar.releasePointerCapture(id); } catch {}
      applyState();
    };
    bar.addEventListener('pointerup', endDrag);
    bar.addEventListener('pointercancel', endDrag);

    ctrl.layout = layout;
    ctrl.pulseScroll = pulseScroll;
    ctrl.updatePointer = updatePointer;
    ctrl.clearPointer = () => {
      ctrl.near = false;
      ctrl.hover = false;
      if (!ctrl.drag) applyState();
    };
    return ctrl;
  }

  let yCtrl, xCtrl, moveRaf = 0, lastMove = null, scrollRaf = 0;
  let pointerTargets = null;
  const scrollQueue = new Set();

  function init() {
    if (yCtrl) return;
    yCtrl = makeController('y');
    xCtrl = makeController('x');

    document.addEventListener('pointermove', e => {
      if (e.pointerType === 'touch') return;
      lastMove = { x: e.clientX, y: e.clientY, target: e.target };
      if (!moveRaf) {
        moveRaf = requestAnimationFrame(now => {
          moveRaf = 0;
          if (!lastMove) return;
          const m = lastMove;
          if (!pointerTargets || pointerTargets.target !== m.target || now >= pointerTargets.expires) {
            pointerTargets = { target: m.target, expires: now + POINTER_TARGET_TTL,
              y: findScrollable(m.target, 'y'), x: findScrollable(m.target, 'x') };
          }
          yCtrl.updatePointer(m.x, m.y, m.target, pointerTargets.y);
          xCtrl.updatePointer(m.x, m.y, m.target, pointerTargets.x);
        });
      }
    }, { passive: true });

    const onScroll = e => {
      pointerTargets = null;
      const t = e.target === document || e.target === window ? docEl() : e.target;
      if (!t || t.nodeType !== 1) return;
      scrollQueue.add(t);
      if (!scrollRaf) {
        scrollRaf = requestAnimationFrame(() => {
          scrollRaf = 0;
          scrollQueue.forEach(el => {
            if (canScroll(el, 'y')) yCtrl.pulseScroll(el);
            if (canScroll(el, 'x')) xCtrl.pulseScroll(el);
          });
          scrollQueue.clear();
        });
      }
    };
    document.addEventListener('scroll', onScroll, { capture: true, passive: true });
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', () => {
      pointerTargets = null;
      if (yCtrl.target) yCtrl.layout(yCtrl.target);
      if (xCtrl.target) xCtrl.layout(xCtrl.target);
    }, { passive: true });
    document.documentElement.addEventListener('pointerleave', () => {
      pointerTargets = null;
      yCtrl.clearPointer();
      xCtrl.clearPointer();
    });
    window.addEventListener('blur', () => {
      pointerTargets = null;
      yCtrl.clearPointer();
      xCtrl.clearPointer();
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, { once: true });
  else init();
})();
