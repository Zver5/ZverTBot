# Dead-code and architecture audit

**Baseline:** `main` at `1e3b3035d9becb80441eb82eb86f15890d028a86` (ZverTBot 2.1.0)  
**Audit branch:** `refactor/dead-code-architecture-audit`

This is a conservative static audit of the repository tree, source modules, internal
references, tests, and deployment/docs references. A symbol is not classified as
dead solely because it has no direct Python call: Telegram callback registration,
dynamic imports, CLI entry points, systemd units, and external compatibility imports
must also be considered.

## Confirmed findings and actions

### 1. Cascade routing compatibility shims

- `services/cascade/routing_policy.py` and
  `services/cascade/routing_policy_applier.py` contain only wildcard re-exports
  from the canonical `services.xray` implementation.
- No internal imports/call sites were found for either compatibility path in the
  current repository.
- The docstrings explicitly promise backward-compatible imports, so deleting the
  modules now could break out-of-repository consumers.
- **Action in this PR:** replace wildcard imports with explicit public exports.
  This preserves the compatibility path while preventing accidental export of
  implementation dependencies such as `re`, `deepcopy`, `os`, and lock helpers.
- **Later decision:** remove the shims only after confirming that no external
  integrations rely on the old import paths, or after a deprecation window.

### 2. Standalone VPS status CLI

- `services/vps_status_cli.py` has no runtime, installer, systemd, or documentation
  reference in the repository; its only in-repository consumer is
  `tests/test_vps_status_cli.py`.
- The CLI is technically invokable with `python -m services.vps_status_cli`, so
  absence of internal callers alone does not prove it is unwanted.
- **Candidate:** either document it as a supported operator CLI (and retain it), or
  remove the module and its test if the HTTP endpoint is the only supported
  integration. Do not remove until the intended operator interface is confirmed.

## Architecture simplification candidates

These are decomposition candidates, not evidence that the modules are broken.
Split only after mapping imports, callback registration, and public function usage;
preserve existing handler entry points while moving implementation behind them.

| Module | Current size | Candidate simplification |
|---|---:|---|
| `handlers/admin/cascade.py` | 2,492 lines | Separate node management, chain/outbound management, client routing, and connection flows. Keep callback entry points stable. |
| `handlers/admin/cascade_wizard.py` | 1,760 lines | Separate wizard state/lifecycle, Telegram presentation, and operation orchestration. Avoid duplicating logic already owned by `services/cascade`. |
| `handlers/admin/management.py` | 1,015 lines | Separate service control, backups, reports/statistics, cleanup, and AI diagnosis. |
| `services/vps_monitor.py` | 1,031 lines | Separate probes by subsystem (network, VPN services, backups/security) while keeping aggregation in one coordinator. |
| `services/vpn_server_setup.py` | 1,004 lines | Separate Xray and AWG provisioning flows and shared validation/command primitives. |
| `services/client_service.py` | 984 lines | Separate protocol-specific client operations from shared metadata/history and delivery. |
| `services/xray/config_manager.py` | 784 lines | Review boundaries between parsing, validation/readiness, and config mutation. |
| `services/stats.py` | 616 lines | Separate collection/adaptation from Telegram presentation. |

## Guardrails for the remaining audit

1. Do not delete code based only on low textual reference counts.
2. Treat callback strings, handler registration, import side effects, systemd units,
   installer scripts, shell scripts, and documented CLI commands as references.
3. For each deletion, add or update a regression test proving the replacement path.
4. Keep each refactor narrowly scoped; no broad formatting or unrelated renames.
5. Preserve public handler/service entry points unless the same PR updates all
   callers and tests.
6. Re-run Ruff, compileall, targeted pytest, full pytest, and all required CI jobs.

## Initial conclusion

The first safe change is to make the two unused-in-repository compatibility shims
explicit rather than deleting them. The largest architectural payoff is likely in
the cascade handlers and the VPS monitor, but those refactors need separate,
behavior-preserving PRs after dependency maps are complete.
