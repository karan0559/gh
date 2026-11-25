"use strict";

const menu = document.getElementById("mobile-menu");
const trigger = menu.querySelector("summary");

menu.addEventListener("click", (event) => {
  const link = event.target.closest("a");
  if (!link?.hash || link.pathname !== location.pathname) return;
  menu.open = false;
  document.getElementById(link.hash.slice(1))?.focus({ preventScroll: true });
});

menu.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !menu.open) return;
  event.preventDefault();
  menu.open = false;
  trigger.focus();
});
