# SEMS API examples and response captures

These sanitized JSON files document response shapes observed while testing the
GoodWe SEMS and SEMS+ APIs. Credentials, tokens, trace IDs, station IDs, serial
numbers, and names are replaced with placeholders or representative values.
The machine-readable [`index.json`](./index.json) catalogs the committed
examples, including file-backed fixtures under `tests/test-data/`, their
provenance, and known test consumers. Sanitized examples with unverified
capture context are explicitly labeled as such. Legacy SEMS response examples
are kept in [`legacy/`](./legacy/). See the repository
[architecture plan](../ARCHITECTURE_PLAN.md) and [follow-up work](../TODO.md)
for the current integration design and open coverage items.

[`openapi.yaml`](./openapi.yaml) is a partial, evidence-based OpenAPI 3.1
description of selected endpoints. It is not an official or complete GoodWe
contract. Captured responses are linked to their fixture files; reported and
synthetic data is labeled separately and must not be treated as verified API
behavior.

## Capturing a new endpoint or response

Treat this directory as a publishable, default-deny catalog.

### Private or local capture

Store raw and installation-specific captures under `local/` while sanitizing
them. It is ignored by the directory-wide rule. Do not add local files to
[`index.json`](./index.json), this README, or tests, because clean CI checkouts
will not contain them.

Ignore rules are not secure storage. Keep especially sensitive HAR, cookie,
header, and authentication material outside the repository when possible.

### Publishable capture

1. Enable `custom_components.sems: debug` logging in Home Assistant.
2. Reproduce the request or response shape and copy the relevant payload into
   `local/`. The integration logs SEMS+ response data in redacted form, but
   always review it manually.
3. Remove credentials, cookies, authorization headers, signatures, live
   tokens, station IDs, serial numbers, trace IDs, personal names, precise
   locations, and other installation-specific data. Replace them with stable
   placeholders.
4. Move the sanitized JSON into the appropriate publishable directory. Put
   legacy monitor responses in [`legacy/`](./legacy/); keep SEMS+ Web
   responses at the top level or in a purpose-specific subdirectory.
5. Stage the reviewed file explicitly with `git add -f -- <path>`. This avoids
   listing publishable or installation-specific capture names in
   [`.gitignore`](./.gitignore), while retaining default-deny behavior for
   future captures.

   ```console
   git add -f -- api_examples/path/to/sanitized_capture.json
   ```

6. Add it to [`index.json`](./index.json), including provenance and its test
   consumers. Update the response reference below with its endpoint and field
   details.
7. Add or update a fixture-backed regression test before adding a production
   mapping. Include units, device type, region, and known limitations in the
   fixture or test documentation.

Anything named in `index.json`, this README, or tests must exist in a clean
clone. Never reference a `local/` file from committed metadata, documentation,
or tests. Extract and sanitize relevant JSON from browser captures; do not
commit an unredacted HAR.

## Response reference

| File | Request | Token required | Main response fields |
| --- | --- | --- | --- |
| [`legacy/legacy_monitor_empty.json`](./legacy/legacy_monitor_empty.json) | `POST /api/v3/PowerStation/GetMonitorDetailByPowerstationId` with `powerStationId` in the JSON body | Legacy token from `Common/CrossLogin`, sent in the `token` header | `code`, `components`, `hasError`, `msg`, empty `data` |
| `web_cross_login.json` | `POST /web/sems/sems-user/api/v1/auth/cross-login` | Account credentials; returns a SEMS+ Web token | `code=00000`, regional `api`, `region`, Web token metadata |
| `station_list.json` | `POST /web/sems/sems-plant/api/portal/stations/page` with `current` and `size` | SEMS+ Web token and `X-Signature` | `dataList[].id`, station status, capacity, generation, and timezone |
| `browser_api_endpoints.json` | Sanitized inventory of API URLs observed in the Web UI | Web token and `X-Signature` for authenticated calls | Authentication, station, device, alarm, message, and UI-support endpoints |
| `device_start_stop.json` | `POST /web/sems/sems-remote/api/v2/address/remote/getAllDeviceFunctionTabs` or `getTopTreeByCode`, followed by `getDeviceFunctionTabMenus` and `/web/sems/sems-remote/api/v1/address/remote/setDeviceFunctionParameters` | SEMS+ Web token and `X-Signature` | Menu discovery and two supported command schemas: shared `status_setting` at `80017` (`restart=1`, `stop=2`, `start_up=4`) and separate `40330`/`40331`/`40332` action functions; the newest detail capture has no control write |
| [`device_function_parameters.json`](./device_function_parameters.json) | `POST /web/sems/sems-remote/api/v1/address/remote/get-cache-device-function-parameters` | SEMS+ Web token and `X-Signature` | Successful single- and three-address state reads: outer `code`, inner `data`, and `resultValues` for address values; `read_fail` is not present in this capture |
| [`immediate_charging_issue_350.json`](./immediate_charging_issue_350.json) | Reported reproduction for `POST /web/sems/sems-remote/api/v1/address/remote/get-cache-device-function-parameters` | N/A; issue report, not a raw response | GW15K model-specific `47545`/`47546`/`47603` function IDs and reported `read_fail`; exact raw failure and successful `475xx` response bodies were not captured |
| `station_flow.json` | `GET /web/sems/sems-plant/api/stations/flow?stationId=<station_id>` | SEMS+ Web token and `X-Signature` | `id`, `name`, `status`, `pSystem`, `pAc`, `consumFlag`, `refreshTime` |
| `station_flow_import.json` | `GET /web/sems/sems-plant/api/stations/flow?stationId=<station_id>` | SEMS+ Web token and `X-Signature` | Importing example with `pGrid`, `pConsum`, and flow direction |
| [`station_flow_battery_directions.json`](./station_flow_battery_directions.json) | `GET /web/sems/sems-plant/api/stations/flow?stationId=<station_id>` | SEMS+ Web token and `X-Signature` | Four hybrid charge/discharge and import/export samples; `pBat` and `pGrid` are in kW |
| [`station_flow_third_party_pv.json`](./station_flow_third_party_pv.json) | `GET /web/sems/sems-plant/api/stations/flow?stationId=<station_id>` | SEMS+ Web token and `X-Signature` | Non-GoodWe inverter station with `pThird` PV power, zero `pAc`, and import/export `pGrid`; values are in kW |
| `all_status.json` | `GET /web/sems/sems-plant/api/stations/device/all-status?stationId=<station_id>` | SEMS+ Web token and `X-Signature` | `deviceDetailList`, `statusDetailList`, `snList`, `detailMap` |
| [`micro_inverter_all_status_issue_275.json`](./micro_inverter_all_status_issue_275.json) | `GET /web/sems/sems-plant/api/stations/device/all-status?stationId=<station_id>` | SEMS+ Web token and `X-Signature` | Issue-reported `MICRO_INVERTER` discovery shape with two `snList` entries and redacted `detailMap` values; not a raw API capture |
| `smart_meter_all_status.json` | `GET /web/sems/sems-plant/api/stations/device/all-status?stationId=<station_id>` | SEMS+ Web token and `X-Signature` | `INVERTER` plus `SMART_METER` device discovery |
| `telemetry.json` | `GET /web/sems/sems-plant/api/equipments/<sn>/telemetry?deviceType=INVERTER&pwId=<station_id>` | SEMS+ Web token and `X-Signature` | `sn`, `hTotal`, `Temperature`, `pAc`, `qAc`, `gridPF`, `Vac`, `Iac`, `Fac`, MPPT fields |
| [`telemetry_three_phase.json`](./telemetry_three_phase.json) | `GET /web/sems/sems-plant/api/equipments/<sn>/telemetry?deviceType=INVERTER&pwId=<station_id>` | SEMS+ Web token and `X-Signature` | Three-phase inverter (GW5000-DT, EU): `ac` group with `PHASE-A/B/C:Pac`, `PHASE-A/B/C:Vac`, `PHASE-A/B/C:Iac`, `Fac`, `PHASE-A/B/C:fac`; no plain `Vac`/`Iac` factors |
| `smart_meter_telemetry.json` | `GET /web/sems/sems-plant/api/equipments/<meter_sn>/telemetry?deviceType=SMART_METER&pwId=<station_id>` | SEMS+ Web token and `X-Signature` | `totalPac`, per-phase power, voltage, and current |
| `telecounting.json` | `GET /web/sems/sems-plant/api/equipments/<sn>/telecounting?deviceType=INVERTER&pwId=<station_id>` | SEMS+ Web token and `X-Signature` | `pAc`, `ratedPower`, `proPvStatsToday`, `proPvStatsWeek`, `proPvStatsMonth`, `proPvStatsYear`, `proPvStatsTotal` |
| `smart_meter_telecounting.json` | `GET /web/sems-plant/api/equipments/<meter_sn>/telecounting?deviceType=SMART_METER&pwId=<station_id>` | SEMS+ Web token and `X-Signature` | `proGridStats*` and `proPurchaseStats*` import counters |
| `smart_meter_related_devices.json` | `GET /web/sems-plant/api/equipments/<sn>/relatedDevices` for `INVERTER` and `SMART_METER` | SEMS+ Web token and `X-Signature` | Both responses return an empty `data` list |
| [`semsplus_hybrid/all_status.json`](./semsplus_hybrid/all_status.json) | `GET /web/sems-plant/api/stations/device/all-status?stationId=<station_id>` | SEMS+ Web token and `X-Signature` | `INVERTER`, `BATTERY_RACK`, and `DONGLE` groups; install `addTime` |
| [`semsplus_hybrid/station_flow.json`](./semsplus_hybrid/station_flow.json) | `GET /web/sems-plant/api/stations/flow?stationId=<station_id>` | SEMS+ Web token and `X-Signature` | Hybrid `pSystem`, `pAc`, `pBat`, `pGrid`, `pConsum`, `soc`, and flow directions |
| [`semsplus_hybrid/battery_system_telemetry.json`](./semsplus_hybrid/battery_system_telemetry.json) | `GET /web/sems-plant/api/equipments/<bat_sys_sn>/telemetry?deviceType=BAT_SYS&pwId=<station_id>` | SEMS+ Web token and `X-Signature` | BAT_SYS SOC/SOH, power, voltage, current, temperature, and current limits |
| [`semsplus_hybrid/direct_battery_racks_issue_319.json`](./semsplus_hybrid/direct_battery_racks_issue_319.json) | Diagnostics-derived normalized coordinator snapshot from [issue #319](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/319); not a direct HTTP response | N/A | One integrated cabinet and six direct `BATTERY_RACK` records, including online racks with missing telemetry and counters plus the reported unavailable-source sets |
| [`semsplus_hybrid/inverter_telemetry.json`](./semsplus_hybrid/inverter_telemetry.json) | `GET /web/sems-plant/api/equipments/<sn>/telemetry?deviceType=INVERTER&pwId=<station_id>` | SEMS+ Web token and `X-Signature` | Hybrid inverter AC/PV and MPPT factors |
| [`semsplus_hybrid/inverter_telecounting.json`](./semsplus_hybrid/inverter_telecounting.json) | `GET /web/sems-plant/api/equipments/<sn>/telecounting?deviceType=INVERTER&pwId=<station_id>` | SEMS+ Web token and `X-Signature` | PV, charge, and discharge counters |
| [`semsplus_hybrid/related_devices_storage_cabinet.json`](./semsplus_hybrid/related_devices_storage_cabinet.json) | `GET /web/sems-plant/api/equipments/<sn>/relatedDevices?deviceType=ENERGY_STORAGE_INTEGRATED_CABINET&pwId=<station_id>` | SEMS+ Web token and `X-Signature` | Related BAT_SYS device metadata |
| [`semsplus_hybrid/statistics_day.json`](./semsplus_hybrid/statistics_day.json) | `POST /web/sems-plant/api/stations/statistics` with local timestamp boundaries | SEMS+ Web token and `X-Signature` | Nested daily series plus flat energy summaries |
| [`semsplus_hybrid/statistics_year_2025.json`](./semsplus_hybrid/statistics_year_2025.json) | `POST /web/sems-plant/api/stations/statistics` with `dimension=year` | SEMS+ Web token and `X-Signature` | Real yearly series for lifetime aggregation |
| [`semsplus_hybrid/statistics_year_2026.json`](./semsplus_hybrid/statistics_year_2026.json) | `POST /web/sems-plant/api/stations/statistics` with `dimension=year` | SEMS+ Web token and `X-Signature` | Current-year series for lifetime aggregation |
| [`semsplus_hybrid/statistics_invalid_dimension.json`](./semsplus_hybrid/statistics_invalid_dimension.json) | `POST /web/sems-plant/api/stations/statistics` with `dimension=total` | SEMS+ Web token and `X-Signature` | Rejected `S0327` response; `total` is not supported |

The hybrid capture set and its observed units and device relationships are
documented in [`semsplus_hybrid/README.md`](./semsplus_hybrid/README.md).
The `direct_battery_racks_issue_319.json` file is separate `issue_report`
evidence derived from sanitized Home Assistant diagnostics, not an API
capture. It preserves the normalized device and availability shape needed to
regress direct battery-rack entity creation.
The separate [`station_flow_battery_directions.json`](./station_flow_battery_directions.json)
capture records the EU installation's reported flow signs in all four
battery/grid operating states. It keeps the 19:31 portal observation, 19:32
flow response, and the time-aligned 19:33 flow response with local sensor
readings separate.

## Endpoint without a response fixture

The integration has an optional request for
`POST /web/sems-plant/api/stations/production`, but the available sanitized
evidence contains the request and not its response. Do not treat its response
fields or currency mapping as verified until a real response is sanitized and
added as a fixture. Track the capture and validation in
[`TODO.md`](../TODO.md).

## `semsplus_hybrid` capture set

The sanitized files in [`semsplus_hybrid/`](./semsplus_hybrid/) are the
incorporated hybrid capture set. They cover the hybrid station's device
discovery, station flow, inverter telemetry and counters, related BAT_SYS
metadata, and station statistics. The capture-specific README documents the
synthetic month fixture and the observed units; duplicate top-level copies are
not maintained.

## Token types

The legacy monitor endpoint expects the token returned by the legacy
`/api/v3/Common/CrossLogin` login. The SEMS+ endpoints expect the token returned
by the SEMS+ Web `/web/sems/sems-user/api/v1/auth/cross-login` login. Web
requests also require an `X-Signature` header generated from the Web token and
the current timestamp.

The SEMS+ standard login and legacy login are not interchangeable with the
SEMS+ Web token. The legacy monitor response is included because it can return
HTTP 200 and success code `0` while providing no inverter data. The SEMS+ Web
endpoints provide the replacement station, device, telemetry, and energy
counter data.

## Browser capture

The SEMS+ Web UI was opened at:

```text
https://semsplus.goodwe.com/
```

After login, the UI navigated to the station detail view and returned a
successful Web login response. The response identifies the regional gateway:

```text
https://eu-gateway.semsportal.com/web/sems
```

The useful authenticated requests are:

| Purpose | Request |
| --- | --- |
| Station overview and power flow | `GET /web/sems/sems-plant/api/stations/flow?stationId=<station_id>` |
| Inverter discovery | `GET /web/sems/sems-plant/api/stations/device/all-status?stationId=<station_id>` |
| Inverter telemetry | `GET /web/sems/sems-plant/api/equipments/<sn>/telemetry?deviceType=INVERTER&pwId=<station_id>` |
| Energy counters | `GET /web/sems/sems-plant/api/equipments/<sn>/telecounting?deviceType=INVERTER&pwId=<station_id>` |
| Related storage devices | `GET /web/sems/sems-plant/api/equipments/<sn>/relatedDevices?sn=<sn>&deviceType=ENERGY_STORAGE_INTEGRATED_CABINET&pwId=<station_id>` |

The browser capture also loaded static JavaScript and CSS assets. Those files
are not useful API fixtures. Credentials, cookies, authorization headers,
signatures, and live tokens must not be stored in this directory.

The complete sanitized endpoint inventory is in
[`browser_api_endpoints.json`](./browser_api_endpoints.json). It includes
additional UI endpoints such as user information, alarm counts, station
listing, translations, and notification configuration. The endpoints required
for inverter migration remain device discovery, telemetry, telecounting, and
related-device discovery.

## Calls implemented by `SemsApi`

| Method | HTTP request | Token |
| --- | --- | --- |
| `getLoginToken` | `POST /api/v3/Common/CrossLogin` (legacy fallback) or `POST /web/sems/sems-user/api/v1/auth/cross-login` (SEMS+ login) | Legacy token or SEMS+ Web token, depending on the successful login |
| `getPowerStationIds` | `POST /web/sems/sems-plant/api/portal/stations/page` with `current` and `size` | SEMS+ Web token |
| `getData` | SEMS+ Web station flow, device discovery, telemetry, and telecounting requests | SEMS+ Web token |
| `getEnergyStorageIntegratedCabinets` | `GET /web/sems/sems-plant/api/equipments/<sn>/relatedDevices?sn=<sn>&deviceType=ENERGY_STORAGE_INTEGRATED_CABINET&pwId=<station_id>` | SEMS+ Web token |
| `getBatteryGeneralFunctions` | `POST /web/sems/sems-remote/api/v2/address/remote/getDeviceFunctionTabMenus` | SEMS+ Web token |
| `getTopTreeByCode`, `getAllDeviceFunctionTabs`, `getDeviceFunctionTabMenus` | `POST /web/sems/sems-remote/api/v2/address/remote/getTopTreeByCode`, `getAllDeviceFunctionTabs`, and `getDeviceFunctionTabMenus` | SEMS+ Web token |
| `getBatteryImmediateChargingStates` | `POST /web/sems/sems-remote/api/v1/address/remote/get-cache-device-function-parameters` | SEMS+ Web token |
| `setDeviceFunctionParameters` | `POST /web/sems/sems-remote/api/v1/address/remote/setDeviceFunctionParameters` | SEMS+ Web token |
| `change_status` | Discovered SEMS+ Web `setDeviceFunctionParameters` | SEMS+ Web token |

The `startImmediateCharging`, `stopImmediateCharging`,
`setImmediateChargingEndSoC`, and `setImmediateChargingChargingPower` methods
are convenience wrappers around `setDeviceFunctionParameters`. Their request
body selects the corresponding battery function address and value.

## Privacy

Do not add live API responses to this directory. Remove credentials, tokens,
station identifiers, serial numbers, trace IDs, and personal names before
adding or updating an example.

## EV charger (HCA wallbox) endpoints

Derived from the SEMS+ Web UI charger page. The integration was checked
against a live HCA charger (values and every control). [A redacted HAR report
in issue #182](https://github.com/TimSoethout/goodwe-sems-home-assistant/issues/182#issuecomment-4110082226)
contains response excerpts for `detail`, `getLastCharge`, equipment
information, and `getDevicesByType`; these are cataloged as `issue_report`,
not complete API captures. The issue samples do not cover the `all-status`,
telemetry, telecounting, `control-item-content-list`, or station-flow `pEvChar`
responses used by this integration. In particular, `getDevicesByType` is not
the `all-status` endpoint used for discovery. Tests still use hand-built
responses for those uncovered shapes. Chargers are discovered as `EV_CHARGER`
devices in `all-status`.

The `detail` and `getLastCharge` excerpts are exercised by
[`tests/test_ev_charger.py`](../tests/test_ev_charger.py); their reported
fields are not evidence for fields absent from the excerpts.

### Issue #182 response excerpts

| File | Issue-reported endpoint | Fields shown |
| --- | --- | --- |
| [`ev_charger_detail_issue_182.json`](./ev_charger_detail_issue_182.json) | `/web/sems/sems-remote/api/ev-charger/detail` | `chargeMode`, `chargePower`, `chargePowerSetted`, `status`, `workState`, `schedule*` |
| [`ev_charger_last_charge_issue_182.json`](./ev_charger_last_charge_issue_182.json) | `/web/sems/sems-plant/api/v1/chargePile/getLastCharge` | `chargeLog` values and a short `curveList` |
| [`ev_charger_equipment_information_issue_182.json`](./ev_charger_equipment_information_issue_182.json) | `/web/sems/sems-plant/api/equipments/<sn>/information?deviceType=EV_CHARGER` | Equipment information factors |
| [`ev_charger_device_list_issue_182.json`](./ev_charger_device_list_issue_182.json) | `/web/sems/sems-plant/api/web/device/station/getDevicesByType?deviceType=EV_CHARGER` | Device serial, name, type, status, and HEMS flag |

### Current integration requests

| Purpose | Request |
| --- | --- |
| Live values / counters | `GET /web/sems/sems-plant/api/equipments/<sn>/telemetry` and `.../telecounting` with `deviceType=EV_CHARGER&pwId=<station_id>` |
| Mode settings | `GET /web/sems/sems-remote/api/ev-charger/control-item-content-list/<sn>` (`productModel`, `chargeMode`, `chargeMaxPower`) |
| Charge state | `GET /web/sems/sems-plant/api/v1/chargePile/getLastCharge?chargeSn=<sn>&pwId=<station_id>`; `chargeLog.workStu`: 0 offline, 2 fault, 6 charging, 8/10 available, 9 maintenance; `chargeLog.status` = plug status |
| Current mode and settings | `POST /web/sems/sems-remote/api/ev-charger/detail` with `{sn, productModel}`: `chargeMode`, `chargeMaxPower`, `ratedMaxiChargePower`, `buyPwrLimit`, `ensureMinimumChargingPower`, `gridControlLimitSwitch`/`gridControlLimitValue`, `dynamicLoad`/`currentLimit`, `phaseSwitch`, `lockChargingPlug`, `chargedNow` (plug and charge) |
| Change a setting | `POST /web/sems/sems-remote/api/ev-charger/set-config` with `{sn, plantId, productModel, <field>: value}`; toggles are sent as 0/1; ranges come from the mode settings' `controlItemRanges` |
| Live charging power | `stations/flow` field `pEvChar` (kW, station total) |
| Last session | `getLastCharge` `chargeLog`: `currentChargeQuantity`, `greenElec`, `purElec` (kWh), `averCharP`, `maxCharP` (kW), `chargeTimeLength` (min), `chargeStartTime`, `chargeEndTime`, `chargeEndCauseDetail`, `mileage` |
| Start / stop | `POST /web/sems/sems-remote/api/ev-charger/startCharge` or `stopCharge` with `{sn, plantId, productModel, mode}` |
| Charge mode | `POST /web/sems/sems-remote/api/ev-charger/set-mode` with `{mode, sn, plantId, productModel}`; mode 0 fast (also sends `chargeMaxPower`, `chargePowerSetted`), 1 PV, 2 PV + battery |

Also present in the UI but not implemented: `set-scheduled` / `cancel-charge` (scheduled charging), RFID
`card/*`, and `chargePile/queryChargeLogList` (session history).
