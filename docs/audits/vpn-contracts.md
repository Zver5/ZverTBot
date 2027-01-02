# VPN service contracts and migration safety

## Scope and compatibility boundary

The contracts define the application boundary for VPN client adapters.
This PR now includes validated models, capability-specific interfaces, four
protocol client-list adapters, typed provisioning adapters for all four
protocols, and typed Hysteria credential rotation. The admin create flow and
AWG first-client setup use the provisioning adapters; Hysteria rotation uses
the immutable result snapshot. Protocol managers, persistent stores, native
journals and runtime transaction helpers remain the source of truth underneath.
The cross-protocol delete/rename coordinator remains on its established
application path until separate parity and recovery gates are complete. The
client-detail statistics screen now consumes typed live-status contracts for
AWG and Hysteria. VLESS and NaiveProxy deliberately expose no live-status
capability because their current sources cannot prove live presence. The
screen continues to read persistent lifetime traffic from `usage.json`; it
does not substitute typed raw daemon-counter snapshots for those totals.

The identifiers in VpnProtocol describe client protocols:

- vless — implemented by the Xray engine;
- awg — AmneziaWG;
- hysteria — Hysteria 2;
- naiveproxy — NaiveProxy.

Do not globally replace xray with vless: server installation, systemd service
status, setup wizard and configuration status currently use the engine
identifier xray. VPN cascade is Xray routing orchestration, not a client
protocol.

## Contract model

- VpnProtocolDescriptor declares only capabilities implemented by one
  concrete protocol adapter.
- VpnClientListService and VpnClientProvisionService separate read and create
  capabilities so they can be migrated independently. VpnClientService is the
  combined list/create contract. None exposes delete or rename: those remain
  application-level transactions coordinated by services.client_service.
- Status, traffic, connection-link, config-export, credential-rotation and
  config-validation interfaces are optional. A protocol must not be forced to
  invent data or fake a capability.
- VpnOperationResult distinguishes SUCCEEDED, FAILED, PARTIAL and
  RECOVERY_REQUIRED. FAILED means no mutation remains committed (or rollback
  completed); PARTIAL means the server-side mutation committed but a
  post-commit/delivery step failed; RECOVERY_REQUIRED means state is uncertain
  or inconsistent and a durable recovery record is required. Do not use
  PARTIAL for a mutation whose new credential/config snapshot was lost.
- VpnClientCreationResult separates client identity, generated credential,
  assigned address, immutable connection-link snapshots and an optional
  immutable client-config snapshot. A committed VLESS/Hysteria/NaiveProxy create
  (SUCCEEDED or PARTIAL) must retain its generated UUID/password. A successful
  non-AWG create must also return an immutable connection-link snapshot for
  immediate QR/text delivery; each link must identify the same client and
  embed the returned credential. PARTIAL may omit links only when the exact
  credential is retained so link generation can be retried without repeating
  the mutation. A committed AWG create (SUCCEEDED or PARTIAL) must retain both its
  assigned IP and the complete generated client-config snapshot. The contract
  checks that it has one Interface with a private key, at least one complete
  Peer, and an Interface Address matching the returned assigned IP. QR and
  document must use the exact same snapshot. Config export is performed before
  the native transaction is marked committed. If export fails, the manager
  compensates the runtime peer, persistent config and registry while the
  prepared journal remains available. A verified rollback returns FAILED; an
  incomplete rollback returns RECOVERY_REQUIRED with its durable operation ID.
  A committed AWG create without its immutable config snapshot is invalid.
- VpnCredentialRotationResult requires a fresh connection-link snapshot
  for SUCCEEDED rotation so the exact new configuration can be delivered.
  PARTIAL means the password change committed but a later delivery step failed;
  the exact new credential must still be retained so link generation/delivery
  can be retried without rotating again. If the new credential was lost after
  commit, report RECOVERY_REQUIRED and reference a durable recovery record,
  not PARTIAL with no material.
- PARTIAL and RECOVERY_REQUIRED create/rotation results must retain the
  affected VpnClient identity so recovery and reconciliation know exactly
  which account is uncertain. FAILED results must not carry committed client
  material.
- RECOVERY_REQUIRED now also requires a non-empty `reconciliation_id` on
  VpnOperationResult. This must reference a durable, validated recovery record,
  not merely be a log correlation ID. The record must preserve the operation,
  protocol, client identity, native identifiers, pre/post state and exact
  recovery steps. Do not return RECOVERY_REQUIRED until that record is durable.
- For AWG create, username and assigned IP alone are not sufficient to
  reconcile an orphan peer safely: the native public key is the authoritative
  peer identity, and it may no longer be present in the registry after a
  failed cleanup write. Every non-failed AWG creation result must retain the
  assigned IP as a valid IP address, while a durable recovery record referenced
  by `reconciliation_id` must preserve the public key and the necessary
  registry/config/runtime state. A clean FAILED result must not claim committed
  client material.
- VpnClient contains normalized identity only. Unknown enabled state is
  None; protocol-specific metadata remains in the adapter.
- VpnClientStatus.online means live presence only. Last activity and
  observation time are separate. Recent traffic, access-log activity or an old
  handshake must not be presented as a live connection.
- VpnConnectionLink and VpnClientConfig.content contain credential material
  and use VpnSecret to prevent accidental repr disclosure. VpnSecret is not
  encrypted storage and does not prevent deliberate introspection,
  serialization or reveal(). Never use dataclasses.asdict(), JSON
  serialization, logs or exception text for secret-bearing objects. Operation
  messages, details and validation problems must be sanitized too; do not copy
  raw exception text when it may contain passwords, keys, URIs or config data.
- VpnTrafficStats represents raw cumulative source-counter snapshots in
  bytes, not the application's persistent lifetime usage. A source may reset
  after a daemon restart. Consumers retain a baseline, accumulate deltas and
  treat a decreasing value as a reset. None is unavailable; zero is measured
  zero.
- Any measured traffic direction requires a timezone-aware `observed_at`.
  If the native API does not timestamp its counters, the adapter records the
  UTC time at which it obtained the snapshot. A snapshot with no available
  counters remains distinct from measured zero.
- VpnConfigValidationService is read-only. There is deliberately no shared
  apply_config method: native runtime and service lifecycle semantics differ
  materially between Xray, AWG, Hysteria and NaiveProxy.

## Existing application behavior that adapters must preserve

### Client discovery, identity and creation

The current cross-protocol client service is services/client_service.py:

- The application query service list_vpn_clients(proto) returns typed
  VpnClient records from the protocol adapter. Presentation layers may extract
  username strings at the UI boundary; no bare-name compatibility facade is
  retained in the service layer.
- get_client_protocol(username) resolves names case-insensitively and raises
  if the same name exists in more than one protocol.
- The legacy list implementation used list(set(users)), so its ordering was
  nondeterministic. The new adapters return a stable order by username.casefold()
  and then the original username.
- Xray has two different deduplication identities: get_all_vless_clients()
  deduplicates by exact username, while get_vless_clients() deduplicates by
  UUID and records inbound ports. The normal client list and telemetry/status
  discovery can therefore disagree if a malformed config contains the same
  email with different UUIDs or the same UUID with different emails. Normal
  multi-inbound entries with the same UUID must still become one logical
  client with all inbound ports. Conflicting username/UUID combinations must
  be detected and surfaced as ambiguous configuration; never silently choose
  the first identity or merge credentials.
- The protocol-neutral VpnClient identity currently contains username and
  protocol, not the native UUID/public key. That is sufficient only after the
  adapter has proved the username maps to exactly one native identity. Reject
  duplicate case-folded names within a protocol and across protocols rather
  than emitting indistinguishable VpnClient records.
- Username uniqueness is global and case-insensitive. Existing validators
  cross-check VLESS, AWG, Hysteria and NaiveProxy. Do not replace them with
  protocol-local duplicate checks or silently normalize the stored name.
- Historical baseline: protocol creation exposed different second tuple values
  (VLESS UUID, AWG assigned IP, Hysteria/NaiveProxy password). Current
  provisioning managers return NativeMutationResult; the adapters consume its
  explicit state and extract the credential/address from the typed result.
- Existing managers perform native validation and runtime/config changes.
  Adapters must preserve their username rules, credential formats, error
  behavior and global uniqueness checks.

### Delivery is not interchangeable

The current Telegram delivery boundary is handlers/client_delivery.py:

| Protocol | Existing delivery behavior | Adapter requirement |
|---|---|---|
| VLESS | One or more VLESS URIs; multiple inbounds trigger port selection and QR delivery; text config sends every link | Return a sequence, preserve inbound/port identity, endpoint_port, labels and ordering; never collapse links into one URI |
| AWG | Generates a complete AmneziaWG client config, sends QR and a separate .conf document | Export the full text config; assigned IP alone is not a deliverable |
| Hysteria 2 | Generates a hysteria2:// URI including per-user password, shared Salamander obfuscation password, SNI and UDP port | Preserve all URI parameters and encode credentials exactly as today |
| NaiveProxy | Generates a naive+https:// URI with escaped username/password, host and port | Preserve URI scheme, escaping, TLS host and port |

The client-card flow does not necessarily send credentials immediately. The user
may request QR/config later. Link/config retrieval therefore remains a
first-class adapter capability, not a side effect that can be discarded after
creation.

### Delivery snapshot consistency

The current Telegram delivery path can read the same material more than once:
VLESS links are generated separately for QR and text delivery; AWG config is
generated once for the QR and again for the document; Hysteria rotation checks
one freshly generated link and then the QR helper generates another. The
adapter boundary must avoid these split reads:

- Fetch VLESS links once as an ordered snapshot and reuse that same snapshot
  for port selection, QR generation and text output. Carry the inbound port
  and presentation label as metadata instead of forcing handlers to infer
  everything from a secret URI.
  Also compare generated ports with every VLESS inbound containing the client:
  `xray_get_link()` currently logs and skips an inbound whose Reality settings
  cannot be read, then returns the remaining links as an ordinary non-empty
  result. A new adapter must fail the snapshot (or explicitly report it as
  partial) when any expected inbound is missing; it must not silently return a
  successful subset. Add a multi-inbound fixture with one invalid Reality
  inbound to verify this behavior.
- Export AWG config once and use the exact same bytes for both QR and document.
- A successful Hysteria rotation returns the new link/secret in its result.
  The Telegram layer must send that exact material rather than regenerating it
  from storage after the password has changed.
- Rotation now returns the exact generated credential and immutable link
  snapshot from the same adapter operation. The adapter holds the existing
  re-entrant `client_operation_lock` across native mutation and link
  generation; the Telegram handler sends that returned snapshot through
  `send_connection_link_snapshot()` and does not re-read mutable config.
  A concurrency regression test pauses the first link generation, starts a
  second rotation, and verifies the second native mutation cannot enter until
  the first snapshot is complete. Each result is checked against its own
  generated credential.
- If Telegram rejects a send after creation/rotation committed, report
  delivery failure separately from mutation failure. Tell the operator that
  the client/password already changed; do not retry create/rotation blindly.
- Require a URI with credentials, host and explicit port. Validate that its
  scheme and endpoint_port match the protocol and actual URI. Keep the
  port/label outside the secret URI so the UI does not need to parse or log
  credential-bearing material.
- VLESS URI userinfo is the native UUID, not the Telegram/client username.
  The contract now requires a valid UUID-only userinfo value (no password
  component). `VpnConnectionLink.username` must remain the application identity; an adapter
  must resolve both from the same unique Xray client record. When a rotation
  result includes the new UUID, validate it against the URI userinfo rather
  than comparing that UUID directly with the application username.
- The current VLESS implementation is VLESS+Reality over TCP. A link is not
  usable merely because it has a valid `vless://` scheme, host and port. The
  contract now requires the generator's native `encryption=none`,
  `security=reality`, `type=tcp`, `fp=chrome`, and exactly one non-empty
  `sni`, `pbk` and `sid` parameter; an optional Flow must be unambiguous.
  This prevents incomplete or duplicate-parameter URIs from being reported as
  valid connection links.
- Hysteria URI auth is a protocol-specific exception: the current generator
  percent-encodes the complete `username:password` pair into the URI userinfo
  component (`username%3Apassword@host`). `urlsplit().password` is therefore
  empty even though the URI contains valid credentials. Decode that userinfo
  and split once at the first colon; do not apply NaiveProxy's separate
  username/password parser to Hysteria links. The contract now validates the
  decoded username against the client identity and, when both are returned,
  verifies the URI credential matches the rotation credential.
  It also requires the existing Salamander obfuscation password, SNI and
  explicit `insecure=0` verification setting; a syntactically valid but
  incomplete URI would otherwise fail against the deployed Hysteria config.
  The validator also rejects duplicate `obfs-password` or `sni` values so
  clients cannot interpret an ambiguous URI differently.

### Delete and rename are not ordinary CRUD

Do not move these operations directly into per-protocol adapters in the first
migration pass.

- delete_client(username, proto) is an application-level transaction guarded
  by client_operation_lock. It prepares a durable delete journal, updates the
  native protocol config/runtime, removes usage and Telegram bindings inside the
  native commit boundary, marks phases and clears the journal.
- AWG deletion coordinates runtime peer removal, awg0.conf, the AWG registry
  and metadata. Hysteria/NaiveProxy deletion applies config and preserves the
  previous service state. Xray uses apply_xray_config with
  service_policy="preserve".
- The delete manager's on_commit callback is part of the rollback boundary.
  Running metadata cleanup after the protocol mutation has returned is not
  equivalent: metadata failure could leave a deleted VPN account with stale
  bindings or usage.
- rename_client(old, new) is a cross-store transaction with a durable
  journal. It can touch Xray config, AWG registry and peer comments, Hysteria
  users, NaiveProxy users, usage.json, Telegram bindings and NaiveProxy
  traffic state. It snapshots and restores systemd active states and rolls back
  in reverse order.
- Rename currently returns a list of errors; an empty list means success. A
  non-empty list can mean partial mutation or rollback trouble. Do not flatten
  that into success=False without retaining the distinction between fully
  rolled back, partially applied and recovery-required states.
- Recovery/journal exceptions must propagate as recovery-required failures.
  Never catch them and turn them into a normal user-facing failed operation
  that permits subsequent client mutations.

The first adapter stage must leave delete/rename dispatch and journals in
services.client_service. A separate transaction design and recovery test
suite is required before those operations can move.

### Locks and transaction ownership

- client_operation_lock is a process-wide flock plus thread-local
  re-entrancy guard. It serializes client mutations and traffic collection.
  Do not replace it with a new per-adapter lock or call a blocking lock from an
  async event loop.
- Existing managers and config helpers already use the re-entrant lock.
  Preserve the same lock boundary; do not move a write outside it.
- The first read-only adapter stage now guards list_clients(),
  list_vpn_clients() and get_client_protocol() with the existing re-entrant
  client_operation_lock. Cross-protocol identity resolution holds one outer
  lock across all four protocol reads; nested adapter/facade calls reuse that
  same lock. Do not introduce another lock or change lock ordering.
- Xray create and rename currently use apply_xray_config's default restart
  policy; delete explicitly uses service_policy="preserve". The transaction
  includes stale-config detection, backup, atomic write, listener checks,
  commit callback and rollback. A restart can start an inactive service.
- AWG add/delete use live awg set operations plus persistent config/registry
  writes. They do not share the Xray/Hysteria/NaiveProxy restart model and
  assume the AWG interface is available; a generic service restart is not
  equivalent.
- Hysteria create uses the default start_if_inactive=True; credential
  rotation explicitly uses False so it cannot start an intentionally stopped
  service. Delete and rename also use False. The helper snapshots service
  state, writes config, verifies the transition and rolls back.
- NaiveProxy create uses the default start_if_inactive=True; delete and rename
  use False. Its _apply may also need a controlled restart for legacy Caddyfiles
  with the Admin API disabled. Preserve this migration and rollback behavior.
- Therefore a generic apply_config(config) without native lifecycle policy
  is unsafe. Keep config application in existing protocol transaction helpers;
  read-only identity discovery and config validation may be shared.
- The sync contract is intentional. The separate asyncio/aiogram migration
  must not silently convert these blocking managers into async methods or
  bypass their locks/journals.

## Verified telemetry semantics

| Protocol | Upload | Download | Status/activity source |
|---|---|---|---|
| VLESS/Xray | Xray user uplink | Xray user downlink | last_seen is inferred from traffic delta (currently over 100 bytes), not a live-presence API |
| AWG | Peer rx_bytes (server receives from client) | Peer tx_bytes (server sends to client) | Numeric latest-handshake timestamp with a 300-second freshness window; unavailable runtime reads remain unknown |
| Hysteria 2 | API tx (client upload in server-remote perspective) | API rx | /online returns connected device counts; this is the strongest live-presence source |
| NaiveProxy | Caddy bytes_read (client to proxy) | Caddy size (proxy to client) | Access-log request time is recent activity, not a live tunnel state; traffic may lag until completed log records |

The traffic collector already handles source-counter resets by comparing
snapshots and adding deltas to persistent usage.json. It must remain the
single owner of that accumulation. NaiveProxy traffic uses a persistent
sidecar state and has different reset characteristics from daemon counters.
Do not swap raw source counters and lifetime usage totals under one ambiguous
field.

The current reset handling is only a decrease heuristic. Xray, AWG and
Hysteria collectors add the new raw value when it is lower than the previous
snapshot. If a daemon/interface restarts and the counter grows past the old
snapshot before the next poll, the reset is invisible and the old snapshot is
subtracted, permanently undercounting traffic. This is possible for a busy
client between collection intervals; a simple `raw < previous` test is not a
complete reset detector.

The contract carries optional `counter_epoch`, and the lifetime collector
now compares it with the previously persisted epoch. A changed epoch treats
the current raw value as the first delta of a new generation, including when
the new value already exceeds the old baseline. The collector derives:
- Xray: systemd invocation ID plus the VLESS UUID.
- AWG: systemd invocation ID plus the peer PublicKey.
- Hysteria: systemd invocation ID plus the client username. Hysteria account
  mutations restart the service, so the invocation ID changes with its
  in-memory counter generation.
- NaiveProxy has no resettable daemon counter: its cumulative source is
  reconstructed from retained Caddy access-log events. A sidecar generation
  change therefore does not imply a zero-based counter reset. The collector
  keeps monotonic-difference semantics for rebuilt sidecar totals and does
  not advertise the sidecar's storage generation as a traffic counter epoch.

The identifiers contain no private keys or passwords. When systemd cannot
provide an invocation ID for Xray, AWG or Hysteria, the collector retains the
previous epoch and falls back to the legacy decrease detector rather than
inventing a generation. Regression tests exercise reset-and-overtake for the
three resettable daemon-counter protocols; a separate NaiveProxy test verifies
that a rebuilt sidecar whose replayed total overtakes the old baseline uses
the monotonic difference and does not double-count the replay.

For AWG, use the numeric timestamp from awg show awg0 latest-handshakes when
an absolute time is required. The human-readable latest_handshake string is
not itself a timestamp. For VLESS, last_seen is only a traffic-derived
activity estimate. For NaiveProxy, request activity is not connection presence.

### Status semantics mismatch and telemetry failure handling

The existing VPS status UI is not a faithful source of protocol-neutral live
presence. Preserve its presentation only as legacy behavior; do not copy its
boolean decisions into VpnClientStatus.online:

- VLESS/Xray has no authoritative per-client live-presence API in the current
  path. The UI sets online when the collector's last five-minute traffic delta
  exceeds 100 bytes. This is recent activity, not proof of a live tunnel.
  Adapters must expose online=None and keep last_activity_at separate.
- Hysteria 2 has an authoritative /online device-count API. The typed status
  adapter now uses only that source and returns online=None when the API is
  unavailable or malformed; it does not fall back to traffic deltas. The
  native parser validates the response atomically, so a malformed username
  or device-count row makes the whole observation unavailable rather than
  turning one client into a false offline result.
- NaiveProxy access-log activity proves only a recent request, not a live
  tunnel. The adapter does not advertise CLIENT_STATUS, so consumers must not
  present recent request activity as online presence. The client statistics
  screen displays accumulated lifetime traffic only; it does not invent an
  online/offline state from access-log activity.
- Xray has no authoritative live-presence source in this migration. Traffic
  counters remain traffic telemetry only; a missing or zero traffic delta
  must not be interpreted as offline status.
- AWG uses the numeric timestamp from latest-handshakes and a 300-second
  recency threshold. The status adapter now requires a complete runtime peer
  snapshot and a complete handshake snapshot. A failed command or malformed
  line maps to online=None; a successful snapshot with no peer or a zero
  handshake maps to offline. Future timestamps are rejected as unknown, and
  online is true only when 0 <= age < 300 seconds.

VpnClientStatus.online therefore has three meanings: True/False only when a
protocol-specific authoritative live source was successfully observed;
None when no live source exists or the observation failed. last_activity_at
may be populated from traffic/access logs/handshakes independently. observed_at
must identify when the source was actually queried, not when a cached value was
rendered. Do not synthesize active_devices for protocols without a real
connection count.
The contract now enforces this protocol boundary: `active_devices` is accepted
only for Hysteria, whose `/online` API supplies the count. It rejects counts
attached to AWG/VLESS/NaiveProxy statuses rather than relying only on adapter
discipline.

Timestamp compatibility also needs an explicit migration. The current traffic
collector persists `last_seen` using naive `datetime.now().isoformat()` for
VLESS and Hysteria. Those values do not contain a timezone, while the new
contract correctly rejects naive datetimes. New writes must use timezone-aware
UTC timestamps (RFC 3339/ISO 8601 with an offset). Historical naive values must
not be silently interpreted as UTC; either interpret them using a documented
server-local-time assumption or leave the historical activity unknown. AWG's
numeric handshake epoch and NaiveProxy's access-log epoch can be converted
directly to timezone-aware UTC datetimes.

Required status tests must cover: Hysteria /online success with positive and
zero counts plus API failure; AWG valid recent/old/zero/future timestamps and
command failures; Xray traffic activity without live-presence proof; NaiveProxy
recent access-log activity without live-presence proof; and measured offline
versus unavailable telemetry. Existing tests that assert offline after an AWG
command error encode the current ambiguity and must be revised during the
status migration.

Telemetry APIs also use inconsistent failure sentinels today:

- Xray's per-counter query and Hysteria's traffic API return None on transport
  failure, while Hysteria's valid empty mapping means no reported counters.
- Resolved: the ambiguous AWG get_runtime_peers() wrapper is removed. All
  consumers use get_runtime_peers_snapshot(): unavailable runtime returns
  None, a valid zero-peer interface returns an empty mapping, and malformed
  interface/peer/transfer output raises. IP allocation fails closed; VPS,
  GeoIP and lifetime traffic collectors preserve previous AWG telemetry when
  runtime reads are unavailable or malformed.
- NaiveProxy's get_naiveproxy_raw_stats() returns None on collector/state
  errors, preserving the previous usage snapshots instead of replacing them
  with a valid-looking empty result.

The NaiveProxy persisted-counter and access-log ingestion hazards were
hardened in the current migration branch:

- `_counter()` now accepts only non-negative JSON integers. Invalid, missing,
  negative, boolean, floating-point or string counters fail closed instead of
  being converted to zero. Persisted client counters and file offsets are
  validated before collection or rename.
- Malformed JSON, non-object events, events without a usable username and
  invalid/missing `bytes_read` or `size` values now raise a data-quality
  error. The collector writes updated offsets and totals only after the
  complete log scan succeeds, so a failed scan does not advance the offset or
  persist a partial total.
- Rename and rename-recovery merge both counter directions before mutating the
  in-memory state. Corrupt values leave the original state and durable rename
  journal intact for repair and retry.
- The Home Assistant traffic exporter now distinguishes unavailable telemetry
  from a valid empty result. On collection failure it preserves the previous
  NaiveProxy snapshots instead of replacing them with an empty mapping.

A permanently malformed record and an incomplete trailing record currently
both stop collection at the same offset; operator repair or log rotation is
required before collection can resume. A separate quarantine/diagnostic
workflow for permanently malformed records remains future work.

This is a pre-adapter telemetry blocker. Native read boundaries must expose
success-with-data, success-empty and unavailable/error distinctly (for example
with a typed snapshot/result), without turning an unavailable counter into
zero. A protocol adapter must not infer a healthy empty result from {} where
the native API currently swallows errors. For VpnTrafficStats, measured zero
is 0; unavailable counters are None. The same distinction must be tested for
all four protocols.

The AWG address allocator now fails closed. It unions registry assignments,
persistent \`awg0.conf\` peers and a successfully parsed runtime snapshot. Both
config and runtime parsers preserve every comma-separated \`AllowedIPs\` entry,
including CIDR networks; the allocator parses each with
\`ipaddress.ip_network()\` and reserves every pool candidate contained by those
networks. Unavailable runtime state, malformed interface output, malformed
peer blocks, invalid networks and duplicate identities abort allocation rather
than treating unknown state as free space. Regression tests cover config-only
and runtime-only peers, multi-entry AllowedIPs, a subnet covering the full
allocation pool, and unavailable/malformed runtime state.

The distinction is also required per direction, not only per client. The AWG
runtime parser now requires an explicit valid transfer line and rejects missing,
malformed or unsupported counters instead of defaulting them to zero.
Hysteria's native traffic parser validates both counters for every returned
row. The typed adapter and lifetime collector preserve a missing per-client
Hysteria row as unavailable rather than fabricating a zero row; only explicit
numeric zero is measured zero. Preserve the Xray NOT_FOUND case as zero only
because the current manager documents those counters as lazily initialized.

Hysteria's /online source is documented by the current manager/UI as a count
of connected devices. The contract now names this optional field
active_devices; do not reinterpret it as a transport-connection count. Keep
the boolean online decision independent of the count representation.

Rename recovery also snapshots the pre-existing NaiveProxy traffic entries for
both old and new names. On rollback it separates the original counters from
events written during the Caddy reload, restoring the prior target entry
instead of merging two unrelated identities into one.

## Configuration and service identity

- VpnProtocol.VLESS is correct for a client identity; get_installed_protocols,
  setup screens and systemd status currently use xray. Keep engine/service
  identity separate from client protocol identity.
- AWG config is text; Xray, Hysteria and NaiveProxy configs are structured
  objects. Generic validation may be typed, but persistence and application
  remain native.
- Hysteria and NaiveProxy have distinct start-if-inactive behavior. Xray has
  explicit restart, start-if-inactive and preserve service policies. AWG
  updates runtime and persistent peer state without the same restart model.
- Never let a client-adapter refactor alter Xray cascade outbounds, routing,
  listener state or config transaction ownership.

## Confirmed blockers in current manager result semantics

The contract types can represent partial and recovery-required outcomes, but
several existing manager APIs currently erase the distinction before an adapter
can map it. These are migration blockers, not reasons to guess from message text.

### Create operations

- AWG username injection is now guarded at the native boundary.
  `awg_add_user()` rejects names outside the protocol username allowlist
  before running commands or writing state. `add_peer_to_config()` repeats
  validation before interpolating a name into the `# Name:` comment, and
  `rename_peer_in_config()` rejects an invalid replacement name. Regression
  tests cover newline/config-section injection through create and rename
  helpers; handler-side validation is not treated as a security boundary.
- `xray_add_user` returns `(bool, str)` and catches every exception from
  `apply_xray_config`. That transaction can raise after a failed rollback.
  The adapter currently cannot reliably distinguish a clean rejection from a
  configuration or service state that needs operator recovery.
- `awg_add_user` writes the registry before applying the live peer and then
  persists `awg0.conf`. If persistent config writing fails, it attempts to
  remove the live peer. If that rollback command also fails, the manager only
  logs the failure, removes the registry entry and returns `False`. This can
  leave an untracked live peer. The manager must surface rollback failure as a
  typed recovery-required outcome and preserve enough identity to reconcile
  runtime, registry and config.
  The current failure tuple also omits the already allocated IP, so an adapter
  cannot populate the contract's required `assigned_address` from that return
  value. The typed outcome must return the IP (or retain a durable reconciliation
  record) even when the registry entry is removed.
  There is a second registry rollback failure path: if the initial live
  `awg set ... allowed-ips` command fails, the manager deletes the just-written
  registry entry and saves the registry. If that cleanup save fails, the outer
  handler returns `False` while the registry can still advertise a client
  whose peer was never confirmed in runtime or persistent config. The same
  ghost registry state can occur after a successful runtime removal when
  `awg0.conf` persistence fails but registry cleanup then fails. Because
  `list_vpn_clients("awg")` reads the registry, this can appear as a provisioned
  client and reserve its IP despite incomplete creation. Add fault-injection
  tests for registry cleanup write failure after both failure paths; preserve
  the public key, private key, username and assigned IP in a recovery record,
  and classify the outcome as recovery-required rather than a clean failure.
- Historical note: the NaiveProxy manager initially collapsed rollback
  failures into ordinary failure tuples. This was subsequently replaced by
  typed `NativeMutationResult` outcomes without tuple compatibility and a durable
  create-recovery journal. The current adapter maps an uncertain result with a
  real operation ID to `RECOVERY_REQUIRED`.

The mutation-boundary requirement is implemented for create operations
across all four protocols. Native outcomes distinguish committed, verified
not-committed and uncertain states; adapters map uncertain outcomes to
recovery-required results only when a matching durable operation ID exists.
The tuple emulation was subsequently removed from NativeMutationResult, and
native create/delete/rename consumers now use named fields. The application
delete and rename coordinators validate typed outcomes against their own
durable journal operation IDs.

### Credential rotation and delivery

- Capability parity is intentionally uneven today: the only native manager
  rotation operation is Hysteria 2 (`hysteria_rotate_credentials`). Xray,
  AWG and NaiveProxy do not expose an equivalent credential-rotation method.
  Their descriptors must not advertise `CREDENTIAL_ROTATE` merely because the
  shared interface supports it; capability is declared per concrete adapter.

- `hysteria_rotate_credentials` returns the exact newly generated password
  in its typed NativeMutationResult. The adapter passes that exact password
  into the link generator; it does not re-read the credential from mutable
  config when building the delivery snapshot.
- Hysteria create and rotation now write a private snapshot (0600) and a
  metadata-only write-ahead journal (0600) before the config mutation. Startup
  recovery restores and verifies the previous config and service active state
  when the journal is still `prepared`; a `committed` journal is retained as
  committed and safely cleaned. A pending prepared journal blocks further
  client operations. This is the first protocol-specific durable recovery
  slice; it does not yet enable adapters or cover delete/rename.
  Credential rotation now explicitly uses `start_if_inactive=False`:
  an active Hysteria service is restarted to apply the new password, while an
  intentionally stopped service remains stopped. This preserves the pre-
  operation service state and avoids an unrelated availability change.
  Regression coverage verifies the inactive case.
  The rotation handler now distinguishes `FAILED`, `PARTIAL` and
  `RECOVERY_REQUIRED`. It claims the previous settings were preserved only
  for a verified failure; an uncertain result instead displays the recovery
  ID and tells the administrator not to repeat the operation before
  reconciliation.
- The current delivery helper regenerates VLESS links and AWG config in
  separate reads for different delivery artifacts. A migration must pass one
  immutable material snapshot through QR, text and document generation.
- Telegram send failures occur after server-side mutations. They need a
  delivery result separate from the mutation result; retrying create or
  rotation is unsafe.

### Historical prerequisites before the first mutation adapters

The following gates were the original prerequisites and are now implemented
for the create and credential-rotation adapter paths:

1. Typed mutation/rollback outcomes and durable recovery journals for all four
   protocol create paths.
2. Fault-injection coverage for native rollback failures and journal recovery.
3. Matching durable operation IDs on uncertain outcomes, with startup recovery
   blocking unsafe follow-up mutations.
4. Typed adapter mapping to `VpnOperationStatus`, without inferring transaction
   state from booleans, localized messages or generic exception strings.

These historical gates do not replace the remaining end-to-end operation,
delivery, concurrency and rollout audits below.

## Required migration gates

The model unit tests in this PR are necessary but not sufficient. Before any
adapter is wired into production handlers, complete these gates:

1. Contract compatibility: map every old manager return value and exception
   to the new result, including partial mutation and recovery-required states.
2. Read-only parity: compare adapter lists, canonical usernames and protocol
   resolution against the current functions on the same fixtures. The four
   list adapters and the typed list_vpn_clients query service are implemented;
   the bare-name compatibility facade is removed. Typed status and traffic
   adapters now exist for the protocols with validated authoritative
   sources (AWG, Hysteria, VLESS traffic and NaiveProxy traffic); AWG/Hysteria
   status consumers and VLESS/NaiveProxy traffic collectors still need a
   complete application-consumer parity pass. No writes in shadow mode.
3. Delivery parity: verify all VLESS inbounds/ports, AWG QR plus document,
   Hysteria URI parameters and NaiveProxy URI escaping byte-for-byte.
4. Create parity: test success, duplicate names across all four protocols,
   invalid names, unavailable daemon/config, and failures at every write/apply
   step. Ensure a created client is never duplicated after Telegram delivery
   failure.
5. Credential rotation: test server-side commit, new link generation, QR
   generation and Telegram send failure separately. Never report a clean
   failure after the password has already changed.
6. Delete recovery: inject failure before/after each journal phase, native
   mutation and metadata callback. Verify rollback and that a pending journal
   blocks all subsequent client mutations.
7. Rename recovery: inject failures across Xray, AWG, Hysteria, NaiveProxy,
   usage, bindings and NaiveProxy traffic. Verify reverse rollback, service
   active/inactive restoration and restart recovery after process termination.
8. Service lifecycle: test each add/delete/rename path with the service
   initially active and inactive. Confirm that adapters do not start a service
   that the old operation deliberately left stopped.
9. Traffic correctness: assert direction mapping, byte units, counter resets,
   unavailable APIs, stale snapshots and preservation of accumulated usage
   totals.
10. Status correctness: prove that only authoritative live sources set
    online=True; activity timestamps remain separate.
11. Concurrency: test simultaneous Telegram callbacks, collector overlap,
    process-level locking and journal recovery. Do not introduce nested locks
    with different ordering.
12. Rollout/rollback: keep old managers as the source of truth during the
    first adapter release. Enable one read-only consumer at a time, compare
    shadow results, then switch create/delivery behind a reversible feature
    flag. Delete/rename stay on the old coordinator until a separate
    transaction adapter design passes all recovery gates.

## Current decision

PR #122 now contains the shared contracts and four protocol list adapters,
with `services/client_service.list_vpn_clients()` returning typed
`VpnClient` records; the bare-name compatibility facade has been removed.
It also contains typed create adapters for VLESS, AWG, Hysteria and
NaiveProxy, plus Hysteria credential rotation. The admin create flow and AWG
first-client setup use the provisioning adapters; Hysteria rotation uses the
typed rotation adapter and an immutable link snapshot. All four create paths
have protocol-specific durable recovery journals and startup reconciliation.

Delete and rename remain coordinated at the application layer, but their
native protocol operations now return `NativeMutationResult` and the
coordinator validates explicit committed/failed/uncertain states against its
durable journal. Hysteria and NaiveProxy rename managers receive the journal
operation ID and propagate it on uncertain rollback. These operations are not
yet exposed as independent protocol mutation adapters; that is an architectural
boundary still to assess, not a tuple/bool compatibility exception.

Typed status and traffic adapters are implemented for the available native
sources, with AWG/Hysteria status and traffic snapshot contracts plus
VLESS/NaiveProxy traffic contracts. Existing lifetime-usage presentation and
collection paths remain authoritative where the new raw snapshots are not yet
a full replacement; VLESS and NaiveProxy do not claim authoritative live
presence. Remaining work includes consumer parity, counter-epoch/reset
coverage, malformed telemetry handling, fault injection across multi-store
delete/rename recovery, and staged rollout review.

PR #122 must remain Draft until those remaining gates are satisfied. CI
success is necessary but does not by itself authorize merging.


## First native mutation outcome slice

Historical first mutation-boundary change: NaiveProxy initially introduced
typed mutation states while preserving two-item unpacking for existing
coordinator callers. That transitional behavior has since been removed.

- A successful create/delete/rename returns a `NativeMutationResult` marked
  `COMMITTED`; verified failures are `NOT_COMMITTED`.
- If native config/service compensation fails, the manager returns
  `UNCERTAIN`. Delete and rename propagate the durable application operation
  ID so the coordinator can reconcile against its journal.
- All production consumers use named fields such as `success`, `message`,
  `state` and `operation_id`; tuple unpacking and tuple equality are not
  supported.
- This section records the initial implementation history; the current
  contract is the typed-only interface described above.


## Native mutation outcomes across the four protocols

The native create, delete, rename and Hysteria rotation paths expose
shared typed transaction outcomes. `NativeMutationResult` is typed-only:
it does not implement tuple unpacking, indexing, length or tuple equality.

- Xray and Hysteria distinguish a verified rollback from a rollback failure.
- Xray create and Hysteria create/rotation now write protocol-specific
  write-ahead journals and secure snapshots before native config mutation.
- Hysteria credential rotation returns the newly generated password instead
  of discarding it behind a generic success message.
- AWG creation now applies runtime peer, persistent config and registry as one
  compensated sequence; each store is restored on failure and failed
  compensation is reported as `UNCERTAIN`.
- NaiveProxy, Xray, Hysteria and AWG successful create paths expose
  `COMMITTED`; rollback failures expose `UNCERTAIN`.

All four create paths now have durable write-ahead journals and startup
reconciliation. The typed provisioning adapters translate uncertain outcomes
to `RECOVERY_REQUIRED` using the matching operation ID.



## Hysteria create/rotation write-ahead recovery

Hysteria credential creation and rotation now use a dedicated recovery journal,
separate from the delete and rename journals:

- The previous Hysteria config is stored in a private snapshot file with mode
  0600. The journal contains only operation metadata and the snapshot filename,
  also with mode 0600; the snapshot directory is restricted to 0700.
- The journal is written in phase \`prepared\` before the first config write.
  A crash at any point before the durable \`committed\` phase causes startup
  recovery to restore the previous config and the service's original
  active/inactive state, then verify both before clearing the journal.
- Once \`committed\` is durable, recovery keeps the new credential and only
  clears stale journal/snapshot files.
- A prepared journal blocks all normal client operations under the shared
  process lock. Recovery bypasses only its own journal guard and refuses to
  proceed if a delete or rename journal is also pending.
- If rollback or durable commit recording is uncertain, the typed native
  result carries the actual operation ID. The journal remains available for
  startup reconciliation; no synthetic reconciliation ID is generated.

This slice covers Hysteria create and password rotation. Delete/rename remain
on their existing coordinator paths. The typed adapter and Telegram rotation
handler now consume the returned credential and immutable connection-link
snapshot.



## Xray create write-ahead recovery

VLESS client creation now records the previous Xray config and the service's
active/inactive state before the native config transaction performs its first
write:

- The snapshot and metadata journal use private 0600 files in a 0700 snapshot
  directory. The journal stores no config secrets.
- The transaction's pre-write hook runs only after stale-config and service
  state checks. If the prior service state cannot be classified as active or
  inactive, creation fails before the config is changed.
- A prepared journal is rolled back at startup: the previous config is
  validated and restored, Xray is restarted when it was previously active, or
  left stopped when it was previously inactive. Config and service state are
  verified before the journal is cleared.
- A durable committed phase preserves the created client and only needs
  journal cleanup. An uncertain native result carries the actual journal
  operation ID.
- The shared operation lock blocks other client operations while either the
  Xray or Hysteria mutation journal is prepared. Their recovery functions
  reject overlapping pending journals rather than guessing which snapshot
  should win.

This slice covers Xray/VLESS creation only. It does not change delete/rename
or cascade transactions. The VLESS provisioning adapter uses this journal and
returns a complete immutable link snapshot or a `PARTIAL` result.



## AWG create write-ahead recovery

AWG peer creation now writes a durable intent before the first runtime change:

- The snapshot contains the previous \`awg0.conf\` and complete AWG registry,
  including client private keys. It is stored in a mode-0600 file under a
  mode-0700 directory. The metadata-only journal is also mode 0600 and records
  the new peer's PublicKey and assigned IP.
- Startup recovery restores the registry and persistent config, then removes
  the journaled PublicKey from runtime. Runtime removal is verified by reading
  \`awg show awg0\` again; malformed output or an unavailable active interface
  fails closed and leaves the journal in place.
- If the AWG interface is confirmed stopped, runtime removal is already
  satisfied. Otherwise an unsuccessful removal command is accepted only if a
  follow-up runtime read proves that the peer is absent.
- The prepared journal blocks further client operations. Recovery refuses to
  proceed if a delete, rename, Hysteria or Xray journal is also pending.
- An uncertain create result carries the actual journal operation ID; the
  durable record also retains the assigned IP and PublicKey needed for later
  adapter reconciliation.

This covers AWG peer creation only. AWG delete/rename remain in their existing
coordinator paths. The AWG provisioning adapter returns the exact generated
config snapshot and assigned address, or a `PARTIAL` result when export fails.



## NaiveProxy create write-ahead recovery

NaiveProxy account creation now persists the previous JSON config, exact
Caddyfile contents and service active/inactive state before either config file
is changed:

- The snapshot and metadata journal are mode 0600 under a mode-0700 directory.
  The snapshot contains credentials and is never copied into journal metadata.
- If startup finds a prepared journal, recovery restores both config files,
  restarts the service when it was previously active (or keeps it stopped when
  it was inactive), and verifies the files and service state before clearing
  the journal.
- A committed phase preserves the new account and permits stale journal cleanup.
  Uncertain results carry the actual operation ID.
- The shared operation lock blocks normal client mutations while the
  NaiveProxy journal is prepared. Recovery rejects overlap with delete, rename,
  Hysteria, Xray or AWG pending journals.

This completes the first durable create/rotation recovery boundary across all
four VPN protocols. The typed provisioning adapters and corresponding admin
create flows are now wired. Delete/rename remain on their existing
application-level coordinator and are not part of this migration slice.



## Typed provisioning adapters and Telegram delivery

The protocol adapters now expose typed create outcomes for VLESS, AWG,
Hysteria and NaiveProxy. Hysteria also exposes typed credential rotation.


Native operation identifiers are validated as non-blank strings. Regression
coverage exercises empty, whitespace-only, tab and newline identifiers for
both `NativeMutationResult` and `NativeRollbackError`.
Native managers return typed `NativeMutationResult` outcomes directly; no
legacy two-value return path remains beneath the adapters. Adapters translate
typed \`UNCERTAIN\` results only when a real durable operation ID is present.

- Successful creates return a client identity plus protocol-appropriate
  credential/link snapshots. AWG returns the immutable client config snapshot
  and assigned address.
- If native creation commits but link/config export fails, the adapter returns
  \`PARTIAL\` and retains the credential/address where available. Partial AWG
  export failure does not fabricate a config snapshot.
- If native state is uncertain, the adapter returns \`RECOVERY_REQUIRED\` with
  the actual journal ID. AWG also resolves the assigned address from that
  journal.
- Successful operation messages are generic. Credentials stay in redacted
  \`VpnSecret\` values and are also excluded from the native mutation result
  representation.
- The admin client-create flow now uses the provision adapter. The AWG
  first-client setup path uses the same adapter and sends the exact immutable
  config snapshot. Hysteria credential rotation passes the exact generated
  password into the link generator and uses the resulting immutable
  connection-link snapshot for QR/text delivery.

This is the first adapter/handler wiring slice. Delete/rename remain in their
existing coordinator paths. Additional handler surfaces and fault-injection
coverage still need to be reviewed before the PR can leave Draft.



## Latest adapter audit corrections

The post-wiring audit found and corrected two compatibility/safety gaps:

- VLESS link generation can skip an inbound whose Reality settings are
  unavailable. The adapter now compares the ordered ports returned by
  `xray_get_ports()` with the ports in the generated immutable link snapshot.
  A non-empty subset is reported as `PARTIAL`, retaining the exact generated
  UUID; it is never marked as a successful complete configuration.
- VLESS link snapshots now retain the legacy first/second inbound labels, and
  snapshot delivery renders that label instead of replacing all inbounds with
  one generic title.
- Adapter-level link/config export and recovery exceptions are no longer
  copied verbatim into public operation messages. This avoids exposing
  exception text that may contain configuration or credential material.

The regression suite now covers an incomplete multi-inbound VLESS snapshot and
checks the preserved first-inbound label. CI for the latest branch head remains
the acceptance gate; this does not change the staged migration boundary.


The Hysteria rotation policy is now explicit: rotation preserves the prior
service state. The journal helper accepts the lifecycle policy as an explicit
argument, create retains its existing start-if-inactive behavior, and rotation
passes `start_if_inactive=False`. A regression test verifies that rotating
credentials does not start a stopped service.


AWG client-config export is now part of the native create transaction,
before the durable journal is marked committed. The manager returns the exact
generated config as a redacted native-result payload; the adapter wraps that
same value in the immutable client-config contract. If export fails, the
manager compensates the runtime peer, persistent config and registry while the
prepared journal is still present. A verified rollback is a normal failure;
an incomplete rollback remains UNCERTAIN with its durable operation ID.
Consequently, a committed AWG creation cannot be represented as PARTIAL without
a client-config snapshot. Regression tests cover export failure and verify
rollback before commit, plus payload redaction.

### Rename identity validation follow-up

A final cross-protocol rename review found that the preflight uniqueness check
covered VLESS, AWG and Hysteria but omitted the existing NaiveProxy validator.
That allowed a rename to collide with an already provisioned NaiveProxy user
when the old and new names differed beyond case. The coordinator now checks
all four protocol namespaces before writing the durable rename intent; a
regression test covers the NaiveProxy collision. Case-only renames retain the
existing behavior because the current account is itself present in each
relevant namespace.

### AWG status freshness gap

The status audit found that `services.stats.get_client_stats_text()`
previously marked an AWG client active whenever `latest_handshake` was any
non-empty value other than `never`, without calculating its age. It also
rendered unavailable runtime telemetry as offline. This path is now corrected:
it uses the numeric timestamp from `awg show awg0 latest-handshakes`, applies
the 300-second freshness window, treats timestamp zero or stale handshakes as
offline, and preserves missing/unavailable telemetry as unknown. Regression
tests cover fresh, stale, never, missing timestamp and failed runtime reads.

Do not regress these semantics when wiring `VpnClientStatus.online`: status
adapters must preserve the distinction between confirmed offline and unknown.
The AWG status formatter is corrected, but a protocol-neutral status adapter
and the other protocols' status parity remain outstanding.

Hysteria status also requires a positive connected-device count: an API entry
with count zero is offline, not active with zero devices. The stats formatter
now follows this rule, with a regression test. An unavailable `/online` API
continues to produce an unknown status.

### NaiveProxy traffic sidecar reset handling

NaiveProxy access-log counters are cumulative in a separate sidecar state file.
The sidecar now persists a non-secret `generation_id` and the typed traffic
adapter exposes it as `counter_epoch`. Normal scans and client renames retain
the generation; rebuilding the sidecar creates a new generation, so consumers
can distinguish a reset that has already overtaken the previous counter
baseline from ordinary monotonic growth. Invalid generation IDs fail closed.
The generation ID is not a credential and contains no user data.

### Hysteria telemetry payload validation

The Hysteria `/traffic` and `/online` readers now fail the complete snapshot
when any returned client entry is malformed, incomplete, negative, or uses a
non-integer value. They no longer silently skip a bad row or coerce booleans,
floats, and missing counters into plausible values. The collector can therefore
retain the previous persisted snapshot on an unreliable API response instead
of treating a partial response as zero traffic or an authoritative offline
state. An empty object remains a valid empty snapshot.

### Typed Hysteria telemetry adapter

The Hysteria client adapter now also implements the optional
`VpnClientStatusService` and `VpnTrafficStatsService` contracts. Presence
uses the authoritative `/online` response: an API failure yields
`online=None`, while a valid response without the username means zero active
devices. Traffic returns a typed cumulative tx/rx snapshot; API failure or a
missing per-client row remains unavailable (`None`) rather than being
fabricated as a measured zero. Both resolvers reject protocols that have not
declared the corresponding capability. This is the
first protocol implementation of the status/traffic contracts; other protocol
adapters and application consumer migration remain outstanding.


### Typed AWG telemetry adapter

The AWG adapter now implements the shared status and traffic interfaces:

- Client identity is resolved through the AWG registry's PublicKey, then matched
  against the live `awg show` peer snapshot. A readable snapshot without the
  peer confirms offline; an unavailable runtime snapshot remains unknown.
- Presence uses the numeric latest-handshake timestamp and the existing
  300-second freshness window. Timestamp zero or a stale handshake confirms
  offline; a missing/unreadable timestamp remains unknown. Future timestamps
  are treated as unknown rather than incorrectly marking a client online.
- Traffic uses the peer's raw runtime tx/rx byte counters. Missing runtime
  telemetry or a peer absent from the live snapshot returns no snapshot, not
  fabricated zero totals. These counters remain source snapshots, not
  persistent lifetime usage.
- The adapter does not replace the existing Telegram statistics formatter;
  application-consumer migration and cross-source parity remain separate gates.


### Typed VLESS traffic adapter

VLESS traffic counters originate from Xray StatsService and are accumulated by
the existing traffic collector. The collector now records a per-client,
timezone-aware `_source_observed_at` only when both raw uplink and downlink
queries succeed. Failed or partial queries preserve the previous observation
time. The typed adapter exposes the last successful raw source snapshot from
`_snap_up` / `_snap_down`; it does not mistake lifetime totals in
`usage.json` for raw daemon counters. A missing, malformed, or legacy
snapshot without an observation timestamp is unavailable. VLESS live presence
is intentionally not advertised: the current last-seen/traffic-delta heuristic
is not authoritative live-online telemetry.

### AWG traffic direction

AWG runtime counters are server-relative: peer `rx_bytes` is client upload,
while peer `tx_bytes` is client download. The typed adapter follows the same
direction mapping as the existing cumulative collector.


### Typed NaiveProxy traffic adapter

NaiveProxy counters are cumulative bytes reconstructed from Caddy access-log
events. The traffic-state file now records a timezone-aware observation time
whenever the active/rotated logs are successfully scanned. The typed adapter
consumes pending log events under the shared client-operation lock and returns
the resulting per-user cumulative counters with that timestamp. Legacy state
without an observation time, missing clients, or invalid counters are treated
as unavailable. This is traffic telemetry, not authoritative online presence.

## Typed delete and rename migration (2027-01-01)

- `NativeMutationResult` tuple emulation has been removed. The create, delete
  and rename test suites now assert explicit fields rather than tuple
  unpacking or tuple equality.
- AWG, Hysteria 2 and NaiveProxy delete managers return typed results. The
  application delete coordinator accepts only `COMMITTED`; uncertain results
  must carry the same operation ID as the durable delete journal.
- Hysteria and NaiveProxy rename managers now return typed results on
  validation, success, verified failure and rollback uncertainty. The
  application rename coordinator passes its durable journal ID to each native
  rename call and rejects uncertain results that do not match that ID.
- This does not yet complete the architectural review: rename/delete are still
  orchestrated in `client_service`, and the full operation matrix, recovery
  ordering, multi-store fault injection and obsolete-interface audit remain
  open.
- The first exact-HEAD CI run after these changes stopped at Ruff before pytest;
  formatting was corrected. A full test result for the newest HEAD is still
  required.

## Typed native output separation (2027-01-01)

- `NativeMutationResult.message` is diagnostic text only. Successful create
  and credential-rotation managers no longer place UUIDs, passwords or
  assigned client addresses in that field.
- `NativeMutationData` carries protocol outputs in explicit fields:
  `credential` for VLESS/Hysteria/NaiveProxy and `assigned_address` plus
  `client_config` for AWG. AWG address/config must be supplied together;
  credential data cannot be mixed with AWG config data; non-committed
  mutations cannot return committed output.
- The untyped `payload: object` field has been removed. Secret-bearing values
  remain excluded from repr output.
- The adapter's internal native-operation translation now returns a named
  `_NativeOperationOutcome` with separate `operation` and typed `data` fields;
  tuple unpacking is no longer used at this boundary.
- The adapter requires committed create/rotation results to contain the
  expected credential or AWG client snapshot instead of silently re-reading
  mutable AWG config as a fallback.
- The exact-HEAD CI run and upgrade-compatibility gates remain required before
  isolated VPS testing.
- Release-manifest validation now refuses ownership of mutable `data/*.json`,
  GeoIP database files and mutation snapshot directories (while allowing the
  shipped static `data/asn_types.json`). This prevents an obsolete-file cleanup
  from deleting VPN registries, traffic counters or recovery journals on an
  existing installation. Release-package tests also verify runtime state is
  excluded while journal source modules remain included.


## Exact-head validation (2027-01-01)

- Validated branch head at this checkpoint: `158a1f5eda655618ce18c3371651d666c7ffc3c6`.
- CI run `53136913776`: all six jobs passed.
- Full test suite: 3564 passed; coverage 83.56% (80% required).
- Ruff, ShellCheck, Python compilation, MkDocs strict, NaiveProxy Caddy
  validation, dependency audit and deployment-package verification: PASS.
- Dead-code audit run `53136913773` and documentation workflow run
  `53136913817`: PASS.

This documentation update creates a new branch HEAD, so these results are a
baseline for the preceding code-bearing commit. CI must pass again on the
resulting exact HEAD before the PR can be considered validated.
- Isolated VPS upgrade/runtime validation has not started. It remains gated on
  completion of the code and compatibility audit.

- The final dead-code review removed two unused optional protocol interfaces (`VpnConnectionLinkService` and `VpnClientConfigExportService`); actual link/config snapshots remain represented by the concrete typed result contracts.


### Write-ahead journal publication failure window (2027-01-01)

The four protocol create journals (AWG, Xray, Hysteria and NaiveProxy) now
preserve their private recovery snapshot when the journal write reports an
exception but publication may already have occurred. In particular,
`atomic_write()` can replace the journal and then fail while syncing the parent
directory. Cleanup now rereads the journal: it removes the snapshot only when
publication is confirmed absent or belongs to another operation; an unreadable
journal is treated as uncertain and the snapshot is retained. This prevents a
visible prepared journal from being stranded without its rollback data.

Each protocol journal has a fault-injection regression test that raises after
the journal replacement and verifies both the prepared record and its snapshot
remain readable.

Exact code-bearing HEAD `9f50dad9a85908a2eafe643492ac761dfd0604d3` passed all
six CI jobs (run `53148437004`), the documentation workflow
(`53148437032`) and dead-code audit (`53148436997`). Ruff, ShellCheck,
Python compilation, full tests (3576 passed), coverage (83.53%; 80% required),
strict documentation build, Caddy validation, dependency audit and deployment
package validation all passed. Isolated VPS upgrade/runtime validation has
not started and remains gated on the remaining compatibility and architecture
audit.


### Uncertain journal publication propagation (2027-01-01)

A journal write can raise after `atomic_write()` has replaced the journal but
failed while syncing its parent directory. In that case the journal publisher
now raises `NativeJournalPublicationError` with the generated operation ID
while retaining the private snapshot. The AWG, Xray, Hysteria and NaiveProxy
create managers map this condition to the typed `UNCERTAIN` outcome instead of
reporting `NOT_COMMITTED`. Hysteria credential rotation uses the same typed
publication error path. The application adapter can then inspect the matching
journal and attempt recovery; it does not lose the reconciliation identifier.

Fault-injection tests cover the journal layer and each of the four manager
create paths.

Exact code-bearing HEAD `d3f3f3e95faed7b99df7aa75dce51a6371174b5c` passed all
six CI jobs (run `53151517306`), Documentation (run `53151517229`) and Dead code
audit (run `53151517225`). The full suite passed: 3580 tests; coverage 83.57%
(80% required). Ruff, ShellCheck, Python compilation, strict MkDocs, NaiveProxy
Caddy validation, dependency audit and deployment-package verification all
passed. A documentation-only follow-up will require its own exact-HEAD CI run.
Isolated VPS upgrade/runtime validation has not started.


### AWG recovery when the journal cannot be read (2027-01-01)

The AWG provisioning adapter no longer converts an unreadable or missing
recovery journal into an uncaught exception after the native operation has
already returned `RECOVERY_REQUIRED`. It preserves the operation's
reconciliation ID and returns the client identity even when the assigned IP
cannot be established. The creation contract therefore permits an AWG
`RECOVERY_REQUIRED` result without `assigned_address`; when an address is
available it is still validated. Confirmed `SUCCEEDED` and `PARTIAL` AWG
creations continue to require an assigned address and immutable client config.

Regression tests cover the contract and adapter behavior with an unreadable
journal, plus validation of a known address.

Exact code-bearing HEAD `1220526b1156fddc5da939367fab23e9251ad241` passed all
six CI jobs (run `53152807659`): 3582 tests passed; coverage 83.58% (80%
required). Ruff, ShellCheck, Python compilation, strict MkDocs, NaiveProxy
Caddy validation, dependency audit and deployment-package verification all
passed. A documentation-only follow-up will require its own exact-HEAD CI run.


### NaiveProxy traffic counter epoch propagation (2027-01-01)

The NaiveProxy access-log collector persists a validated `generation_id` so
consumers can distinguish a rebuilt/reset cumulative counter store from a
monotonic increase. The typed traffic adapter now validates and exposes that
value as `VpnTrafficStats.counter_epoch`. Legacy states without a generation
remain readable with an unknown epoch; malformed generation IDs make the
snapshot unavailable rather than silently dropping reset information.

Regression tests assert the epoch is propagated and malformed values are
rejected.

Exact code-bearing HEAD `e0aa18afe4fdb707dae4271549c173ed5ca6e791` passed all
six CI jobs (run `53153761596`): 3584 tests passed; coverage 83.60% (80%
required). Ruff, ShellCheck, Python compilation, strict MkDocs, NaiveProxy
Caddy validation, dependency audit and deployment-package verification all
passed. A documentation-only follow-up will require its own exact-HEAD CI run.


### Hysteria Traffic Stats API secret destination hardening (2027-01-01)

The local Traffic Stats API reader now sends its Authorization secret only to
loopback. `localhost` is normalized to `127.0.0.1`; IPv4/IPv6 loopback is
accepted; unspecified listeners are mapped to loopback; arbitrary DNS names
and non-loopback IP addresses are rejected. This prevents a modified or
malformed `trafficStats.listen` value from directing the bot's API secret to a
remote HTTP endpoint.

Regression tests cover localhost normalization, wildcard IPv6 mapping, and
rejection of external IP and hostname destinations.

Exact code-bearing HEAD `e61c491d8da835b08ee367f134c5bc200fb56f3a` passed all
six CI jobs (run `53154169357`): 3585 tests passed; coverage 83.62% (80%
required). Ruff, ShellCheck, Python compilation, strict MkDocs, NaiveProxy
Caddy validation, dependency audit and deployment-package verification all
passed. A documentation-only follow-up will require its own exact-HEAD CI run.


## Base-branch synchronization (2027-01-01)

PR #122 was synchronized with the current `main` head `d9f49e4fe513a7c7b81b97ba9bb81a6f54a82812` (release 2.3.1). The merge preserves the typed provisioning and immutable AWG/link delivery paths while incorporating the VLESS multi-inbound configuration chooser and the release's Fail2ban allowlist, version and documentation changes. The branch is now based on the current main head; this synchronization does not authorize deployment or merge.

The merge commit and its resulting tree still require a fresh exact-HEAD CI run and focused review of the merged Telegram delivery handlers. Upgrade compatibility against a preserved existing installation and isolated VPS validation remain outstanding. Production `/opt/ZverTBot` must not be modified during validation.


### Legacy rename-journal schema compatibility (2027-01-01)

The upgrade audit found a persistent-state compatibility regression: the rename journal schema had been advanced from version 1 to version 2, while the loader rejected every version except the new one. An installation interrupted during a pre-upgrade rename could therefore fail startup recovery after upgrading. The loader now accepts both schema versions. Version 1 journals use their original NaiveProxy traffic reconciliation semantics because they do not contain the new before-image; version 2 journals continue to require and validate that before-image. Regression tests cover loading a private schema-1 journal and recovering its old/new traffic keys. This fix preserves recovery of pending rename operations created by the previous release.

The new compatibility tests and code have not yet been executed on the synchronized exact HEAD; fresh CI is still required. Preserved-installation upgrade and isolated VPS validation remain outstanding.


## Validation after complete main synchronization (2027-01-01)

The full 20-file delta from the PR base to current `main` was reconciled, including the Fail2ban allowlist service and handlers, navigation registry, VPS backup status fields, VLESS multi-inbound selection, and their associated tests. The earlier partial merge had omitted the second page of the GitHub compare response; those remaining files are now restored from current main, with the VPN-specific test migration retained in `tests/test_client_service.py`.

Exact code-bearing validation head: `1218403912c30410d1cd47d19199491fe9031747`.

- Ruff: passed.
- First-party Python compile: passed.
- ShellCheck and GitHub Actions SHA pin audit: passed.
- Full pytest suite: 3,603 passed; coverage 83.57%.
- Deployment package build and verification: passed.
- Locked dependency vulnerability audit: passed.
- MkDocs strict build: passed.
- NaiveProxy Caddy build and Caddyfile validation: passed.
- CodeQL and Python/Actions static analysis: passed.
- Deployment: skipped intentionally; no production server was changed.

The PR is mergeable against current main and remains Draft. GitHub reports 665 commits ahead; use **squash merge** when all release gates are complete to avoid importing the long feature-branch commit history into main.

Still outstanding: a preserved-installation upgrade rehearsal using a copy of a real previous-release installation, and an isolated VPS runtime test under `/opt/ZverTBot-pr122` with separate config, state, ports and Telegram token. Neither has been performed against production. Keep `/opt/ZverTBot` untouched until those checks pass.

### Cross-store delete and rename recovery fault boundaries (2027-01-02)

Added focused crash-boundary regression coverage for two cases where a durable
journal must make progress after a write has taken effect but the operation
reports an error:

- AWG deletion recovery: `awg0.conf` has already been updated, but the
  configuration writer raises before the registry is updated. A retry must
  recognize the absent peer and finish registry cleanup without repeating a
  destructive operation.
- AWG rename recovery: the registry and `awg0.conf` have both been
  restored to the old username, but the config writer raises after its atomic
  replacement (for example, during a durability check). A retry must recognize
  the already-restored state and must not rename the peer a second time.
- Delete transaction recovery: protocol cleanup has completed and the journal
  advanced to `protocol_applied`, but metadata cleanup fails. A later recovery
  must safely repeat the protocol reconciliation and complete metadata cleanup.
- Hysteria 2 and NaiveProxy delete recovery: when the service is already
  inactive, reconciliation removes the account from persistent configuration
  without starting or reloading the service. NaiveProxy still regenerates its
  persistent Caddyfile.

These tests exercise idempotence at the boundary between independently
persisted stores. They do not replace fault injection for every write and
service-control step, nor do they establish runtime parity on a VPS. The new
tests have not yet been executed on this exact HEAD; fresh CI is required.

### AWG adapter telemetry validation (2027-01-02)

The AWG status and traffic adapters now reject malformed runtime snapshot
shapes without leaking attribute errors into Telegram handlers. Traffic
counters are read only from a dictionary snapshot and validated as
non-negative integers before constructing the typed byte snapshot. Status
handshake lookup treats unavailable or malformed telemetry as unknown rather
than offline. The status reader is protected by one shared client-operation
lock (a redundant nested decorator was removed).

Regression coverage now includes non-dictionary peer snapshots, peer objects
without counters, negative counters, malformed handshake snapshots,
handshake-query failures, and malformed AWG registries. Status and traffic
adapters return unavailable rather than leaking an attribute error when the
registry is not a mapping. This exact HEAD still requires CI execution.

## Exact-head validation (2027-01-02; supersedes earlier pending validation notes)

Validated branch HEAD: `0c2b416fc61bf98112b80d3b5822a8cccf588003`.

- GitHub reports the branch mergeable against current `main`, with zero commits behind.
- All six merge-conflict paths reported for PR #122 are resolved.
- CI run `53279118697` passed. Full pytest suite: **3,642 passed in 50.12s**; coverage **83.61%** (80% required).
- Ruff, GitHub Actions SHA pin validation, ShellCheck and first-party Python compilation passed.
- Reproducible dependency-lock generation, locked dependency vulnerability audit, NaiveProxy Caddy build/config validation, strict MkDocs build and deployment-package build/verification passed.
- CodeQL Python/Actions analysis and the PR validation workflow passed.
- The non-blocking Vulture inventory completed and was uploaded as artifact `zvertbot-vulture-inventory` (run `53279118720`). It is a candidate inventory, not proof that every reported symbol is dead. In particular, pytest fixtures, framework callbacks and imports re-exported from `config.config` require reachability/context review before removal. The remaining manual dead-code review is not considered complete solely because the inventory job succeeded.
- The previous exact-head run reported 31 test failures. Those failures were addressed; no tests were disabled and the coverage threshold was not reduced.

The six conflict paths were:
`services/client_rename_journal.py`,
`tests/test_awg_lifecycle.py`,
`tests/test_client_service.py`,
`tests/test_clients.py`,
`tests/test_hysteria_integration.py` and
`tests/test_naiveproxy_integration.py`.

Preserved-installation upgrade rehearsal and isolated VPS runtime validation under
`/opt/ZverTBot-pr122` remain outstanding. Production `/opt/ZverTBot` has not
been modified and must remain untouched until those checks pass.

