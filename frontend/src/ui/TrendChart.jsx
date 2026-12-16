import { useLayoutEffect, useRef, useState } from "react";
import { date } from "../lib/format.js";

const HEIGHT = 170;
const PAD = { top: 12, right: 14, bottom: 22, left: 34 };

// Score of each run over time: one line, 0–100. The runs below the chart are its table.
export default function TrendChart({ points }) {
  const box = useRef(null);
  const [width, setWidth] = useState(0);
  const [at, setAt] = useState(null);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);
  const times = points.map(point => new Date(point.finished_at).getTime());
  const [first, last] = [times[0], times.at(-1)];
  const x = time => PAD.left + ((time - first) / Math.max(1, last - first)) * Math.max(0, width - PAD.left - PAD.right);
  const y = score => PAD.top + (1 - score / 100) * (HEIGHT - PAD.top - PAD.bottom);
  const line = points.map((point, index) => `${index ? "L" : "M"}${x(times[index]).toFixed(1)},${y(point.score).toFixed(1)}`).join("");
  const sameDay = last - first < 36 * 3600 * 1000;
  const tick = time => new Date(time).toLocaleString(undefined, sameDay ? { hour: "numeric", minute: "2-digit" } : { month: "short", day: "numeric" });
  const move = event => {
    const pointer = event.clientX - box.current.getBoundingClientRect().left;
    setAt(times.reduce((best, time, index) => (Math.abs(x(time) - pointer) < Math.abs(x(times[best]) - pointer) ? index : best), 0));
  };
  const keys = event => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    setAt(current => Math.max(0, Math.min(points.length - 1, (current ?? points.length - 1) + (event.key === "ArrowLeft" ? -1 : 1))));
  };
  const shown = at === null ? null : points[at];
  return (
    <div ref={box} className="relative" onPointerMove={move} onPointerLeave={() => setAt(null)}>
      {width > 0 && (
        <svg width={width} height={HEIGHT} role="img" tabIndex={0} onKeyDown={keys} onBlur={() => setAt(null)} className="block rounded-lg"
          aria-label={`Health score from ${date(points[0].finished_at)} to ${date(points.at(-1).finished_at)}: now ${points.at(-1).score}, lowest ${Math.min(...points.map(point => point.score))}. Use the arrow keys to read each run.`}>
          {[0, 50, 100].map(value => (
            <g key={value}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y(value)} y2={y(value)} className="stroke-line" strokeWidth="1" />
              <text x={PAD.left - 8} y={y(value) + 4} textAnchor="end" className="fill-muted text-[11px] tabular-nums">{value}</text>
            </g>
          ))}
          <text x={PAD.left} y={HEIGHT - 5} className="fill-muted text-[11px]">{tick(first)}</text>
          <text x={width - PAD.right} y={HEIGHT - 5} textAnchor="end" className="fill-muted text-[11px]">{tick(last)}</text>
          {shown && <line x1={x(times[at])} x2={x(times[at])} y1={PAD.top} y2={HEIGHT - PAD.bottom} className="stroke-muted" strokeWidth="1" />}
          <path d={line} fill="none" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" className="stroke-brand-600 dark:stroke-[#8f6dff]" />
          <circle cx={x(times[at ?? points.length - 1])} cy={y((shown || points.at(-1)).score)} r="4" strokeWidth="2" className="fill-brand-600 stroke-canvas dark:fill-[#8f6dff] dark:stroke-panel" />
        </svg>
      )}
      {shown && (
        <div role="status" className="pointer-events-none absolute top-0 z-10 rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-xs shadow-lg dark:bg-raised" style={{ left: Math.min(Math.max(0, x(times[at]) + 10), Math.max(0, width - 170)) }}>
          <p className="font-semibold tabular-nums">Score {shown.score}</p><p className="whitespace-nowrap text-muted">{date(shown.finished_at)}</p>
        </div>
      )}
    </div>
  );
}
