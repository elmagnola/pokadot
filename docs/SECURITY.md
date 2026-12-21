### Overview & Threat Model

Pokadot’s core function is executing arbitrary commands (by default named recipes from the local justfile via `just`; `type = "shell"` runs inline `bash -c`) on a Linux PC triggered by HTTP requests. Because executing commands from a web server carries inherent risk of Remote Code Execution (RCE), the application relies on an intentionally restrictive threat model:

1. **Intended Environment:** A single-user Linux workstation connecting to a primary Android phone via a physical USB cable using an `adb reverse` port tunnel.
2. **Assumed Attacker:** A malicious website visited in the PC’s browser trying to reach `localhost`, or network eavesdroppers on the local network (LAN/Wi-Fi).

---

### How the Security Model Works

The application implements several defensive layers specifically designed to isolate the server:

1. **Loopback-Only Binding (`127.0.0.1`)**
   - The server binds strictly to IPv4 loopback (`127.0.0.1`), never `0.0.0.0` or LAN interfaces. Devices on the local Wi-Fi or LAN cannot connect directly.
   - The phone only reaches the server because `adb reverse` bridges `localhost:8765` on Android directly to `127.0.0.1:8765` on the PC through the physical USB cable.

2. **Mitigation of Browser-Based Attacks (Anti-DNS Rebinding & Anti-CSRF)**
   - **Anti-DNS Rebinding:** Malicious websites can register domains with near-zero TTLs that resolve first to an attacker IP and then rebind to `127.0.0.1`. Pokadot rejects any incoming HTTP request whose `Host` header is not strictly `localhost:<port>` or `127.0.0.1:<port>` with HTTP `403 Forbidden`.
   - **Anti-CSRF:** If an `Origin` header is present, it must strictly match `http://localhost:<port>` or `http://127.0.0.1:<port>`. Missing `Origin` headers are permitted (needed for non-browser/PWA navigation), but all `POST` requests require `Content-Type: application/json` (returning `415 Unsupported Media Type` otherwise). Standard HTML forms cannot send JSON content types without triggering a CORS preflight, and Pokadot emits no CORS headers.

3. **Opaque Button Identifiers (No Remote Command Injection)**
   - The client never passes bash strings, recipe names, script arguments, or URLs to the server. The client only sends an opaque button identifier (e.g., `POST /api/press/hello`).
   - The recipes, shell commands and secrets (`${secrets.*}`) exist only on the PC host in `justfile` / `config.toml` / `secrets.toml` or fixed generated server-side actions. They are never serialized or sent down to the client via `/api/layout`, `/api/state`, SSE streams, or API responses.
   - Settings → **Edit Files** likewise sends only opaque button IDs. The server opens its own fixed `config.toml` and `justfile` paths with `xdg-open`; neither the paths nor the file contents are returned to the phone.

4. **Information Leakage & Traversal Protections**
   - Error messages to the client are generic enums (`failed`, `timeout`, `busy`, `unavailable`). Stderr output and stack traces are logged locally to `journald` and are never returned to the client, with one deliberate exception: a button explicitly marked `notice = true` in `config.toml` (or a fixed generated action such as the Settings ADB switch) carries its own command's clipped stdout/stderr (at most 40 lines / 2000 chars) to the client so the user can read the outcome. No secret, URL, check command or other server-side config is included.
   - Asset serving (`/assets/...`) explicitly validates against directory traversal (`../`).

---

### Is It Sufficient?

**Verdict: Sufficient for its narrowly defined use case, but fragile against common real-world edge cases.**

#### Where It Is Sufficient:
- **Against external LAN attackers:** Because the port is not exposed on any network interface, attackers on the same Wi-Fi network cannot touch the service.
- **Against passive drive-by web attacks on the PC:** The combination of strict `Host` validation, `Origin` checking, and the JSON `Content-Type` requirement prevents standard malicious web pages running in Chrome/Firefox from issuing cross-origin triggers or performing DNS rebinding.
- **Against client tampering of commands:** Because buttons are mapped strictly by ID, an attacker who gains access to the API cannot inject arbitrary new bash strings; they can only trigger actions already explicitly defined in `config.toml`.

---

#### Where It Falls Short or Is Fragile:

1. **Any App on the Android Device Can Trigger Commands**
   - When `adb reverse tcp:8765 tcp:8765` is running, `localhost:8765` is open to the entire Android operating system.
   - **Any application on the phone** that holds the standard `android.permission.INTERNET` can make local HTTP requests to `http://localhost:8765/api/press/<id>`. Because there is **no authentication token or shared secret**, any app or background process on your phone can enumerate button IDs via `/api/layout` and trigger arbitrary configured actions on your PC.

2. **Local Multi-User or Sandboxed Process Isolation**
   - The documentation argues: *"there is no token, because anything on your PC can already run commands as you."*
   - This assumption is not always true:
     - **Multi-user systems:** Any other user account logged into the PC can connect to `127.0.0.1:8765` and execute commands under *your* user privileges.
     - **Sandboxed applications (Flatpak, Firejail, containers):** Sandboxed desktop applications that do not have host filesystem access or terminal access may still have access to the host network namespace (loopback). A compromised Flatpak or Electron application could connect to port `8765` and escape its sandbox by triggering host commands.

3. **Browser Extensions and Non-Browser PC Software**
   - While regular web pages are restrained by `Host` and `Origin` headers, **browser extensions** (with host permissions) or local Electron apps can spoof or omit `Host` and `Origin` headers entirely. Without an authentication token, they have unrestricted access to Pokadot.

4. **Accidental Exposure (Port Forwarding, Reverse Proxies, VPNs)**
   - The documentation explicitly notes that the lack of token relies on binding to `127.0.0.1`. However, users frequently configure reverse proxies (Nginx, Caddy), SSH tunnels (`ssh -L`), or mesh VPNs (Tailscale, WireGuard) to access local tools remotely. If a user forwards this port over a network without realizing Pokadot has zero authentication, the server instantly becomes an unauthenticated remote execution endpoint.

---

### Recommendations to Improve Security

If you want to harden Pokadot without ruining the frictionless developer experience:

1. **Add a Simple Local Bearer Token / Cookie:**
   - Generate a random session token in `<config_dir>/token` or pass it in the URL when opening the client (e.g., `http://localhost:8765/?token=xyz`).
   - Store it in `localStorage` on the phone client and require `Authorization: Bearer <token>` on all `/api/*` endpoints.
   - This completely closes the Android multi-app loopback hole, prevents unauthorized local processes from interacting with it, and safeguards against accidental port forwarding.
2. **Consider a Unix Domain Socket (if native client support is ever added):**
   - For PC-only interactions, Unix domain sockets with standard Linux file permissions (`0600`) enforce user-level isolation far better than TCP loopback ports.
