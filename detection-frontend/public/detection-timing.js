export function comparePlanTimings(previous, current) {
  const previousSteps = new Map(previous.pattern_steps.map((step) => [step.pattern_id, step]));
  const steps = new Map();
  for (const step of current.pattern_steps) {
    const before = previousSteps.get(step.pattern_id);
    if (!before) continue;
    const cumulativeDelta = step.cumulative_cost_ms - before.cumulative_cost_ms;
    const stepDelta = step.marginal_estimated_cost_ms - before.marginal_estimated_cost_ms;
    if (Math.abs(cumulativeDelta) >= 0.005 || Math.abs(stepDelta) >= 0.005) {
      steps.set(step.pattern_id, { before, cumulativeDelta, stepDelta });
    }
  }

  const transfers = new Map();
  for (const [operation, after] of Object.entries(current.operation_schedule)) {
    const before = previous.operation_schedule[operation];
    if (before && before.pattern_id !== after.pattern_id) {
      transfers.set(operation, { before, after });
    }
  }
  return { steps, transfers };
}

export function summarizeNodeTimings(runs, nodes) {
  const leaves = new Map(nodes.filter((node) => node.role === 'leaf').map((node) => [node.patternId, node.id]));
  const computeNodes = new Map(nodes.flatMap((node) => (node.ops || []).map((op) => [op, node.id])));
  const totals = new Map();

  for (const run of runs) {
    const sampleTimes = new Map();
    for (const trace of run.pattern_traces || []) {
      const id = leaves.get(trace.pattern_id);
      if (id && trace.status !== 'skipped' && Number.isFinite(trace.elapsed_ms)) {
        sampleTimes.set(id, trace.elapsed_ms);
      }
    }
    for (const trace of run.operation_traces || []) {
      const id = computeNodes.get(trace.operation_id);
      if (id && trace.status === 'completed' && !trace.reused && Number.isFinite(trace.elapsed_ms)) {
        sampleTimes.set(id, (sampleTimes.get(id) ?? 0) + trace.elapsed_ms);
      }
    }
    for (const [id, ms] of sampleTimes) {
      const total = totals.get(id) ?? { ms: 0, samples: 0 };
      total.ms += ms;
      total.samples += 1;
      totals.set(id, total);
    }
  }

  return Object.fromEntries([...totals].map(([id, { ms, samples }]) => [id, { meanMs: ms / samples, samples }]));
}
