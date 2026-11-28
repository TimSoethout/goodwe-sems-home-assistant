# GoodWe SEMS Integration

This context describes the solar and charging equipment monitored and controlled through a GoodWe SEMS account.

## Language

**Account**:
A SEMS identity that grants access to one or more stations and a shared authenticated session.
_Avoid_: User

**Station**:
A solar power installation represented in SEMS by one station identifier.
_Avoid_: Plant, power station

**Device**:
A station-owned piece of equipment reported by SEMS, such as an inverter, meter, battery, dongle, or charger.
_Avoid_: Entity

**Inverter**:
A device that converts or directs photovoltaic power and can expose inverter readings or generation controls.
_Avoid_: Dongle

**Inverter-like Device**:
A device category that is represented alongside inverters in station data, including an inverter or an energy-storage integrated cabinet.
_Avoid_: Inverter

**Smart Meter**:
A device that reports grid import, grid export, or other electrical measurements for the station.

**Power Flow**:
The station-wide balance of photovoltaic production, grid, load, battery, and EV charging power.
_Avoid_: HomeKit

**Battery Storage**:
The energy storage equipment attached to a station.
_Avoid_: Battery

**Battery Cabinet**:
An individual battery cabinet discovered within a storage system.
_Avoid_: Battery rack

**Battery Rack**:
A SEMS device type that represents a rack of batteries as separate station hardware.
_Avoid_: Battery cabinet

**Dongle**:
A data logger that connects station hardware to SEMS.
_Avoid_: Inverter

**EV Charger**:
A charging device for an electric vehicle, with separate readings and controls from inverter and battery equipment.
_Avoid_: Vehicle charger

**Telemetry**:
Live or sampled measurements reported for a device at a point in time.
_Avoid_: Counter

**Energy Counter**:
A cumulative or period-based quantity of energy, such as generation or grid import for a day or lifetime.
_Avoid_: Telemetry

**Visitor Account**:
A SEMS account granted monitoring access without a general expectation of remote-control permission.
_Avoid_: Read-only account

**Remote-control Permission**:
The separate authorization allowing an account to change inverter or charger operation.
_Avoid_: Authentication
