import { apiGet, apiPost } from "./api.js";

const FEELING_EMOJI = {
  happy: "😊",
  sad: "😢",
  fear: "😨",
  anger: "😠",
  disgust: "🤢",
  surprise: "😲",
};

const $ = (id) => document.getElementById(id);

function localInputValue(date = new Date()) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function localDateValue(date = new Date()) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function selectedDay() {
  return $("journal-day")?.value || localDateValue();
}

function defaultSpan(day) {
  const today = localDateValue();
  if (day === today) {
    const now = new Date();
    const start = new Date(now.getTime() - 30 * 60 * 1000);
    const dayStart = new Date(`${day}T00:00:00`);
    return {
      start: localInputValue(start < dayStart ? dayStart : start),
      end: localInputValue(now),
    };
  }
  return { start: `${day}T12:00`, end: `${day}T12:30` };
}

function bindFeeling(form) {
  const hidden = form.elements.feeling;
  form.querySelectorAll(".feeling-btn").forEach((button) => {
    button.addEventListener("click", () => {
      hidden.value = button.dataset.feeling;
      form.querySelectorAll(".feeling-btn").forEach((other) => {
        other.setAttribute("aria-pressed", other === button ? "true" : "false");
      });
    });
  });
}

function bindStress(form) {
  const label = form.querySelector(".journal-stress-value");
  const sync = () => {
    if (label) label.textContent = form.elements.stress.value;
  };
  form.elements.stress.addEventListener("input", sync);
  sync();
}

function feelingText(feeling) {
  if (!feeling) return "";
  return `${FEELING_EMOJI[feeling] || ""} ${feeling}`.trim();
}

function showMessage(id, text, isError = false) {
  const message = $(id);
  if (!message) return;
  message.hidden = false;
  message.classList.toggle("error", isError);
  message.textContent = text;
}

function addMomentForm({ focus = true } = {}) {
  const host = $("journal-moment-forms");
  const template = $("journal-moment-template");
  if (!host || !template) return;
  const form = template.content.firstElementChild.cloneNode(true);
  const span = defaultSpan(selectedDay());
  form.elements.start.value = span.start;
  form.elements.end.value = span.end;
  bindFeeling(form);
  bindStress(form);
  form.querySelector(".journal-cancel-moment")?.addEventListener("click", () => form.remove());
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    if (!form.elements.feeling.value) {
      showMessage("journal-event-message", "Choose a feeling.", true);
      return;
    }
    button.disabled = true;
    showMessage("journal-event-message", "Saving…");
    try {
      await apiPost("/journal/event", {
        start: form.elements.start.value,
        end: form.elements.end.value,
        stress: Number(form.elements.stress.value),
        feeling: form.elements.feeling.value,
        note: form.elements.note.value.trim() || null,
      });
      form.remove();
      showMessage("journal-event-message", "Saved. Add another with + if you need to.");
      await loadJournal();
      ensureDefaultMomentForm();
    } catch (error) {
      showMessage("journal-event-message", error.message, true);
      button.disabled = false;
    }
  });
  host.append(form);
  if (focus) form.elements.start.focus();
}

function ensureDefaultMomentForm() {
  if (!$("journal-moment-forms")?.children.length) addMomentForm({ focus: false });
}

export function initJournal() {
  const dayInput = $("journal-day");
  if (dayInput && !dayInput.value) dayInput.value = localDateValue();
  dayInput?.addEventListener("change", () => {
    $("journal-moment-forms")?.replaceChildren();
    ensureDefaultMomentForm();
    loadJournal().catch((error) => console.error(error));
  });
  $("journal-add-moment")?.addEventListener("click", () => addMomentForm());
  ensureDefaultMomentForm();

  const dayForm = $("journal-day-form");
  dayForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = dayForm.querySelector("button[type=submit]");
    const note = dayForm.elements.note.value.trim();
    if (!note) {
      showMessage("journal-day-message", "Write the day review first.", true);
      return;
    }
    button.disabled = true;
    showMessage("journal-day-message", "Saving…");
    try {
      await apiPost("/journal/day", { day: selectedDay(), note });
      showMessage("journal-day-message", "Saved. This replaces any earlier review for that day.");
      await loadJournal();
    } catch (error) {
      showMessage("journal-day-message", error.message, true);
    } finally {
      button.disabled = false;
    }
  });
}

export async function loadJournal() {
  const day = selectedDay();
  const data = await apiGet(`/journal?day=${encodeURIComponent(day)}`);
  const events = $("journal-event-list");
  if (events) {
    const items = data.events || [];
    events.replaceChildren(
      ...items.map((item) => {
        const li = document.createElement("li");
        li.className = "journal-moment";
        const span = item.end && item.end !== item.start
          ? `${item.start.slice(11)} → ${item.end.slice(11)}`
          : item.start.slice(11);
        const bits = [span, `stress ${item.stress}/10`, feelingText(item.feeling)];
        if (item.note) bits.push(item.note);
        li.textContent = bits.filter(Boolean).join(" · ");
        return li;
      }),
    );
    if (!items.length && !$("journal-moment-forms")?.children.length) {
      const empty = document.createElement("li");
      empty.className = "muted";
      empty.textContent = "No overwhelming moments saved yet.";
      events.append(empty);
    }
  }
  const dayForm = $("journal-day-form");
  const overview = (data.days || [])[0];
  if (dayForm && document.activeElement !== dayForm.elements.note) {
    dayForm.elements.note.value = overview?.note || "";
  }
}

export function ensureJournal() {
  ensureDefaultMomentForm();
  return loadJournal().catch((error) => console.error(error));
}
