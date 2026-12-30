# Ingress, DNS and controlled recovery

Public ingress and alternate controlled hostname are separate from application authorization. Never mutate sibling records, authoritative NS, www SaaS/O2O, or other projects to resolve AnyFlip. Initial recovery records below are historical, not proof of current connectivity.

Work status and accepted closure are governed by [GitHub Issues](https://github.com/yiwssx/anyflip-downloader/issues), not by this technical document. Historical evidence is not new authorization.

## DNS isolation diagnostics and containment

Incident: https://github.com/yiwssx/new-www.rcat.ac.th/issues/786
Cross-project incident status and evidence: https://github.com/yiwssx/new-www.rcat.ac.th/issues/786 (use the website issue record, not a duplicate tracker).

### Confirmed constraints — do not ask owner to reconfirm
- Institutional authoritative zone rcat.ac.th uses maria/kirk in its domain operator account.
- Domain operator changed only www CNAME for SaaS/O2O. The provider rcat.dpdns.org uses separate roan/serena NS.
- AnyFlip A=202.29.239.145 was added as DNS-only, same as longstanding rms/pdf/iot/radio hosts.
- AnyFlip public DNS unexpectedly returns Cloudflare anycast IPs even though the intended setting is DNS-only.
- Internal AnyFlip GUI on 10.10.1.100:8094/healthz and RMS direct-origin HTTPS worked in prior internal probes.
- The provider SaaS account only registers www as a custom hostname. Shared edge IP alone does not prove shared origin.

### Run — non-destructive, no root
    bash scripts/diagnose-public-dns.sh

The script reads both institutional authoritative nameservers, compares www/RMS, tests normal public HTTPS, and tests direct RMS HTTPS using curl --resolve while preserving Host and TLS SNI. It never uses -k or changes DNS, proxy, server, firewall, containers or certificates.

Timeouts from an external vantage point are not proof of a global outage; network policy and geography may influence results.

### Containment
- Never redirect all institutional subdomains into the O2O gateway as a workaround.
- Never change institutional NS, www CNAME, RMS origin or sibling DNS records to repair AnyFlip.
- The institutional all-record DNS drift monitor is owned by the website workstream; do not create duplicate scheduled monitoring in this repo.

### Acceptance criteria
- maria and kirk return anyflip A=202.29.239.145 with no unapproved IPv6 or CNAME.
- Public HTTPS /healthz works from authorized external locations.
- www SaaS/O2O remains operational and all institutional subdomains preserve their DNS records.
- Verified production restoration recorded on incident #786 before closure.

## Controlled Tunnel recovery and safety

Incident: [new-www #786](https://github.com/yiwssx/new-www.rcat.ac.th/issues/786).

### What was provisioned on Cloudflare (2026-11-02)

- Controlled zone: `rcat.dpdns.org`. No changes to `rcat.ac.th` or its DNS account.
- New remotely-managed Cloudflare Tunnel: `rcat-anyflip-direct-ingress`, UUID `3f3c41dd-8c67-4cbf-a743-3881eba895cf`.
- New independent proxied DNS CNAME: `anyflip.rcat.dpdns.org` -> `3f3c41dd-8c67-4cbf-a743-3881eba895cf.cfargotunnel.com`.
- Exact ingress: `anyflip.rcat.dpdns.org` -> `http://10.10.1.100:8094`; catch-all -> HTTP 404.
- At provisioning the tunnel was **INACTIVE** until a connector runs on `10.10.1.100`. DNS-only publication does not make the application reachable.
- At provisioning the original URL `anyflip.rcat.ac.th` was unaffected and **will not automatically be repaired** by this alternative entry point.
- The separate `www.rcat.ac.th` SaaS/O2O Gateway, Vercel routing, institutional Reverse Proxy, and RMS/PDF/IoT/Radio are unchanged.

### Verified host bind correction (2026-11-03)

Operator's Ubuntu diagnostics confirm `anyflip-downloader-anyflip-web-1` is **healthy**, the quota systemd service **active**, and `10.10.1.100:8094/healthz` returns **HTTP 200** while `127.0.0.1:8094` refuses. The prior tunnel ingress and deployment preflight wrongly used loopback and have both been corrected. This does not fix the original `anyflip.rcat.ac.th` URL; it establishes a separate controlled-domain route.

### Safe connection procedure on the existing Ubuntu host (10.10.1.100)

This operation runs a **new, independent** Docker Compose project; it does not rebuild or restart the AnyFlip app or alter its storage/quota services.

1. Update the checked-out source to a released commit after the CI passes:

   ```bash
   cd /opt/anyflip-downloader
   git pull --ff-only
   ```

2. In your connected Cloudflare account, open **Networking > Tunnels > rcat-anyflip-direct-ingress**. Copy the tunnel token from the connector install step. **Never paste the token into GitHub, ChatGPT, shell history or application logs.** The startup script prompts for it invisibly and writes to `~/.config/rcat-anyflip/tunnel.env` with file mode 0600. The file is stored outside this repository.

3. Run one command on the Ubuntu server:

   ```bash
   bash scripts/start-tunnel-ingress.sh
   ```

   The script first verifies `http://10.10.1.100:8094/healthz`, validates Docker access, then launches only the `anyflip-tunnel` service from `compose.tunnel.yaml` under Docker Compose project `rcat-anyflip-ingress`. Host networking is deliberate: the live Docker Web GUI publishes ONLY `10.10.1.100:8094` (LAN interface) on this Ubuntu host; loopback `127.0.0.1:8094` refused connections in the 2026-11-03 physical probe. Cloudflared shares the host network and connects to the LAN-bound local address, without opening an inbound firewall port or changing Apache. Do not replace/recreate the Web GUI: its quota service and existing named volumes remain intact.

4. Verify external HTTPS with:

   ```bash
   bash scripts/verify-tunnel-ingress.sh
   ```

   Acceptance is a real HTTPS 200 at `https://anyflip.rcat.dpdns.org/healthz`; an inactive connector can return a Cloudflare 1016 or 1033 error. Then test an authenticated browser session/download, independently of the health endpoint.

### Authentication and cutover safety

- A public tunnel bypasses the institution's existing Apache reverse proxy; **do not assume it inherits Apache's access controls**. The AnyFlip app must enforce its own authentication before production use.
- The existing `ANYFLIP_AUTH_MODE` defaults to `token` until separately configured. The remote tunnel cannot change this application environment. Do not disable authentication to make the fallback pass.
- If Google Workspace login is already enabled, Google OAuth requires an *exact* authorized callback URL matching the alternative hostname: `https://anyflip.rcat.dpdns.org/auth/google/callback`. The OAuth client and server-side `GOOGLE_REDIRECT_URI` must be updated in a deliberate auth cutover; existing sessions may be invalidated on app restart. See `docs/IDENTITY_AND_ACCESS.md`. The alternate public health endpoint returning 200 does **not** prove interactive sign-in works.
- Preserve volume `/data/jobs`, quota loopback mount and `anyflip-quota.service`; do not run a second Web GUI or change `compose.web.yaml`.

### Rollback and cleanup

To stop only the new tunnel (not AnyFlip, its data, RMS or `www`):

```bash
cd /opt/anyflip-downloader
docker compose --project-name rcat-anyflip-ingress --env-file "$HOME/.config/rcat-anyflip/tunnel.env" -f compose.tunnel.yaml stop anyflip-tunnel
```

The original production routes remain untouched. After full acceptance, decide separately whether the new URL is an acceptable published entry point or whether the original `anyflip.rcat.ac.th` must be restored through another authorized path. **Do not close Incident #786 merely because the tunnel exists.**

Cloudflare official documentation: [Tunnel getting started](https://developers.cloudflare.com/tunnel/get-started/), [Tunnel routing and CNAME](https://developers.cloudflare.com/tunnel/concepts/routing/).
