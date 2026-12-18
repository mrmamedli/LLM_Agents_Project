"use strict";

async function backendAvailable() {
  try {
    const response = await fetch("/health", {
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    return response.ok && (await response.json()).status === "ok";
  } catch {
    return false;
  }
}

function watchBackend(container, onRecovery) {
  const button = container.querySelector("button");
  const status = container.querySelector(".retry-status");
  button.disabled = false;
  status.textContent = "";
  const timer = setInterval(check, 15000);
  button.onclick = check;

  async function check() {
    if (button.disabled) return;
    button.disabled = true;
    status.textContent = "Проверяем связь…";
    if (await backendAvailable()) {
      clearInterval(timer);
      status.textContent = "Связь восстановлена";
      onRecovery();
      return;
    }
    status.textContent = "Сервер пока не отвечает";
    button.disabled = false;
  }
}
