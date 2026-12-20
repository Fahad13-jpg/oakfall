// Refreshes the available times when the party size or day changes. The server checks everything again on submit.
const form = document.getElementById("booking-form");
const times = document.getElementById("times");
const submit = document.getElementById("submit");
const submitText = submit.textContent;
const summary = document.getElementById("summary");
let request;

// Repeats the choice in words just above the button, so nobody confirms the wrong evening.
function summarize() {
  if (!summary) return;
  const data = new FormData(form);
  const [date, time] = [data.get("date"), data.get("time")];
  const put = (key, text) => { summary.querySelector(`[data-sum="${key}"]`).textContent = text; };
  put("party", data.get("party") ?? "");
  put("date", date ? new Date(`${date}T12:00`).toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" }) : "");
  put("time", time ? `${Number(time.slice(0, 2)) % 12 || 12}:${time.slice(3)} PM` : "Choose a time");
  summary.hidden = !date;
}

async function refresh() {
  const data = new FormData(form);
  const chosen = data.get("time");
  const query = new URLSearchParams({ party: data.get("party"), date: data.get("date") });
  request?.abort();
  const current = (request = new AbortController());
  times.setAttribute("aria-busy", "true");
  try {
    const response = await fetch(`${form.dataset.timesUrl}?${query}`, { signal: current.signal });
    if (!response.ok) throw new Error(response.status);
    times.innerHTML = await response.text(); // Our own template, which escapes everything it prints.
    const same = chosen && times.querySelector(`input[value="${CSS.escape(chosen)}"]:not(:disabled)`);
    if (same) same.checked = true;
  } catch (error) {
    if (error.name === "AbortError") return;
    const retry = Object.assign(document.createElement("button"), { type: "button", className: "text-link", textContent: "Try again" });
    const message = Object.assign(document.createElement("p"), { className: "error", textContent: "We could not load the times. Check your connection. " });
    retry.addEventListener("click", refresh);
    message.append(retry);
    times.replaceChildren(message);
  }
  if (request === current) times.removeAttribute("aria-busy");
  summarize();
}

form.addEventListener("change", (event) => {
  summarize();
  if (event.target.name === "party" || event.target.name === "date") refresh();
});
form.addEventListener("submit", () => {
  submit.disabled = true;
  submit.textContent = form.dataset.busy;
});
// The browser's Back button can restore this page exactly as it was, disabled button included.
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  submit.disabled = false;
  submit.textContent = submitText;
  refresh();
});
summarize();
form.querySelector("[aria-invalid]")?.focus();
