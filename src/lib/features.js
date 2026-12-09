// What this install offers (GET /api/features). The transcript-only edition
// has no Ollama, voices or Rio, so the page hides those parts entirely.
// Loaded once before the workspace renders; read with features().
let current = { mode: 'full', ai: true, voices: true, rio: true };

export async function loadFeatures() {
  try {
    const res = await fetch('/api/features');
    if (res.ok) current = { ...current, ...(await res.json()) };
  } catch (e) {
    /* backend down: keep the full layout, its own errors explain the rest */
  }
  return current;
}

export const features = () => current;
