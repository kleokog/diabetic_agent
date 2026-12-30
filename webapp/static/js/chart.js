import { formatTime, minutesOfDay } from "./format.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const MAX_GAP_MINUTES = 40;
const PADDING = { top: 28, right: 12, bottom: 26, left: 34 };
const EVENT_ICON = 16;
const MEAL_BADGE_W = 28;
const MEAL_BADGE_H = 20;
const BASE_HEIGHT = 248;
const MARKER_WIDTH = 26;
const MARKER_ROW_HEIGHT = 20;
const MACRO_ROW_HEIGHT = 16;
const MACRO_ROWS = [
  { key: "carbs", label: "Carbs", colour: "#c47a2c" },
  { key: "fat", label: "Fat", colour: "#5a5fc7" },
  { key: "protein", label: "Protein", colour: "#2f8a6b" },
];

function macroText(value) {
  if (value == null || Number.isNaN(Number(value))) return "–";
  const n = Number(value);
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

function el(name, attrs = {}) {
  const node = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function isWalking(activity) {
  const name = String(activity || "").trim().toLowerCase();
  return name === "walking" || name === "walk" || name === "hike" || name === "hiking" || name.includes("walk");
}

function mealBadgeLetter(label) {
  const name = String(label || "Meal").trim().toLowerCase();
  if (name.startsWith("breakfast") || name === "b") return "B";
  if (name.startsWith("lunch") || name === "l") return "L";
  if (name.startsWith("dinner") || name === "d") return "D";
  if (name.startsWith("snack") || name === "s") return "S";
  return (label || "M").trim().charAt(0).toUpperCase() || "M";
}

function appendMealMark(svg, px, label) {
  // Letter chips (B/L/D) stay readable at chart scale; tiny cutlery icons do not.
  const group = el("g", {
    class: "event-mark event-meal",
    transform: `translate(${(px - MEAL_BADGE_W / 2).toFixed(1)}, 3)`,
  });
  group.append(el("rect", {
    class: "event-mark-bg",
    x: 0, y: 0, width: MEAL_BADGE_W, height: MEAL_BADGE_H, rx: 6,
  }));
  const letter = el("text", {
    class: "event-mark-letter",
    x: MEAL_BADGE_W / 2,
    y: 14.5,
    "text-anchor": "middle",
  });
  letter.textContent = mealBadgeLetter(label);
  group.append(letter);
  svg.append(group);
}

function appendActivityMark(svg, px, kind) {
  const group = el("g", {
    class: `event-mark event-${kind}`,
    transform: `translate(${(px - EVENT_ICON / 2).toFixed(1)}, 5)`,
  });
  group.append(el("circle", {
    class: "event-mark-bg",
    cx: EVENT_ICON / 2,
    cy: EVENT_ICON / 2,
    r: EVENT_ICON / 2 + 1,
  }));
  group.append(el("use", {
    href: kind === "walk" ? "#i-walk" : "#i-dumbbell",
    width: String(EVENT_ICON),
    height: String(EVENT_ICON),
  }));
  svg.append(group);
}

/**
 * Draws one day of glucose: the goal band shaded, the line coloured by range,
 * scan readings as dots, and a hover/touch cursor with the exact value.
 */
export function renderDayChart(container, tooltip, {
  readings,
  insulin = [],
  meals = [],
  workouts = [],
  targetLow,
  targetHigh,
}) {
  container.querySelectorAll("svg, .chart-empty").forEach((node) => node.remove());
  tooltip.hidden = true;

  if (!readings.length && !insulin.length && !meals.length && !workouts.length) {
    container.style.height = "";
    const empty = document.createElement("div");
    empty.className = "chart-empty";
    empty.textContent = "No readings for this day";
    container.prepend(empty);
    return;
  }

  const width = container.clientWidth;
  const leftPad = meals.length ? 52 : PADDING.left;
  const innerW = width - leftPad - PADDING.right;
  const xOf = (minutes) => leftPad + (minutes / 1440) * innerW;

  // Insulin markers sit in rows under the plot; a marker drops to the next row when it would overlap.
  const markerRows = [];
  const markers = insulin.map((dose) => {
    const minutes = minutesOfDay(dose.t);
    const px = xOf(minutes);
    let row = markerRows.findIndex((lastX) => px - lastX >= MARKER_WIDTH + 2);
    if (row === -1) {
      row = markerRows.length;
      markerRows.push(px);
    } else {
      markerRows[row] = px;
    }
    return { ...dose, minutes, px, row };
  });

  const mealLanes = [];
  const mealMarks = meals.map((meal) => {
    const minutes = minutesOfDay(meal.t);
    const px = xOf(minutes);
    let lane = mealLanes.findIndex((lastX) => px - lastX >= 28);
    if (lane === -1) {
      lane = mealLanes.length;
      mealLanes.push(px);
    } else {
      mealLanes[lane] = px;
    }
    return { ...meal, minutes, px, lane };
  });
  const mealLaneCount = Math.max(1, mealLanes.length);

  const markerSpace = markerRows.length ? markerRows.length * MARKER_ROW_HEIGHT + 8 : 0;
  const macroSpace = meals.length ? MACRO_ROWS.length * MACRO_ROW_HEIGHT * mealLaneCount + 10 : 0;
  container.style.height = `${BASE_HEIGHT + markerSpace + macroSpace}px`;

  const height = container.clientHeight;
  const bottom = PADDING.bottom + markerSpace + macroSpace;
  const innerH = height - PADDING.top - bottom;

  const maxValue = Math.max(260, ...readings.map((r) => r.v)) + 10;
  const minValue = Math.min(40, ...readings.map((r) => r.v));
  const x = xOf;
  const y = (value) => PADDING.top + (1 - (value - minValue) / (maxValue - minValue)) * innerH;

  const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "Glucose over the day" });

  // The line colour follows the value: a vertical gradient with hard stops at the thresholds.
  const gradientId = "glucose-gradient";
  const defs = el("defs");
  const gradient = el("linearGradient", { id: gradientId, gradientUnits: "userSpaceOnUse", x1: 0, x2: 0, y1: y(maxValue), y2: y(minValue) });
  const stops = [
    [maxValue, "--very-high"], [251, "--very-high"], [250, "--high"], [targetHigh + 1, "--high"],
    [targetHigh, "--in-range"], [targetLow, "--in-range"], [targetLow - 1, "--low"], [54, "--low"],
    [53, "--very-low"], [minValue, "--very-low"],
  ];
  for (const [value, colour] of stops) {
    const offset = Math.min(1, Math.max(0, (maxValue - value) / (maxValue - minValue)));
    gradient.append(el("stop", { offset, "stop-color": cssVar(colour) }));
  }
  defs.append(gradient);
  svg.append(defs);

  svg.append(el("rect", { class: "target-band", x: leftPad, width: innerW, y: y(targetHigh), height: y(targetLow) - y(targetHigh), rx: 4 }));
  svg.append(el("line", { class: "low-line", x1: leftPad, x2: leftPad + innerW, y1: y(70), y2: y(70) }));

  for (const value of [targetLow, targetHigh, 250]) {
    const label = el("text", { class: "axis-label", x: leftPad - 8, y: y(value) + 4, "text-anchor": "end" });
    label.textContent = value;
    svg.append(label);
  }
  for (const hour of [0, 4, 8, 12, 16, 20, 24]) {
    svg.append(el("line", { class: "grid-line", x1: x(hour * 60), x2: x(hour * 60), y1: PADDING.top + innerH, y2: PADDING.top + innerH + 4 }));
    const label = el("text", { class: "axis-label", x: x(hour * 60), y: height - 6, "text-anchor": hour === 0 ? "start" : hour === 24 ? "end" : "middle" });
    label.textContent = `${String(hour).padStart(2, "0")}:00`;
    svg.append(label);
  }

  const sensor = readings.filter((r) => r.kind === "sensor");
  const lineSource = sensor.length ? sensor : readings;
  let path = "";
  let previous = null;
  for (const reading of lineSource) {
    const minutes = minutesOfDay(reading.t);
    const move = previous === null || minutes - previous > MAX_GAP_MINUTES;
    path += `${move ? "M" : "L"}${x(minutes).toFixed(1)},${y(reading.v).toFixed(1)}`;
    previous = minutes;
  }
  svg.append(el("path", { class: "glucose-line", d: path, stroke: `url(#${gradientId})` }));

  if (sensor.length) {
    for (const reading of readings.filter((r) => r.kind !== "sensor")) {
      svg.append(el("circle", { class: "scan-dot", cx: x(minutesOfDay(reading.t)), cy: y(reading.v), r: 3.5, fill: `url(#${gradientId})` }));
    }
  }

  const plotBottom = PADDING.top + innerH;

  // Meals and workouts: top event ticks so eating/exercise show on the glucose day.
  const eventMarks = [
    ...meals.map((m) => ({ minutes: minutesOfDay(m.t), kind: "meal", label: m.label || "Meal", detail: m.carbs != null ? `${Math.round(m.carbs)} g carbs` : "" })),
    ...workouts.map((w) => {
      const walk = isWalking(w.activity);
      return {
        minutes: minutesOfDay(w.t),
        kind: walk ? "walk" : "training",
        label: w.activity || (walk ? "Walk" : "Workout"),
        detail: w.duration_min != null ? `${Math.round(w.duration_min)} min` : "",
      };
    }),
  ];
  for (const mark of eventMarks) {
    const px = x(mark.minutes);
    svg.append(el("line", {
      class: `event-line event-${mark.kind}`,
      x1: px, x2: px, y1: PADDING.top, y2: plotBottom,
    }));
    if (mark.kind === "meal") appendMealMark(svg, px, mark.label);
    else appendActivityMark(svg, px, mark.kind);
  }

  for (const marker of markers) {
    svg.append(el("line", { class: `dose-line dose-${marker.kind}`, x1: marker.px, x2: marker.px, y1: PADDING.top, y2: plotBottom }));
    const top = plotBottom + 8 + marker.row * MARKER_ROW_HEIGHT;
    const group = el("g", { class: `dose dose-${marker.kind}` });
    group.append(el("rect", { x: marker.px - MARKER_WIDTH / 2, y: top, width: MARKER_WIDTH, height: 16, rx: 8 }));
    const label = el("text", { x: marker.px, y: top + 11.5, "text-anchor": "middle" });
    label.textContent = marker.units === null ? "?" : String(marker.units).replace(/\.0$/, "");
    group.append(label);
    svg.append(group);
  }

  if (meals.length) {
    const macroTop = plotBottom + markerSpace + 8;
    const rowHeight = MACRO_ROW_HEIGHT * mealLaneCount;
    MACRO_ROWS.forEach((row, rowIndex) => {
      const rowTop = macroTop + rowIndex * rowHeight;
      const label = el("text", {
        class: "macro-label",
        x: leftPad - 6,
        y: rowTop + 12,
        "text-anchor": "end",
        fill: row.colour,
      });
      label.textContent = row.label;
      svg.append(label);
      svg.append(el("line", {
        class: "macro-guide",
        x1: leftPad,
        x2: leftPad + innerW,
        y1: rowTop + rowHeight - 1,
        y2: rowTop + rowHeight - 1,
      }));
      for (const meal of mealMarks) {
        const value = el("text", {
          class: "macro-value",
          x: meal.px,
          y: rowTop + 12 + meal.lane * MACRO_ROW_HEIGHT,
          "text-anchor": "middle",
          fill: row.colour,
        });
        value.textContent = macroText(meal[row.key]);
        svg.append(value);
      }
    });
  }

  const cursorLine = el("line", { class: "cursor-line", y1: PADDING.top, y2: PADDING.top + innerH, visibility: "hidden" });
  const cursorDot = el("circle", { class: "cursor-dot", r: 5, visibility: "hidden", stroke: `url(#${gradientId})` });
  svg.append(cursorLine, cursorDot);
  container.prepend(svg);

  const points = readings.map((r) => ({ ...r, minutes: minutesOfDay(r.t) }));
  const hide = () => {
    cursorLine.setAttribute("visibility", "hidden");
    cursorDot.setAttribute("visibility", "hidden");
    tooltip.hidden = true;
  };
  svg.addEventListener("pointermove", (event) => {
    if (!points.length) return;
    const rect = svg.getBoundingClientRect();
    const minutes = ((event.clientX - rect.left - leftPad) / innerW) * 1440;
    const nearest = points.reduce((best, p) => (Math.abs(p.minutes - minutes) < Math.abs(best.minutes - minutes) ? p : best));
    if (Math.abs(nearest.minutes - minutes) > MAX_GAP_MINUTES) return hide();
    const px = x(nearest.minutes);
    const py = y(nearest.v);
    cursorLine.setAttribute("x1", px);
    cursorLine.setAttribute("x2", px);
    cursorDot.setAttribute("cx", px);
    cursorDot.setAttribute("cy", py);
    cursorLine.setAttribute("visibility", "visible");
    cursorDot.setAttribute("visibility", "visible");
    const nearbyDoses = markers
      .filter((m) => Math.abs(m.minutes - nearest.minutes) <= 10)
      .map((m) => `${m.units ?? "?"} u ${m.kind === "long" ? "long-acting" : "rapid"}`);
    const nearbyEvents = eventMarks
      .filter((m) => Math.abs(m.minutes - nearest.minutes) <= 20)
      .map((m) => [m.label, m.detail].filter(Boolean).join(" "));
    const nearbyMeals = meals
      .filter((m) => Math.abs(minutesOfDay(m.t) - nearest.minutes) <= 20)
      .map((m) => `${m.label || "Meal"} ${macroText(m.carbs)} g carbs, ${macroText(m.fat)} g fat, ${macroText(m.protein)} g protein`);
    tooltip.textContent = [
      `${formatTime(nearest.t)} · ${nearest.v} mg/dL${nearest.kind === "scan" ? " · scan" : ""}`,
      ...nearbyDoses,
      ...nearbyEvents,
      ...nearbyMeals,
    ].join(" · ");
    tooltip.style.left = `${Math.min(Math.max(px, 70), width - 70)}px`;
    tooltip.style.top = `${Math.max(py - 44, -8)}px`;
    tooltip.hidden = false;
  });
  svg.addEventListener("pointerleave", hide);
}
