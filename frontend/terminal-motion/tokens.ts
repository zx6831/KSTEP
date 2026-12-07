export const E_OUT = [.22, 1, .36, 1] as const;
export const E_P4 = [.16, 1, .3, 1] as const;
export const E_IN = [.4, 0, 1, 1] as const;
export const E_INOUT = [.65, 0, .35, 1] as const;
export const SPRING = { stiffness: 260, damping: 26, mass: .6 };
export const layoutSpring = { type: "spring", duration: .45, bounce: 0 } as const;
export const timings = { title: .85, subtitle: .55, card: .85, list: .55, pageExit: .22,
  text: .3, modalIn: .35, modalOut: .16, menu: .45, menuOut: .15, toast: .45,
  toastOut: .3, count: 1.4, gauge: 1.3 } as const;