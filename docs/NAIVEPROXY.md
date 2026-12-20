# NaiveProxy

NaiveProxy is a separate protocol implemented with a custom Caddy binary and the Naive-aware `forward_proxy` module. It does not run inside Xray and does not modify existing VLESS, AmneziaWG, or Hysteria services.

## Server build

- Caddy `v2.11.9`, built with `xcaddy` `v0.4.7`.
- Naive `forward_proxy` module pinned to commit `e747854e78743dba85c039b38ed185fb11d93667`.
- Go archive is selected from official distribution metadata and SHA-256 verified before extraction.
- `golang.org/x/net` and `github.com/klauspost/compress` are pinned to patched versions during the build.
- Dedicated binary: `/usr/local/bin/caddy-naive`; a system Caddy binary is not overwritten.

The CI workflow builds this binary and runs `caddy validate` against the generated NaiveProxy Caddyfile.

## Installation

```bash
./install.sh -naiveproxy
```

The `-all` option includes NaiveProxy as well.

Requirements:
- Public IPv4 configured as `SERVER_IP`.
- TCP/80 available for Let's Encrypt IP certificate issuance and renewal.
- TCP/8443 is preferred; if occupied, the installer searches the configured high-port range.
- The selected TCP port is managed with the dedicated `ZverTBot-NaiveProxy` firewall marker.

The service uses the managed certificate release at `/etc/hysteria/certs/current`. If Hysteria is installed, its renewal timer is reused; otherwise NaiveProxy enables its own daily Certbot timer. Both deploy hooks restart every active service using the shared certificate and roll the certificate symlink back if a restart fails.

## Client accounts

The root-only JSON config is `/etc/naiveproxy/config.json`; the generated Caddyfile is `/etc/naiveproxy/Caddyfile`. Each account has its own password. The Telegram share URI is:

```text
naive+https://USER:PASSWORD@SERVER:PORT?padding=true#NaiveProxy
```

The admin interface supports account creation, deletion, rename, search, QR generation, and link delivery. Usernames are checked across VLESS, AmneziaWG, Hysteria 2, and NaiveProxy. The final account cannot be deleted, because an empty authentication list could otherwise expose an unauthenticated forward proxy.

NaiveProxy-capable clients include NekoBox, Exclave, Husi, and v2rayN; import behavior depends on the client version and platform.

## Security

- Per-user HTTP Basic authentication.
- Caddy admin API disabled.
- Dedicated `caddy` service user with read-only access to the managed certificate and web root.
- Atomic config updates with previous-config restoration if the service cannot apply a change.
- Transactional TCP firewall setup that only removes NaiveProxy-owned rules.
- Access log output excluded from the Caddy configuration.
- Separate TCP service; no Xray ports or existing protocol firewall rules are rewritten.

## Current limitations

Per-client traffic statistics and VPN-cascade integration are not implemented yet. The UI does not advertise these capabilities.
