import { useEffect, useState } from "react";
import { useReducedMotion } from "motion/react";

// Also react to a preference change while a long-running trading window is open.
export function useUserReducedMotion() {
  const initial = useReducedMotion();
  const [reduced, setReduced] = useState(() => initial ?? matchMedia("(prefers-reduced-motion: reduce)").matches);
  useEffect(() => {
    const query = matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduced(query.matches);
    query.addEventListener("change", update); update();
    return () => query.removeEventListener("change", update);
  }, []);
  return reduced;
}
