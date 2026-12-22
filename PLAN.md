# PLAN: single-user token auth for pokadot

## Goal
Stop other phone apps, other local users and sandboxed processes (without access to the token) from calling `/api/*`. No new dependencies, no accounts, no login page.

## Design
- One random token in `<config_dir>/token`, mode 0600.
- `GET /api/login?token=…` sets an `HttpOnly`, `SameSite=Strict` cookie (1 year) and redirects (303) to `/`, with `Cache-Control: no-store`.
- Every other `/api/*` route returns 401 without a matching cookie. Static files stay public.
- A cookie works for both `fetch` and `EventSource`.
- Keep the existing Host, Origin and Content-Type checks.

## Changes
1. **Contract (`AGENTS.md`)**: §1 lists an auth token as a non-goal, and §4 (marked Fixed) says "No token or login". Update both first.
2. **New `src/pokadot/auth.py`**:
   - `load_token(config_dir)`: create with `secrets.token_urlsafe(32)` using `O_CREAT | O_EXCL` and mode 0600; on `FileExistsError`, read the existing file.
   - Refuse to start if the token is empty. An empty token would match a missing cookie.
   - `matches(value, token)`: `hmac.compare_digest` on encoded bytes.
3. **`server.py`**: load the token in `create_application`, store it under a new `web.AppKey` in `server_keys.py`, and add the `/api/login` route.
4. **`security.py`**: after the Host/Origin checks, require the cookie for paths under `/api/`, except `/api/login`.
5. **`cli.py`**:
   - `status`: send the cookie.
   - `url`: print the login URL.
   - Add `pair`: send the login URL to the phone. Feed the `am start` command to `adb shell` over **stdin**, so the token stays out of the PC's process arguments. Target the browser package explicitly (e.g. `-p com.android.chrome`, configurable by flag), so another app can't claim the URL. Honor `ANDROID_SERIAL`.
6. **`frontend/app.js`**: on 401, show "Not paired: run `pokadot pair`". Existing installs then need `pokadot update-frontend`.
7. **`examples/config.toml`**: `http-demo` calls `/api/status` and will get 401. Point it at another URL or remove it. Don't put the token in the config.
8. **Docs**: update `docs/GUIDE.md`, `docs/SECURITY.md` and the README.

Unchanged: `scripts/tunnel.sh` autolaunch and the tray's "open" keep using the plain URL, since the cookie persists. `access_log=None` is already set, so the query string isn't access-logged.

## Order
Contract → `auth.py` → server and middleware → CLI → frontend → example and docs.

## Verification
| Check | Expected |
|---|---|
| `/api/layout`, no cookie | 401 |
| Wrong cookie, or wrong login token | 401 |
| Correct login token | 303 and `Set-Cookie` |
| Press and SSE after pairing | Work |
| Restart server, reload phone | Still paired |
| Token file mode | 0600 |
| Empty token file | Server refuses to start |
| `pokadot status` | Works |
| Installed PWA after pairing | Works |

Also check whether `backup-config` includes the token. Excluding it is preferable; re-pairing is cheap.

## Rotation
Delete `<config_dir>/token`, restart the server and pair each browser again. A desktop browser is paired by pasting the output of `pokadot url`.

## Limits
- No protection against processes running as you, or root on either device.
- Cookies aren't isolated by port. Another `localhost` server that your browser visits can receive this one.
- While the tunnel is down, a phone app listening on the same port can capture the cookie.
- Traffic is plain HTTP. This design is not sufficient for LAN or Tailscale exposure.
