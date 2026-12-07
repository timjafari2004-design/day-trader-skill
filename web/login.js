"use strict";
const form = document.querySelector("#login-form");
const status = document.querySelector("#login-status");
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector("button");
  const input = form.querySelector("input");
  button.disabled = true;
  status.textContent = "Anmeldung wird geprüft …";
  try {
    const response = await fetch("/api/login", {
      method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({code: input.value.trim()})
    });
    input.value = "";
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Anmeldung fehlgeschlagen.");
    window.location.replace("/");
  } catch (error) {
    input.value = "";
    status.textContent = error.message || "Verbindung fehlgeschlagen. Bitte erneut versuchen.";
    button.disabled = false;
    input.focus();
  }
});
