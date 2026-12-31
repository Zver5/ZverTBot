# VPN service contracts

## Purpose and naming

The contracts define a stable application boundary for VPN client operations.
They do not replace protocol-specific managers, configuration formats, runtime
commands, locking, or rollback logic.

The canonical client protocol identifiers are:

- `vless` — implemented by the Xray engine;
- `awg` — AmneziaWG;
- `hysteria` — Hysteria 2;
- `naiveproxy` — NaiveProxy.

Xray is an implementation/daemon name, not the client protocol identifier used
by the current application service layer. Cascade is an orchestration feature
over Xray outbounds and routing, not a client protocol.

## Contract model

- `VpnProtocol` contains application-facing protocol identifiers.
- `VpnProtocolDescriptor` declares only capabilities verified for a concrete
  adapter. A method existing on an object does not imply that it is supported.
- `VpnClientService` contains the core list/create/delete/rename operations.
- Status, traffic, connection-link, config-export and credential-rotation
  interfaces are separate optional protocols. This avoids requiring every
  adapter to implement methods that its protocol cannot support.
- `VpnOperationResult` carries only a stable success/message/code envelope.
  Created-client identity and delivery material are represented separately by
  `VpnClientCreationResult`; credential material uses the redacted
  `VpnSecret` wrapper and is revealed only at an explicit delivery boundary.
- `VpnClient` contains only normalized identity. An unknown enabled state is
  `None`, not an invented `True`; protocol-specific metadata stays in adapters.
- `VpnClientStatus` keeps live online state, active device count, last activity
  time and observation time separate. This prevents a recent log entry or stale
  handshake from being mistaken for a live connection.
- `VpnConnectionLink.uri` and `VpnClientConfig.content` use `VpnSecret`.
  Connection URIs, private keys and passwords must never appear in repr/logs.
  A connection-link service returns a sequence because VLESS can expose
  multiple inbound links for one client.
- Traffic counters are integer bytes. `None` means unavailable; zero means a
  measured zero. Observation timestamps are timezone-aware datetimes.
- `VpnConfigService[ConfigT]` is generic because native config formats differ.
  For example, AWG uses text configuration while Xray, Hysteria and NaiveProxy
  use structured configuration. There is deliberately no universal config
  dictionary.

## Capability and interface rules

1. Adapters must publish a descriptor that matches their implemented behavior.
2. Callers must check `ensure_capability` before using an optional interface.
3. Unsupported capabilities raise `UnsupportedVpnCapabilityError`; callers
   must not silently substitute zero values, empty data or fake success.
4. `validate_config` is read-only. `apply_config` owns the native validation,
   persistence, reload/restart, transaction and rollback sequence.
5. Generic client models and logs must never contain passwords, private keys,
   UUID credentials, tokens or complete connection URIs. Never serialize or log
   a secret after explicitly revealing it for client delivery.
6. Protocol adapters must preserve the existing client-operation lock and
   crash-recovery guarantees. The contract layer must not introduce a second,
   weaker transaction mechanism.

## Current implementation boundary

The current application has protocol-specific managers and a cross-protocol
client service. Their behavior is not uniform:

- VLESS creation returns a UUID; deletion and rename participate in the shared
  client service and Xray config transaction.
- AWG creation returns an assigned IP while private/public keys are maintained
  in the AWG registry; deletion also compensates runtime, config and registry
  changes.
- Hysteria and NaiveProxy create operations return generated passwords and
  apply config through service-aware rollback paths.
- Hysteria supports per-user credential rotation. This must remain an optional
  capability rather than a required method on every adapter.
- Status and traffic data have protocol-specific sources and freshness
  guarantees. Capabilities must not be declared until those sources are
  verified individually.

The first adapter pass must map these existing behaviors without changing
credential formats, username rules, URI formats, service lifecycle, storage or
routing. In particular, do not move secrets into generic client identity.

## Verified current feature map

This matrix records existing application behavior, not capabilities already
implemented by adapters. The first adapter pass must preserve these distinctions.

| Area | VLESS / Xray | AmneziaWG | Hysteria 2 | NaiveProxy |
|---|---|---|---|---|
| Client list/create/delete/rename | Supported | Supported | Supported | Supported |
| Credential rotation | No current operation | No current operation | Supported per user | No current operation |
| Traffic source | Xray stats API | AWG runtime peer counters | Hysteria Traffic Stats API | Caddy access-log accounting |
| Connection material | VLESS URI(s) | Client configuration | hysteria2 URI | naive+https URI |
| Presence/activity | Traffic-derived last-seen only | Latest handshake timestamp | Dedicated /online API | Recent access-log activity, not live presence |

Important interpretation notes:

- AWG's current status screen treats a peer with a recorded handshake as active;
  it does not apply a recency threshold. Preserve the handshake as last activity;
  do not copy that behavior into a normalized online boolean without explicitly
  defining and testing the threshold.
- Hysteria's /online endpoint reports connected device counts and is the
  strongest current source for an online-state capability. Preserve the count
  as active connections instead of reducing it to a boolean.
- NaiveProxy access-log activity is not a live tunnel state. Traffic totals are
  accounted from completed log records and can lag until a CONNECT session ends.
- VLESS last-seen is inferred from traffic deltas; it is not an authoritative
  connection-presence API.
- AWG, Xray and Hysteria traffic counters have protocol-specific direction
  conventions. Adapters must normalize upload/download directions with parity
  tests instead of assuming tx/rx names mean the same thing.

## Preparation sequence

1. Stabilize and test the protocol-neutral models and interfaces (this stage).
2. Document a per-protocol capability matrix against real manager behavior.
3. Add thin adapters without changing the existing managers' public behavior.
4. Add parity tests comparing adapter results with current manager behavior.
5. Migrate read-only list/status/traffic consumers first, only where reliable.
6. Migrate create/delete/rename/rotation one operation and protocol at a time,
   preserving locks, journals, rollback and service active-state semantics.
7. Remove duplicated dispatch only after parity and recovery tests pass.

The experimental `migration/asyncio-aiogram` branch remains independent. This
contract stage does not migrate the Telegram runtime or introduce async
interfaces.
