import React, { useLayoutEffect } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AuthProvider, useAuth } from "../auth-context";
import { getTheme, setTheme } from "../theme";
import { forgetHere, syncPush } from "@/lib/push";
import { api, refreshAccessToken, setAccessToken, setPendingDeletionHandler } from "@/lib/api";

jest.mock("@/lib/api", () => ({
  api: {
    auth: { me: jest.fn(), avatar: jest.fn(), restoreAccount: jest.fn(), updateProfile: jest.fn(), resetPassword: jest.fn() },
  },
  setAccessToken: jest.fn(),
  refreshAccessToken: jest.fn(),
  setPendingDeletionHandler: jest.fn(),
  setAgreementHandler: jest.fn(),
}));

jest.mock("@/lib/push", () => ({ syncPush: jest.fn(), forgetHere: jest.fn() }));

// The real screen replaces children while pending; stand in for it and keep ctx current.
const mockCapture: { fn: (c: unknown) => void } = { fn: () => {} };
jest.mock("@/components/RestoreAccountScreen", () => ({
  __esModule: true,
  default: function MockScreen() {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    mockCapture.fn(require("../auth-context").useAuth());
    return null;
  },
}));

// Row 112: the one-time agreement screen, and the page the browser is on.
jest.mock("@/components/AiAgreementScreen", () => ({
  __esModule: true,
  default: function MockAgreement() {
    return <div data-testid="agreement-screen" />;
  },
}));
let mockPathname: string | null = "/diaries";
jest.mock("next/navigation", () => ({ usePathname: () => mockPathname }));

const me = api.auth.me as jest.Mock;
const avatar = api.auth.avatar as jest.Mock;
const restoreAccount = api.auth.restoreAccount as jest.Mock;
const updateProfile = api.auth.updateProfile as jest.Mock;

const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;
const profile = (over: Record<string, unknown> = {}) => ({
  id: "u1",
  email: "a@b.c",
  display_name: null,
  subscription_tier: "free",
  is_admin: false,
  email_verified_at: null,
  temperature_unit: "F",
  avatar: { kind: "initial" },
  deletion_scheduled_for: null,
  ai_agreed_at: "2026-12-16T09:00:00Z",
  time_zone: ZONE,
  ...over,
});

let ctx: ReturnType<typeof useAuth>;
mockCapture.fn = (c) => {
  ctx = c as ReturnType<typeof useAuth>;
};
function Probe() {
  const value = useAuth();
  // After commit, not during render (React Compiler rule react-hooks/globals, row 61).
  useLayoutEffect(() => {
    ctx = value;
  });
  return null;
}
const mount = () =>
  render(
    <AuthProvider>
      <Probe />
    </AuthProvider>,
  );

let n = 0;
beforeEach(() => {
  jest.resetAllMocks();
  n = 0;
  mockPathname = "/diaries";
  updateProfile.mockResolvedValue({});
  (forgetHere as jest.Mock).mockResolvedValue(null);
  (refreshAccessToken as jest.Mock).mockResolvedValue("ok");
  URL.createObjectURL = jest.fn(() => `blob:${++n}`);
  URL.revokeObjectURL = jest.fn();
});

describe("AuthProvider", () => {
  it("auth-context's initial refresh uses the shared refresh", async () => {
    me.mockResolvedValue(profile());
    global.fetch = jest.fn() as unknown as typeof fetch;
    render(<AuthProvider>x</AuthProvider>);
    await waitFor(() => expect(api.auth.me).toHaveBeenCalled());
    expect(refreshAccessToken).toHaveBeenCalledTimes(1);
    expect(global.fetch).not.toHaveBeenCalled();
  });

  it("pendingDeletion follows /me deletion_scheduled_for", async () => {
    me.mockResolvedValue(profile({ deletion_scheduled_for: "2026-11-24T17:04:00Z" }));
    mount();
    await waitFor(() => expect(ctx.loading).toBe(false));
    expect(ctx.pendingDeletion).toBe(true);
  });

  it("the handler flips pendingDeletion", async () => {
    me.mockResolvedValue(profile());
    mount();
    await waitFor(() => expect(ctx.loading).toBe(false));
    expect(ctx.pendingDeletion).toBe(false);
    const handler = (setPendingDeletionHandler as jest.Mock).mock.calls.at(-1)![0];
    act(() => handler());
    expect(ctx.pendingDeletion).toBe(true);
  });

  it("restore clears pendingDeletion and re-reads /me", async () => {
    me.mockResolvedValueOnce(profile({ deletion_scheduled_for: "2026-11-24T17:04:00Z" }));
    me.mockResolvedValue(profile());
    restoreAccount.mockResolvedValue(undefined);
    mount();
    await waitFor(() => expect(ctx.pendingDeletion).toBe(true));
    await act(async () => {
      await ctx.restore();
    });
    expect(restoreAccount).toHaveBeenCalled();
    expect(me).toHaveBeenCalledTimes(2);
    expect(ctx.pendingDeletion).toBe(false);
  });

  it("avatarUrl is an object URL only for a photo avatar, revoking the old one", async () => {
    me.mockResolvedValueOnce(profile({ avatar: { kind: "photo" } }));
    avatar.mockResolvedValue(new Blob(["x"]));
    const view = mount();
    await waitFor(() => expect(ctx.avatarUrl).toBe("blob:1"));

    me.mockResolvedValueOnce(profile({ avatar: { kind: "photo" } }));
    await act(async () => {
      await ctx.refreshUser();
    });
    expect(ctx.avatarUrl).toBe("blob:2");
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:1");

    me.mockResolvedValueOnce(profile({ avatar: { kind: "icon", name: "cat" } }));
    await act(async () => {
      await ctx.refreshUser();
    });
    expect(ctx.avatarUrl).toBeNull();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:2");

    me.mockResolvedValueOnce(profile({ avatar: { kind: "photo" } }));
    await act(async () => {
      await ctx.refreshUser();
    });
    view.unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:3");
  });

  const deferred = <T,>() => {
    let resolve!: (v: T) => void;
    const promise = new Promise<T>((r) => (resolve = r));
    return { promise, resolve };
  };
  const photo = () => profile({ avatar: { kind: "photo" } });

  it("an older refreshUser resolving after a newer one does not overwrite it", async () => {
    me.mockResolvedValueOnce(profile());
    mount();
    await waitFor(() => expect(ctx.loading).toBe(false));

    const oldBlob = deferred<Blob>();
    me.mockResolvedValueOnce(photo());
    avatar.mockReturnValueOnce(oldBlob.promise);
    let first!: Promise<void>;
    act(() => {
      first = ctx.refreshUser();
    });
    await waitFor(() => expect(avatar).toHaveBeenCalledTimes(1));

    me.mockResolvedValueOnce(profile({ avatar: { kind: "icon", name: "cat" } }));
    await act(async () => {
      await ctx.refreshUser();
    });
    expect(ctx.user?.avatar).toEqual({ kind: "icon", name: "cat" });

    await act(async () => {
      oldBlob.resolve(new Blob(["x"]));
      await first;
    });
    expect(ctx.user?.avatar).toEqual({ kind: "icon", name: "cat" });
    expect(ctx.avatarUrl).toBeNull();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("logout during an in-flight refresh leaves no user and no avatar URL", async () => {
    me.mockResolvedValueOnce(profile());
    (api.auth as unknown as Record<string, jest.Mock>).logout = jest.fn().mockResolvedValue(undefined);
    mount();
    await waitFor(() => expect(ctx.loading).toBe(false));

    const blob = deferred<Blob>();
    me.mockResolvedValueOnce(photo());
    avatar.mockReturnValueOnce(blob.promise);
    let refresh!: Promise<void>;
    act(() => {
      refresh = ctx.refreshUser();
    });
    await waitFor(() => expect(avatar).toHaveBeenCalled());

    await act(async () => {
      await ctx.logout();
    });
    await act(async () => {
      blob.resolve(new Blob(["x"]));
      await refresh;
    });
    expect(ctx.user).toBeNull();
    expect(ctx.avatarUrl).toBeNull();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("unmount during the avatar fetch does not leak an object URL", async () => {
    const blob = deferred<Blob>();
    me.mockResolvedValueOnce(photo());
    avatar.mockReturnValueOnce(blob.promise);
    const view = mount();
    await waitFor(() => expect(avatar).toHaveBeenCalled());
    view.unmount();
    await act(async () => {
      blob.resolve(new Blob(["x"]));
    });
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("user and avatarUrl change together, never pairing a photo with the old URL", async () => {
    me.mockResolvedValueOnce(photo());
    avatar.mockResolvedValueOnce(new Blob(["x"]));
    mount();
    await waitFor(() => expect(ctx.avatarUrl).toBe("blob:1"));

    const blob = deferred<Blob>();
    me.mockResolvedValueOnce(photo());
    avatar.mockReturnValueOnce(blob.promise);
    act(() => {
      void ctx.refreshUser();
    });
    await waitFor(() => expect(avatar).toHaveBeenCalledTimes(2));
    // mid-flight: the context still shows a consistent old pair
    expect(ctx.user?.avatar.kind).toBe("photo");
    expect(ctx.avatarUrl).toBe("blob:1");
    await act(async () => {
      blob.resolve(new Blob(["y"]));
    });
    expect(ctx.avatarUrl).toBe("blob:2");
  });
});

describe("the account's light or dark choice", () => {
  beforeEach(() => act(() => setTheme("light")));

  it("replaces the browser's when the account loads, and is kept for next time", async () => {
    me.mockResolvedValue(profile({ theme: "dark" }));
    mount();
    await waitFor(() => expect(ctx.user).not.toBeNull());
    expect(getTheme()).toBe("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(localStorage.getItem("pd-theme")).toBe("dark");
  });

  it.each([undefined, null, "blue"])("leaves the browser's alone when the server sends %s", async (theme) => {
    me.mockResolvedValue(profile({ theme }));
    mount();
    await waitFor(() => expect(ctx.user).not.toBeNull());
    expect(getTheme()).toBe("light");
  });

  it("leaves the browser's alone when nobody is signed in", async () => {
    (refreshAccessToken as jest.Mock).mockResolvedValue("refused");
    mount();
    await waitFor(() => expect(ctx.loading).toBe(false));
    expect(getTheme()).toBe("light");
  });

  it("stays after signing out, until the next person signs in", async () => {
    (api.auth as unknown as Record<string, jest.Mock>).logout = jest.fn().mockResolvedValue(undefined);
    me.mockResolvedValue(profile({ theme: "dark" }));
    mount();
    await waitFor(() => expect(ctx.user).not.toBeNull());
    await act(() => ctx.logout());
    expect(ctx.user).toBeNull();
    expect(getTheme()).toBe("dark");
    me.mockResolvedValue(profile({ id: "u2", theme: "system" }));
    await act(() => ctx.refreshUser());
    expect(getTheme()).toBe("system");
  });

  it("is applied at once, not after the profile photo arrives", async () => {
    avatar.mockReturnValue(new Promise(() => {}));
    me.mockResolvedValue(profile({ theme: "dark", avatar: { kind: "photo" } }));
    mount();
    await waitFor(() => expect(getTheme()).toBe("dark"));
  });

  it("is applied on the screen for an account waiting to be deleted", async () => {
    me.mockResolvedValue(profile({ theme: "dark", deletion_scheduled_for: "2026-12-10T00:00:00Z" }));
    mount();
    await waitFor(() => expect(getTheme()).toBe("dark"));
  });
});

describe("row 112: the AI agreement", () => {
  const page = () => (
    <AuthProvider footer={<footer data-testid="footer" />}>
      <div data-testid="page" />
    </AuthProvider>
  );

  it("an account that has not agreed sees the agreement, not the page", async () => {
    me.mockResolvedValue(profile({ ai_agreed_at: null }));
    render(page());
    expect(await screen.findByTestId("agreement-screen")).toBeInTheDocument();
    expect(screen.queryByTestId("page")).toBeNull();
    expect(screen.getByTestId("footer")).toBeInTheDocument();
  });

  // /profile and /contact: someone who would rather not agree can delete the account or
  // ask a question first. Neither sends anything to the AI.
  // Row 127: pages opened from an email's link work for anyone, agreed or not.
  it.each([
    "/ai", "/privacy", "/terms", "/", "/plans", "/login", "/register", "/p/abc", "/s/abc", "/profile", "/export", "/contact",
    "/forgot", "/unsubscribe", "/confirm/abc", "/reset/abc", "/restore/abc",
  ])(
    "%s opens without agreeing",
    async (path) => {
      mockPathname = path;
      me.mockResolvedValue(profile({ ai_agreed_at: null }));
      render(page());
      await waitFor(() => expect(me).toHaveBeenCalled());
      expect(await screen.findByTestId("page")).toBeInTheDocument();
      expect(screen.queryByTestId("agreement-screen")).toBeNull();
    },
  );

  it.each(["/aircraft", "/profile/x", "/contacts", "/p", "/diaries/x", "/confirmed", "/resets", "/restore", "/diaries/restore", "/forgot/x", "/s/friend-abc"])("%s is covered", async (path) => {
    mockPathname = path;
    me.mockResolvedValue(profile({ ai_agreed_at: null }));
    render(page());
    expect(await screen.findByTestId("agreement-screen")).toBeInTheDocument();
  });

  it("an account that has agreed sees the page", async () => {
    me.mockResolvedValue(profile());
    render(page());
    await waitFor(() => expect(me).toHaveBeenCalled());
    expect(await screen.findByTestId("page")).toBeInTheDocument();
    expect(screen.queryByTestId("agreement-screen")).toBeNull();
  });

  it("nobody signed in: the page as before", async () => {
    (refreshAccessToken as jest.Mock).mockResolvedValue("refused");
    render(page());
    expect(await screen.findByTestId("page")).toBeInTheDocument();
    expect(screen.queryByTestId("agreement-screen")).toBeNull();
  });

  it("an account waiting to be deleted sees the restore screen first", async () => {
    me.mockResolvedValue(
      profile({ ai_agreed_at: null, deletion_scheduled_for: "2026-12-20T00:00:00Z" }),
    );
    render(page());
    await waitFor(() => expect(ctx.pendingDeletion).toBe(true));
    expect(screen.queryByTestId("agreement-screen")).toBeNull();
    expect(screen.queryByTestId("page")).toBeNull();
  });
});

describe("browser time zone (row 127)", () => {
  it("saves the zone once when the account's differs", async () => {
    me.mockResolvedValue(profile({ time_zone: "Pacific/Auckland" === ZONE ? "Asia/Tokyo" : "Pacific/Auckland" }));
    mount();
    await waitFor(() => expect(updateProfile).toHaveBeenCalledWith({ time_zone: ZONE }));
    await act(async () => {
      await ctx.refreshUser();
    });
    expect(updateProfile).toHaveBeenCalledTimes(1);
  });

  it("sends nothing when the account already has it", async () => {
    me.mockResolvedValue(profile());
    mount();
    await waitFor(() => expect(ctx.loading).toBe(false));
    expect(updateProfile).not.toHaveBeenCalled();
  });

  it("a failed save does not break the page", async () => {
    me.mockResolvedValue(profile({ time_zone: null }));
    updateProfile.mockRejectedValue(new Error("down"));
    mount();
    await waitFor(() => expect(ctx.loading).toBe(false));
    expect(ctx.user).not.toBeNull();
  });
});

describe("resetPassword", () => {
  it("stores the session like sign-in and loads the user", async () => {
    (refreshAccessToken as jest.Mock).mockResolvedValue("refused");
    (api.auth.resetPassword as jest.Mock).mockResolvedValue({ access_token: "tok" });
    me.mockResolvedValue(profile());
    mount();
    await waitFor(() => expect(ctx.loading).toBe(false));
    await act(async () => {
      await ctx.resetPassword("raw", "newpassword1");
    });
    expect(api.auth.resetPassword).toHaveBeenCalledWith("raw", "newpassword1");
    expect(setAccessToken).toHaveBeenCalledWith("tok");
    expect(ctx.user?.id).toBe("u1");
  });
});

describe("phone notices in this browser", () => {
  it("follow the sign-in: checked on a visit, told of a new sign-in, ended by signing out", async () => {
    const auth = api.auth as unknown as Record<string, jest.Mock>;
    auth.login = jest.fn().mockResolvedValue({ access_token: "tok" });
    auth.logout = jest.fn().mockResolvedValue(undefined);
    me.mockResolvedValue(profile());
    mount();
    await waitFor(() => expect(ctx.loading).toBe(false));
    expect(syncPush).toHaveBeenLastCalledWith("u1", { newSignIn: false });
    await act(() => ctx.login("a@b.c", "pw"));
    expect(syncPush).toHaveBeenLastCalledWith("u1", { newSignIn: true });
    expect(forgetHere).not.toHaveBeenCalled();
    await act(() => ctx.logout());
    expect(forgetHere).toHaveBeenCalledTimes(1);
  });
});

describe("the connection drops while the app loads (row 143)", () => {
  const refresh = refreshAccessToken as jest.Mock;
  const page = () => (
    <AuthProvider>
      <Probe />
      <div data-testid="page" />
    </AuthProvider>
  );
  const settle = (ms = 0) => act(() => jest.advanceTimersByTimeAsync(ms));

  beforeEach(() => {
    jest.useFakeTimers();
    localStorage.clear();
  });
  afterEach(() => jest.useRealTimers());

  it("says so in place of the page, never 'signed out', and carries on by itself", async () => {
    refresh.mockResolvedValue("unreachable");
    me.mockResolvedValue(profile());
    render(page());
    await settle();
    expect(screen.getByRole("status")).toHaveTextContent("We can't reach Perfect Day right now.");
    expect(screen.queryByTestId("page")).toBeNull();

    refresh.mockResolvedValue("ok");
    await settle(60_000);
    expect(screen.getByTestId("page")).toBeInTheDocument();
    expect(ctx.loading).toBe(false);
    expect(ctx.user?.id).toBe("u1");
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["the connection", new TypeError("Failed to fetch")],
    ["a restarting server", Object.assign(new Error("HTTP 502"), { status: 502 })],
    ["too many requests", Object.assign(new Error("HTTP 429"), { status: 429 })],
  ])("reading the profile fails because of %s: asks again", async (_n, error) => {
    me.mockRejectedValueOnce(error);
    me.mockResolvedValue(profile());
    render(page());
    await settle();
    expect(screen.queryByTestId("page")).toBeNull();
    await settle(60_000);
    expect(ctx.user?.id).toBe("u1");
  });

  it.each([
    ["the session ended", new Error("unauthorized")],
    ["the account is gone", Object.assign(new Error("account_unavailable"), { status: 401 })],
  ])("%s: that is an answer, so the page may send them to sign in", async (_n, error) => {
    me.mockRejectedValue(error);
    render(page());
    await settle();
    expect(ctx.loading).toBe(false);
    expect(ctx.user).toBeNull();
    await settle(60_000);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("the sign-in ended while the connection was gone: signed out once the server says so", async () => {
    refresh.mockResolvedValueOnce("unreachable").mockResolvedValue("refused");
    render(page());
    await settle(60_000);
    expect(ctx.loading).toBe(false);
    expect(ctx.user).toBeNull();
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("asks at once when the connection is back, and on Try again", async () => {
    refresh.mockResolvedValue("unreachable");
    me.mockResolvedValue(profile());
    render(page());
    await settle();
    await act(async () => void window.dispatchEvent(new Event("online")));
    expect(refresh).toHaveBeenCalledTimes(2);
    refresh.mockResolvedValue("ok");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await settle();
    expect(ctx.user?.id).toBe("u1");
  });

  it("asks less and less often, and stops when the page is closed", async () => {
    refresh.mockResolvedValue("unreachable");
    const view = render(page());
    await settle(10 * 60_000);
    const asked = refresh.mock.calls.length;
    expect(asked).toBeGreaterThan(10);
    expect(asked).toBeLessThan(30);
    view.unmount();
    await settle(10 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(asked);
  });

  it.each(["/", "/privacy", "/p/abc", "/reset/abc", "/confirm/abc"])("%s needs nobody signed in, so it stays", async (path) => {
    mockPathname = path;
    refresh.mockResolvedValue("unreachable");
    render(page());
    await settle();
    expect(screen.getByTestId("page")).toBeInTheDocument();
    expect(ctx.loading).toBe(false);
  });

  it("/ where someone was signed in is not turned into the public page", async () => {
    mockPathname = "/";
    localStorage.setItem("pd-signed-in", "1");
    refresh.mockResolvedValue("unreachable");
    render(page());
    await settle();
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(screen.queryByTestId("page")).toBeNull();
  });

  it("signing in by an emailed link meanwhile ends the asking", async () => {
    mockPathname = "/reset/abc";
    refresh.mockResolvedValue("unreachable");
    (api.auth.resetPassword as jest.Mock).mockResolvedValue({ access_token: "tok" });
    me.mockResolvedValue(profile());
    render(page());
    await settle();
    await act(() => ctx.resetPassword("raw", "newpassword1"));
    const asked = refresh.mock.calls.length;
    await settle(60_000);
    expect(refresh).toHaveBeenCalledTimes(asked);
    expect(ctx.user?.id).toBe("u1");
  });
});
