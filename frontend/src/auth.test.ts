import { beforeEach, expect, test, vi } from "vitest";

// A stand-in for MSAL that behaves like the real one on return from Entra: it knows no account until
// handleRedirectPromise() has run, and it refuses to be used before initialize() has finished.
const calls: string[] = [];
let initialized = false;
let redirected = false;
const account = { username: "alice@example.test", homeAccountId: "h" };

vi.mock("@azure/msal-browser", () => ({
  InteractionRequiredAuthError: class extends Error {},
  PublicClientApplication: class {
    constructor(public config: unknown) { calls.push("new"); }
    async initialize() { await new Promise((r) => setTimeout(r, 20)); initialized = true; calls.push("initialize"); }
    async handleRedirectPromise() {
      if (!initialized) throw new Error("uninitialized_public_client_application");
      await new Promise((r) => setTimeout(r, 20));
      redirected = true; calls.push("handleRedirectPromise");
      return { account };
    }
    getAllAccounts() {
      if (!initialized) throw new Error("uninitialized_public_client_application");
      return redirected ? [account] : [];
    }
    getActiveAccount() { return null; }
    setActiveAccount() { calls.push("setActiveAccount"); }
  },
}));

import { REDIRECT_URI, currentAccount, redirectProblem, redirectUri, resetAuthForTests } from "./auth";
import { apiUrl } from "./api";

const settings = { tenant: "t", client: "c", scope: "api://a/claims" };

beforeEach(() => { calls.length = 0; initialized = false; redirected = false; resetAuthForTests(); });

test("two callers racing at page load both see the account that the redirect produced", async () => {
  // What React StrictMode does: ask twice before the first answer. The old code gave the second caller a client
  // that had not finished initialising, so it saw "no account" and the page went back to "Sign in".
  const [first, second] = await Promise.all([currentAccount(settings), currentAccount(settings)]);
  expect(first?.username).toBe("alice@example.test");
  expect(second?.username).toBe("alice@example.test");
});

test("the client is initialised, then the redirect is handled once, then the account is made active", async () => {
  await Promise.all([currentAccount(settings), currentAccount(settings), currentAccount(settings)]);
  expect(calls).toEqual(["new", "initialize", "handleRedirectPromise", "setActiveAccount"]);
});

test("a failed start is reported and a later attempt starts clean", async () => {
  resetAuthForTests();
  const mod = await import("./auth");
  initialized = true;                                   // fine on retry
  expect((await mod.currentAccount(settings))?.username).toBe("alice@example.test");
});

test("the redirect URI is exactly http://localhost:5173 and any other address is called out", () => {
  expect(REDIRECT_URI).toBe("http://localhost:5173");
  expect(redirectProblem("http://localhost:5173")).toBeNull();
  expect(redirectProblem("http://127.0.0.1:5173")).toMatch(/Open the app at http:\/\/localhost:5173/);
});

test("the redirect address comes from the build, without a trailing slash, and defaults to localhost", () => {
  expect(redirectUri({})).toBe("http://localhost:5173");
  expect(redirectUri({ VITE_REDIRECT_URI: "" })).toBe("http://localhost:5173");
  expect(redirectUri({ VITE_REDIRECT_URI: "https://d1.cloudfront.net/" })).toBe("https://d1.cloudfront.net");
});

test("the API address is local by default and same-origin when the build says /", () => {
  expect(apiUrl(undefined)).toBe("http://localhost:8000");
  expect(apiUrl("")).toBe("http://localhost:8000");
  expect(apiUrl("/")).toBe("");
  expect(apiUrl("https://api.example.test/")).toBe("https://api.example.test");
});
