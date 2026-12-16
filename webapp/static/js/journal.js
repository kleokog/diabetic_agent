import { apiGet, apiPost } from "./api.js";

const STRESS_LABELS = ["None", "Mild", "Moderate", "High"];

const $ = (id) => document.getElementById(id);

function localInputValue(date = new Date()) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function initJournal() {
  const correctionForm = $("correction-form");
  const when = correctionForm?.elements.ts;
  if (when && !when.value) when.value = localInputValue();

  correctionForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = $("correction-message");
    const button = correctionForm.querySelector("button[type=submit]");
    const carbsRaw = correctionForm.elements.carbs.value.trim();
    button.disabled = true;
    message.hidden = false;
    message.classList.remove("error");
    message.textContent = "Saving…";
    try {
      await apiPost("/corrections", {
        ts: correctionForm.elements.ts.value,
        name: correctionForm.elements.name.value.trim(),
        tablets: Number(correctionForm.elements.tablets.value || 1),
        carbs: carbsRaw === "" ? null : Number(carbsRaw),
      });
      message.textContent = "Saved — the coach treats this as a fast sugar correction, not a meal.";
      correctionForm.elements.tablets.value = "1";
      correctionForm.elements.carbs.value = "";
      correctionForm.elements.ts.value = localInputValue();
      await loadCorrections();
    } catch (error) {
      message.classList.add("error");
      message.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  const form = $("checkin-form");
  if (!form) return;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = $("checkin-message");
    const button = form.querySelector("button[type=submit]");
    const stress = Number(form.elements.emotional_stress.value);
    const moodRaw = form.elements.mood.value;
    const note = form.elements.note.value.trim();
    const work = form.elements.work_stress?.checked;
    button.disabled = true;
    message.hidden = false;
    message.classList.remove("error");
    message.textContent = "Saving…";
    try {
      await apiPost("/checkins", {
        emotional_stress: stress,
        mood: moodRaw === "" ? null : Number(moodRaw),
        note: note || null,
        context: work ? "work" : "",
        tags: work ? ["work"] : [],
      });
      message.textContent = "Saved — coach can use this on day refresh.";
      form.elements.note.value = "";
      form.elements.work_stress.checked = false;
      await loadCheckins();
    } catch (error) {
      message.classList.add("error");
      message.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

export async function loadCheckins() {
  const root = $("checkin-list");
  if (!root) return;
  const data = await apiGet("/checkins?limit=21");
  const items = data.checkins || [];
  if (!items.length) {
    root.innerHTML = "<li class=\"muted\">No check-ins yet. Log emotional stress on hard days so coach can link it to glucose.</li>";
    return;
  }
  root.replaceChildren(
    ...items.map((c) => {
      const li = document.createElement("li");
      const stress = STRESS_LABELS[c.emotional_stress] ?? String(c.emotional_stress);
      const bits = [`${c.t.replace("T", " ")} · stress ${stress}`];
      if (c.mood != null) bits.push(`mood ${c.mood}/5`);
      if ((c.tags || []).includes("work")) bits.push("work");
      if (c.note) bits.push(c.note);
      li.textContent = bits.join(" · ");
      return li;
    }),
  );
}

export async function loadCorrections() {
  const root = $("correction-list");
  if (!root) return;
  const data = await apiGet("/corrections?limit=21");
  const items = data.corrections || [];
  if (!items.length) {
    root.innerHTML = "<li class=\"muted\">No tablets yet. Log them here, or import a Cronometer servings file that includes Dextro Energy.</li>";
    return;
  }
  root.replaceChildren(
    ...items.map((item) => {
      const li = document.createElement("li");
      const bits = [`${item.t.replace("T", " ")} · ${item.name}`];
      if (item.amount) bits.push(item.amount);
      if (item.carbs_g != null) bits.push(`${item.carbs_g} g`);
      if (item.glucose_at_mg_dl != null) bits.push(`glucose ${item.glucose_at_mg_dl}`);
      li.textContent = bits.join(" · ");
      return li;
    }),
  );
}

export function ensureJournal() {
  return Promise.all([
    loadCheckins().catch((error) => console.error(error)),
    loadCorrections().catch((error) => console.error(error)),
  ]);
}
