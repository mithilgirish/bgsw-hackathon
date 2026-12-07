"use client";

import "@xyflow/react/dist/style.css";
import { Controls, MarkerType, Position, ReactFlow, type Edge, type Node } from "@xyflow/react";
import { useMemo } from "react";
import type { ResultPayload } from "@/types/contracts";
import { clock, humanize } from "./format";
import type { OpenEvidence } from "./Overview";
import { RiskBadge, Section } from "./ui";

const COLUMN = 230;
const ROW = 100;

/**
 * A tree of each card's strongest link, so the graph stays readable. The root cause is
 * preferred as parent; otherwise the heaviest link from an earlier event.
 */
function layout(result: ResultPayload): { nodes: Node[]; edges: Edge[]; hidden: number } {
  const { nodes, edges, root_cause_node } = result.evidence_graph;
  const ordered = [...nodes].sort((a, b) => a.first_seen.localeCompare(b.first_seen));
  const depth = new Map<string, number>();
  const used = new Map<number, number>(); // column -> cards placed
  const links: Edge[] = [];

  const flowNodes = ordered.map((node): Node => {
    const incoming = edges
      .filter((e) => e.target === node.id && depth.has(e.source))
      .sort(
        (a, b) =>
          Number(b.source === root_cause_node) - Number(a.source === root_cause_node) ||
          b.weight - a.weight,
      );
    const parent = incoming[0];
    const column = parent ? depth.get(parent.source)! + 1 : 0;
    const row = used.get(column) ?? 0;
    depth.set(node.id, column);
    used.set(column, row + 1);

    if (parent) {
      const fromRoot = parent.source === root_cause_node;
      const color = fromRoot ? "var(--ct-red)" : "var(--ct-line-strong)";
      links.push({
        id: `${parent.source}->${node.id}`,
        source: parent.source,
        target: node.id,
        style: { stroke: color, strokeWidth: fromRoot ? 1.5 : 1, strokeDasharray: parent.dependency ? "5 3" : undefined },
        markerEnd: { type: MarkerType.ArrowClosed, color },
      });
    }

    const root = node.id === root_cause_node;
    return {
      id: node.id,
      position: { x: column * COLUMN, y: row * ROW },
      className: root ? "ct-node ct-node-root" : "ct-node",
      ariaLabel: `${humanize(node.signal)} on ${node.node}${root ? ", likely root cause" : ""}`,
      data: {
        label: (
          <>
            {root && <span className="ct-node-tag">Likely root cause</span>}
            <strong>{humanize(node.signal)}</strong>
            <span>{node.node}</span>
            <span>
              {clock(node.first_seen)} · {node.count}×
            </span>
          </>
        ),
      },
      sourcePosition: Position.Right,
      targetPosition: Position.Left,
    };
  });

  return { nodes: flowNodes, edges: links, hidden: edges.length - links.length };
}

export function RootCause({ result, onEvidence }: { result: ResultPayload; onEvidence: OpenEvidence }) {
  const graph = useMemo(() => layout(result), [result]);
  const byId = new Map(result.evidence_graph.nodes.map((n) => [n.id, n]));
  const open = (id: string) => {
    const node = byId.get(id);
    if (node) onEvidence(node.event_ids, `${humanize(node.signal)} on ${node.node}`);
  };

  return (
    <Section title="Root cause" note={result.root_cause.explanation}>
      <div className="ct-split ct-split-wide">
        <div className="ct-graph">
          <div className="ct-graph-canvas">
            <ReactFlow
              key={result.run_id}
              nodes={graph.nodes}
              edges={graph.edges}
              fitView
              fitViewOptions={{ padding: 0.12, maxZoom: 1 }}
              minZoom={0.2}
              nodesDraggable={false}
              nodesConnectable={false}
              preventScrolling={false}
              zoomOnScroll={false}
              onNodeClick={(_, node) => open(node.id)}
            >
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>
          <p className="ct-muted">
            Select a card to read its log lines. Arrows show order and shared containers or machines,
            not proven cause. Dashed arrows follow a known service dependency.
            {graph.hidden > 0 && ` ${graph.hidden} weaker links are not drawn.`}
          </p>
        </div>

        <ol className="ct-timeline" aria-label="Event timeline">
          {result.timeline.map((entry) => (
            <li key={`${entry.event_id}-${entry.signal}`}>
              <button
                type="button"
                onClick={() => onEvidence([entry.event_id], `${humanize(entry.signal)} on ${entry.node}`)}
              >
                <time>{clock(entry.timestamp)}</time>
                <span>
                  <strong>{humanize(entry.signal)}</strong>
                  <span className="ct-muted">
                    {entry.service} · {entry.node} · {entry.count}×
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ol>
      </div>

      <details className="ct-data">
        <summary>Show graph nodes as a list</summary>
        <ul className="ct-node-list">
          {result.evidence_graph.nodes.map((node) => (
            <li key={node.id}>
              <RiskBadge risk={node.severity} />
              <button type="button" className="ct-link" onClick={() => open(node.id)}>
                {humanize(node.signal)} on {node.node}
              </button>
            </li>
          ))}
        </ul>
      </details>
    </Section>
  );
}
