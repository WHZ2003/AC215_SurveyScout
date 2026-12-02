import { afterEach, describe, expect, it, vi } from "vitest";
import { API_URL, api } from "@/lib/api";

function answer(status, body, statusText = "") {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    text: async () => text,
    json: async () => JSON.parse(text),
  };
}

function fetchReturning(response) {
  const fetch = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

afterEach(() => vi.unstubAllGlobals());

describe("the API client", () => {
  it("calls the API URL and returns the JSON body", async () => {
    const fetch = fetchReturning(answer(200, { library: { papers: 40 } }));
    expect(await api.status()).toEqual({ library: { papers: 40 } });
    expect(fetch).toHaveBeenCalledWith(`${API_URL}/api/v1/status`, {
      headers: { "Content-Type": "application/json" },
    });
  });

  it("posts a search as JSON", async () => {
    const fetch = fetchReturning(answer(200, { results: [] }));
    await api.search({ query: "agents", k: 8, mode: "hybrid" });
    const [url, options] = fetch.mock.calls[0];
    expect(url).toBe(`${API_URL}/api/v1/search`);
    expect(options.method).toBe("POST");
    expect(JSON.parse(options.body)).toEqual({ query: "agents", k: 8, mode: "hybrid" });
  });

  it("encodes a project id and a memory id once", async () => {
    const fetch = fetchReturning(answer(200, []));
    await api.memories("run:abc");
    expect(fetch.mock.calls[0][0]).toBe(`${API_URL}/api/v1/projects/run%3Aabc/memories`);
    await api.updateMemory("run:abc", "m/1", { status: "archived", expected_revision: 2 });
    const [url, options] = fetch.mock.calls[1];
    expect(url).toBe(`${API_URL}/api/v1/projects/run%3Aabc/memories/m%2F1`);
    expect(options.method).toBe("PATCH");
  });

  it("resumes a review with an empty body by default", async () => {
    const fetch = fetchReturning(answer(202, { run_id: "r1", status: "queued" }));
    await api.resumeReview("r1");
    const [url, options] = fetch.mock.calls[0];
    expect(url).toBe(`${API_URL}/api/v1/reviews/r1/resume`);
    expect(options.body).toBe("{}");
  });

  it("turns FastAPI's detail sentence into the error message and keeps the status", async () => {
    fetchReturning(answer(404, { detail: "Run not found" }));
    const error = await api.review("missing").catch((e) => e);
    expect(error).toBeInstanceOf(Error);
    expect(error.message).toBe("Run not found");
    expect(error.status).toBe(404);
  });

  it("shows a validation error's list as text, not as [object Object]", async () => {
    const detail = [{ loc: ["body", "question"], msg: "String should have at least 10 characters" }];
    fetchReturning(answer(422, { detail }));
    const error = await api.startReview({ question: "short" }).catch((e) => e);
    expect(error.message).toBe(JSON.stringify(detail));
    expect(error.status).toBe(422);
  });

  it("keeps a body that is not JSON as it came", async () => {
    fetchReturning(answer(502, "Bad Gateway from the proxy"));
    const error = await api.reviews().catch((e) => e);
    expect(error.message).toBe("Bad Gateway from the proxy");
    expect(error.status).toBe(502);
  });

  it("falls back to the status text, then to the status code, when the body is empty", async () => {
    fetchReturning(answer(503, "", "Service Unavailable"));
    expect((await api.status().catch((e) => e)).message).toBe("Service Unavailable");
    fetchReturning(answer(500, ""));
    expect((await api.status().catch((e) => e)).message).toBe("HTTP 500");
  });
});
