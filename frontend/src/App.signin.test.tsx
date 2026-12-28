import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

const state = { account: null as null | { username: string }, fail: false };

vi.mock("./auth", () => ({
  authSettings: () => ({ tenant: "t", client: "c", scope: "s" }),
  devPickerAllowed: () => false,
  redirectProblem: () => null,
  currentAccount: vi.fn(async () => { if (state.fail) throw new Error("boom"); return state.account; }),
  signIn: vi.fn(), signOut: vi.fn(), accessToken: vi.fn(async () => "token"),
}));
vi.mock("./api", async (orig) => ({
  ...(await orig<typeof import("./api")>()),
  getMe: vi.fn(async () => ({ user_id: "alice", roles: ["adjuster"] })),
  listClaims: vi.fn(async () => []), listFlagged: vi.fn(async () => []),
}));

import App from "./App";

afterEach(cleanup);

test("after the redirect, a signed-in account shows the dashboard, not the sign-in button", async () => {
  state.account = { username: "alice@example.test" }; state.fail = false;
  render(<App />);
  expect(await screen.findByText(/Signed in as alice@example.test/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Sign in with Microsoft/ })).toBeNull();
});

test("no account shows the sign-in button", async () => {
  state.account = null; state.fail = false;
  render(<App />);
  expect(await screen.findByRole("button", { name: /Sign in with Microsoft/ })).toBeInTheDocument();
});

test("a sign-in failure is shown instead of silently looping", async () => {
  state.account = null; state.fail = true;
  render(<App />);
  expect(await screen.findByRole("alert")).toHaveTextContent(/Sign-in could not be completed: boom/);
});
