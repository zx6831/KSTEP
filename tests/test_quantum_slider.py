"""Pixel and animation checks for the shared slider renderer on software-only Chromium."""
import json

from test_position_adjust_click import WEB, terminal

terminal_view = terminal


def test_software_slider_draws_the_gradient_and_animated_particles(terminal_view):
    _, _, _, js = terminal_view
    js((WEB / 'quantum-noise.js').read_text(encoding='utf-8'))
    report = json.loads(js("""JSON.stringify((() => {
      try {
      const canvas = document.createElement('canvas');
      document.body.appendChild(canvas);
      const getContext = canvas.getContext.bind(canvas);
      canvas.getContext = (kind, ...options) => kind === 'webgl2' ? null : getContext(kind, ...options);
      canvas.getBoundingClientRect = () => ({width:240,height:16});
      const frames = [];
      const view = {devicePixelRatio:1,requestAnimationFrame:fn=>frames.push(fn),cancelAnimationFrame(){}};
      const surface = window.__agQuantumNoise.createQuantumNoiseSurface({canvas, window:view,
        position:.6, isLight:true, backgroundColor:'rgb(248, 250, 252)', front:.6});
      const context = getContext('2d');
      const read = (x,y,w,h) => [...context.getImageData(x,y,w,h).data];
      const average = (x,w) => read(x,0,w,16).filter((_,i)=>i%4===0).reduce((a,b)=>a+b,0)/(w*16);
      surface.drawFrame();
      const [filled,tail,unfilled] = [average(20,35),average(154,35),average(218,20)];
      const before = read(20,0,80,16);
      frames.shift()(120);
      frames.shift()(180);
      const after = read(20,0,80,16);
      surface.setState({position:.25,front:.25,immediate:true});
      surface.drawFrame();
      const retracted = average(130,20);
      surface.setState({position:.6,front:.6,isLight:false,backgroundColor:'rgb(32, 40, 51)',immediate:true});
      surface.drawFrame();
      const [darkFilled,darkUnfilled] = [average(20,35),average(218,20)];
      const darkPeak = read(10,0,145,16).reduce((peak,value,i)=>i%4===3?peak:Math.max(peak,value),0);
      surface.destroy();
      canvas.remove();
      return {kind:surface.rendererKind,filled,tail,unfilled,retracted,darkFilled,darkUnfilled,darkPeak,
        changed:before.some((value,i)=>value!==after[i])};
      } catch (error) {return {error:String(error)};}
    })())"""))
    assert report.get('kind') == '2d', report
    assert abs(report['unfilled'] - 248) < 1, report
    assert report['filled'] + 15 < report['unfilled'], report
    assert report['filled'] < report['tail'] < report['unfilled'], report
    assert abs(report['retracted'] - report['unfilled']) < 1, report
    assert report['darkFilled'] > report['darkUnfilled'] + 10, report
    assert report['darkPeak'] == 255, report
    assert report['changed'], report


def test_visible_slider_keeps_animating_when_idle_and_pauses_when_hidden(terminal_view):
    _, _, _, js = terminal_view
    js((WEB / 'quantum-noise.js').read_text(encoding='utf-8'))
    report = json.loads(js("""JSON.stringify((() => {
      const track = document.createElement('div');
      const canvas = document.createElement('canvas');
      canvas.style.cssText = 'display:block;width:240px;height:16px';
      track.appendChild(canvas);
      document.body.appendChild(track);
      const context = canvas.getContext('2d');
      const putImageData = context.putImageData.bind(context);
      let draws = 0;
      context.putImageData = (...args) => { draws++; putImageData(...args); };

      const page = Object.assign(new EventTarget(), {hidden:false});
      const motion = Object.assign(new EventTarget(), {matches:false});
      const pending = new Map();
      let nextId = 0, now = 0, resize, intersect;
      const view = {
        document:page,
        matchMedia:() => motion,
        ResizeObserver:class {
          constructor(callback) { resize = callback; }
          observe() {}
          disconnect() {}
        },
        IntersectionObserver:class {
          constructor(callback) { intersect = visible => callback([{isIntersecting:visible}]); }
          observe() {}
          disconnect() {}
        },
        requestAnimationFrame(callback) { pending.set(++nextId, callback); return nextId; },
        cancelAnimationFrame(id) { pending.delete(id); },
      };
      const advance = count => {
        const before = draws;
        for (let i = 0; i < count; i++) {
          now += 1000 / 60;
          const callbacks = [...pending.values()];
          pending.clear();
          callbacks.forEach(callback => callback(now));
        }
        return draws - before;
      };
      const read = () => [...context.getImageData(20,0,80,16).data];
      const surface = window.__agQuantumNoise.createQuantumNoiseSurface({canvas, window:view,
        position:.6, front:.6, isLight:true});
      intersect?.(true);
      advance(20);
      // The terminal signals pause after interaction settles. The visible surface still animates.
      surface.pause();
      advance(20);
      const before = read();
      const idleDraws = advance(60);
      const changed = read().some((value, i) => value !== before[i]);

      track.hidden = true;
      const hiddenDraws = advance(60);
      const hiddenPending = pending.size;
      track.hidden = false;
      resize();
      const resumedDraws = advance(12);

      canvas.style.width = '0px';
      const zeroWidthDraws = advance(12);
      canvas.style.width = '240px';
      canvas.style.height = '0px';
      resize();
      const zeroHeightDraws = advance(12);
      canvas.style.height = '16px';
      resize();

      page.hidden = true;
      page.dispatchEvent(new Event('visibilitychange'));
      const background = [advance(30), pending.size];
      page.hidden = false;
      page.dispatchEvent(new Event('visibilitychange'));
      const foreground = advance(12);

      intersect?.(false);
      const offscreen = [advance(30), pending.size];
      intersect?.(true);
      motion.matches = true;
      motion.dispatchEvent(new Event('change'));
      const reduced = [advance(30), pending.size];
      motion.matches = false;
      motion.dispatchEvent(new Event('change'));
      surface.setState({isLight:false, immediate:true});
      const resumedDark = advance(60);
      surface.destroy();
      canvas.remove();
      track.remove();
      return {idleDraws,changed,hiddenDraws,hiddenPending,resumedDraws,zeroWidthDraws,zeroHeightDraws,
        background,foreground,offscreen,reduced,resumedDark,destroyedPending:pending.size};
    })())"""))
    assert 29 <= report['idleDraws'] <= 31, report
    assert report['changed'], report
    assert report['hiddenDraws'] == report['hiddenPending'] == 0, report
    assert report['resumedDraws'] > 0, report
    assert report['zeroWidthDraws'] == report['zeroHeightDraws'] == 0, report
    assert report['background'] == report['offscreen'] == report['reduced'] == [0, 0], report
    assert report['foreground'] > 0, report
    assert 29 <= report['resumedDark'] <= 31, report
    assert report['destroyedPending'] == 0, report
