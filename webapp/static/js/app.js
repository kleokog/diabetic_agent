import { ensureCoach, initCoach, loadCoach } from "./coach.js";
import { initImports, loadImportHistory, showImportView } from "./imports.js";
import { ensureJournal, initJournal } from "./journal.js";
import { ensureLifestyle, initLifestyle, loadLifestyle } from "./lifestyle.js";
import { initSettings, loadSettings } from "./settings.js";
import { ensureTrends, initTrends, loadTrends } from "./trends.js";
import { initToday, loadToday, redrawChart } from "./today.js";

const VIEWS = ["today", "trends", "lifestyle", "coach", "journal", "settings", "import"];
const NAV_FOR_VIEW = { import: "settings" };

function currentView() {
  const name = window.location.hash.replace("#", "");
  return VIEWS.includes(name) ? name : "today";
}

function showView() {
  const name = currentView();
  const navName = NAV_FOR_VIEW[name] || name;
  document.querySelectorAll("[data-view]").forEach((view) => {
    view.hidden = view.dataset.view !== name;
  });
  document.querySelectorAll("[data-nav]").forEach((link) => {
    link.classList.toggle("active", link.dataset.nav === navName);
  });
  if (name === "today") redrawChart();
  if (name === "trends") ensureTrends().catch(showError);
  if (name === "lifestyle") ensureLifestyle().catch(showError);
  if (name === "coach") ensureCoach().catch(showError);
  if (name === "journal") ensureJournal();
  if (name === "settings") {
    loadSettings().catch(showError);
    loadImportHistory().catch(showError);
  }
  if (name === "import") showImportView();
  window.scrollTo({ top: 0 });
}

function showError(error) {
  console.error(error);
}

function initSheet() {
  const sheet = document.getElementById("log-sheet");
  const backdrop = document.getElementById("sheet-backdrop");
  const message = document.getElementById("log-sheet-message");
  const open = () => {
    if (message) {
      message.hidden = true;
      message.classList.remove("error");
      message.textContent = "";
    }
    sheet.hidden = false;
    backdrop.hidden = false;
  };
  const close = () => { sheet.hidden = true; backdrop.hidden = true; };
  document.querySelectorAll("[data-open-sheet]").forEach((button) => button.addEventListener("click", open));
  document.querySelectorAll("[data-close-sheet]").forEach((button) => button.addEventListener("click", close));
  backdrop.addEventListener("click", close);
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") close(); });

  document.getElementById("log-import")?.addEventListener("click", () => {
    close();
    window.location.hash = "import";
  });
  document.getElementById("log-checkin")?.addEventListener("click", () => {
    close();
    window.location.hash = "journal";
  });
  document.getElementById("log-correction")?.addEventListener("click", () => {
    close();
    window.location.hash = "journal";
    document.getElementById("correction-form")?.scrollIntoView({ block: "start" });
  });
  document.getElementById("log-sync-libre")?.addEventListener("click", async () => {
    if (!message) return;
    message.hidden = false;
    message.classList.remove("error");
    message.textContent = "Syncing LibreLinkUp…";
    try {
      const response = await fetch("/api/imports/librelinkup/sync", {
        method: "POST",
        credentials: "same-origin",
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || `Sync failed (${response.status})`);
      message.textContent =
        `Synced ${data.inserted} new of ${data.fetched} points (${data.first} → ${data.last}).`;
      loadToday().catch(showError);
      loadImportHistory().catch(showError);
    } catch (error) {
      message.classList.add("error");
      message.textContent = error.message;
    }
  });
}

let resizeTimer;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(redrawChart, 150);
});
window.addEventListener("hashchange", showView);

initSheet();
initToday();
initTrends();
initLifestyle();
initCoach();
initJournal();
initSettings(() => {
  loadToday().catch(showError);
  loadTrends().catch(showError);
  loadLifestyle().catch(showError);
  loadCoach().catch(showError);
});
initImports(() => {
  // Land on the latest day that has data (not empty calendar-today).
  loadToday().catch(showError);
  loadTrends().catch(showError);
  loadLifestyle().catch(showError);
  loadCoach().catch(showError);
  loadImportHistory().catch(showError);
});
showView();
loadToday().catch(showError);
loadCoach().catch(showError);
