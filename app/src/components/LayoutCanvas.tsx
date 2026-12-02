import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { parseCf2, toSvgPath } from "../lib/cf2";
import type { SheetLayout } from "../lib/protocol";
import { fmtIn } from "../lib/units";

const MM_PER_IN = 25.4;

interface ViewBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface Props {
  layout: SheetLayout;
  fitToken: number;
  onZoom?: (pxPerMm: number) => void;
}

function sheetFitBox(sheetWIn: number, sheetHIn: number): ViewBox {
  const w = Math.max(sheetWIn * MM_PER_IN, 10);
  const h = Math.max(sheetHIn * MM_PER_IN, 10);
  const pad = Math.max(w, h) * 0.09;
  // y is negated when drawing (SVG y-down, model y-up), so sheet spans x: [0, w], y: [-h, 0].
  return { x: -pad, y: -h - pad, w: w + 2 * pad, h: h + 2 * pad };
}

export function LayoutCanvas({ layout, fitToken, onZoom }: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const sheetW = layout.sheet_in.width;
  const sheetH = layout.sheet_in.height;
  const wMm = sheetW * MM_PER_IN;
  const hMm = sheetH * MM_PER_IN;

  const fit = useMemo(() => sheetFitBox(sheetW, sheetH), [sheetW, sheetH]);
  const [view, setView] = useState<ViewBox>(() => fit);
  const drag = useRef<{ x: number; y: number } | null>(null);
  const fitRef = useRef<ViewBox>(fit);
  fitRef.current = fit;

  useEffect(() => setView(fit), [fit, fitToken]);

  const parsed = useMemo(() => {
    if (!layout.cf2) return null;
    try {
      return parseCf2(layout.cf2);
    } catch {
      return null;
    }
  }, [layout.cf2]);

  const paths = useMemo(
    () => (parsed ? parsed.primitives.map((p, i) => ({ key: i, type: p.type, d: toSvgPath(p) })) : []),
    [parsed],
  );

  const scale = useCallback(() => {
    const ctm = svgRef.current?.getScreenCTM();
    return ctm ? ctm.a : 1;
  }, []);

  useEffect(() => {
    if (!onZoom) return;
    const id = requestAnimationFrame(() => onZoom(scale()));
    return () => cancelAnimationFrame(id);
  }, [view, onZoom, scale]);

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const ctm = svg.getScreenCTM();
      if (!ctm) return;
      const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(ctm.inverse());
      const delta = Math.max(-200, Math.min(200, e.deltaY));
      setView((v) => {
        const f0 = fitRef.current;
        const f = Math.min(Math.max(Math.exp(delta * 0.0015), (f0.w * 1e-3) / v.w), (f0.w * 20) / v.w);
        return { x: p.x - (p.x - v.x) * f, y: p.y - (p.y - v.y) * f, w: v.w * f, h: v.h * f };
      });
    };
    svg.addEventListener("wheel", onWheel, { passive: false });
    return () => svg.removeEventListener("wheel", onWheel);
  }, []);

  const m = layout.margins_in;
  const gMm = m.gripper_in * MM_PER_IN;
  const tTopMm = m.trim_top_in * MM_PER_IN;
  const tLeftMm = m.trim_left_in * MM_PER_IN;
  const tRightMm = m.trim_right_in * MM_PER_IN;
  const strokeThin = Math.max(wMm, hMm) * 0.0018;
  const fontSize = Math.max(wMm, hMm) * 0.022;
  const labelSize = Math.max(wMm, hMm) * 0.017;

  const endDrag = () => {
    drag.current = null;
  };

  return (
    <svg
      ref={svgRef}
      role="img"
      aria-label={`Multi-up sheet layout: ${layout.ups}-up on ${fmtIn(sheetW)} x ${fmtIn(sheetH)} in sheet`}
      className="canvas"
      viewBox={`${view.x} ${view.y} ${view.w} ${view.h}`}
      preserveAspectRatio="xMidYMid meet"
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        drag.current = { x: e.clientX, y: e.clientY };
        e.currentTarget.setPointerCapture(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (!drag.current) return;
        const s = scale();
        if (!Number.isFinite(s) || s <= 0) return;
        const dx = (e.clientX - drag.current.x) / s;
        const dy = (e.clientY - drag.current.y) / s;
        drag.current = { x: e.clientX, y: e.clientY };
        setView((v) => ({ ...v, x: v.x - dx, y: v.y - dy }));
      }}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      onLostPointerCapture={endDrag}
      onDoubleClick={() => setView(fit)}
    >
      {/* Corrugated sheet background */}
      <rect
        x={0}
        y={-hMm}
        width={wMm}
        height={hMm}
        fill="rgba(210, 180, 140, 0.14)"
        stroke="currentColor"
        strokeOpacity={0.55}
        strokeWidth={strokeThin * 1.4}
      />

      {/* Gripper margin band at bottom (y = 0 .. gripper_in -> SVG y = -gMm .. 0) */}
      {gMm > 0 && (
        <g aria-label="Gripper margin">
          <rect
            x={0}
            y={-gMm}
            width={wMm}
            height={gMm}
            fill="rgba(217, 119, 6, 0.22)"
            stroke="rgba(217, 119, 6, 0.65)"
            strokeWidth={strokeThin}
          />
          <text
            x={tLeftMm + fontSize * 0.4}
            y={-gMm * 0.28}
            fontSize={labelSize * 0.82}
            fill="rgba(180, 83, 9, 0.95)"
          >
            Gripper {fmtIn(m.gripper_in)}"
          </text>
        </g>
      )}

      {/* Usable margin rectangle (dashed) */}
      <rect
        x={tLeftMm}
        y={-(hMm - tTopMm)}
        width={Math.max(0, wMm - tLeftMm - tRightMm)}
        height={Math.max(0, hMm - gMm - tTopMm)}
        fill="none"
        stroke="currentColor"
        strokeOpacity={0.28}
        strokeWidth={strokeThin}
        strokeDasharray={`${strokeThin * 5} ${strokeThin * 4}`}
      />

      {/* Subtle fill behind each placed up */}
      {layout.placements.map((up) => (
        <rect
          key={`bg-${up.index}`}
          x={up.x * MM_PER_IN}
          y={-(up.y + up.height_in) * MM_PER_IN}
          width={up.width_in * MM_PER_IN}
          height={up.height_in * MM_PER_IN}
          fill="var(--card)"
          fillOpacity={0.75}
        />
      ))}

      {/* Composed dieline paths */}
      {paths.map((p) => (
        <path key={p.key} d={p.d} className={`ln ln-${p.type}`} />
      ))}

      {/* Highlighted shared-cut (common-line) segments */}
      {layout.shared_cuts?.map(([a, b], idx) => (
        <line
          key={`sh-${idx}`}
          x1={a[0] * MM_PER_IN}
          y1={-a[1] * MM_PER_IN}
          x2={b[0] * MM_PER_IN}
          y2={-b[1] * MM_PER_IN}
          stroke="#dc2626"
          strokeWidth={strokeThin * 2.2}
          strokeLinecap="round"
        />
      ))}

      {/* Up index & rotation markers */}
      {layout.placements.map((up) => {
        const cx = (up.x + up.width_in / 2) * MM_PER_IN;
        const cy = -(up.y + up.height_in / 2) * MM_PER_IN;
        const tag = `#${up.index + 1}${up.rotation_deg ? ` (${up.rotation_deg}°)` : ""}`;
        return (
          <text
            key={`lbl-${up.index}`}
            x={cx}
            y={cy}
            textAnchor="middle"
            dominantBaseline="central"
            fontSize={labelSize}
            fill="currentColor"
            fillOpacity={0.55}
            fontWeight={600}
          >
            {tag}
          </text>
        );
      })}

      {/* Sheet dimensions & flute direction indicator */}
      <text
        x={wMm / 2}
        y={-hMm - fontSize * 0.7}
        textAnchor="middle"
        fontSize={fontSize}
        fill="currentColor"
        fillOpacity={0.8}
        fontWeight={500}
      >
        Sheet W: {fmtIn(sheetW)} in
      </text>
      <text
        x={wMm + fontSize * 0.6}
        y={-hMm / 2}
        textAnchor="start"
        dominantBaseline="central"
        fontSize={fontSize}
        fill="currentColor"
        fillOpacity={0.8}
        fontWeight={500}
      >
        H: {fmtIn(sheetH)}"
      </text>
      <text
        x={0}
        y={-hMm - fontSize * 0.7}
        textAnchor="start"
        fontSize={labelSize}
        fill="#2563eb"
        fontWeight={600}
      >
        {layout.sheet_flute === "y" ? "Flutes ↑ (Y)" : "Flutes → (X)"}
      </text>
    </svg>
  );
}
