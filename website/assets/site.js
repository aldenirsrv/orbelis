"use strict";
const menu = document.querySelector(".mobile-menu");
if (menu) menu.addEventListener("click", () => {
  const next = menu.getAttribute("aria-expanded") !== "true";
  menu.setAttribute("aria-expanded", String(next));
  document.getElementById("nav-links").classList.toggle("open", next);
});
document.querySelectorAll("#nav-links a").forEach(link => link.addEventListener("click", () => {
  if (menu) { menu.setAttribute("aria-expanded", "false"); document.getElementById("nav-links").classList.remove("open"); }
}));
document.querySelectorAll(".copy").forEach(button => button.addEventListener("click", async () => {
  const text = button.dataset.copy || document.getElementById(button.dataset.copyTarget)?.textContent;
  if (!text) return;
  const label = button.textContent;
  try { await navigator.clipboard.writeText(text); button.textContent = "Copied!"; }
  catch { button.textContent = "Select text to copy"; }
  clearTimeout(button.copyTimer);
  button.copyTimer = setTimeout(() => { button.textContent = label; }, 1800);
}));
const signals = {
  metrics: ["Prometheus /metrics", "Metrics scraper", "Prometheus exposition", "Prometheus", "Metrics store · Grafana", "Scrape the service's metrics endpoint. Forward or translate samples with your chosen collection pipeline."],
  traces: ["OTLP/HTTP spans", "OTel Collector", "W3C trace context", "Grafana Tempo", "Trace store · Grafana", "Configure a reachable OTLP/HTTP collector. Route spans to an authenticated compatible trace backend."],
  logs: ["JSON stdout / stderr", "Log collector", "Parse structured events", "Grafana Loki", "Logs · trace correlation", "Collect JSON operational events from application output. Configure parsing, forwarding and access controls separately."]
};
const archFields = ["arch-contract","arch-collector","arch-transport","arch-backend","arch-detail","arch-note"];
document.querySelectorAll("[data-signal]").forEach(button => button.addEventListener("click", () => {
  document.querySelectorAll("[data-signal]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
  signals[button.dataset.signal].forEach((value, idx) => { document.getElementById(archFields[idx]).textContent = value; });
}));
const search = document.querySelector("#docs-filter");
if (search) search.addEventListener("input", () => {
  const query = search.value.trim().toLowerCase();
  document.querySelectorAll("[data-doc-link]").forEach(link => { link.hidden = !link.textContent.toLowerCase().includes(query); });
});
const toggle = document.querySelector("#theme-toggle");
if (toggle) {
  try {
    if (localStorage.getItem("orbelis-doc-theme") === "dark") document.body.classList.add("docs-dark");
  } catch {}
  const sync = () => { toggle.setAttribute("aria-pressed", String(document.body.classList.contains("docs-dark"))); toggle.textContent = document.body.classList.contains("docs-dark") ? "Light mode" : "Dark mode"; };
  sync();
  toggle.addEventListener("click", () => {
    document.body.classList.toggle("docs-dark");
    try { localStorage.setItem("orbelis-doc-theme", document.body.classList.contains("docs-dark") ? "dark" : "light"); } catch {}
    sync();
  });
}
