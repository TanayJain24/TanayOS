"use client";

import { useMemo } from "react";
import { motion } from "framer-motion";
import { useStore, projectAgentCount, projectHasFailure } from "@/lib/store";
import { useElementSize } from "@/lib/use-size";
import { shipIsWarning } from "@/lib/ship";
import { progressPercent, projectProgress } from "@/lib/progress";
import { Core } from "./core";
import { ProjectNode, type NodeState } from "./project-node";

export function Orbit() {
  const allProjects = useStore((s) => s.projects);
  const projects = useMemo(() => allProjects.filter((p) => p.status !== "ARCHIVED"), [allProjects]);
  const agents = useStore((s) => s.agents);
  const ships = useStore((s) => s.ships);
  const mode = useStore((s) => s.mode);
  const [ref, { width, height }] = useElementSize<HTMLDivElement>();

  const n = Math.max(projects.length, 1);

  // Fit the whole orbit (nodes + their labels) inside the measured box, so nothing
  // ever spills onto the chat panel below or under the top bar above.
  const layout = useMemo(() => {
    if (!width || !height) return null;
    const angles = Array.from({ length: n }, (_, i) => -Math.PI / 2 + (i * 2 * Math.PI) / n);
    const minSin = Math.min(-1, ...angles.map(Math.sin));
    const maxSin = Math.max(...angles.map(Math.sin), 0.3);
    const narrow = width < 640;
    const LABEL = narrow ? 40 : 46; // label block height incl. margin
    const PAD = 8;
    const fit = (node: number) => (height - 2 * PAD - 2 * (node / 2 + LABEL)) / (maxSin - minSin);
    let nodeSize = narrow || height < 520 ? 60 : 76;
    let ry = fit(nodeSize);
    if (ry < 110) {
      nodeSize = 52;
      ry = fit(nodeSize);
    }
    ry = Math.max(40, Math.min(ry, 240));
    const compact = narrow || nodeSize < 76;
    const labelHalf = narrow ? 56 : 88;
    // when height is scarce, spread wider instead so labels stay clear of each other
    const rx = Math.max(90, Math.min(width / 2 - labelHalf - 4, Math.max(ry * 1.7, 330)));
    const cx = width / 2;
    const top = PAD + LABEL + nodeSize / 2;
    const used = ry * (maxSin - minSin) + 2 * (nodeSize / 2 + LABEL) + 2 * PAD;
    const cy = top + ry * -minSin + Math.max(0, (height - used) / 2);
    const coreSize = ry < 80 ? 60 : ry < 100 ? 84 : compact ? 96 : 128;
    return { cx, cy, rx, ry, nodeSize, compact, narrow, coreSize };
  }, [width, height, n]);

  const nodes = useMemo(() => {
    if (!layout) return [];
    return projects.map((p, i) => {
      const angle = -Math.PI / 2 + (i * 2 * Math.PI) / n;
      const agentCount = projectAgentCount(agents, p.id);
      const ship = ships[p.id]?.stage;
      const state: NodeState = {
        agents: agentCount,
        failing: p.status === "BLOCKED" || projectHasFailure(agents, p.id) || shipIsWarning(ship),
        active: p.status === "ACTIVE",
        ship,
        canPromote: ships[p.id]?.can_promote,
        done: !!ships[p.id]?.ready_notice,
        progress: agentCount > 0 ? projectProgress(agents, p.id) : null,
      };
      state.percent = progressPercent(state.progress);
      return {
        p,
        x: layout.cx + layout.rx * Math.cos(angle),
        y: layout.cy + layout.ry * Math.sin(angle),
        labelAbove: Math.sin(angle) < -0.8,
        state,
      };
    });
  }, [projects, agents, ships, layout, n]);

  const totalRunning = nodes.reduce((acc, n) => acc + n.state.agents, 0);

  return (
    <div ref={ref} className="relative h-full w-full">
      {layout && (
        <>
          <svg className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden>
            <ellipse
              cx={layout.cx}
              cy={layout.cy}
              rx={layout.rx}
              ry={layout.ry}
              fill="none"
              stroke="white"
              strokeOpacity={0.06}
              strokeDasharray="2 6"
            />
            <ellipse cx={layout.cx} cy={layout.cy} rx={layout.rx * 0.55} ry={layout.ry * 0.55} fill="none" stroke="white" strokeOpacity={0.03} />
            {nodes.map(({ p, x, y, state }) => {
              const color = p.color ?? "#c9c9d6";
              return (
                <g key={p.id}>
                  <motion.line
                    x1={layout.cx}
                    y1={layout.cy}
                    x2={x}
                    y2={y}
                    stroke={state.failing ? "#fb923c" : color}
                    strokeOpacity={state.active || state.agents ? 0.18 : 0.07}
                    strokeWidth={1}
                    initial={{ pathLength: 0 }}
                    animate={{ pathLength: 1 }}
                    transition={{ duration: 0.9, ease: "easeOut" }}
                  />
                  {state.agents > 0 && (
                    <line
                      x1={layout.cx}
                      y1={layout.cy}
                      x2={x}
                      y2={y}
                      stroke={color}
                      strokeOpacity={0.75}
                      strokeWidth={1.25}
                      strokeDasharray="3 17"
                      strokeLinecap="round"
                      className="animate-dash-flow"
                    />
                  )}
                </g>
              );
            })}
          </svg>

          <Core x={layout.cx} y={layout.cy} running={totalRunning} projects={projects.length} size={layout.coreSize} />

          {nodes.map(({ p, x, y, state, labelAbove }, i) => (
            <ProjectNode
              key={p.id}
              project={p}
              x={x}
              y={y}
              origin={{ x: layout.cx, y: layout.cy }}
              size={layout.nodeSize}
              state={state}
              index={i}
              above={y > layout.cy}
              labelAbove={labelAbove}
              narrow={layout.narrow}
            />
          ))}

          {!projects.length && mode !== "connecting" && (
            <div className="absolute inset-x-0 bottom-6 text-center text-sm text-white/35">No projects registered yet.</div>
          )}
        </>
      )}
    </div>
  );
}
