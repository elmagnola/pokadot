### Overview & Threat Model

Pokadot's core function is executing arbitrary commands (by default named recipes from the local justfile via `just`; `type = "shell"` runs inline `bash -c`) on a Linux PC triggered by HTTP requests. Because executing commands from a web server carries inherent risk of Remote Code Execution (RCE), the application relies on an intentionally restrictive threat model:

1. **Intended Environment:** A single-user Linux workstation connecting to a primary Android phone via a physical USB cable using an `adb reverse` port tunnel. The optional wireless-ADB switch moves the phone's adb transport onto Wi-Fi, which breaks the "USB only" assumption (see *Where It Falls Short*, item 5).
2. **Assumed Attacker:** A malicious website visited in the PC's browser, another app on the phone, another local user or a sandboxed desktop app that can reach loopback, or someone who forwards the port by accident.
3. **Pairing Secret:** One random token in `<config_dir>/token` (mode 0600) is the only credential. There are no accounts and no login page; `pokadot pair` delivers a one-time login URL to the phone's browser, which then keeps a cookie for a year.

---

### How the Security Model Works

1. **Loopback-Only Binding (`127.0.0.1`)**
   - The server binds strictly to IPv4 loopback (`127.0.0.1`), never `0.0.0.0` or LAN interfaces. Devices on the local Wi-Fi or LAN cannot connect directly.
   - The phone only reaches the server because `adb reverse` bridges `localhost:8765` on Android directly to `127.0.0.1:8765` on the PC through the physical USB cable.

2. **Mitigation of Browser-Based Attacks (Anti-DNS Rebinding & Anti-CSRF)**
   - **Anti-DNS Rebinding:** Malicious websites can register domains with near-zero TTLs that resolve first to an attacker IP and then rebind to `127.0.0.1`. Pokadot rejects any incoming HTTP request whose `Host` header is not strictly `localhost:<port>` or `127.0.0.1:<port>` with HTTP `403 Forbidden`.
   - **Anti-CSRF:** If an `Origin` header is present, it must strictly match `http://localhost:<port>` or `http://127.0.0.1:<port>`. Missing `Origin` headers are permitted (needed for non-browser/PWA navigation), but all `POST` requests require `Content-Type: application/json` (returning `415 Unsupported Media Type` otherwise). Standard HTML forms cannot send JSON content types without triggering a CORS preflight, and Pokadot emits no CORS headers. These headers are stripped from error responses too.

3. **Pairing Cookie on Every API Route**
   - `GET /api/login?token=…` compares the token in constant time (`hmac.compare_digest`) and, on a match, sets a year-long `HttpOnly`, `SameSite=Strict` cookie and redirects to `/`. A wrong token gets `401`.
   - Every `/api/*` route except `/api/login` requires that cookie, including SSE and the button-press endpoint. Static files stay public so the PWA can load and pair itself.
   - The CLI's `status` sends the cookie from the token file; `url` prints the login URL; `pair` feeds the URL to `adb shell` over **stdin** and targets an explicit browser package (Firefox for Android or Chrome by default), so the token never appears in the PC's process arguments and no other app can claim the URL.
   - `backup-config` leaves the token out of archives. Deleting `<config_dir>/token`, restarting and re-pairing rotates it.

4. **Opaque Button Identifiers (No Remote Command Injection)**
   - The client never passes bash strings, recipe names, script arguments, or URLs to the server. The client only sends an opaque button identifier (e.g., `POST /api/press/hello`).
   - The recipes, shell commands and secrets (`${secrets.*}`) exist only on the PC host in `justfile` / `config.toml` / `secrets.toml` or fixed generated server-side actions. They are never serialized or sent down to the client via `/api/layout`, `/api/state`, SSE streams, or API responses.
   - Settings → **Edit Files** likewise sends only opaque button IDs. The server opens its own fixed `config.toml` and `justfile` paths with `xdg-open`; neither the paths nor the file contents are returned to the phone.

5. **Information Leakage & Traversal Protections**
   - Error messages to the client are generic enums (`failed`, `timeout`, `busy`, `unavailable`, `unauthorized`). Stderr output and stack traces are logged locally to `journald` and are never returned to the client, with one deliberate exception: a button explicitly marked `notice = true` in `config.toml` (or a fixed generated action such as the Settings ADB switch) carries its own command's clipped stdout/stderr (at most 40 lines / 2000 chars) to the client so the user can read the outcome. No secret, URL, check command or other server-side config is included.
   - Asset serving (`/assets/...`) explicitly validates against directory traversal (`../`).
   - Login responses set `Cache-Control: no-store`; the login token is never access-logged (`access_log=None`).

---

### Is It Sufficient?

**Verdict: Sufficient for its narrowly defined use case — loopback, one paired browser, one user — with explicit limits below.**

#### Where It Is Sufficient:
- **Against external LAN attackers:** The port is not exposed on any network interface, attackers on the same Wi-Fi network cannot connect directly, and accidental port forwarding now meets a token-protected API instead of an unauthenticated one. This holds while the phone is on USB; in wireless-ADB mode the *phone's* adbd is on the LAN and the deck's traffic rides on it (item 5 below).
- **Against passive drive-by web attacks on the PC:** Strict `Host` validation, `Origin` checking, the JSON `Content-Type` requirement and the pairing cookie prevent ordinary web pages from triggering the deck.
- **Against other apps on the phone:** A different Android app has no cookie, so it cannot call `/api/*` even though `adb reverse` exposes the port to the whole device. Only an explicitly chosen browser package (Firefox or Chrome by default) receives the login URL.
- **Against local multi-user and sandboxed access:** Another user account, Flatpak/Electron app or browser extension without the cookie cannot push buttons.
- **Against client tampering of commands:** Buttons are mapped strictly by ID, so an attacker who gains access to the API can only trigger actions already defined in `config.toml`.

#### Where It Falls Short or Is Fragile:

1. **Processes running as you, or root, are not stopped.** Anything that can read `<config_dir>/token` can mint its own cookie and call every route. The token raises the bar for sandboxed/other-user processes; it is not a sandbox boundary.
2. **Cookies are not isolated by port.** Another `localhost` server that the paired browser visits can receive this cookie and replay it. Keep the rest of your loopback services trustworthy.
3. **Tunnel-down window on the phone.** While the tunnel is down, an app listening on the same port on the phone can capture the URL if it is launched again; the one-time delivery and explicit browser package limit this, but do not treat the USB tunnel as a confidential channel.
4. **Traffic is plain HTTP.** The token travels in a URL once and in a cookie thereafter, unencrypted over the tunnel. This design is not sufficient for LAN, Wi-Fi, Tailscale or a reverse proxy.
5. **Wireless ADB puts the transport on the LAN, unencrypted.** The server itself never leaves loopback, but the optional **Switch Wireless/USB Mode** Settings key (`phone-adb-mode-toggle`, shipped in `examples/justfile`) runs `adb tcpip 5555`. That is the legacy ADB transport: it has no TLS (Android 11+'s *Wireless debugging* pairing is a different, encrypted protocol and is not used), so the phone's adbd listens on its Wi-Fi address and the forwarded deck — plain HTTP, including the pairing cookie on every request — crosses the LAN readable and injectable by anyone on that network. adbd still requires an authorized RSA key, so a new host needs the phone's confirmation, but a passive sniffer needs nothing. Use USB on untrusted networks and switch back with `adb usb`. Nothing on the PC side changes: `adb reverse` still delivers to `127.0.0.1`.
6. **Rotation is manual.** There is no expiry, revocation list or per-device credential; deleting the token file invalidates every paired browser at once.

---

### Recommendations to Improve Security

Already implemented from the earlier recommendation to add a token/cookie: the token lives in `<config_dir>/token`, the login URL pairs a browser with an `HttpOnly`/`SameSite=Strict` cookie, and every API route checks it.

Further hardening, if the threat model ever changes:

1. **Do not expose the port beyond loopback.** If remote access is truly needed, put it behind an authenticated TLS proxy and treat this token as only one layer. The same applies to the phone side: keep ADB on USB on networks you do not control.
2. **Rotate after sharing a backup or a screen:** delete `<config_dir>/token`, restart the server and pair again.
3. **Consider a Unix domain socket (if a native PC client is ever added):** file permissions would enforce user-level isolation more strongly than a TCP loopback port.
