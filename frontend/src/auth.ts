import { InteractionRequiredAuthError, PublicClientApplication } from "@azure/msal-browser";

/** Entra only accepts https or http://localhost for a single-page app, so the app is always opened at localhost. */
export const REDIRECT_URI = "http://localhost:5173";

type Env = Record<string, string | boolean | undefined>;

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

let app: PublicClientApplication | null = null;

async function client(settings: AuthSettings): Promise<PublicClientApplication> {
  if (!app) {
    app = new PublicClientApplication({
      auth: {
        clientId: settings.client,
        authority: `https://login.microsoftonline.com/${settings.tenant}`,
        redirectUri: REDIRECT_URI,
      },
      cache: { cacheLocation: "sessionStorage" },   // gone when the tab closes
    });
    await app.initialize();
    await app.handleRedirectPromise();
  }
  return app;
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
