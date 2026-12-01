// An empty build-time URL uses the current origin (Cloud Run's frontend proxy).
// Local Compose can still supply an explicit browser-accessible API URL.
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:9000";

async function request(path, options = {}) {
  const response = await fetch(`${API_URL}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    // FastAPI answers {"detail": ...}; show that sentence, not the raw JSON body.
    const body = await response.text();
    let detail = body;
    try {
      const parsed = JSON.parse(body);
      if (parsed?.detail !== undefined) detail = typeof parsed.detail === "string" ? parsed.detail : JSON.stringify(parsed.detail);
    } catch {
      // not JSON: keep the text as it came
    }
    const error = new Error(detail || response.statusText || `HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

export const api = {
  status: () => request("/api/v1/status"),
  search: (body) => request("/api/v1/search", { method: "POST", body: JSON.stringify(body) }),
  startReview: (body) => request("/api/v1/reviews", { method: "POST", body: JSON.stringify(body) }),
  review: (id) => request(`/api/v1/reviews/${id}`),
  reviews: () => request("/api/v1/reviews"),
  memories: (project) => request(`/api/v1/projects/${encodeURIComponent(project)}/memories`),
  memoryAudit: (project) => request(`/api/v1/projects/${encodeURIComponent(project)}/memory-audit`),
  memoryHistory: (project, id) => request(`/api/v1/projects/${encodeURIComponent(project)}/memories/${encodeURIComponent(id)}/history`),
  updateMemory: (project, id, body) => request(`/api/v1/projects/${encodeURIComponent(project)}/memories/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(body) }),
  evidence: (id) => request(`/api/v1/evidence/${encodeURIComponent(id)}`),
  contexts: (id) => request(`/api/v1/reviews/${id}/contexts`),
  maintenance: (project, id) => request(`/api/v1/projects/${encodeURIComponent(project)}/maintenance/${id}`, { method: "POST" }),
  resumeReview: (id, options = {}) => request(`/api/v1/reviews/${id}/resume`, { method: "POST", body: JSON.stringify(options) }),
};
