# VPN service contracts

## Goal

Provide a stable application boundary for VPN operations while retaining each
protocol's native configuration and runtime behavior. This is an incremental
refactor: existing protocol managers are not replaced in this stage.

## Shared contract

- `VpnProtocol`: canonical protocol identifiers.
- `VpnProtocolDescriptor` and `VpnCapability`: explicit feature support.
- `VpnOperationResult`: common operation result envelope.
- `VpnClient` / `VpnClientStatus`: normalized client identity and optional
  online state. Credentials and protocol secrets are intentionally excluded.
- `VpnTrafficStats`: byte counters; unavailable counters are represented by
  `None`, never fabricated as zero.
- `VpnConnectionLink`: typed connection material.
- `VpnConfigValidation`: validation result, separate from applying config.
- `VpnClientService` / `VpnConfigService`: structural interfaces for adapters.

## Important boundaries

1. A common interface does not mean common storage or a common engine.
2. Protocol-specific fields stay in the adapter and its native config model.
3. Unsupported capabilities must be declared and rejected explicitly; callers
   must not infer support from a method existing on a generic object.
4. `validate_config` is read-only. `apply_config` owns protocol-specific
   transaction, reload, restart and rollback behavior.
5. Traffic values are bytes. Missing telemetry is `None`.
6. Secrets must not be copied into generic client metadata or logs.

## Migration sequence

1. Add and test the shared types and interfaces (this stage).
2. Add thin adapters around existing Xray, AWG, Hysteria and NaiveProxy
   managers, declaring actual capabilities.
3. Migrate read-only status, statistics and link consumers to the adapters.
4. Migrate client mutations one protocol at a time, preserving each manager's
   locking and rollback guarantees.
5. Remove duplicated cross-protocol dispatch only after parity tests pass.

Cascade is deliberately not modelled as a client protocol. It orchestrates Xray
outbounds, routing and chain state and should receive a separate orchestration
contract rather than pretending to be another client backend.

## Non-goals

- No changes to production VPN configuration or services.
- No changes to credentials, client naming rules, URI formats or routing.
- No universal config schema.
- No migration of the Telegram runtime or the experimental asyncio branch.
