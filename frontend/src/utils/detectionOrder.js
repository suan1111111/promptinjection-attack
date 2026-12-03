export function reorderSiblingBranch(tree, sourceId, targetId, placement) {
  if (sourceId === targetId) return null
  const parent = tree.nodes.find((node) => node.children.includes(sourceId))
  if (!parent?.children.includes(targetId)) return null

  const children = parent.children.filter((id) => id !== sourceId)
  const insertion = children.indexOf(targetId) + (placement === 'after' ? 1 : 0)
  if (insertion === parent.children.indexOf(sourceId)) return null

  children.splice(insertion, 0, sourceId)
  return { ...tree, nodes: tree.nodes.map((node) => node === parent ? { ...parent, children } : node) }
}
