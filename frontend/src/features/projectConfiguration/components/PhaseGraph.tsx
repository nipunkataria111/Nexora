import { useId, useLayoutEffect, useRef, useState, type DragEvent } from "react";
import { joinClassNames } from "../../../utils/joinClassNames";
import type { PlanPhase } from "../types";
import { connectorPath, toPhaseColumns } from "./phaseLayout";
import styles from "./PhaseGraph.module.scss";

interface PhaseGraphProps {
  phases: readonly PlanPhase[];
  selectedId: string | null;
  /** false: cards can be opened but not dragged. */
  canReorder: boolean;
  onSelect: (phaseId: string) => void;
  /** A card was dropped on another: it takes that phase's place (0-based). */
  onMove: (phaseId: string, toIndex: number) => void;
}

interface Connector {
  key: string;
  path: string;
}

/** The phases as cards joined by dependency arrows, read left to right. */
export function PhaseGraph({ phases, selectedId, canReorder, onSelect, onMove }: PhaseGraphProps) {
  const cardsRef = useRef(new Map<string, HTMLButtonElement>());
  const canvasRef = useRef<HTMLDivElement>(null);
  const draggedIdRef = useRef<string | null>(null);
  const [connectors, setConnectors] = useState<Connector[]>([]);
  const arrowId = useId();
  const nameById = new Map(phases.map((phase) => [phase.id, phase.name]));
  const listNames = (ids: readonly string[]) => ids.map((id) => nameById.get(id)).join(", ");

  // Arrows follow wherever the cards ended up, so they are measured after layout.
  useLayoutEffect(() => {
    function measure() {
      const boxOf = (id: string) => {
        const card = cardsRef.current.get(id);
        return card
          ? {
              left: card.offsetLeft,
              top: card.offsetTop,
              width: card.offsetWidth,
              height: card.offsetHeight,
            }
          : null;
      };
      setConnectors(
        phases.flatMap((phase) =>
          phase.dependsOn.flatMap((dependencyId) => {
            const from = boxOf(dependencyId);
            const to = boxOf(phase.id);
            const key = `${dependencyId}-${phase.id}`;
            return from && to ? [{ key, path: connectorPath(from, to) }] : [];
          }),
        ),
      );
    }
    measure();
    if (typeof ResizeObserver === "undefined" || !canvasRef.current) return;
    const observer = new ResizeObserver(measure);
    observer.observe(canvasRef.current);
    return () => observer.disconnect();
  }, [phases]);

  function drop(event: DragEvent, targetId: string) {
    event.preventDefault();
    const draggedId = draggedIdRef.current;
    draggedIdRef.current = null;
    if (draggedId && draggedId !== targetId) {
      onMove(
        draggedId,
        phases.findIndex((phase) => phase.id === targetId),
      );
    }
  }

  return (
    <div className={styles.scroller}>
      <div ref={canvasRef} className={styles.canvas}>
        <svg className={styles.connectors} width="100%" height="100%" aria-hidden="true">
          <defs>
            <marker
              id={arrowId}
              viewBox="0 0 8 8"
              refX="7"
              refY="4"
              markerWidth="8"
              markerHeight="8"
              markerUnits="userSpaceOnUse"
              orient="auto"
            >
              <path d="M 0 0 L 8 4 L 0 8 z" className={styles.arrowHead} />
            </marker>
          </defs>
          {connectors.map((connector) => (
            <path
              key={connector.key}
              d={connector.path}
              className={styles.connector}
              markerEnd={`url(#${arrowId})`}
            />
          ))}
        </svg>
        {toPhaseColumns(phases).map((column) => (
          <ul key={column[0].id} className={styles.column}>
            {column.map((phase) => {
              return (
                <li key={phase.id}>
                  <button
                    type="button"
                    ref={(card) => {
                      if (card) cardsRef.current.set(phase.id, card);
                      else cardsRef.current.delete(phase.id);
                    }}
                    className={joinClassNames(
                      styles.card,
                      phase.id === selectedId && styles.cardSelected,
                    )}
                    aria-pressed={phase.id === selectedId}
                    draggable={canReorder}
                    onDragStart={(event) => {
                      draggedIdRef.current = phase.id;
                      // Firefox only starts a drag that carries data.
                      event.dataTransfer?.setData("text/plain", phase.id);
                    }}
                    onDragOver={(event) => {
                      if (canReorder) event.preventDefault();
                    }}
                    onDrop={(event) => drop(event, phase.id)}
                    onClick={() => onSelect(phase.id)}
                  >
                    <span className={styles.name}>
                      <span className={styles.position}>{phase.position}</span>
                      {phase.name}
                    </span>
                    {phase.workflows.length + phase.hiddenWorkflowCount > 0 && (
                      <span className={styles.note}>
                        {`${phase.workflows.length + phase.hiddenWorkflowCount} workflows`}
                      </span>
                    )}
                    <span className={styles.note}>
                      {phase.dependsOn.length > 0 ? `After ${listNames(phase.dependsOn)}` : "First"}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        ))}
      </div>
    </div>
  );
}
