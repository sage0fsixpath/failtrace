/**
 * A small, deterministic force layout for bubble maps (tens of nodes).
 *
 * Bubbles repel each other and never overlap, links pull connected bubbles together, and a weak pull
 * keeps everything near the centre. `fixed` bodies (e.g. the one being dragged) don't move but still
 * push the others, so dragging a bubble makes its neighbours give way.
 */

export interface Body {
  id: string;
  x: number; // centre
  y: number;
  r: number;
  fixed?: boolean;
}

export interface Link {
  source: string;
  target: string;
  strength?: number;
}

const REPULSION = 9000;
const SPRING = 0.04;
const GRAVITY = 0.012;
const GAP = 46; // room for the label under each bubble

/** Deterministic starting positions on a spiral (same input, same picture). */
export function seed(ids: { id: string; r: number }[]): Body[] {
  return ids.map(({ id, r }, i) => {
    const angle = i * 2.399963; // golden angle
    const dist = 60 + 55 * Math.sqrt(i);
    return { id, r, x: Math.cos(angle) * dist, y: Math.sin(angle) * dist };
  });
}

export function relax(bodies: Body[], links: Link[], iterations = 300): Body[] {
  const b = bodies.map((x) => ({ ...x, vx: 0, vy: 0 }));
  const index = new Map(b.map((x, i) => [x.id, i]));
  for (let it = 0; it < iterations; it++) {
    const alpha = 1 - it / iterations;
    for (let i = 0; i < b.length; i++) {
      for (let j = i + 1; j < b.length; j++) {
        const p = b[i], q = b[j];
        let dx = q.x - p.x, dy = q.y - p.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 0.01) {
          dx = (i - j) * 0.1 + 0.1;
          dy = 0.1;
          d2 = dx * dx + dy * dy;
        }
        const d = Math.sqrt(d2);
        const min = p.r + q.r + GAP;
        let f = (REPULSION * alpha) / d2;
        if (d < min) f += (min - d) * 0.5; // hard collision push
        const fx = (dx / d) * f, fy = (dy / d) * f;
        p.vx -= fx; p.vy -= fy;
        q.vx += fx; q.vy += fy;
      }
    }
    for (const l of links) {
      const si = index.get(l.source), ti = index.get(l.target);
      if (si === undefined || ti === undefined) continue;
      const p = b[si], q = b[ti];
      const dx = q.x - p.x, dy = q.y - p.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const rest = p.r + q.r + 90;
      const f = (d - rest) * SPRING * (l.strength ?? 1);
      const fx = (dx / d) * f, fy = (dy / d) * f;
      p.vx += fx; p.vy += fy;
      q.vx -= fx; q.vy -= fy;
    }
    for (const p of b) {
      if (p.fixed) {
        p.vx = 0;
        p.vy = 0;
        continue;
      }
      p.vx -= p.x * GRAVITY;
      p.vy -= p.y * GRAVITY;
      p.x += Math.max(-40, Math.min(40, p.vx * 0.5));
      p.y += Math.max(-40, Math.min(40, p.vy * 0.5));
      p.vx *= 0.6;
      p.vy *= 0.6;
    }
  }
  return b.map(({ id, x, y, r, fixed }) => ({ id, x, y, r, fixed }));
}
