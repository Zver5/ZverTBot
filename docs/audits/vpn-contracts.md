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
- Status, traffic, connection-link and credential-rotation interfaces are
  separate optional protocols. This avoids requiring every adapter to implement
  methods that its protocol cannot support.
- `VpnOperationResult` carries only a stable success/message/code envelope.
  Created-client identity and delivery material are represented separately by
  `VpnClientCreationResult`; credential material uses the redacted
  `VpnSecret` wrapper and is revealed only at an explicit delivery boundary.
- `VpnClient.metadata` is copied into an immutable mapping and must contain
  non-secret descriptive strings only.
- `VpnConnectionLink.uri` is hidden from repr: connection URIs may embed
  credentials and must be treated as secrets.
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
5. Generic client metadata and logs must never contain passwords, private keys,
   UUID credentials, tokens or complete connection URIs.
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
routing. In particular, do not move secrets into `VpnClient` or generic
metadata.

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
