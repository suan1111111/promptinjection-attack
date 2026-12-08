import { chooseReuseBundles } from './reuse-bundles.js';

const EDGE_CLEARANCE = 4;

const coord = (value) => Math.round(value * 100) / 100;

function curve(from, to) {
  const third = (to.x - from.x) / 3;
  return ` C ${coord(from.x + third)} ${coord(from.y + from.slope * third)}, ${coord(to.x - third)} ${coord(to.y - to.slope * third)}, ${coord(to.x)} ${coord(to.y)}`;
}

export function treeEdgeTail(from, x, y, portX = x) {
  return curve(from, { x, y, slope: 0 }) + ` H ${coord(portX)}`;
}

export function routeTreeEdges(edges, nodes, layerX, { chains, yOf }) {
  const layerOf = (node) => node.role === 'leaf' ? layerX.length - 1 : node.depth;
  const columns = layerX.map((x) => ({ x, halfWidth: 0, lanes: [] }));
  for (const node of nodes) {
    const column = columns[layerOf(node)];
    column.halfWidth = Math.max(column.halfWidth, node.w / 2);
    column.lanes.push({ y: node.y, halfHeight: node.h / 2 });
  }

  const routes = edges.map(({ key, from, to, y1, y2, kind }) => {
    const start = layerOf(from);
    const end = layerOf(to);
    const chain = chains.get(key)?.chain || [from.id, to.id];
    const stops = chain.slice(1, -1).map((id, index) => {
      const layer = start + index + 1;
      const waypoint = { layer, y: yOf.get(id), room: 0 };
      columns[layer].lanes.push(waypoint);
      return waypoint;
    });
    return { key, from, to, y1, y2, start, end, stops, kind };
  });

  const freeSpace = (waypoint, neighbor) => {
    if (!neighbor) return Infinity;
    const distance = Math.abs(waypoint.y - neighbor.y);
    return neighbor.halfHeight === undefined ? distance / 2 : distance - neighbor.halfHeight;
  };
  for (const { lanes } of columns) {
    lanes.sort((a, b) => a.y - b.y);
    lanes.forEach((lane, index) => {
      if (lane.halfHeight !== undefined) return;
      const above = freeSpace(lane, lanes[index - 1]);
      const below = freeSpace(lane, lanes[index + 1]);
      lane.room = Math.max(0, Math.min(above, below) - EDGE_CLEARANCE);
    });
  }

  const paths = routes.map(({ key, from, to, y1, y2, start, end, stops, kind }) => {
    const first = columns[start];
    const last = columns[end];
    let tail = { x: first.x + first.halfWidth, y: y1, slope: 0 };
    let prefix = `M ${coord(from.x + from.w / 2)} ${coord(y1)} H ${tail.x}`;
    stops.forEach(({ layer, y, room }, index) => {
      const { x, halfWidth } = columns[layer];
      const previous = columns[layer - 1];
      const next = columns[layer + 1];
      const riseIn = y - (stops[index - 1]?.y ?? y1);
      const riseOut = (stops[index + 1]?.y ?? y2) - y;
      const gapIn = x - halfWidth - (previous.x + previous.halfWidth);
      const gapOut = next.x - next.halfWidth - (x + halfWidth);
      // Reserve the same vertical lane for the waypoint and its adjoining control points.
      // This keeps a sloping route clear of nodes and preserves the order of neighboring lines.
      const maxSlope = room / (halfWidth + Math.max(gapIn, gapOut) / 3);
      const slope = riseIn * riseOut > 0
        ? Math.sign(riseIn) * Math.min(maxSlope, Math.abs(riseIn) / (x - previous.x), Math.abs(riseOut) / (next.x - x))
        : 0;
      const left = { x: x - halfWidth, y: y - halfWidth * slope, slope };
      const right = { x: x + halfWidth, y: y + halfWidth * slope, slope };
      prefix += curve(tail, left) + ` L ${right.x} ${coord(right.y)}`;
      tail = right;
    });
    const portX = to.x - to.w / 2;
    // Keep the same SVG commands so direct leaf paths can animate into or out of a shared trunk.
    if (to.role === 'leaf' && !stops.length) prefix += curve(tail, tail);
    const path = prefix + treeEdgeTail(tail, last.x - last.halfWidth, y2, portX);
    return { key, from, to, kind, path, prefix, tail, portX, portY: y2 };
  });
  const bundles = chooseReuseBundles(paths, layerX.length - 2);
  return paths.map((route) => {
    const bundle = bundles.get(route.key);
    if (!bundle) return route;
    const { start, fork } = bundle;
    const { from, portX, portY } = route;
    const prefix = `M ${coord(from.x + from.w / 2)} ${coord(start.y)} H ${coord(start.x)}` + curve(start, fork);
    return { ...route, prefix, tail: fork, path: prefix + treeEdgeTail(fork, portX, portY) };
  });
}

export function captureTreeMotion(svg) {
  const top = svg.getBoundingClientRect().top;
  return {
    paths: new Map([...svg.querySelectorAll('[data-tree-edge]')].map((edge) => [edge.dataset.treeEdge, edge.getAttribute('d')])),
    nodes: new Map([...svg.querySelectorAll('[data-node-id]')].map((node) => [
      node.dataset.nodeId, node.querySelector('.node-box').getBoundingClientRect().top - top,
    ])),
  };
}

export function animateTreeMotion(svg, before) {
  const top = svg.getBoundingClientRect().top;
  const scale = svg.getScreenCTM()?.a;
  if (!scale) return;
  const timing = { duration: 220, easing: 'ease-out' };
  const animations = [];
  for (const edge of svg.querySelectorAll('[data-tree-edge]')) {
    const oldPath = before.paths.get(edge.dataset.treeEdge);
    const newPath = edge.getAttribute('d');
    if (oldPath && oldPath !== newPath) {
      animations.push(edge.animate([{ d: `path('${oldPath}')` }, { d: `path('${newPath}')` }], timing));
    }
  }
  for (const node of svg.querySelectorAll('[data-node-id]')) {
    const oldY = before.nodes.get(node.dataset.nodeId);
    const newY = node.querySelector('.node-box').getBoundingClientRect().top - top;
    const offset = (oldY - newY) / scale;
    if (Math.abs(offset) > 0.5) {
      animations.push(node.animate([{ transform: `translateY(${offset}px)` }, { transform: 'translateY(0)' }], timing));
    }
  }
  return Promise.allSettled(animations.map((animation) => animation.finished));
}
