window.NymElapsed = function (element, signal) {
  let start, timer;
  function refresh() {
    clearTimeout(timer);
    if (start === undefined || document.hidden) {
      element.textContent = "";
      return;
    }
    const elapsed = performance.now() - start;
    const seconds = Math.min(9999, Math.floor(elapsed / 1000));
    element.textContent = seconds < 10 ? "" : `${seconds}s`;
    if (seconds < 9999) {
      timer = setTimeout(refresh, Math.max(10, seconds + 1) * 1000 - elapsed);
    }
  }
  document.addEventListener("visibilitychange", refresh, { signal });
  signal?.addEventListener("abort", () => clearTimeout(timer));
  return seconds => {
    start = seconds == null ? undefined : performance.now() - seconds * 1000;
    refresh();
  };
};
