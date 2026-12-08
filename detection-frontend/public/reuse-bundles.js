const STEPS = 40;
const FORKS = [16, 22, 28];

function trace(start, end, solid, from = 0, to = STEPS) {
  const width = end.x - start.x;
  const control1 = start.y + start.slope * width / 3;
  const control2 = end.y - end.slope * width / 3;
  const points = Array.from({ length: to - from + 1 }, (_, i) => {
    const t = i / (to - from);
    const inv = 1 - t;
    return inv ** 3 * start.y + 3 * inv ** 2 * t * control1
      + 3 * inv * t ** 2 * control2 + t ** 3 * end.y;
  });
  const stepX = width / (to - from);
  const length = points.slice(1).reduce((sum, y, i) => sum + Math.hypot(stepX, y - points[i]), 0);
  return { from, to, points, solid, length };
}

function crossings(traces) {
  let mixed = 0;
  let total = 0;
  for (const [i, a] of traces.entries()) {
    for (let j = 0; j < i; j += 1) {
      const b = traces[j];
      if (a.solid && b.solid) continue;
      const from = Math.max(a.from, b.from);
      const to = Math.min(a.to, b.to);
      let previous = 0;
      for (let k = from; k <= to; k += 1) {
        const delta = a.points[k - a.from] - b.points[k - b.from];
        if (Math.abs(delta) < 0.01) continue;
        const sign = Math.sign(delta);
        if (previous && sign !== previous) {
          total += 1;
          if (a.solid || b.solid) mixed += 1;
        }
        previous = sign;
      }
    }
  }
  return { mixed, total };
}

function nearbyReuseGroups(outgoing) {
  const groups = [];
  let group = [];
  for (const route of outgoing.sort((a, b) => a.tail.y - b.tail.y)) {
    const eligible = route.kind === 'dashed';
    const previous = group.at(-1);
    if (!eligible || (previous && route.to.y - previous.to.y > route.to.h * 3.2)) {
      if (group.length > 1) groups.push(group);
      group = [];
    }
    if (eligible) group.push(route);
  }
  if (group.length > 1) groups.push(group);
  return groups;
}

export function chooseReuseBundles(routes, directLayer) {
  // Only bundle inside the last gap, where the paths cannot cross a compute node.
  // The left and right boundaries of this gap are shared by all incoming leaf routes.
  const incoming = routes.filter((route) => route.to.role === 'leaf');
  const bySource = new Map();
  const traces = new Map();
  const endpoint = ({ portX, portY }) => ({ x: portX, y: portY, slope: 0 });
  for (const route of incoming) {
    traces.set(route.key, trace(route.tail, endpoint(route), route.kind === 'solid'));
    if (route.from.depth !== directLayer) continue;
    if (!bySource.has(route.from.id)) bySource.set(route.from.id, []);
    bySource.get(route.from.id).push(route);
  }

  const bundles = new Map();
  for (const outgoing of bySource.values()) {
    for (const group of nearbyReuseGroups(outgoing)) {
      const first = group[0];
      const start = { x: first.tail.x, y: group.reduce((sum, route) => sum + route.tail.y, 0) / group.length, slope: 0 };
      const targets = group.map(endpoint);
      const low = Math.min(...targets.map(({ y }) => y));
      const high = Math.max(...targets.map(({ y }) => y));
      const nearY = Math.min(high, Math.max(low, start.y));
      const width = first.portX - start.x;
      const original = group.map((route) => traces.get(route.key));
      const remaining = new Map(traces);
      for (const route of group) remaining.delete(route.key);

      const baseline = crossings([...traces.values()]);
      let best = null;
      for (const step of FORKS) {
        const t = step / STEPS;
        const fork = {
          x: start.x + width * t,
          y: start.y + (nearY - start.y) * t ** 2 * (3 - 2 * t),
          slope: (nearY - start.y) * 6 * t * (1 - t) / width,
        };
        const trunk = trace(start, fork, false, 0, step);
        const branches = targets.map((end) => trace(fork, end, false, step));
        const scores = crossings([...remaining.values(), trunk, ...branches]);
        if (scores.mixed > baseline.mixed || scores.total >= baseline.total) continue;
        if (branches.some((branch, i) => trunk.length + branch.length > original[i].length * 1.08)) continue;
        const length = trunk.length + branches.reduce((sum, branch) => sum + branch.length, 0);
        if (!best || scores.total < best.total || (scores.total === best.total && length < best.length)) {
          best = { ...scores, fork, trunk, branches, length };
        }
      }
      if (!best) continue;

      traces.set(Symbol(), best.trunk);
      group.forEach(({ key }, i) => {
        traces.set(key, best.branches[i]);
        bundles.set(key, { start, fork: best.fork });
      });
    }
  }
  return bundles;
}
