// Marks the section being read and filters without a full page load. The links work without this script.
const bar = () => document.querySelector(".menu-bar");
let watcher;

function watch() {
  watcher?.disconnect();
  watcher = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      const link = bar().querySelector(`.jump a[href="#${entry.target.id}"]`);
      if (entry.isIntersecting) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    }
  }, { rootMargin: "-35% 0px -64% 0px" });
  document.querySelectorAll(".menu-station").forEach((section) => watcher.observe(section));
}

let request;
async function show(url) {
  request?.abort();
  const current = (request = new AbortController());
  const reading = bar().querySelector(".jump [aria-current]")?.hash;
  const wasStuck = document.getElementById("menu").getBoundingClientRect().top < 0;
  try {
    const response = await fetch(url, { signal: current.signal });
    if (!response.ok) throw new Error(response.status);
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    document.getElementById("menu").replaceWith(page.getElementById("menu"));
  } catch (error) {
    if (error.name !== "AbortError") location.assign(url);
    return false;
  }
  watch();
  // Stay in the section being read, if the filter left anything in it.
  if (wasStuck) (document.querySelector(reading || "#menu") ?? document.getElementById("menu")).scrollIntoView({ behavior: "instant" });
  return true;
}

document.addEventListener("click", async (event) => {
  const link = event.target.closest(".filters a");
  if (!link || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (!await show(link.href)) return;
  history.pushState(null, "", link.href);
  bar().querySelector(".filters [aria-current]")?.focus({ preventScroll: true });
});
addEventListener("popstate", () => {
  const now = document.querySelector(".filters [aria-current]")?.search ?? "";
  if (now !== location.search) show(location.href);
});
watch();
