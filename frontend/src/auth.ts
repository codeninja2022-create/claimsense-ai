import { InteractionRequiredAuthError, PublicClientApplication } from "@azure/msal-browser";

type Env = Record<string, string | boolean | undefined>;

/** Where Entra sends the user back. Local default; a deployed build sets VITE_REDIRECT_URI to its https address.
 * Entra compares it exactly, so a trailing slash is dropped to match `window.location.origin`. */
export function redirectUri(env: Env = import.meta.env as Env): string {
  return String(env.VITE_REDIRECT_URI || "http://localhost:5173").replace(/\/+$/, "");
}

export const REDIRECT_URI = redirectUri();

export type AuthSettings = { tenant: string; client: string; scope: string };

export function authSettings(env: Env = import.meta.env as Env): AuthSettings | null {
  const tenant = String(env.VITE_ENTRA_TENANT_ID ?? "");
  const client = String(env.VITE_ENTRA_WEB_CLIENT_ID ?? "");
  const api = String(env.VITE_ENTRA_API_CLIENT_ID ?? "");
  if (!tenant || !client || !api) return null;
  return { tenant, client, scope: String(env.VITE_ENTRA_API_SCOPE || `api://${api}/claims`) };
}

/** The development user picker exists only in `npm run dev`, and only when asked for. A production build never has it. */
export function devPickerAllowed(env: Env = import.meta.env as Env): boolean {
  return env.DEV === true && env.VITE_AUTH_MODE === "dev";
}

/** The redirect target. Entra only accepts it exactly as registered, and only at localhost. */
export function redirectProblem(origin: string = window.location.origin): string | null {
  return origin === REDIRECT_URI
    ? null
    : `Open the app at ${REDIRECT_URI} (you are at ${origin}). Microsoft sign-in only returns to that exact address.`;
}

// One shared, fully-prepared client. Everything awaits the SAME promise, so no caller can use the client (or read
// "no account") before initialize() and handleRedirectPromise() have finished. Two callers racing here (React
// StrictMode runs effects twice) was what made the page fall back to "Sign in" after a successful redirect.
let ready: Promise<PublicClientApplication> | null = null;

export function resetAuthForTests() {
  ready = null;
}

function client(settings: AuthSettings): Promise<PublicClientApplication> {
  ready ??= (async () => {
    const msal = new PublicClientApplication({
      auth: {
        clientId: settings.client,
        authority: `https://login.microsoftonline.com/${settings.tenant}`,
        redirectUri: REDIRECT_URI,
      },
      cache: { cacheLocation: "sessionStorage" },   // gone when the tab closes; MSAL keeps its redirect state here
    });
    await msal.initialize();
    const result = await msal.handleRedirectPromise();      // reads #code=... when we have just come back from Entra
    const account = result?.account ?? msal.getAllAccounts()[0];
    if (account) msal.setActiveAccount(account);
    return msal;
  })().catch((error) => {
    ready = null;                                           // let a retry start clean; the caller shows the error
    throw error;
  });
  return ready;
}

export async function currentAccount(settings: AuthSettings) {
  const msal = await client(settings);
  return msal.getActiveAccount() ?? msal.getAllAccounts()[0] ?? null;
}

export async function signIn(settings: AuthSettings) {
  const msal = await client(settings);
  await msal.loginRedirect({ scopes: [settings.scope], redirectUri: REDIRECT_URI });
}

export async function signOut(settings: AuthSettings) {
  const msal = await client(settings);
  await msal.logoutRedirect({ postLogoutRedirectUri: REDIRECT_URI });
}

/** A fresh access token for the API. Silent when possible; otherwise sends the user back through sign-in. */
export async function accessToken(settings: AuthSettings): Promise<string> {
  const msal = await client(settings);
  const account = msal.getActiveAccount() ?? msal.getAllAccounts()[0];
  if (!account) {
    await msal.loginRedirect({ scopes: [settings.scope], redirectUri: REDIRECT_URI });
    throw new Error("Signing in");
  }
  try {
    return (await msal.acquireTokenSilent({ scopes: [settings.scope], account })).accessToken;
  } catch (error) {
    if (error instanceof InteractionRequiredAuthError) {
      await msal.acquireTokenRedirect({ scopes: [settings.scope], account, redirectUri: REDIRECT_URI });
    }
    throw error;
  }
}
