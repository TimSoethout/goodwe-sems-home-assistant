# Release notes

## Unreleased

## 12.0.0 - 2026-12-27

## Improve SEMS+ availability, compatibility, and reliability

- Discover and preserve SEMS+ micro-inverter, station, battery, cabinet,
  EV-charger, and smart-meter entities through partial or unavailable
  refreshes.
- Reconcile dynamic EV charger entities across sensor, switch, number, and
  select platforms, with missing chargers retired only after three consecutive
  missing refreshes.
- Read model-specific immediate-charging controls and keep valid counters
  available during telemetry, telecounting, and HTTP 429 failures.
- Modernize account setup and reconfiguration, preserve registry customizations
  when reconfiguration fails, and classify transient API failures accurately.
- Improve localization with a Basque translation and keep legacy entity IDs and
  authentication compatibility available.

### Prerelease history

- **12.0.0-beta.4 - 2026-12-26** — harden account reconfiguration and
  source-specific failure handling, and normalize EV charger boolean values.
- **12.0.0-beta.3 - 2026-12-23** — improve immediate-charging controls,
  nighttime hybrid-inverter PV reporting, telecounting counters, and add
  Basque localization.
- **12.0.0-beta.2 - 2026-12-11** — improve account setup, transient failure
  classification, device-registry compatibility, and Home Assistant API usage.
- **12.0.0-beta.1 - 2026-12-08** — add micro-inverter support, partial snapshot
  preservation, EV charger reconciliation, account reconfiguration, and remove
  legacy monitoring and control fallbacks.

### Compatibility and limitations

- No configuration or entity migration is required.
- Legacy authentication remains available, but SEMS+ accounts should use the
  SEMS+ Web account and gateway for station monitoring and control.
- SEMS+ can still return HTTP 429 or temporary unavailable optional data;
  available source data and valid counters recover on later polls.
- Immediate-charging reads use inverter-menu function IDs first and legacy IDs
  as a fallback. Unsupported or failed readings leave the affected entities
  unavailable.
- Micro-inverter monitoring requires the captured `MICRO_INVERTER` device type.
- EV Start/Stop remains unavailable until the charge mode is known.
- Restart and battery controls require SEMS+ remote-control permission.
- A live six-battery installation and additional inverter firmware remain
  unverified; verify Start/Stop and battery controls for your hardware.
- Live SEMS control hardware behavior remains to be verified separately.

### Related

- [#275](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/275) -
  SEMS+ micro-inverter discovery.
- [#350](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/350) -
  model-specific immediate-charging function IDs.
- [#390](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/390) -
  reconfiguration registry rollback.
- [#391](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/391) -
  optional station-flow transport failures.
- [#392](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/392) -
  mixed authentication outcomes.
- [#393](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/393) -
  transient control failure classification.
- [#394](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/394) -
  EV charger string boolean values.
- [#395](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/395) -
  failure-handling boundary fixes.

### Contributors

- [@neviim](https://github.com/neviim) - micro-inverter issue report and
  workaround.
- [@dobrovodskyroman-source](https://github.com/dobrovodskyroman-source) -
  immediate-charging issue report, diagnostics, and installation testing.
- [@bycorekci](https://github.com/bycorekci) - micro-inverter and
  immediate-charging implementation and regression coverage.
- [@kieranlee1970](https://github.com/kieranlee1970) - hybrid-inverter issue
  report and PV-source diagnosis.
- [@maegras](https://github.com/maegras) - HomeKit PV fix and installation
  validation.
- [@lasharor](https://github.com/lasharor) - period-counter implementation and
  counter validation.
- [@jokinzengotita](https://github.com/jokinzengotita) - Basque translation and
  language review.
- [@TimSoethout](https://github.com/TimSoethout) - implementation, review,
  captures, typed refactors, and release preparation.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation,
  regression coverage, and validation.
- [@claude](https://github.com/claude) - period-counter implementation support.

## 12.0.0-beta.4 - 2026-12-26

## Harden account and failure handling

- Preserve config-entry, device, and entity registry state when account
  reconfiguration fails before changes are committed.
- Keep optional station-flow, battery, and EV transport failures scoped to
  their source instead of marking the whole station unreachable.
- Prefer a definitive credential rejection over mixed login transport failures.
- Preserve transient control failure causes instead of showing misleading
  permission or re-registration guidance.
- Normalize EV charger configuration boolean values, including string `0`/`1`
  and true/false forms.

### Compatibility and limitations

- This beta requires HACS prerelease updates to be enabled.
- No configuration or entity migration is required.
- No live control commands or credentialed write operations were used for
  validation.
- The failure-handling changes are covered by regression tests.
- Live SEMS control hardware behavior remains to be verified separately.

### Related

- [#390](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/390) -
  reconfiguration registry rollback.
- [#391](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/391) -
  optional station-flow transport failures.
- [#392](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/392) -
  mixed authentication outcomes.
- [#393](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/393) -
  transient control failure classification.
- [#394](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/394) -
  EV charger string boolean values.
- [#395](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/395) -
  failure-handling boundary fixes.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - implementation, regression
  coverage, and release preparation.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation and
  regression coverage.

## 12.0.0-beta.3 - 2026-12-23

## Improve charging controls, counters, and localization

- Read immediate-charging switch, end-charge SoC, and charging-power state
  with the function IDs advertised by each inverter's battery menu, while
  retaining the built-in IDs as a fallback.
- Keep HomeKit PV production at zero at night for GoodWe hybrid inverters
  when SEMS reports `pSystem` as zero, instead of treating AC output from
  battery discharge as PV generation.
- Prevent failed telecounting groups from carrying day, week, month, or year
  counters into a new period; valid same-period and lifetime values remain
  available.
- Add a Basque translation for the integration.

### Compatibility and limitations

- This beta requires HACS prerelease updates to be enabled.
- No configuration or entity migration is required.
- Immediate-charging reads use the inverter's menu IDs first and the legacy
  built-in IDs when model-specific data is unavailable. Invalid, null, or
  failed state responses leave the affected entities unavailable.
- The GoodWe HomeKit PV fix preserves existing third-party PV and AC fallbacks.
  It applies when a GoodWe inverter explicitly reports zero `pSystem`.
- The immediate-charging fix is covered by diagnostics and regression tests;
  live validation on the reported GW15K-ET-20 installation was not performed.
- EV charger counter validation remains separate and is not changed by this
  beta.

### Related

- [#350](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/350) -
  model-specific immediate-charging function IDs.
- [#367](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/367) -
  immediate-charging state reads and response validation.
- [#302](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/302) -
  partial telecounting failures and counter validation.
- [#351](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/351) -
  period-aware counter carryover.
- [#250](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/250) -
  hybrid-inverter nighttime PV reporting.
- [#380](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/380) -
  zero HomeKit PV fallback correction.
- [#383](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/383) -
  Basque translation.

### Contributors

- [@dobrovodskyroman-source](https://github.com/dobrovodskyroman-source) -
  immediate-charging issue report, diagnostics, and installation testing.
- [@bycorekci](https://github.com/bycorekci) - immediate-charging
  implementation and regression coverage.
- [@kieranlee1970](https://github.com/kieranlee1970) - hybrid-inverter issue
  report and PV-source diagnosis.
- [@maegras](https://github.com/maegras) - HomeKit PV fix and installation
  validation.
- [@lasharor](https://github.com/lasharor) - period-aware counter fix.
- [@jokinzengotita](https://github.com/jokinzengotita) - Basque translation and
  language review.
- [@TimSoethout](https://github.com/TimSoethout) - review, immediate-charging
  validation, and release preparation.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - immediate-charging
  validation and regression coverage.
- [@claude](https://github.com/claude) - period-counter implementation support.

## 12.0.0-beta.2 - 2026-12-11

## Improve account setup and device-registry compatibility

- Prevent duplicate account entry reloads and keep transient SEMS API failures
  classified as unavailable instead of permanent setup failures.
- Modernize config-entry exception handling, device-registry migration, and
  sensor percentage units for current Home Assistant APIs.

### Compatibility and limitations

- This beta requires HACS prerelease updates to be enabled.
- Legacy Home Assistant device-registry APIs remain supported as fallbacks.

### Related

- [#374](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/374) -
  modernize deprecated percentage units.
- [#375](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/375) -
  modernize config-entry exception handling.
- [#376](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/376) -
  modernize device-registry migration.
- [#377](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/377) -
  prevent duplicate entry reloads.
- [#378](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/378) -
  classify transient SEMS failures as unavailable.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - implementation and release
  preparation.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation and
  regression coverage.

## 12.0.0-beta.1 - 2026-12-08

## Improve station, micro-inverter, and EV charger availability

- Discover and expose SEMS+ `MICRO_INVERTER` devices and preserve their
  per-inverter sensors.
- Preserve valid station, inverter, HomeKit, cabinet, and EV-charger state
  across partial refreshes and unavailable optional sources.
- Reconcile EV charger entities across sensor, switch, number, and select
  platforms; keep unavailable sources registered and retire missing chargers
  only after three consecutive missing refreshes.
- Keep missing inverter `pac` telemetry unknown instead of reporting `0`, and
  prevent EV charger Start/Stop commands while the charge mode is unknown.
- Add account reconfiguration that validates credentials and station
  membership, rejects duplicate stations, and reloads affected entries.
- Remove legacy monitor, discovery, and remote-control fallback routes;
  SEMS+ Web remains the live data and control path.

### Compatibility and limitations

- This beta requires HACS prerelease updates to be enabled.
- Micro-inverter monitoring requires the captured `MICRO_INVERTER` device type;
  no inverter command entities are added for that device type.
- SEMS+ control actions are no longer available through the legacy
  `/PowerStation/SaveRemoteControlInverter` fallback, and legacy station
  discovery and monitor endpoints are not used.
- Legacy authentication remains available, but accounts that need station
  monitoring or control should use the SEMS+ Web account and gateway.
- Visitor-account setup now starts from `https://semsplus.goodwe.com/` instead
  of the inactive SEMS portal station-specific URL.
- Offline or waiting inverters may leave `pac` unavailable until telemetry
  becomes valid; EV Start/Stop remains blocked until a known charge mode is
  available.

### Related

- [#275](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/275) -
  SEMS+ micro-inverter discovery.
- [#352](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/352) -
  micro-inverter entity support.
- [#341](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/341) -
  EV charger entity reconciliation.
- [#357](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/357) -
  missing telemetry and EV charge mode protection.
- [#361](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/361) -
  partial station snapshot availability.
- [#343](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/343) -
  removal of the legacy monitor and control fallback.
- [#356](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/356) -
  account reconfiguration and EV rediscovery quality-scale follow-up.
- [#368](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/368) -
  visitor-account setup portal update.
- [#344](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/344) -
  inactive visitor-account portal path.

### Contributors

- [@neviim](https://github.com/neviim) - micro-inverter issue report and
  workaround.
- [@bycorekci](https://github.com/bycorekci) - micro-inverter implementation
  and regression coverage.
- [@TimSoethout](https://github.com/TimSoethout) - station, EV charger, and
  release implementation.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation,
  regression coverage, and typed boundary refactor.

## 11.13.5 - 2026-12-03

## Preserve SEMS+ entities and counters through partial and rate-limited polls

- Preserve every discovered battery slot and keep battery, HomeKit, daily
  energy, lifetime energy, and smart-meter entities registered through
  transient SEMS+ telemetry, statistics, battery, and control failures.
- Spread week/month/year telecounting refreshes across separate polls and keep
  the last normalized counters available during HTTP 429 and retry failures,
  including smart-meter daily and lifetime counters outside the midnight
  rollover hold.
- Preserve direct battery-rack entities for every discovered SEMS+ rack, mark
  empty battery slots unavailable, and retain available telemetry and counters.
- Use SEMS+ Web `pThird` PV power for the HomeKit PV sensor when `pSystem` is
  not reported.
- Add captured three-phase `PHASE-A/B/C:Iac` grid-current sensors and restore
  the inverter Standby-to-Restart control path.
- Paginate station discovery, serialize shared-account station refreshes, and
  normalize station and battery-cabinet responses once before coordinator
  entities consume them.
- Protect smart-meter daily values across transient drops and midnight rollover,
  and retain valid partial source data until later successful polls recover.

### Prerelease history

- **11.13.5-beta.8 - 2026-12-01** — preserve direct battery-rack entities,
  unavailable empty slots, and direct-rack telemetry/counter fallback.
- **11.13.5-beta.7 - 2026-11-30** — stabilize telecounting during HTTP 429,
  stagger slow refresh groups, and preserve cached counters.
- **11.13.5-beta.6 - 2026-11-28** — improve partial-poll reliability and
  recovery, restore Standby-to-Restart, and strengthen async transport,
  rollover, and shared-account polling.
- Earlier beta releases shipped partial-poll entity and lifetime-statistics
  recovery, three-phase grid-current mapping, shared-account station polling,
  and Standby control improvements.

### Compatibility and limitations

- No configuration changes or entity migrations are required.
- SEMS+ may still return HTTP 429 or temporary unavailable data; optional
  data recovers on a later successful poll.
- Restart and battery controls require SEMS+ remote-control permission.
- Three-phase Iac sensors apply only to devices that report the captured
  `PHASE-A/B/C:Iac` factor keys.
- A live six-battery installation and additional inverter firmware remain
  unverified; verify Start/Stop and battery controls for your hardware.
- Sensors for missing direct-battery-rack telemetry remain unavailable until
  SEMS+ returns supported readings.

### Related

- [#265](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/265) -
  Restart command for inverters in Standby.
- [#296](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/296) -
  captured three-phase SEMS+ grid AC current mapping.
- [#319](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/319) -
  missing battery and daily-energy entities.
- [#320](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/320) -
  partial-poll recovery.
- [#323](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/323) -
  HTTP 429 from telecounting causes unavailable entities and escalating backoff.
- [#337](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/337) -
  telecounting 429 recovery and staggered slow-group refresh.
- [#347](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/347) -
  direct battery-rack normalization and diagnostics-derived regression fixture.
- [#303](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/303),
  [#329](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/329),
  and [#334](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/334) -
  smart-meter rollover, Standby recovery, and async transport review fixes.

### Contributors

- [@PvdGulik](https://github.com/PvdGulik) - three-phase capture, Standby issue
  report, implementation, and hardware validation.
- [@bogpopa](https://github.com/bogpopa) - partial-poll reporting, diagnostics,
  installation testing, and issue troubleshooting.
- [@donok1](https://github.com/donok1) - diagnosis, staggered-refresh proposal,
  and partial-poll testing.
- [@TimSoethout](https://github.com/TimSoethout) - implementation, review,
  captures, rebase work, and release preparation.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation,
  regression coverage, and typed boundary refactor.

## 11.13.4 - 2026-11-24

## Recover entities after SEMS+ rate limits

- Fetch station power flow before the per-device telemetry and counter burst,
  keeping HomeKit data available when a later request reaches the rate limit.
- Add HomeKit, statistics, battery, and optional control entities when their
  data becomes available after the initial refresh.
- Keep optional battery-control capability data across temporary rate limits,
  while marking failed live control-state reads unavailable.
- Preserve rate-limit backoff across unrelated successful requests until a
  complete polling pass recovers.

### Compatibility and limitations

- No configuration changes are required; existing entity IDs and history are
  preserved.
- SEMS+ can still return HTTP 429 for a cold-cache request burst. Missing data
  now recovers on a later refresh instead of making its entities disappear.

### Related

- [#304](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/304) -
  HomeKit and Battery 0 entities missing after restart.
- [#306](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/306) -
  rate-limit recovery and late entity discovery.

### Contributors

- [@donok1](https://github.com/donok1) - diagnosis, proposed patch, and
  installation validation.
- [@TimSoethout](https://github.com/TimSoethout) - implementation review and
  release preparation.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation and
  regression tests.

## 11.13.3 - 2026-11-23

## Prevent smart-meter energy resets from transient counter drops

- Hold single-poll zero or decreasing smart-meter import/export readings, so
  Home Assistant does not treat them as meter resets and duplicate daily energy.
- Preserve the previous period metadata when a counter group fails, allowing the
  first valid reading in a new period to be accepted immediately.
- Accept persistent counter drops on the third consecutive poll, while allowing
  legitimate reporting-period resets.

### Compatibility and limitations

- No configuration changes are required; existing entity IDs and units are
  unchanged.

### Related

- [#297](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/297) -
  smart-meter counter protection and rollover metadata.
- [#298](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/298) -
  SEMS+ telecounting group failures.

### Contributors

- [@mholka](https://github.com/mholka) - smart-meter counter protection.
- [@claude](https://github.com/claude) - initial implementation.
- [@TimSoethout](https://github.com/TimSoethout) - review feedback and regression
  scenario.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation and
  regression tests.

## 11.13.2 - 2026-11-23

## Restore SEMS+ lifetime statistics across years

- Query historical statistics one calendar year at a time and sum the results,
  restoring lifetime totals for installations spanning multiple years.

## Restore SEMS+ energy counters after the telecounting API change

- Request telecounting by group, restoring energy counters for inverters, smart
  meters, storage cabinets, and EV chargers.
- Keep successful group results when another group fails; counters are
  unavailable only when every group request fails.

### Compatibility and limitations

- No configuration changes are required; existing entity IDs and units are
  unchanged.
- Today and lifetime groups refresh every poll. Week, month, and year groups
  refresh at most every 10 minutes; cached values are reused only on the local
  day they were fetched and are not cached during the 23:58–00:20 rollover
  window.

### Related

- [#289](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/289) -
  lifetime statistics across years.
- [#294](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/294) -
  SEMS+ telecounting API change.
- [#295](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/295) -
  per-group telecounting requests and rollover-safe caching.
- [#94](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/94) -
  midnight counter rollover.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - lifetime-statistics fix,
  captures, and regression tests.
- [@mholka](https://github.com/mholka) - per-group telecounting implementation.
- [@SMac3265](https://github.com/SMac3265) - identified the API group
  requirement.
- [@Robernator](https://github.com/Robernator) - identified the rollover-cache
  edge case.
- [@claude](https://github.com/claude) - initial implementation.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation and
  regression tests.

## 11.13.1 - 2026-11-02

This stable release includes all changes shipped in 11.13.1-beta.1 and
11.13.1-beta.2.

## Prevent battery lifetime counter resets after restart

- Withhold initial zero battery charge and discharge lifetime counters until
  SEMS+ returns valid totals.

## Restore SEMS+ inverter start/stop control

- Discover per-inverter Start/Stop functions, support separate and shared
  `status_setting` commands, and retain legacy control as a fallback.
- Map Stop to the captured `stop` action without substituting Restart.

### Compatibility and limitations

- After setup or restart, battery lifetime counters may remain unknown until
  SEMS+ returns valid totals.
- SEMS+ remote-control permission is required for Web control. If discovery
  provides no usable Start/Stop action, the integration uses legacy control.
- The latest shared-function capture contains command metadata but no control
  write; verify Start and Stop on your device.

### Related

- [#249](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/249) -
  battery lifetime counters on cold start.
- [#277](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/277) -
  Start/Stop regression report.
- [#279](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/279) -
  per-inverter command discovery and control.

### Contributors

- [@kieranlee1970](https://github.com/kieranlee1970) - reported the remaining
  cold-start gap.
- [@hansbennis-hub](https://github.com/hansbennis-hub) - HAR captures and
  troubleshooting.
- [@TimSoethout](https://github.com/TimSoethout) - implementation, regression
  tests, and validation.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation and
  regression tests.

## 11.13.1-beta.2 - 2026-10-31

## Restore SEMS+ inverter start/stop control

- Discover available remote-control functions per inverter and support both
  separate Start/Stop functions and the shared `status_setting` function.
- Map HA Stop to the captured `stop` action without substituting the separate
  Restart action; retain legacy control as a compatibility fallback.

### Compatibility and limitations

- SEMS+ remote-control permission is required for Web control. If discovery
  does not provide a usable Start/Stop action, the integration uses legacy
  control.
- The latest shared-function capture contains command metadata but no control
  write for that inverter; please verify Start and Stop on your device.
- HACS users must opt into prereleases to install this beta.

### Related

- [#279](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/279) -
  per-inverter command discovery and control.
- [#277](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/277) -
  Start/Stop regression report.

### Contributors

- [@hansbennis-hub](https://github.com/hansbennis-hub) - HAR captures and
  troubleshooting.
- [@TimSoethout](https://github.com/TimSoethout) - implementation and
  regression tests.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation and
  regression tests.

## 11.13.1-beta.1 - 2026-10-23

## Prevent battery lifetime counter resets after restart

- Withhold initial zero charge and discharge lifetime counters until SEMS+
  returns valid totals, matching the existing PV lifetime-counter behavior.

### Compatibility and limitations

- After setup or restart, battery lifetime counters may remain unknown until
  SEMS+ returns valid totals.
- HACS users must opt into prereleases to install this beta.

### Related

- [#249](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/249) -
  battery lifetime counters on cold start.

### Contributors

- [@kieranlee1970](https://github.com/kieranlee1970) - reported the remaining
  cold-start gap.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation and
  regression test.

## 11.13.0 - 2026-10-22

This stable release includes all changes shipped in 11.13.0-beta.1 through
11.13.0-beta.3. No user-visible integration changes were added after beta.3.

## Add GoodWe EV charger (HCA wallbox) support

- Discover SEMS+ EV chargers as separate devices with status, charging power,
  telemetry, energy counters, and session sensors.
- Start and stop charging, choose Fast, PV, or PV + battery mode, and configure
  Plug and Charge and SEMS+ More Control settings.

## Improve SEMS+ station support and recovery

- Support HomeKit-only stations and correctly scope HomeKit powerflow entities
  to their station.
- Add a 60-3600 second polling-interval option and improve reauthentication.
- Keep stations and sensors available through transient telemetry, statistics,
  discovery, and battery lookup failures; add redacted diagnostics and avoid
  unsupported controls for dongles and battery racks. Do not treat unread
  immediate-charging state as off, fail setup for empty battery slots, or
  create entities for them; link devices to the SEMS+ portal.

## Prevent lifetime energy counter resets

- Hold PV and battery lifetime counters through transient zero or decreasing
  readings, and withhold an initial zero PV total until a valid value arrives.
- Keep the primary PV lifetime sensor enabled while its value is unknown.

### Compatibility and limitations

- The polling interval applies to all stations sharing an account and must be
  between 60 and 3600 seconds.
- EV charger controls require SEMS+ remote-control permission; Visitor accounts
  can read values but cannot control the charger. A full charging session and
  live/session sensors remain unverified, and sanitized API captures are not
  bundled.
- After setup or restart, the PV lifetime sensor may remain unknown until SEMS+
  returns a valid total.

### Related

- [#240](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/240) -
  EV charger support.
- [#182](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/182) -
  EV charger endpoint discovery and response samples.
- [#245](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/245),
  [#252](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/252),
  [#253](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/253),
  [#254](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/254),
  [#255](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/255),
  [#257](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/257),
  [#259](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/259),
  and [#263](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/263) -
  SEMS+ station support and recovery.
- [#260](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/260) -
  lifetime-counter guards.

### Contributors

- [@IDavinciCode](https://github.com/IDavinciCode) - lifetime-counter guard
  and regression tests.
- [@WestLabsAI](https://github.com/WestLabsAI) - SEMS+ reliability,
  HomeKit station support, and polling options.
- [@mholka](https://github.com/mholka) - battery-slot fix, EV charger
  implementation, and testing.
- [@floslight](https://github.com/floslight) - EV charger endpoint samples and
  observations.
- [@TimSoethout](https://github.com/TimSoethout) - review and validation.
- [@claude](https://github.com/claude) - implementation and regression tests.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - lifetime sensor
  availability.

## 11.13.0-beta.3 - 2026-10-18

## Prevent lifetime energy counter resets

- Hold SEMS+ PV and battery lifetime counters through transient zero or
  decreasing readings, preventing Home Assistant's Energy dashboard from
  treating a reset as lifetime usage.
- Withhold an initial zero PV lifetime total until a valid value arrives, and
  keep the primary lifetime energy sensor enabled while its value is unknown.

### Compatibility and limitations

- After setup or restart, the PV lifetime sensor may remain unknown until
  SEMS+ returns a valid total.
- HACS users must opt into prereleases to install this beta.

### Related

- [#260](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/260) -
  lifetime-counter guards and sensor availability.

### Contributors

- [@IDavinciCode](https://github.com/IDavinciCode) - lifetime-counter guard
  and regression tests.
- [@claude](https://github.com/claude) - co-authored API regression tests.
- [@TimSoethout](https://github.com/TimSoethout) and
  [@Copilot](https://github.com/apps/copilot-swe-agent) - primary lifetime
  sensor availability.

## 11.13.0-beta.2 - 2026-10-18

## Improve SEMS+ station support and recovery

- Support HomeKit-only SEMS+ stations and keep HomeKit powerflow entities
  correctly grouped across stations.
- Add an options flow for the polling interval (60-3600 seconds) and improve
  reauthentication after rejected control requests.
- Keep stations and sensors available through transient telemetry, statistics,
  and battery lookup failures; do not treat unread immediate-charging state as
  off or fail setup for an empty battery slot.
- Add redacted diagnostics, avoid unsupported inverter controls for dongles
  and battery racks, and link devices to the SEMS+ portal.

### Compatibility and limitations

- The polling interval applies to all stations sharing an account and must be
  at least 60 seconds, matching SEMS+ data resolution.
- EV charger controls require SEMS+ remote-control permission. A full charging
  session and live/session sensors remain unverified; sanitized API captures
  are not yet bundled.
- HACS users must opt into prereleases to install this beta.

### Related

- [#245](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/245) -
  polling options and reauthentication.
- [#252](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/252),
  [#254](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/254),
  and [#255](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/255)
  - diagnostics, SEMS+ recovery, and station-scoped HomeKit entities.
- [#259](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/259)
  and [#263](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/263)
  - sensor and battery setup recovery.

### Contributors

- [@WestLabsAI](https://github.com/WestLabsAI) - SEMS+ reliability,
  HomeKit station support, and polling options.
- [@claude](https://github.com/claude) - implementation and regression tests.
- [@mholka](https://github.com/mholka) - battery-slot fix and EV charger
  testing.

## 11.13.0-beta.1 - 2026-10-02

## Add GoodWe EV charger (HCA wallbox) support

- Discover EV chargers from SEMS+ and add each as its own device, with
  status, plug, charging power, live telemetry, energy counters, and last
  session sensors.
- Start and stop charging, and choose the charge mode (Fast, PV, or PV +
  battery).
- Toggle Plug and Charge and adjust the SEMS+ More Control settings, such as
  power limits, dynamic load management, phase switching, and plug lock.
- Charger controls require an SEMS+ account with remote-control permission;
  Visitor accounts can read values but cannot control the charger.

### Limitations

- A full charging session and its live/session sensors have not been tested.
- Tests use hand-built responses based on the SEMS+ Web UI request shapes;
  sanitized API captures are not yet bundled.
- HACS users must opt into prereleases to install this beta.

### Related

- [#240](https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/240) -
  EV charger support.
- [#182](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/182) -
  EV charger endpoint discovery and response samples.

### Contributors

- [@mholka](https://github.com/mholka) - implementation and live charger
  testing.
- [@floslight](https://github.com/floslight) - SEMS+ endpoint samples and
  observations.
- [@TimSoethout](https://github.com/TimSoethout) - review and validation.

## 11.12.0 - 2026-10-01

## Improve SEMS+ reliability and recovery

- Protect energy counters from transient zero, decreasing, and stale midnight
  readings while allowing legitimate reporting-period resets.
- Preserve valid lifetime counters and smart-meter telemetry through temporary
  API and inverter refresh failures. Mark failed data sources unavailable
  instead of presenting cached telemetry as current.
- Share SEMS+ clients and sessions across station entries for the same account,
  coordinate token refresh, handle rate limits with a client-wide cool-down,
  and back off failed production and statistics requests.
- Restore smart-meter import/export counters and HomeKit load values, preserve
  entity IDs and energy history, and avoid replacing meter values with missing
  station statistics.
- Keep discovered inverters available through temporary discovery or telemetry
  failures, recover discovery from a recent device inventory, and avoid empty
  battery entities or unstable PV string entities.

### Compatibility

- SEMS+ HomeKit `grid` power is negative for import and positive for export;
  this differs from pre-11.x HomeKit fields.
- Entries using the same normalized username share a client. If saved
  passwords differ, the most recently set-up entry's password is used.
- During temporary discovery failures, inverter entities may remain present
  with inventory up to one hour old; device status remains unavailable until a
  fresh status is received.
- Python 3.14 is the only supported and tested runtime.

### Limitations

- SEMS+ production totals and currency parsing, and HEMS graph units, timezone,
  and direction semantics, still need validation against real measured data.
- Detailed BMS values remain unavailable when the station exposes no BAT_SYS
  response. Generator, grid-meter-power, and detailed load-status fields were
  not present in the captured flow contracts.
- The previous-month energy sensor remains disabled by default unless
  explicitly requested.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - maintenance and validation.
- [@kaaammill](https://github.com/kaaammill) - hybrid flow samples and sign
  observations.
- [@GertJanH](https://github.com/GertJanH) - diagnostics and counter fixes.
- [@WestLabsAI](https://github.com/WestLabsAI) - shared-session and API
  reliability work.
- [@mholka](https://github.com/mholka) and [@claude](https://github.com/claude)
  contributed smart-meter and HomeKit fixes.
- [@davidsonimagerygmailcom](https://github.com/davidsonimagerygmailcom) -
  midnight counter report.
- [@kimjamesmaher-dot](https://github.com/kimjamesmaher-dot) - testing and grid
  sign verification.
- [@robinhood-code](https://github.com/robinhood-code) - beta.3 HomeKit
  regression report.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation,
  regression coverage, and fixture documentation.

## 11.12.0-beta.7 - 2026-09-30

## Recover SEMS+ devices during discovery failures

- Reuse a recent station device inventory after temporary discovery failures,
  while marking device status unavailable until fresh status is received.
- Add regression coverage for hybrid battery/grid flow directions using four
  sanitized SEMS+ samples.

### Compatibility

- During temporary discovery failures, inverter entities may remain present
  using inventory up to one hour old; stale device status is not published.

### Related

- [#234](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/234)
  - SEMS+ hybrid battery/grid flow samples and sign validation.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - device-inventory recovery.
- [@kaaammill](https://github.com/kaaammill) - paired hybrid flow samples and
  sign observations.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - regression coverage
  and sanitized fixture documentation.

## 11.12.0-beta.6 - 2026-09-29

## Mark failed SEMS+ data unavailable

- Mark telemetry and counter sensors unavailable when their API request fails,
  while preserving successful data from other sources.
- Stop publishing cached telemetry as current. Successful empty responses
  still leave missing sensor values unknown.

### Compatibility

- Python 3.14 is now the only supported and tested runtime.

### Related

- [#244](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/244)
  - request-timeout handling.

### Contributors

- [@GertJanH](https://github.com/GertJanH) - reported and diagnosed #244.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - implementation and
  regression coverage.

## 11.12.0-beta.5 - 2026-09-29

## Reduce SEMS+ login storms and improve recovery

- Share one API client and web session among station entries for the same
  account, avoiding competing logins.
- Serialize concurrent logins and reuse a token refreshed by another request.
  Only known session-expiry responses trigger one re-login.
- Handle HTTP 429 and `GY0429` with a client-wide cool-down, honoring numeric
  `Retry-After` values. Setup and reauthentication flows show when to retry.
- Limit concurrent API requests; cache station production and battery function
  menus; back off failed production and statistics requests while retaining
  the last good values.
- Prompt for reauthentication after repeated non-transient login rejections;
  updating a password updates all station entries for the account.

### Compatibility

- Entries with the same normalized username share a client and credentials. If
  their saved passwords differ, the most recently set-up entry's password is
  used.

### Related

- Addresses the repeated token-expiry and login bursts in
  [#192](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/192);
  the C0602 diagnostic trace is in
  [#232](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/232).

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - review and validation.
- [@WestLabsAI](https://github.com/WestLabsAI) - implementation and regression
  tests.

## 11.12.0-beta.4 - 2026-09-28

## Restore smart-meter import/export and HomeKit load values

- Preserve existing HomeKit entity IDs when SEMS+ identifies the smart meter
  by its own serial, avoiding duplicates and retaining Energy dashboard history.
- Prefer smart-meter daily and lifetime import/export counters; missing station
  statistics no longer overwrite meter values with zero.
- Keep HomeKit Load positive and updating while exporting.
- Protect period and lifetime energy counters from transient zero/decreasing
  readings while allowing legitimate period resets.
- Hold SEMS+ counters from 23:58 through 00:19 local time to avoid stale
  previous-day readings after midnight. If no cached values exist, withhold
  counters until the portal settles.
- Preserve valid lifetime counters and smart-meter telemetry across temporary
  API or inverter refresh failures.
- Keep discovered inverters available when telemetry access is denied, exclude
  battery racks and dongles from inverter fallbacks, avoid empty battery
  entities, and keep PV string entities stable.

### Compatibility

- SEMS+ HomeKit `grid` power is signed: negative for import and positive for
  export. This differs from pre-11.x HomeKit fields; downstream automations may
  need to be updated.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - integration maintenance and
  validation.
- [@mholka](https://github.com/mholka) and [@claude](https://github.com/claude) -
  smart-meter and HomeKit fixes.
- [@GertJanH](https://github.com/GertJanH) - reported the counter replay and
  implemented the rollover fix.
- [@davidsonimagerygmailcom](https://github.com/davidsonimagerygmailcom) -
  reported the midnight counter replay.
- [@kimjamesmaher-dot](https://github.com/kimjamesmaher-dot) - tested with a
  shared Monitor account and verified the grid sign convention.
- [@robinhood-code](https://github.com/robinhood-code) - reported the beta.3
  HomeKit regression.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - SEMS+ reliability
  fixes and regression tests.

## 11.12.0-beta.3 - 2026-09-27

## Improve SEMS+ counter and telemetry reliability

- Hold cached energy counters from 23:58 through 00:19 local time to avoid
  SEMS+ replaying the previous day's readings at midnight. If no cached
  readings exist when Home Assistant starts during this window, counters are
  withheld until it ends.
- Publish counter increases immediately, while retaining prior values for
  transient zeros or decreases within the same reporting period.
- Preserve valid lifetime counters and smart-meter telemetry across temporary
  API glitches or inverter refresh failures.
- Keep discovered inverters available when SEMS+ denies telemetry access, and
  avoid treating battery racks or dongles as inverters.
- Avoid empty battery entities and keep PV string entities stable when
  telemetry is temporarily missing.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - integration maintenance and
  validation.
- [@GertJanH](https://github.com/GertJanH) - reported the counter replay and
  implemented the rollover fix.
- [@davidsonimagerygmailcom](https://github.com/davidsonimagerygmailcom) -
  reported the midnight counter replay.
- [@Copilot](https://github.com/apps/copilot-swe-agent) - SEMS+ reliability
  fixes and regression tests.

## 11.12.0-beta.2 - 2026-09-27

## SEMS+ counter and telemetry reliability

- Ignore transient zero or decreasing energy counters while their reporting
  period is unchanged, and publish increases only after a subsequent poll
  confirms them.
- Allow legitimate daily, weekly, monthly, and yearly counter resets when the
  reporting period changes.
- Preserve valid lifetime counters and smart-meter telemetry across temporary
  API glitches or inverter refresh failures.
- Keep discovered battery racks and dongles out of single-inverter fallbacks,
  avoid creating empty battery entities, and create PV string entities
  consistently before telemetry appears.
- Keep discovered inverters available when SEMS+ denies telemetry access.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - implementation and
  validation.
- [@GertJanH](https://github.com/GertJanH) - reported the SEMS+ counter
  regression.
- [@Copilot](https://github.com/Copilot) - type-check fixes.

## 11.12.0-beta.1 - 2026-09-27

## Protect SEMS+ period counters

- Ignore transient zero or decreasing daily, weekly, monthly, and yearly
  counters while their reporting period is unchanged.
- Allow legitimate period resets when the day, week, month, or year changes.

## 11.12.0-beta - 2026-09-27

## SEMS+ reliability improvements

- Ignore transient zero or decreasing lifetime energy counters and retain the
  last valid value.
- Preserve smart-meter telemetry when an inverter refresh temporarily fails.
- Exclude battery racks and dongles from single-inverter fallback decisions.
- Avoid creating empty battery entities when no battery fields are available.
- Create PV string entities consistently before MPPT telemetry appears.

## 11.11.0 - 2026-09-25

## Keep devices available when SEMS+ telemetry is restricted

This release keeps a discovered inverter available when SEMS+ returns an access
rights error for device telemetry, while using station flow values for a
single-inverter installation.

### Changes

- Continued the SEMS+ Web migration and reduced setup and refresh overhead.
- Discover power stations through the SEMS+ Web station-list endpoint.
- Prefer SEMS+ Web authentication and reuse its token, while retaining legacy
  login fallback.
- Fetch historical yearly statistics in one range request and run independent
  production and statistics requests concurrently.
- Cache storage-cabinet discovery and retain the last valid result when a
  refresh is empty.
- Map SEMS+ standby status code `3` to `Waiting`.
- Keep HomeKit load consumption positive while reporting grid export through
  the separate direction status.
- Avoid assigning one station-level meter value to multiple inverters.
- Add SEMS+ Web inverter start/stop control with legacy control fallback.
- Document that inverter control requires an account with remote-control
  permission.
- Preserve discovered battery-rack and dongle devices as Home Assistant
  entities.
- Map battery-rack BMS telemetry to the existing battery entity fields.
- Skip unsupported telemetry and counter requests for dongles.
- Preserve discovered devices when telemetry or counter requests are denied.
- Use station-level `pAc` and `pGrid` for the single-inverter fallback.
- Add regression coverage for restricted telemetry access.

### Limitations

- Web inverter controls require a GoodWe account with remote-control
  permission. Read-only Visitor accounts provide monitoring only.
- The SEMS+ production endpoint is requested optionally, but production totals
  and currency parsing still need validation against real responses.
- The previous-month energy sensor is disabled by default unless explicitly
  requested.
- Detailed BMS values remain unavailable when the station exposes no BAT_SYS
  response.
- Generator, grid-meter-power, and detailed load-status fields were not
  present in the captured flow contracts.
- HEMS graph units, timezone, and direction semantics need validation against
  real measured values.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - implementation and testing.
- [@GoodnessJSON](https://github.com/GoodnessJSON) - diagnostic report and
  troubleshooting data.
- [@Richaaldo](https://github.com/Richaaldo) - sanitized EU SEMS+ Web
  captures and compatibility findings.
- [@kieranlee1970](https://github.com/kieranlee1970) - community battery
  restoration and station-statistics work that informed these changes.

## 11.10.0-beta - 2026-09-25

## Restore SEMS+ battery and dongle entities

This beta restores battery-rack and dongle devices discovered through the
SEMS+ Web API as Home Assistant entities.

### Changes

- Preserve discovered battery-rack and dongle devices in the integration.
- Map battery-rack BMS telemetry to the existing battery entity fields.
- Skip unsupported telemetry and counter requests for dongles.

### Contributor

- [@TimSoethout](https://github.com/TimSoethout) - implementation and testing.

## 11.9.0-beta - 2026-09-25

## SEMS+ Web inverter controls

This beta adds SEMS+ Web inverter start/stop control while preserving
compatibility with accounts that only support the legacy control endpoint.

### Changes

- Use the verified SEMS+ Web control endpoint for inverter start and stop.
- Fall back to the legacy control endpoint when Web authentication or
  permissions are unavailable.
- Show the affected inverter and station in control errors.
- Document the remote-control account permission requirement.

### Limitations

- Web inverter controls require a GoodWe account with remote-control
  permission. Read-only Visitor accounts provide monitoring only.

## 11.8.0-beta - 2026-09-25

## SEMS+ Web migration and refresh optimization

This beta continues the SEMS+ Web migration and reduces setup and refresh
overhead while preserving legacy controls and authentication fallback.

### Changes

- Remove legacy monitor polling from the live data path.
- Discover power stations through the verified SEMS+ Web station-list endpoint.
- Prefer SEMS+ Web authentication and reuse the token during station discovery,
  while retaining legacy login fallback.
- Fetch historical yearly statistics in one range request and run independent
  production and statistics requests concurrently.
- Log compact statistics response ranges and point counts for troubleshooting.
- Disable the previous-month `lastmonthetotle` sensor by default and skip its
  statistics request unless explicitly requested.
- Add sanitized station-list and inverter-control API documentation and fixtures.
- Use the verified SEMS+ Web endpoint for inverter start/stop controls, with
  legacy control fallback.

### Limitations

- Web inverter controls require an account with remote-control permission.
  Accounts without that permission automatically fall back to legacy controls.
- The explicit `include_last_month` API option is available for callers that
  need the disabled-by-default previous-month sensor.

### Contributor

- [@TimSoethout](https://github.com/TimSoethout) - implementation, testing,
  and SEMS+ Web migration.

## 11.7.0-beta - 2026-09-25

## SEMS+ hybrid follow-up fixes

This beta contains the follow-up changes since stable `11.6.0`.

### Changes

- Map SEMS+ standby status code `3` to `Waiting` instead of `Unknown`.
- Keep HomeKit load consumption positive while grid export is reported through
  the separate direction status.
- Avoid assigning one station-level `pmeter` value to multiple inverters.
- Reduce repeated empty legacy-monitor requests by temporarily preferring the
  working SEMS+ Web fallback after an empty response.
- Cache storage-cabinet discovery and retain the last valid discovery result
  when a refresh is empty.
- Organize the sanitized SEMS+ hybrid captures, including the previous-month
  statistics fixture used to document the `lastmonthetotle` request.

### Limitations

- The SEMS+ production endpoint is requested optionally, but a real response
  capture is still needed to validate production totals and currency parsing.
- HEMS graph sign and unit semantics remain unvalidated.

### Contributor

- [@Richaaldo](https://github.com/Richaaldo) - sanitized hybrid SEMS+ Web
  captures and compatibility findings.
- [@kieranlee1970](https://github.com/kieranlee1970) - community battery
  restoration and station-statistics work that informed these follow-up fixes.

## 11.6.0 - 2026-09-25

## Richaaldo EU SEMS+ compatibility fixes

This release incorporates sanitized EU SEMS+ Web contracts reported by
[@Richaaldo](https://github.com/Richaaldo) and fixes response-shape assumptions
that prevented entities from updating on some inverter and battery-rack
stations.

### Changes since 11.1.0

- Added SEMS+ Web authentication with endpoint-specific token profiles,
  browser-compatible headers/signatures, regional gateway handling, and
  session recovery after legacy token renewal.
- Added SEMS+ Web fallback discovery and telemetry for supported inverters,
  integrated storage cabinets, battery racks, dongles, and smart meters.
- Added SEMS+ mappings for inverter status, three-phase voltage, runtime,
  temperature, grid/MPPT values, PV counters, and device-specific
  telecounting.
- Restored smart-meter/HomeKit entities for total and per-phase power,
  voltage/current, and cumulative grid import/export counters.
- Restored station-flow PV, grid, load, battery power, and SOC values,
  including stations without a smart meter.
- Restored supported BAT_SYS battery telemetry and daily/lifetime
  charge/discharge counters while preserving the existing battery entity
  shape.
- Added station day/month/year statistics parsing with defensive validation,
  caching, and compatibility with the Web UI's nested `dataList[]` response.
- Added sanitized real-response examples, fixture-backed regression coverage,
  and expanded release/migration documentation.

### Working with SEMS+ Web

- Parse station statistics from the Web UI's `items` request and nested
  `dataList[]` response, including daily, monthly, and historical series.
- Fetch station flow for stations without a `SMART_METER`.
- Restore PV, grid, load, battery power, and SOC flow fields when reported.
- Discover and preserve `BATTERY_RACK` and `DONGLE` device types.
- Add sanitized EU station-statistics, battery-rack flow, and HEMS graph
  response schemas for future fixture-backed coverage.

### Still limited

- Detailed BMS voltage, current, SOH, and temperature remain unavailable when
  the station exposes no BAT_SYS response.
- Generator, grid-meter-power, and detailed load-status fields were not
  present in the captured flow contracts.
- The HEMS graph endpoint is documented but not yet consumed; units, timezone,
  and direction semantics need validation against real measured values.

### Contributor

- [@Richaaldo](https://github.com/Richaaldo) - sanitized EU SEMS+ Web
  response contracts and compatibility findings.

## 11.5.0-beta - 2026-09-24

## Additional SEMS+ entity recovery

This beta builds on the SEMS+ Web fallback and restores more entities for
installations where the legacy monitor endpoint returns empty data.

### Working with SEMS+ Web

- Battery and BAT_SYS telemetry for supported storage cabinets and store
  devices, including state of charge, state of health, power, voltage,
  current, temperature, and charge/discharge limits.
- Battery daily and lifetime charge/discharge counters when reported.
- Optional station day, month, and historical year energy statistics for
  production, consumption, grid import/export, battery charge/discharge, and
  self-consumption.
- Cached statistics requests with defensive parsing so unavailable or
  malformed historical data does not break coordinator updates.

### Still limited

- Battery/BMS availability depends on the installation exposing a related
  storage device and the corresponding BAT_SYS factors.
- Station statistics depend on the SEMS+ Web statistics endpoint being
  available for the account; no legacy statistics fallback is added.
- Inverter switching and immediate battery-charging controls still use their
  existing control endpoints.

### Contributor

- [@kieranlee1970](https://github.com/kieranlee1970) - community battery
  restoration code and station-statistics implementation that informed this
  beta.

## 11.4.0-beta - 2026-09-24

## SEMS+ Web entity recovery

This release promotes the SEMS+ Web fallback after the legacy monitor endpoint
became unreliable or returned empty data.

### Working with SEMS+ Web

- Inverter discovery, status, live power, runtime, temperature, grid
  measurements, MPPT values, and PV energy counters when those fields are
  reported by the Web API.
- Station-flow HomeKit PV, grid, and load power entities.
- Smart-meter discovery and total power.
- Smart-meter phase A/B/C power, voltage, and current entities.
- Smart-meter daily and lifetime grid import/export energy entities.
- Separate Web authentication/session handling and recovery after legacy token
  renewal.

The entity mappings are based on sanitized real captures in
`api_examples/station_flow_import.json`,
`api_examples/smart_meter_telemetry.json`, and
`api_examples/smart_meter_telecounting.json`.

### Still limited

- Battery and BMS entities are not fully restored by the smart-meter fallback;
  they require the separate SEMS+ battery/device APIs and device-specific
  captures.
- Per-inverter legacy meter and battery charge/discharge fields are only
  available when the corresponding SEMS+ factors are reported.
- Inverter switching and immediate battery-charging controls still use their
  existing control endpoints and are not replaced by the station-flow
  fallback.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - integration changes and
  release preparation.
- [@DingoDan21](https://github.com/DingoDan21) - sanitized SEMS+ smart-meter,
  station-flow, telemetry, and telecounting API captures and validation.

## 11.3.0-beta - 2026-09-24

## What's changed

- Match the SEMS+ Web login contract with the Web client identity, signature, browser User-Agent, Origin, and Referer headers.
- Pair each API endpoint with its required token type and improve authentication error diagnostics.
- Refresh the SEMS+ Web session after a legacy token renewal to avoid transient C0602 discovery failures.
- Treat inverter status 5 (Normal) as an active inverter switch state.
- Add regression coverage for endpoint authentication, token refresh, error reporting, and status handling.

### Contributors

- [@TimSoethout](https://github.com/TimSoethout) - code and release preparation.

## 11.2.0-beta - 2026-09-24

## Beta testing: SEMS+ migration improvements

- Supports SEMS+ cabinet device discovery and device-type-specific telemetry requests.
- Maps SEMS+ three-phase voltage telemetry.
- Adds redacted response logging to help collect sanitized API fixtures.
- Uses sanitized real API responses in regression coverage for supported response shapes.

Please test with SEMS+ cabinet/all-in-one installations and report the device type, region, and sanitized response data when values remain missing. Do not share credentials, tokens, station IDs, serial numbers, or personal names.

## 11.1.0 - 2026-09-24

## Fixes

- Make SEMS legacy chart energy normalization capacity-aware for Wh values reported as kWh.
- Preserve legitimate large kWh values and cumulative totals.
- Add debug logging when chart values are normalized.
- Map active SEMS+ inverter status code 5 to Normal.
- Organize legacy API response examples under the legacy folder.

This release addresses the energy spike reported in issue #228. Please update and reopen the issue if the incorrect energy jump persists.

## 11.1.0-beta - 2026-09-24

## Beta testing: SEMS+ cabinet device support

- Accepts `ENERGY_STORAGE_INTEGRATED_CABINET` devices during SEMS+ discovery.
- Preserves each discovered device type for telemetry and telecounting requests.
- Adds redacted SEMS+ response payloads to debug logging to help collect fixtures for unsupported device types and fields.
- Includes regression coverage for cabinet discovery and device-type request URLs.

Please test this beta with all-in-one/cabinet installations and report:

- whether setup succeeds when no `INVERTER` device is returned;
- whether PV, AC, frequency, voltage, and energy entities populate;
- the device type and region if values remain missing;
- sanitized debug response data, with credentials, tokens, station IDs, serial numbers, and personal names removed.

## 11.0.0 - 2026-09-23

## GoodWe SEMS API migration

This release adds the SEMS+ Web API migration and fallback behavior for inverter discovery, telemetry, and energy counters. It also improves handling of incomplete authentication and legacy monitor responses, and includes additional energy, PV, grid, and optional battery entities where the API provides those values.

## Important API change

GoodWe changed the SEMS API behavior on September 23, 2026. As a result, older integration versions may no longer be able to authenticate or retrieve inverter data. Those versions appear to be broadly unusable for affected accounts. This stable release promotes the SEMS+ migration from beta in the hope of restoring service for as many affected users as possible.

If your installation stopped working after the GoodWe API change, upgrade to 11.0.0 and reload or restart Home Assistant. If the issue persists, please report it in the active tracking issue: https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/219.

## Validation

- 68 focused tests passed
- Ruff lint and format checks passed
- Release asset is generated automatically by the release workflow

## HomeKit testing needed

HomeKit-only and meter-only GoodWe installations have not been fully verified with this release. If you use HomeKit entities, please test 11.0.0 and report whether they are created and update correctly, including sanitized diagnostics if they do not.


## 11.0.0-beta - 2026-09-23

## What's Changed
* Add GitHub funding metadata from existing README sponsorship links by @TimSoethout with @Copilot in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/226
* Add browser User-Agent to SEMS+ API requests by @TimSoethout with @Copilot in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/218
* Harden SEMS+ migration response handling by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/220
* Add SEMS+ Web API client and parsers by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/221
* Enable conservative SEMS+ inverter fallback by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/222
* Add SEMS+ enrichment and evidence-backed fields by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/223
* Isolate optional BAT_SYS telemetry by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/224
* Cover SEMS+ energy counter mappings by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/225


**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/10.6.1...11.0.0-beta

## 10.6.4-beta - 2026-09-19

## What's changed

- Prefer the SEMS+ web-login token after fallback recovery so subsequent token renewals use the working authentication mode.
- Add regression coverage for web-login preference during renewal.

## 10.6.3-beta - 2026-09-18

## What's changed

- Add a SEMS+ web-login fallback when the new authentication endpoint fails.
- Add regression coverage for authentication fallback behavior and simplify related test fixtures.

## 10.6.2-beta - 2026-09-05

### Changes
- Add SEMS+ power-flow fallback for missing HomeKit load and grid values, including HK1000 support.
- Avoid logging battery function retrieval when no battery cabinets are present.

## 10.6.1 - 2026-09-04

## What's Changed
- Fixed battery feature handling and presence checks for installations without batteries.
- Added retry coverage for immediate-charging controls.
- Simplified battery number entities and authentication probe handling.

## 10.6.0-beta - 2026-09-04

## What's Changed
- Added battery feature handling and presence checks with retries for control operations.
- Better guards around the new battery features, which broke version 10.5.0 for users without batteries.
- Added coverage for immediate-charging retry behavior.

## 10.5.0 - 2026-09-02

User-visible changes since 10.4.0:

- Added number and switch controls for immediate battery charging through SEMS+. (Thanks @F21)
- Improved login error logging by recording the attempted authentication methods.
EDIT: demoted to BETA release due to many issues.

## 10.4.0 - 2026-09-01

## Changed
- New automatic power station discovery capability. (I only have a single inverter, so please test if you have more, and/or homekit.)
- Updated integration configuration instructions.
- Removed the outdated Portuguese README.

## 10.4.0-beta - 2026-07-31

Beta release for the new automatic power station discovery capability. This release improves setup experience by automatically discovering the first power station during configuration and includes related maintenance and documentation updates.

I only have a single inverter, so please test if you have more, and/or homekit.

## 10.3.0 - 2026-06-17

## What's Changed
* Add unexposed energy statistics and per-inverter sensors by @DJCallyman in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/186
* New Goodwe logo's
* Legacy HomeKit Load sensor marked with `(legacy)` to indicate difference with non-legacy version.

## New Contributors
* @DJCallyman made their first contribution in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/186

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/10.1.0...10.3.0

## 10.2.0-beta - 2026-06-11

## What's Changed
* Add unexposed energy statistics and per-inverter sensors by @DJCallyman in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/186

## New Contributors
* @DJCallyman made their first contribution in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/186

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/10.1.0...10.2.0-beta

## 10.1.0 - 2026-05-31

# Release 10.1.0

Prepared release notes (commits since previous tag):

- Release: bump version to 10.1.0 (718f272)
- Normalize SEMS `sw_version` to string for HA 2026.12 compatibility (#200) (34f4eb5)

## 10.0.4 - 2026-05-10

## What's changed
- Fixed SEMS+ login payload validation for error 100001 scenarios (#193).
- Improved sensitive-data redaction logic in logs, including better handling of numeric values and dataclass objects.

## Notes
- Stable release (not a pre-release).

## 10.0.3 - 2026-05-08

## 10.0.3
## Summary
Beta release from branch feature/sems-plus-login with SEMS+ authentication updates, API hardening, and lint cleanup.

## Changes since 9.1.1
- Add SEMS+ login support
- Update SEMS API login URLs for the new authentication flow
- Improve API error handling for login and request failures
- Handle API rate limiting to reduce temporary failures
- Refactor authentication flow for clarity and maintainability
- Improve type annotations in authentication code paths
- Fix Ruff UP035 import modernization (Callable from collections.abc)
- Redacting of sensitive information in log messages

## Included commits
- Release 10.0.2-beta
- Fix Ruff UP035 Callable import
- Release 10.0.1-beta
- Refactor SEMS API authentication flow and enhance type annotations for clarity
- Update SEMS API login URLs and enhance error handling for new login flow
- Add SEMS+ login support and handle rate limiting in API calls

## Notes
- This is a prerelease intended for validation of the SEMS+ login path before stable release
- Please report login or API issues via GitHub Issues with secrets removed from logs

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/9.1.1...10.0.3

## 10.0.3-beta - 2026-04-26

## Summary
Beta release from branch feature/sems-plus-login with SEMS+ authentication updates, API hardening, and lint cleanup.

## Changes since 9.1.1
- Add SEMS+ login support
- Update SEMS API login URLs for the new authentication flow
- Improve API error handling for login and request failures
- Handle API rate limiting to reduce temporary failures
- Refactor authentication flow for clarity and maintainability
- Improve type annotations in authentication code paths
- Fix Ruff UP035 import modernization (Callable from collections.abc)

## Included commits
- Release 10.0.2-beta
- Fix Ruff UP035 Callable import
- Release 10.0.1-beta
- Refactor SEMS API authentication flow and enhance type annotations for clarity
- Update SEMS API login URLs and enhance error handling for new login flow
- Add SEMS+ login support and handle rate limiting in API calls

## Notes
- This is a prerelease intended for validation of the SEMS+ login path before stable release
- Please report login or API issues via GitHub Issues with secrets removed from logs

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/master...10.0.3-beta

## 10.0.2-beta - 2026-04-26

## Summary
Beta release from branch feature/sems-plus-login with SEMS+ authentication updates, API hardening, and lint cleanup.

## Changes since 9.1.1
- Add SEMS+ login support
- Update SEMS API login URLs for the new authentication flow
- Improve API error handling for login and request failures
- Handle API rate limiting to reduce temporary failures
- Refactor authentication flow for clarity and maintainability
- Improve type annotations in authentication code paths
- Fix Ruff UP035 import modernization (Callable from collections.abc)

## Included commits
- Release 10.0.2-beta
- Fix Ruff UP035 Callable import
- Release 10.0.1-beta
- Refactor SEMS API authentication flow and enhance type annotations for clarity
- Update SEMS API login URLs and enhance error handling for new login flow
- Add SEMS+ login support and handle rate limiting in API calls

## Notes
- This is a prerelease intended for validation of the SEMS+ login path before stable release
- Please report login or API issues via GitHub Issues with secrets removed from logs

## 10.0.0-beta - 2026-02-28

- Add EV charger sensor support based on evCharge field from power station API\n- Fix tests\n- Fix mypy linting errors

Test version for @smh51.

## 9.1.2-beta - 2026-02-28

## Summary
Beta release from branch fix/multiple-homekit.

Warning: Unfinished FIX release. Could make you loose HomeKit historical data.

## Changes since 9.1.1-beta
- fix tests
- restore multiple HomeKit branch behavior


## 9.1.1 - 2026-03-05

## 9.1.1
### Fixes
- Fix crash on empty powerflow values from SEMS API (#177)
- Fix import/export sensor data paths and add comprehensive test coverage (#167)

### Improvements
- Restore legacy powerflow and homekit unique id behavior to reduce entity churn
- Remove "powerflow" from homekit sensor value paths and add tests for powerflow sensors
- Consolidate API tests and resolve mypy issues

## 9.1.1-beta - 2026-02-16

## Summary
Beta release with powerflow robustness fixes.

## Changes since 9.1.0-beta
- Fix crash on empty powerflow values from SEMS API (#177).
- Restore legacy powerflow behaviour.


## 9.1.0-beta - 2026-02-09

## Summary
Minor beta release with HomeKit/powerflow unique-id migration work.

## Changes since 9.0.0-beta
- Migrate powerflow unique IDs to legacy homekit SN IDs.
- Add/adjust migration test coverage.


## 9.0.0-beta - 2026-02-09

## Summary
Major beta release with HomeKit/powerflow adjustments and test consolidation.

## Changes since 8.2.1-beta
- Restore legacy HomeKit load sensor ID and old unique IDs.
- Add end-to-end powerflow sensor test coverage.
- Consolidate SEMS API tests into the main suite.
- Update Copilot release instructions and README download badges.
- Remove "powerflow" prefix from HomeKit sensor value paths (#168).


## 8.2.1-beta - 2026-02-07

## Summary
Beta release containing the latest fixes and translations since 8.2.0.

## Changes since 8.2.0
- Fix import/export sensor data paths and add comprehensive test coverage (#167).
- Add Spanish translations.
- Update Copilot instructions.


## 8.2.0 - 2026-02-06

## What's Changed
* Feature/separate entities by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/151

**WARNING** Very big revamp. So expect **Breaking Changes**, potentially for HomeKit users.
Make sure you have backups if testing, so you can recover. Feedback is appreciated though.

- Separate entities instead of storing everything in attributes, in proper HA style.
- Should keep history in Power and Energy entities.
- Finally Unit tests, Proper CI, Linting
- The inverter control switch device class changed from `OUTLET` to `SWITCH`; If you have automations/dashboards that filter by device class `outlet`, update them to use device class `switch`

Please try it out. I only tested it with my own Inverter, not with HomeKit, although tests for HomeKit were added.
Let me know if this works, and what you're missing.

Based on major contributions of @L-four and @davidchristen. Thanks a lot!

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/7.4.1...8.2.0

Small fix in version number.

## 8.2.0-beta - 2026-02-01

**WARNING** Very big revamp. So expect **Breaking Changes**, especially for HomeKit users.
Make sure you have backups if testing, so you can recover, or wait for normal release. Feedback is appreciated though.

- Separate entities instead of storing everything in attributes, in proper HA style.
- Should keep history in Power and Energy entities.
- Finally Unit tests, Proper CI, Linting
- The inverter control switch device class changed from `OUTLET` to `SWITCH`; If you have automations/dashboards that filter by device class `outlet`, update them to use device class `switch`

Please try it out. I only tested it with my own Inverter, not with HomeKit.
Let me know if this works, and what you're missing.

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/7.4.1...8.2.0-beta

## 8.1.0-beta - 2026-01-14

- fixes for HomeKit
- unit tests for entities


**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/8.0.0-beta...8.1.0-beta

## 8.0.0-beta - 2026-01-09

**WARNING** Very big revamp. So expect **Breaking Changes**, especially for HomeKit users.
Make sure you have backups if testing, so you can recover, or wait for normal release. Feedback is appreciated though.

- Separate entities instead of storing everything in attributes, in proper HA style.
- Should keep history in Power and Energy entities.

Please try it out. I only tested it with my own Inverter, not with HomeKit.
Let me know if this works, and what you're missing.

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/7.5.0-beta...8.0.0-beta

## 7.5.0-beta - 2025-09-08

Revamp of sems_api.py: DRY, robuster

Vibed-coded tests run by Github Actions.

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/7.4.1...7.5.0-beta

## 7.4.1 - 2025-09-08

Fixed invalid authentication due to SEMS API change.

(Sems portal started returning Chinese instead of English. :))

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/7.4.0...7.4.1

## 7.4.0 - 2025-07-01

## What's Changed
* fix homekit hopefully, release 7.4.0 by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/134
The issue seems to be that the wrong Sensor instances were created for HomeKit devices.
I now added more debug logging and disabled creation of SemsSensor, SemsStatisticsSensor and SemsStatusSwitch for HomeKit devices.


**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/7.2.0...7.4.0

## 7.4.0-beta - 2025-06-23

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/7.3.0-beta...7.4.0-beta

Fix HomeKit sensors, hopefully

## 7.3.0-beta - 2025-06-20

debug logging

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/v7.2.0-beta...7.3.0-beta

## 7.2.0 - 2025-06-19

## What's Changed
* Update README.md template to new ha version by @HermeZ23 in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/127
* Update README.md by @VuurVos in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/129
* 7.2.0 beta release by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/132
Includes:

[v7.2.0-beta](https://github.com/TimSoethout/goodwe-sems-home-assistant/releases/tag/v7.2.0-beta) Pre-release

Full Changelog: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/v7.1.0-beta...v7.2.0-beta

Fetch power station id during config flow

[v7.1.0-beta](https://github.com/TimSoethout/goodwe-sems-home-assistant/releases/tag/v7.1.0-beta) Pre-release

Full Changelog: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/v7.0.0-beta...v7.1.0-beta

entity naming and unique id migration

[v7.0.0-beta](https://github.com/TimSoethout/goodwe-sems-home-assistant/releases/tag/v7.0.0-beta) Pre-release

Full Changelog: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/6.1.1...v7.0.0-beta

WIP, should be feature compatible with 6.1.1 though, but now:

    using data coordinators
    major refactoring of code.
    pre-work for having all attributes as entities in the proper devices

## New Contributors
* @HermeZ23 made their first contribution in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/127
* @VuurVos made their first contribution in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/129

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/6.1.1...7.2.0

## v7.2.0-beta - 2025-04-04

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/v7.1.0-beta...v7.2.0-beta

Fetch power station id during config flow

## v7.1.0-beta - 2025-04-03

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/v7.0.0-beta...v7.1.0-beta

entity naming and unique id migration

## v7.0.0-beta - 2025-03-31

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/6.1.1...v7.0.0-beta

WIP, should be feature compatible with 6.1.1 though, but now:
- using data coordinators
- major refactoring of code.
- pre-work for having all attributes as entities in the proper devices

## 6.1.1 - 2024-10-31

Use zip to release, which should result in HACS showing number of downloads. :D

## What's Changed
* Download counters by @TimSoethout in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/117


**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/6.1.0...6.1.1

## 6.1.0 - 2024-10-09

## What's Changed
* Support Goodwe Power Meter (Issue #92) by @IsaacInsoll in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/115

## New Contributors
* @IsaacInsoll made their first contribution in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/115

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/6.0.0...6.1.0

## 6.0.0 - 2024-09-15

## What's Changed
* Fix deprecated hass.config_entries.async_forward_entry_setup by @markruys in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/113


**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/5.0.0...6.0.0

## 5.0.0 - 2024-03-20

## What's Changed
* Adding power control by @cthulu in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/103

## New Contributors
* @cthulu made their first contribution in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/103

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/4.0.0...5.0.0

## 4.0.0 - 2024-03-11

## What's Changed
* Use new constants by @markruys in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/102

## New Contributors
* @markruys made their first contribution in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/102

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/3.7.4...4.0.0

## 3.7.4 - 2024-01-18

## What's Changed
* Create pt.json by @jacmatias in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/97
* Create README_PT.md by @jacmatias in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/98

## New Contributors
* @jacmatias made their first contribution in https://github.com/TimSoethout/goodwe-sems-home-assistant/pull/97

**Full Changelog**: https://github.com/TimSoethout/goodwe-sems-home-assistant/compare/3.7.3...3.7.4

## 3.7.3 - 2023-05-24

Thanks to @darek-margas .

## 3.7.2 - 2022-10-10

Thanks to @Denifia

## 3.7.1 - 2022-08-17

Added "all_time_generation" for home kit from `kpi` section. Thanks @philipbrennan .

## 3.7.0 - 2022-06-13



## 3.7.0-beta - 2021-12-20

 Make sure API url from authentication reponse is used


## 3.6.0-beta - 2021-11-24

Extra HomeKit sensors, thx @darek-margas

## 3.5.0-beta - 2021-10-31

 Added powerflow sensor #58 by @Ads5555

Please test. :)
Thanks @Ads5555

## 3.4.0 - 2021-09-05

Support HA 2021.9.x new longterm statistics format `total_increasing`

Closes #49 , #50 , #51

## 3.3.1 - 2021-08-21

Defensive programming when determining model type, to support older models (where model type is `null`).

## 3.3.1-beta - 2021-08-20

Defensive programming when fetching model type, to support older versions.

## 3.3.0 - 2021-08-06

- Added HA device to group entities
- Added entity for kWh, to support HA's new energy report

## 3.3.0-beta3 - 2021-08-05



## 3.3.0-beta - 2021-08-05

Added extra sensor that should be compatible with "Long-term Statistics" and therefor the New Energy monitor feature in HA.

## 3.2.0 - 2021-04-26

Update inverterval configurable via config flow

## 3.1.1 - 2021-04-16

Small updates:
- HA version requirements
- content_in_root: false for HACS installs -- if this not works for you try removing the whole integration from HACS, restart and reinstall

## 3.1.0 - 2021-04-16

Major overhaul:
- Supports multiple inverters and plants
- HA async style integration
- HA Flow configuration

Note that entity names will change from `sensor.sem_portal` to `sensor.inverter_$NAME`

## 3.1.0-beta2 - 2021-04-14



## 3.0.0-beta2 - 2021-04-14



## 3.0.0-beta - 2021-04-14



## 2.0.0-beta - 2021-04-14

Pre-release (also to test out `hacs.json`'s `"content_in_root": true`)

## 1.0.1 - 2021-03-07

Added required `version` to manifest for HA 2021.3.0

## v2.0.0-beta - 2020-09-01

* multiple inverters
* async component

## 1.0.0 - 2020-05-28

Battle proven version for a single inverter.
