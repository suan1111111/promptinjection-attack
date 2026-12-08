// Layered (Sugiyama-style) layout for the detection tree.
// - Leaves (last layer) are fixed in the user's priority order.
// - Edges that skip a column get an invisible waypoint in every column they pass,
//   so they travel through a reserved gap instead of cutting across other nodes.
// - Node + waypoint order is optimised to minimise weighted crossings
//   (solid/solid = 100, solid/dashed = 10, dashed/dashed = 1).
// - Y coordinates are an order-preserving least-squares fit (isotonic regression),
//   which keeps every line as straight as possible while never overlapping.

const SEP_REAL = 46;   // node centre to node centre
const SEP_MIXED = 27;  // node centre to waypoint
const SEP_DUMMY = 13;  // waypoint to waypoint

function crossingWeight(a, b) {
  if (a.solid && b.solid) return 100;
  if (a.solid || b.solid) return 10;
  return 1;
}

export function layoutLayeredTree({ nodes, edges, leafOrder, leafStart, leafSpacing }) {
  const top = leafStart;
  const bottom = leafStart + Math.max(0, leafOrder.length - 1) * leafSpacing;
  const nodeById = new Map(nodes.map((n) => [n.id, n]));
  const maxLayer = Math.max(...nodes.map((n) => n.layer));

  // ---- Build layers with waypoints ----
  const layers = [];
  for (let l = 0; l <= maxLayer; l += 1) layers.push([]);
  const items = new Map(); // id -> { id, layer, real, tie }
  nodes.forEach((n, i) => {
    if (n.layer === maxLayer) return; // leaves are handled separately
    const it = { id: n.id, layer: n.layer, real: true, priorityRank: n.priorityRank ?? 998, tie: i };
    items.set(n.id, it);
    layers[n.layer].push(n.id);
  });
  leafOrder.forEach((id, i) => {
    items.set(id, { id, layer: maxLayer, real: true, priorityRank: i + 1, tie: i });
    layers[maxLayer].push(id);
  });

  const segs = layers.map(() => []); // segs[l]: segments between layer l and l+1
  const chains = new Map();
  edges.forEach((e, ei) => {
    const a = nodeById.get(e.u);
    const b = nodeById.get(e.v);
    if (!a || !b || b.layer <= a.layer) return;
    if (b.layer === maxLayer && !items.has(e.v)) return;
    const chain = [e.u];
    for (let l = a.layer + 1; l < b.layer; l += 1) {
      const did = `${e.u}->${e.v}@${l}`;
      items.set(did, { id: did, layer: l, real: false, tie: 1000 + ei });
      layers[l].push(did);
      chain.push(did);
    }
    chain.push(e.v);
    for (let k = 0; k < chain.length - 1; k += 1) {
      segs[a.layer + k].push({ from: chain[k], to: chain[k + 1], solid: e.solid });
    }
    chains.set(`${e.u}->${e.v}`, { chain, solid: e.solid });
  });

  // ---- Ordering (crossing minimisation) ----
  const order = layers.map((ids) => [...ids]);
  const idx = new Map();
  const reindex = (l) => order[l].forEach((id, i) => idx.set(id, i));
  order.forEach((_, l) => reindex(l));
  const norm = (id) => {
    const l = items.get(id).layer;
    const n = order[l].length;
    return n <= 1 ? 0.5 : idx.get(id) / (n - 1);
  };

  const crossings = (l) => {
    const ss = segs[l];
    if (!ss) return 0;
    let c = 0;
    for (let i = 0; i < ss.length; i += 1) {
      const a = ss[i];
      const af = idx.get(a.from);
      const at = idx.get(a.to);
      for (let j = i + 1; j < ss.length; j += 1) {
        const b = ss[j];
        if ((af - idx.get(b.from)) * (at - idx.get(b.to)) < 0) c += crossingWeight(a, b);
      }
    }
    return c;
  };

  const bary = (id, l, wBelow, wAbove) => {
    let sw = 0;
    let s = 0;
    for (const sg of segs[l] || []) {
      if (wBelow && sg.from === id) {
        const w = wBelow * (sg.solid ? 3 : 1);
        sw += w;
        s += w * norm(sg.to);
      }
    }
    for (const sg of (l > 0 ? segs[l - 1] : [])) {
      if (wAbove && sg.to === id) {
        const w = wAbove * (sg.solid ? 3 : 1);
        sw += w;
        s += w * norm(sg.from);
      }
    }
    return sw ? s / sw : norm(id);
  };

  const sortLayer = (l, wBelow, wAbove) => {
    // Real compute nodes strictly stay in execution priority order (higher priority = higher on screen).
    // Waypoints (dummy nodes) sort freely by barycenter into the best gap between real nodes.
    const reals = order[l]
      .filter((id) => items.get(id).real)
      .map((id) => ({ id, pr: items.get(id).priorityRank, k: bary(id, l, wBelow, wAbove), t: idx.get(id) }))
      .sort((a, b) => (a.pr - b.pr) || (a.k - b.k) || (a.t - b.t));
    const dummies = order[l]
      .filter((id) => !items.get(id).real)
      .map((id) => ({ id, k: bary(id, l, wBelow, wAbove), t: idx.get(id) }))
      .sort((a, b) => (a.k - b.k) || (a.t - b.t));

    // Merge reals (strict priority order) and dummies (by barycenter) cleanly
    const merged = [];
    let ri = 0;
    let di = 0;
    while (ri < reals.length && di < dummies.length) {
      if (reals[ri].k <= dummies[di].k) merged.push(reals[ri++].id);
      else merged.push(dummies[di++].id);
    }
    while (ri < reals.length) merged.push(reals[ri++].id);
    while (di < dummies.length) merged.push(dummies[di++].id);
    order[l] = merged;
    reindex(l);
  };

  const canSwap = (idA, idB) => {
    const a = items.get(idA);
    const b = items.get(idB);
    // Never invert two real compute nodes that have different execution priorities
    if (a.real && b.real && a.priorityRank !== b.priorityRank) return false;
    return true;
  };

  const swapPass = (l) => {
    const cost = () => crossings(l - 1) + crossings(l);
    for (let pass = 0; pass < 20; pass += 1) {
      let improved = false;
      for (let i = 0; i < order[l].length - 1; i += 1) {
        if (!canSwap(order[l][i], order[l][i + 1])) continue;
        const before = cost();
        [order[l][i], order[l][i + 1]] = [order[l][i + 1], order[l][i]];
        reindex(l);
        if (cost() < before) {
          improved = true;
        } else {
          [order[l][i], order[l][i + 1]] = [order[l][i + 1], order[l][i]];
          reindex(l);
        }
      }
      if (!improved) break;
    }
  };

  const totalCrossings = () => segs.reduce((s, _, l) => s + crossings(l), 0);

  // Initial: sweep upward from the fixed leaves.
  for (let l = maxLayer - 1; l >= 1; l -= 1) sortLayer(l, 1, 0);
  let best = { c: totalCrossings(), order: order.map((o) => [...o]) };
  for (let iter = 0; iter < 6; iter += 1) {
    for (let l = maxLayer - 1; l >= 1; l -= 1) {
      sortLayer(l, 2, iter % 2 ? 1 : 0);
      swapPass(l);
    }
    for (let l = 1; l <= maxLayer - 1; l += 1) swapPass(l);
    const c = totalCrossings();
    if (c < best.c) best = { c, order: order.map((o) => [...o]) };
  }
  best.order.forEach((o, l) => { order[l] = o; reindex(l); });

  // ---- Y coordinates (order-preserving least squares) ----
  const yOf = new Map();
  leafOrder.forEach((id, i) => yOf.set(id, leafStart + i * leafSpacing));

  const neighbourMean = (id, l, wBelow, wAbove) => {
    let sw = 0;
    let s = 0;
    const isReal = items.get(id)?.real;
    // For Layer 1 (sparse column of 5 shared-base nodes), balance across all children so nodes
    // distribute evenly across the full height instead of clumping at the top.
    const solidW = l === 1 ? 2.2 : 10;
    const dashedW = l === 1 ? 1.0 : (isReal ? 0.35 : 1);
    for (const sg of segs[l] || []) {
      if (wBelow && sg.from === id && yOf.has(sg.to)) {
        const w = wBelow * (sg.solid ? solidW : dashedW);
        sw += w;
        s += w * yOf.get(sg.to);
      }
    }
    for (const sg of (l > 0 ? segs[l - 1] : [])) {
      if (wAbove && sg.to === id && yOf.has(sg.from)) {
        const w = wAbove * (sg.solid ? solidW : dashedW);
        sw += w;
        s += w * yOf.get(sg.from);
      }
    }
    return sw ? s / sw : (top + bottom) / 2;
  };

  const placeLayer = (l, wBelow, wAbove) => {
    const ids = order[l];
    const n = ids.length;
    if (!n) return;
    const realSep = l === 1 ? 56 : SEP_REAL;
    const mixedSep = l === 1 ? 30 : SEP_MIXED;
    const seps = [0];
    for (let i = 1; i < n; i += 1) {
      const r1 = items.get(ids[i - 1]).real;
      const r2 = items.get(ids[i]).real;
      seps.push(r1 && r2 ? realSep : (r1 || r2) ? mixedSep : SEP_DUMMY);
    }
    const total = seps.reduce((s, v) => s + v, 0);
    const scale = total > bottom - top ? (bottom - top) / total : 1;
    const c = [];
    let acc = 0;
    for (let i = 0; i < n; i += 1) { acc += seps[i] * scale; c.push(acc); }

    // Pool-adjacent-violators on z = desired - cumulative separation.
    const blocks = [];
    for (let i = 0; i < n; i += 1) {
      const it = items.get(ids[i]);
      const z = neighbourMean(ids[i], l, wBelow, wAbove) - c[i];
      blocks.push({ v: z, w: it.real ? 1 : 0.6, len: 1 });
      while (blocks.length > 1 && blocks[blocks.length - 2].v > blocks[blocks.length - 1].v) {
        const b2 = blocks.pop();
        const b1 = blocks.pop();
        const w = b1.w + b2.w;
        blocks.push({ v: (b1.v * b1.w + b2.v * b2.w) / w, w, len: b1.len + b2.len });
      }
    }
    const lo = top;
    const hi = bottom - c[n - 1];
    let i = 0;
    for (const b of blocks) {
      const v = Math.max(lo, Math.min(hi, b.v));
      for (let k = 0; k < b.len; k += 1, i += 1) yOf.set(ids[i], Math.round(v + c[i]));
    }
  };

  for (let l = maxLayer - 1; l >= 1; l -= 1) placeLayer(l, 1, 0);
  // Refinement: let middle layers also lean toward their parents so lines straighten out.
  for (let iter = 0; iter < 3; iter += 1) {
    for (let l = 1; l <= maxLayer - 1; l += 1) placeLayer(l, 0.7, l > 1 ? 0.3 : 0);
  }
  // Root(s) sit at the middle of their children.
  for (const id of order[0]) {
    const kids = (segs[0] || []).filter((s) => s.from === id).map((s) => yOf.get(s.to));
    yOf.set(id, kids.length ? Math.round((Math.min(...kids) + Math.max(...kids)) / 2) : Math.round((top + bottom) / 2));
  }

  return { yOf, chains, crossings: best.c };
}
