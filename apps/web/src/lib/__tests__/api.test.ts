import { api, setAccessToken, setAgreementHandler, refreshAccessToken, parseRetryAfter, UPLOAD_TIMEOUT_MS, UPLOAD_STALL_MS, PICTURE_LIMIT_MS, type Photo } from "../api";
import { MAX_PARALLEL_THUMBS, takeTurn } from "../thumbTurns";

const MOCK_TOKEN = "test-token";

beforeEach(() => {
  setAccessToken(MOCK_TOKEN);
  jest.resetAllMocks();
});

describe("api.photos", () => {
  it("has all required methods", () => {
    expect(typeof api.photos.upload).toBe("function");
    expect(typeof api.photos.get).toBe("function");
    expect(typeof api.photos.delete).toBe("function");
    expect(typeof api.photos.listForUser).toBe("function");
    expect(typeof api.photos.attachToEntry).toBe("function");
    expect(typeof api.photos.detachFromEntry).toBe("function");
  });

  it("listForUser makes GET /v1/photos with bearer token and returns Photo[]", async () => {
    const mockPhotos: Photo[] = [
      {
        id: "photo-1",
        mime_type: "image/jpeg",
        bytes: 1024,
        taken_at: "2024-01-01T00:00:00Z",
        lat: null,
        lon: null,
        source: "upload",
        finalized_at: "2024-01-01T00:01:00Z",
        created_at: "2024-01-01T00:00:00Z",
        deleted_at: null,
        has_thumbnail: true,
      },
    ];

    global.fetch = jest.fn().mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => mockPhotos,
    } as unknown as Response);

    const result = await api.photos.listForUser();

    expect(global.fetch).toHaveBeenCalledTimes(1);
    const [url, options] = (global.fetch as jest.Mock).mock.calls[0] as [string, RequestInit];
    expect(url).toMatch(/\/v1\/photos$/);
    expect((options.headers as Record<string, string>)["Authorization"]).toBe(
      `Bearer ${MOCK_TOKEN}`
    );
    expect(result).toEqual(mockPhotos);
  });
});

describe("API error parsing", () => {
  const respond = (status: number, body: unknown) =>
    (global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status,
      json: async () => body,
    }));

  it("surfaces the reason from the plain error envelope", async () => {
    respond(409, { error: { code: "http_error", message: "email_taken" } });
    await expect(api.auth.register("a@b.co", "password1")).rejects.toMatchObject({
      name: "ApiError",
      status: 409,
      message: "email_taken",
      code: "email_taken",
    });
  });

  it("keeps structured tier_limit details", async () => {
    respond(403, { detail: { code: "tier_limit", details: { limit: 1, current: 1 } } });
    await expect(api.diaries.list()).rejects.toMatchObject({
      status: 403,
      code: "tier_limit",
      details: { limit: 1, current: 1 },
    });
  });

  it("reports wrong credentials on login without trying to refresh the session", async () => {
    const fetchMock = respond(401, { error: { code: "http_error", message: "invalid_credentials" } });
    await expect(api.auth.login("a@b.co", "wrong")).rejects.toMatchObject({
      status: 401,
      code: "invalid_credentials",
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("row 54: a 401 saying the account is gone is reported as is, without a refresh", async () => {
    const fetchMock = respond(401, { error: { code: "http_error", message: "account_unavailable" } });
    await expect(api.auth.restoreAccount()).rejects.toMatchObject({
      name: "ApiError",
      status: 401,
      code: "account_unavailable",
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("an ordinary 401 still tries a refresh first", async () => {
    const fetchMock = respond(401, { error: { code: "http_error", message: "unauthorized" } });
    await expect(api.diaries.list()).rejects.toThrow("unauthorized");
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/v1/auth/refresh"))).toBe(true);
  });

  it("falls back to the status when the body is not JSON", async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: async () => {
        throw new Error("not json");
      },
    });
    await expect(api.diaries.list()).rejects.toMatchObject({ status: 502, message: "HTTP 502" });
  });
});

describe("api.photos.upload", () => {
  class FakeXHR {
    static instances: FakeXHR[] = [];
    headers: Record<string, string> = {};
    withCredentials = false;
    status = 0;
    timeout = 0;
    responseText = "";
    sent: unknown;
    upload = {} as { onprogress?: (e: unknown) => void; onload?: () => void };
    onload?: () => void;
    onerror?: () => void;
    onabort?: () => void;
    ontimeout?: () => void;
    open = jest.fn();
    abort() { this.onabort?.(); }
    setRequestHeader(k: string, v: string) { this.headers[k] = v; }
    responseHeaders: Record<string, string> = {};
    getResponseHeader(k: string) { return this.responseHeaders[k] ?? null; }
    send(body: unknown) { this.sent = body; FakeXHR.instances.push(this); }
    respond(status: number, body: unknown) {
      this.status = status; this.responseText = JSON.stringify(body); this.onload?.();
    }
  }
  beforeEach(() => {
    FakeXHR.instances = [];
    (global as unknown as { XMLHttpRequest: unknown }).XMLHttpRequest = FakeXHR;
  });

  it("sends the raw file with bearer token, and retries once after a 401 refresh", async () => {
    const file = new File(["abc"], "a.heic", { type: "image/heic" });
    global.fetch = jest.fn().mockResolvedValueOnce({
      ok: true, status: 200, json: async () => ({ access_token: "new-token" }),
    } as unknown as Response);
    const p = api.photos.upload(file);
    const first = FakeXHR.instances[0];
    expect(first.sent).toBe(file);
    expect(first.withCredentials).toBe(true);
    expect(first.headers["Content-Type"]).toBe("image/heic");
    expect(first.headers["Authorization"]).toBe(`Bearer ${MOCK_TOKEN}`);
    first.respond(401, {});
    await new Promise((r) => setTimeout(r, 0));
    const second = FakeXHR.instances[1];
    expect(second.headers["Authorization"]).toBe("Bearer new-token");
    second.respond(201, { id: "p1" });
    await expect(p).resolves.toEqual({ id: "p1" });
  });

  it("names the entry a photo is for", () => {
    void api.photos.upload(new File(["a"], "a.jpg", { type: "image/jpeg" }), undefined, { entryId: "e1" });
    void api.photos.upload(new File(["a"], "a.jpg", { type: "image/jpeg" }));
    expect(FakeXHR.instances.map((x) => new URL(x.open.mock.calls[0][1]).search)).toEqual(["?entry_id=e1", ""]);
  });

  it("rejects with the API error code on 413", async () => {
    const p = api.photos.upload(new File(["a"], "a.jpg", { type: "image/jpeg" }));
    FakeXHR.instances[0].respond(413, { error: { code: "http_error", message: "size_exceeds_limit" } });
    await expect(p).rejects.toMatchObject({ status: 413, code: "size_exceeds_limit" });
  });

  it("sets a timeout on the request and on the 401 retry, and a timeout settles the call", async () => {
    expect(UPLOAD_TIMEOUT_MS).toBe(600000);
    expect(UPLOAD_STALL_MS).toBe(60000);
    global.fetch = jest.fn().mockResolvedValueOnce({
      ok: true, status: 200, json: async () => ({ access_token: "new-token" }),
    } as unknown as Response);
    const p = api.photos.upload(new File(["a"], "a.jpg", { type: "image/jpeg" }));
    const first = FakeXHR.instances[0];
    expect(first.timeout).toBe(UPLOAD_TIMEOUT_MS);
    first.respond(401, {});
    await new Promise((r) => setTimeout(r, 0));
    const second = FakeXHR.instances[1];
    expect(second.timeout).toBe(UPLOAD_TIMEOUT_MS);
    second.ontimeout?.();
    await expect(p).rejects.toThrow("upload network error");
  });

  describe("stall timer", () => {
    beforeEach(() => jest.useFakeTimers());
    afterEach(() => jest.useRealTimers());
    const progress = (x: FakeXHR) => x.upload.onprogress?.({ lengthComputable: true, loaded: 1, total: 2 });
    const f = () => new File(["a"], "a.jpg", { type: "image/jpeg" });

    it("rejects as a network failure after 60 s with no progress", async () => {
      const p = api.photos.upload(f());
      const assertion = expect(p).rejects.toThrow("upload network error");
      jest.advanceTimersByTime(UPLOAD_STALL_MS);
      await assertion;
    });

    it("keeps going while progress arrives, then resolves", async () => {
      const p = api.photos.upload(f());
      const x = FakeXHR.instances[0];
      for (let i = 0; i < 6; i++) {
        jest.advanceTimersByTime(30000);
        progress(x);
      }
      x.upload.onload?.();
      x.respond(201, { id: "p1" });
      await expect(p).resolves.toEqual({ id: "p1" });
      jest.advanceTimersByTime(UPLOAD_STALL_MS * 2); // timer was cleared: no late abort
    });

    it("a server that never answers after the body is sent surfaces after 60 s", async () => {
      const p = api.photos.upload(f());
      const x = FakeXHR.instances[0];
      jest.advanceTimersByTime(50000);
      x.upload.onload?.();
      const assertion = expect(p).rejects.toThrow("upload network error");
      jest.advanceTimersByTime(UPLOAD_STALL_MS);
      await assertion;
    });

    it("the 401 retry XHR gets the same stall behaviour", async () => {
      global.fetch = jest.fn().mockResolvedValueOnce({
        ok: true, status: 200, json: async () => ({ access_token: "new-token" }),
      } as unknown as Response);
      const p = api.photos.upload(f());
      FakeXHR.instances[0].respond(401, {});
      for (let i = 0; i < 10 && FakeXHR.instances.length < 2; i++) await Promise.resolve();
      expect(FakeXHR.instances).toHaveLength(2);
      expect(FakeXHR.instances[1].timeout).toBe(UPLOAD_TIMEOUT_MS);
      const assertion = expect(p).rejects.toThrow("upload network error");
      jest.advanceTimersByTime(UPLOAD_STALL_MS);
      await assertion;
    });
  });

  describe("sent again, and signed-in state (uploads that finish)", () => {
    const f = () => new File(["a"], "a.jpg", { type: "image/jpeg" });
    const token = (sub: string, seconds: number, issued = 1_000_000) =>
      `h.${btoa(JSON.stringify({ sub, iat: issued, exp: issued + seconds }))}.s`;
    const refreshAnswers = (answer: () => unknown) => {
      global.fetch = jest.fn(async () => answer()) as unknown as typeof fetch;
    };
    const tick = () => new Promise((r) => setTimeout(r, 0));
    afterEach(() => setAccessToken(MOCK_TOKEN));

    it("sends the pick's id, the same one after a 401", async () => {
      refreshAnswers(() => ({ ok: true, status: 200, json: async () => ({ access_token: "new-token" }) }));
      const p = api.photos.upload(f(), undefined, { uploadId: "pick-1" });
      expect(FakeXHR.instances[0].headers["X-Upload-Id"]).toBe("pick-1");
      FakeXHR.instances[0].respond(401, {});
      await tick();
      expect(FakeXHR.instances[1].headers["X-Upload-Id"]).toBe("pick-1");
      FakeXHR.instances[1].respond(201, { id: "p1" });
      await p;
    });

    it("asks for an earlier copy with its id and nothing else; not stored is not an error", async () => {
      const found = api.photos.findUpload({ uploadId: "pick-1", owner: null });
      const x = FakeXHR.instances[0];
      expect(x.headers["X-Upload-Id"]).toBe("pick-1");
      expect((x.sent as Blob).size).toBe(0);
      x.respond(201, { id: "p1" });
      await expect(found).resolves.toEqual({ id: "p1" });

      const missing = api.photos.findUpload({ uploadId: "pick-2", owner: null });
      FakeXHR.instances[1].respond(415, { error: { code: "http_error", message: "unsupported_mime" } });
      await expect(missing).resolves.toBeNull();

      const limited = api.photos.findUpload({ uploadId: "pick-3", owner: null });
      FakeXHR.instances[2].responseHeaders["Retry-After"] = "600";
      FakeXHR.instances[2].respond(429, { error: "Rate limit exceeded: 1000 per 10 minute" });
      await expect(limited).rejects.toMatchObject({ status: 429, retryAfter: 600 });
    });

    it("refreshes a token about to end before sending anything, whatever the phone's clock says", async () => {
      setAccessToken(token("u1", 30));
      refreshAnswers(() => ({ ok: true, status: 200, json: async () => ({ access_token: token("u1", 900) }) }));
      const p = api.photos.upload(f(), undefined, { owner: "u1" });
      expect(FakeXHR.instances).toHaveLength(0);
      await tick();
      expect(FakeXHR.instances).toHaveLength(1);
      expect(FakeXHR.instances[0].headers["Authorization"]).toBe(`Bearer ${token("u1", 900)}`);
      FakeXHR.instances[0].respond(201, { id: "p1" });
      await expect(p).resolves.toEqual({ id: "p1" });
    });

    it("does not refresh a token with time left", () => {
      setAccessToken(token("u1", 900));
      refreshAnswers(() => { throw new Error("not expected"); });
      void api.photos.upload(f(), undefined, { owner: "u1" });
      expect(global.fetch).not.toHaveBeenCalled();
      expect(FakeXHR.instances).toHaveLength(1);
    });

    it("a refresh that can't reach the server is a dropped connection, not a sign-out", async () => {
      refreshAnswers(() => { throw new TypeError("Failed to fetch"); });
      const p = api.photos.upload(f());
      FakeXHR.instances[0].respond(401, {});
      await expect(p).rejects.toThrow("upload network error");
    });

    it("a restarting server answering 502 to the refresh is not a sign-out either", async () => {
      refreshAnswers(() => ({ ok: false, status: 502, json: async () => ({}) }));
      const p = api.photos.upload(f());
      FakeXHR.instances[0].respond(401, {});
      await expect(p).rejects.toThrow("upload network error");
    });

    it("a refused refresh is a sign-out", async () => {
      refreshAnswers(() => ({ ok: false, status: 401, json: async () => ({}) }));
      const p = api.photos.upload(f());
      FakeXHR.instances[0].respond(401, {});
      await expect(p).rejects.toMatchObject({ status: 401 });
    });

    it("never sends a photo under another account than the one that picked it", async () => {
      setAccessToken(token("u2", 900));
      await expect(api.photos.upload(f(), undefined, { owner: "u1" })).rejects.toMatchObject({ status: 401 });
      // Nor after a refresh that turns out to be someone else's.
      setAccessToken(token("u1", 900));
      refreshAnswers(() => ({ ok: true, status: 200, json: async () => ({ access_token: token("u2", 900) }) }));
      const p = api.photos.upload(f(), undefined, { owner: "u1" });
      FakeXHR.instances[0].respond(401, {});
      await expect(p).rejects.toMatchObject({ status: 401 });
      expect(FakeXHR.instances).toHaveLength(1);
      // Nor signed out.
      setAccessToken("");
      await expect(api.photos.upload(f(), undefined, { owner: "u1" })).rejects.toMatchObject({ status: 401 });
      expect(FakeXHR.instances).toHaveLength(1);
    });

    it("a 429 carries how long to wait", async () => {
      const p = api.photos.upload(f());
      FakeXHR.instances[0].responseHeaders["Retry-After"] = "42";
      FakeXHR.instances[0].respond(429, { error: { code: "http_error", message: "too_many_uploads" } });
      await expect(p).rejects.toMatchObject({ status: 429, retryAfter: 42 });
    });
  });

  it("settles when the XHR is aborted or times out", async () => {
    const f = new File(["a"], "a.jpg", { type: "image/jpeg" });
    const p1 = api.photos.upload(f);
    FakeXHR.instances[0].onabort?.();
    await expect(p1).rejects.toThrow("upload network error");
    const p2 = api.photos.upload(f);
    FakeXHR.instances[1].ontimeout?.();
    await expect(p2).rejects.toThrow("upload network error");
  });
});

describe("shared token refresh", () => {
  const isRefresh = (url: string) => url.endsWith("/v1/auth/refresh");

  it("three 401s at once make one refresh call", async () => {
    let refreshed = false;
    global.fetch = jest.fn(async (url: string) => {
      if (isRefresh(url)) {
        await new Promise((r) => setTimeout(r, 10));
        refreshed = true;
        return { ok: true, status: 200, json: async () => ({ access_token: "new-token" }) } as unknown as Response;
      }
      if (!refreshed) return { ok: false, status: 401, json: async () => ({}) } as unknown as Response;
      return { ok: true, status: 200, json: async () => ({ ok: true }) } as unknown as Response;
    }) as unknown as typeof fetch;

    const results = await Promise.all([
      api.photos.listForUser(),
      api.photos.listForUser(),
      api.photos.listForUser(),
    ]);

    const refreshCalls = (global.fetch as jest.Mock).mock.calls.filter(([u]) => isRefresh(u as string));
    expect(refreshCalls).toHaveLength(1);
    expect(results).toHaveLength(3);
  });

  it("a refresh after the first settles starts a new one", async () => {
    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ access_token: "t" }),
    })) as unknown as typeof fetch;

    const a = refreshAccessToken();
    const b = refreshAccessToken();
    expect(await a).toBe("ok");
    expect(await b).toBe("ok");
    expect(global.fetch).toHaveBeenCalledTimes(1);

    expect(await refreshAccessToken()).toBe("ok");
    expect(global.fetch).toHaveBeenCalledTimes(2);
  });

  it("a 200 without an access_token is a failed refresh", async () => {
    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({}),
    })) as unknown as typeof fetch;

    expect(await refreshAccessToken()).toBe("unreachable");
  });

  it.each([
    ["a 401", "refused", () => ({ ok: false, status: 401, json: async () => ({}) })],
    ["a network error", "unreachable", () => { throw new Error("net"); }],
  ])("a failed refresh (%s) is %s, and clears the in-flight promise", async (_n, result, first) => {
    global.fetch = jest
      .fn()
      .mockImplementationOnce(async () => first())
      .mockImplementationOnce(async () => ({
        ok: true,
        status: 200,
        json: async () => ({ access_token: "t2" }),
      })) as unknown as typeof fetch;

    expect(await refreshAccessToken()).toBe(result);
    expect(await refreshAccessToken()).toBe("ok");
    expect(global.fetch).toHaveBeenCalledTimes(2);
  });
});

it("a call whose refresh can't reach the server fails as a network error, not as signed out", async () => {
  global.fetch = jest.fn(async (url: string) => {
    if (url.endsWith("/v1/auth/refresh")) throw new TypeError("Failed to fetch");
    return { ok: false, status: 401, json: async () => ({}) };
  }) as unknown as typeof fetch;
  await expect(api.photos.attachToEntry("e1", "p1")).rejects.toBeInstanceOf(TypeError);
  await expect(api.photos.get("p1", "thumb")).rejects.toBeInstanceOf(TypeError);
});

it("reads Retry-After as seconds or as a date", () => {
  expect(parseRetryAfter("30")).toBe(30);
  expect(parseRetryAfter(new Date(Date.now() + 90_000).toUTCString())).toBeGreaterThan(80);
  expect(parseRetryAfter(new Date(Date.now() - 90_000).toUTCString())).toBe(0);
  expect(parseRetryAfter("soon")).toBeUndefined();
  expect(parseRetryAfter(null)).toBeUndefined();
});

// Row 100: the diary page's "Draft (N)" and "Writing…" come from the AI-status endpoint.
describe("api.geocode.search", () => {
  it("sends the typed town in the body, never in the address: addresses are logged", async () => {
    const fetchMock = jest.fn().mockResolvedValue({ ok: true, status: 200, json: async () => [] });
    global.fetch = fetchMock;
    await expect(api.geocode.search("Mukilteo & more")).resolves.toEqual([]);
    const [url, options] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/v1\/geocode$/);
    expect(options).toMatchObject({ method: "POST", body: JSON.stringify({ q: "Mukilteo & more" }) });
  });
});

describe("api.entries.draftSummary", () => {
  it("counts new drafts and entries being written", async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ entries: { a: "queued", b: "writing" }, new_drafts: 3 }),
    });
    await expect(api.entries.draftSummary("diary-1")).resolves.toEqual({ newDrafts: 3, writing: 2 });
    expect((global.fetch as jest.Mock).mock.calls[0][0]).toMatch(/\/v1\/diaries\/diary-1\/entries\/ai-status$/);
  });

  it("an API without the count reads as none new", async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ entries: {} }) });
    await expect(api.entries.draftSummary("diary-1")).resolves.toEqual({ newDrafts: 0, writing: 0 });
  });
});

describe("api.entries.markDraftsSeen", () => {
  it("POSTs /v1/diaries/{id}/drafts/seen", async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, status: 204, json: async () => null });
    await api.entries.markDraftsSeen("diary-1");
    const [url, init] = (global.fetch as jest.Mock).mock.calls[0];
    expect(url).toMatch(/\/v1\/diaries\/diary-1\/drafts\/seen$/);
    expect(init.method).toBe("POST");
  });
});

describe("api.auth.register", () => {
  const ok = () =>
    (global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 201,
      json: async () => ({ access_token: "t" }),
    }));
  const body = () => JSON.parse(((global.fetch as jest.Mock).mock.calls[0] as [string, RequestInit])[1].body as string);

  it("sends the invite path as next (row 127, R19)", async () => {
    ok();
    await api.auth.register("a@b.co", "password1", undefined, "/invite/abc");
    expect(body()).toEqual({ email: "a@b.co", password: "password1", ai_agreement: true, next: "/invite/abc" });
  });

  it("sends no next without one", async () => {
    ok();
    await api.auth.register("a@b.co", "password1", "Sam");
    expect(body()).toEqual({ email: "a@b.co", password: "password1", display_name: "Sam", ai_agreement: true });
  });
});

// Row 143: a request that hangs used to hold its place in the queue until the browser gave up.
describe("pictures have a time limit", () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  it("thumbnails that hang are given up, and later ones get their turn", async () => {
    const signals: AbortSignal[] = [];
    global.fetch = jest.fn((_url: string, init: RequestInit) => {
      signals.push(init.signal!);
      return new Promise(() => {});
    }) as unknown as typeof fetch;
    const ended: string[] = [];
    const ids = Array.from({ length: MAX_PARALLEL_THUMBS + 1 }, (_, i) => `p${i}`);
    ids.forEach((id) => takeTurn(() => api.photos.get(id, "thumb").catch((e: Error) => ended.push(e.name))));

    await jest.advanceTimersByTimeAsync(PICTURE_LIMIT_MS.small - 1);
    expect(global.fetch).toHaveBeenCalledTimes(MAX_PARALLEL_THUMBS);
    await jest.advanceTimersByTimeAsync(1);
    expect(ended).toEqual(Array(MAX_PARALLEL_THUMBS).fill("TimeoutError"));
    expect(signals[0].aborted).toBe(true);
    expect(global.fetch).toHaveBeenCalledTimes(MAX_PARALLEL_THUMBS + 1);
    await jest.advanceTimersByTimeAsync(PICTURE_LIMIT_MS.small);
  });

  it("a hanging sign-in refresh counts too", async () => {
    global.fetch = jest.fn((url: string) =>
      url.endsWith("/v1/auth/refresh") ? new Promise(() => {}) : Promise.resolve({ ok: false, status: 401 }),
    ) as unknown as typeof fetch;
    const failed = expect(api.photos.get("p1", "thumb")).rejects.toMatchObject({ name: "TimeoutError" });
    await jest.advanceTimersByTimeAsync(PICTURE_LIMIT_MS.small);
    await failed;
  });

  it("the time someone takes to read the terms doesn't count (row 133)", async () => {
    let agree: (agreed: boolean) => void = () => {};
    setAgreementHandler(() => new Promise((r) => { agree = r; }));
    let agreed = false;
    global.fetch = jest.fn(async () =>
      agreed
        ? { ok: true, status: 200, blob: async () => "picture" }
        : { ok: false, status: 403, statusText: "", headers: new Headers(), json: async () => ({ detail: { code: "agreement_required", version: 2, changes: [] } }) },
    ) as unknown as typeof fetch;
    let result: unknown = "waiting";
    const got = api.photos.get("p1", "thumb").then((b) => { result = b; }, (e) => { result = e; });
    await jest.advanceTimersByTimeAsync(PICTURE_LIMIT_MS.small * 3);
    expect(result).toBe("waiting");
    agreed = true;
    agree(true);
    await jest.advanceTimersByTimeAsync(0);
    await got;
    expect(result).toBe("picture");
    setAgreementHandler(null);
  });

  it("a big picture on a slow connection gets longer", async () => {
    global.fetch = jest.fn(
      () => new Promise((r) => setTimeout(() => r({ ok: true, status: 200, blob: async () => "big" }), PICTURE_LIMIT_MS.big - 1)),
    ) as unknown as typeof fetch;
    const got = api.photos.get("p1", "full");
    await jest.advanceTimersByTimeAsync(PICTURE_LIMIT_MS.big);
    await expect(got).resolves.toBe("big");
    expect(jest.getTimerCount()).toBe(0);
  });
});
