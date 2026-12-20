// Closes the phone navigation when leaving a page, so the Back button does not bring it back open.
addEventListener("pagehide", () => document.getElementById("site-nav")?.hidePopover?.());
