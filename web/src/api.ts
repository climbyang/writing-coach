// Thin JSON client. The bearer token is set once by the pairing link.

export interface ApiResult<T = any> {
  ok: boolean;
  status: number;
  data: T;
}

const TOKEN_KEY = "wc_token";

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

export function hasToken(): boolean {
  return !!localStorage.getItem(TOKEN_KEY);
}

export async function api<T = any>(method: string, path: string, body?: unknown): Promise<ApiResult<T>> {
  const headers: Record<string, string> = {
    Authorization: `Bearer ${localStorage.getItem(TOKEN_KEY) ?? ""}`,
  };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const resp = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  let data: any = null;
  try {
    data = await resp.json();
  } catch {
    data = null;
  }
  return { ok: resp.ok, status: resp.status, data };
}

/** api() that maps network failure to status 0 instead of throwing. */
export async function safeApi<T = any>(method: string, path: string, body?: unknown): Promise<ApiResult<T>> {
  try {
    return await api<T>(method, path, body);
  } catch {
    return { ok: false, status: 0, data: null as any };
  }
}
