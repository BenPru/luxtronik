# Advanced Features

This page documents integration features that go beyond the basic entity tables in [README.md](README.md) — things that are easy to overlook, easy to misunderstand, or only relevant to specific hardware configurations.

## Integration Options

Beyond the initial setup, this integration has an **Options** flow: go to **Settings → Devices & Services → Luxtronik → Configure** to reach it. It lets you change, after setup and without removing/re-adding the integration:

- **External indoor temperature sensor** — replaces the heat pump's own room-thermostat reading (`Room Thermostat Temperature`) as the *current temperature* shown on the Heating climate entity, if you have a more accurate HA temperature sensor elsewhere in the house. If no room thermostat is connected to the heat pump, the climate card shows no current temperature at all unless you set this option. With the RBE room target option on, the sensor is still **only used for display** — it is not used to calculate the heating correction; the heat pump regulates on the RBE's own reading.
- **External power consumption sensor** — see [COP calculation](#cop-calculation-and-the-external-power-sensor) below.
- **Update interval** — how often the integration polls the heat pump for new data.
- **Set the room target in Home Assistant (RBE)** — only offered with a plain RBE room unit. See [Room target for a plain RBE](#room-target-for-a-plain-rbe).

## Actions

The integration adds two actions. You find them under **Developer Tools → Actions**, and in automations and scripts.

| Action | What it does |
|---|---|
| `luxtronik2.write` | Writes one raw controller parameter. See [Writing a parameter directly](#writing-a-parameter-directly-luxtronik2write) below. |
| `luxtronik2.recalculate_evu` | Rebuilds the EVU lockout windows of the Status sensor from its recorded history. It does not write to the heat pump. See [EVU / Grid-Lock Status](#evu--grid-lock-status); it is also offered as a **Device** action. |

### Writing a parameter directly (`luxtronik2.write`)

Use this for a setting the integration has no entity for. For everything else, use the entity: it knows the value's unit and range, and keeps you inside the limits this integration considers safe. This action does neither, so read the [Warning in the README](README.md#️-warning) first.

```yaml
action: luxtronik2.write
data:
  parameter: ID_Ba_Bw_akt
  value: Automatic
  device_id: <your heat pump device>
```

| Field | Required | Meaning |
|---|---|---|
| `parameter` | yes | The parameter's name as the [python-luxtronik](https://github.com/Bouni/python-luxtronik/blob/master/luxtronik/parameters.py) library knows it, e.g. `ID_Ba_Bw_akt` (hot water mode) or `ID_Einst_WK_akt` (heating curve offset). Only settings can be written: names starting with `ID_Einst_`, `ID_Ba_`, `ID_Soll_`, `ID_Sollwert_`, `ID_SU_` or `ID_RBE_`, and a few the integration itself writes. Anything else is refused. |
| `value` | yes | The value in the form the library uses: a number in the parameter's own unit (`-1.5` for a 0.5 K step offset, `45` for 45 °C), or the name of a choice for a selection parameter (`Automatic`, `Party`, `Off`, ...). |
| `device_id` | only with more than one heat pump | Which heat pump to write to. Any device of that heat pump works, its sub-devices included. |
| `config_entry_id` | no | Alternative to `device_id`: the heat pump's config entry. |

The write is confirmed the same way as an entity change (see [How Data Is Updated](README.md#5-how-data-is-updated)): if the controller rejects or changes the value, the action fails with an error that says so. On firmware V1.90.0 and V2.90.0 all writes are blocked (see [Known Limitations](README.md#6-known-limitations)).

## DHW Manual Frequency (Matching Compressor Power to Solar Surplus)

The **DHW Manual Frequency** Number entity (Config category, enabled by default, 0–120 Hz) forces the compressor to run at a fixed frequency while heating DHW, instead of letting the heat pump's own control logic choose it:
- **`0` = Automatic** — the heat pump picks the frequency itself (the normal/default behavior).
- **`20`–`120` Hz** — the compressor is forced to run at (approximately) that fixed frequency for the whole DHW heating cycle.

Only the **MSW brine inverters** (MSW1-4S, MSW2-6S, MSW2-9S, MSW3-12, MSW3-12S, MSW4-16) use this setting, so only those units get the entity. Other inverters, such as the LD9V, accept a value but their compressor control never reads it: an LD9V heats DHW at a fixed heating power instead ([#941](https://github.com/BenPru/luxtronik/issues/941)).

Because a modulating compressor draws roughly proportionally less power at a lower frequency, this can be used for solar self-consumption: setting a **lower** frequency than the heat pump would have chosen on its own draws less instantaneous power, but takes correspondingly **longer** to reach the DHW target temperature. That lets a DHW charge track a modest, steady solar surplus for a longer stretch of time instead of the heat pump defaulting to a short, higher-power burst that could exceed what your panels are producing and pull the difference from the grid.

Two things worth knowing before relying on this:
- **The actual frequency can land about 1 Hz below whatever you set.** This was confirmed empirically and discussed at length in [GitHub issue #674](https://github.com/BenPru/luxtronik/issues/674) — if you need to verify the real value, compare against the **Compressor frequency** sensor (formerly "Pump frequency") during a DHW run rather than trusting the setpoint alone.
- **Remember to set it back to `0` (Automatic)** once you no longer have a surplus to chase — leaving a low fixed frequency in place on a cloudy day will make DHW heating take unnecessarily long, or fail to comfortably keep up with demand.

## Heating Circuit Control Mode (Bypassing the Heating Curve)

The **Heating circuit control mode** select entity (`select.<prefix>_heating_control_circuit_mode`, disabled by default, Config category) lets you change *how* the heat pump decides its flow/return target temperature for heating, with three options:
- **Heating curve control - Controlled by outside temperature** (the normal/default mode): the heat pump calculates its own target from the heating curve parameters and current outdoor temperature — this is what the rest of this README assumes.
- **Manual set temperature**: ignores the heating curve and outdoor temperature entirely, and instead uses a fixed target you set yourself via the **Manual return target temperature** Number entity (also disabled by default, 20–70°C).
- **Analog in**: the target is driven by an external analog input wired to the controller — not further configurable from Home Assistant.

This exists specifically for setups **without a room thermostat** that want to run the heat pump at a fixed flow/return temperature and build their own control logic on top (e.g. adjusting the manual target based on an indoor sensor and available solar power), instead of relying on the built-in outside-temperature-based curve. See [GitHub issue #482](https://github.com/BenPru/luxtronik/issues/482) for the original request and discussion this was built from.

A few things worth knowing before using it:
- **The Manual return target temperature (Number) and the Return target temperature (Sensor) are two different parameters.** The Number entity is what you write; the Sensor is the heat pump's own *calculated* current target, and it only catches up once the heat pump re-evaluates internally on its next poll (default every 60s — see [Integration Options](#integration-options) to poll faster if you need quicker feedback while testing). Seeing the sensor lag behind right after a change, or right after switching modes, is expected, not a sync bug.
- **The heat pump still enforces its own configured maximum flow temperature** (set on the physical/installer panel) regardless of what you request through the Number entity — so this cannot push the system past whatever ceiling was configured during commissioning.
- Because this fully replaces the built-in heating-curve regulation, treat it like the heating-curve parameters elsewhere in this README: avoid changing it frequently or aggressively via automations, since heat pumps are slow-reacting systems.
- **The state values changed.** This entity used to report the raw digits `0` / `1` / `2`; it now reports `heating_curve_control` / `fixed_temperature` / `analog_in`, which is what the displayed names already said. An automation comparing the old digits, or calling `select.select_option` with one, needs updating.

## Room Thermostat (RBE) Type and What "Target Temperature" Means

The Heating and Cooling climate entities' **Target Temperature** field does not always mean "desired room temperature" — what it actually controls depends on which room control unit (if any) is connected, detected from firmware parameter `P0033` (and, for RBE units specifically, the RBE's own firmware version):

| Detected type | Heating Target Temperature | Cooling Target Temperature |
| :--- | :--- | :--- |
| None / RFV / RFV-K / RFV-DK / RBE older than firmware 2.0 | A **correction offset**, −5…+5 °C, added to the heating curve — the same value as the **Target Temperature Correction** Number entity. Not an absolute room temperature. With a plain RBE, the **Set the room target in Home Assistant (RBE)** option turns it into a room temperature instead — see [Room target for a plain RBE](#room-target-for-a-plain-rbe). | The **Minimal Outdoor Temperature** threshold that must be exceeded before cooling is allowed to run at all — an outdoor-air value, not a room or water temperature. |
| RBE firmware 2.0+ ("RBE Plus"), or a directly reported "Smart" room unit | An actual **absolute desired room temperature**, read from and written to the room control unit itself. | Same absolute room-temperature parameter as Heating above — heating and cooling share one target, since both are driven by the same physical room unit. |

In other words: with an older/no room control unit, moving the Heating climate card's target temperature is really nudging the *heating curve* up or down by a few degrees (exactly like the **Target Temperature Correction** Number entity, because it's the same parameter), and the Cooling card's target temperature is really setting the *outdoor temperature* cooling waits for, not a room or flow temperature. Only a newer RBE ("RBE Plus", firmware ≥ 2.0) or a "Smart" room unit turns these into genuine room-temperature setpoints.

The **Room thermostat type** diagnostic sensor on the Heating device shows which type your system has been detected as: `None`, `RFV`, `RFV-K`, `RFV-DK`, `RBE`, `RBE Plus` or `Smart`. The **Room Thermostat Temperature** and **Room Thermostat Target** sensors (and the **Room temperature impact factor** setting) only exist when a room thermostat is connected.

### Room target for a plain RBE

With a plain RBE (not RBE Plus), the room target is the dial on the RBE itself and cannot be written. The **Set the room target in Home Assistant (RBE)** option (off by default) turns the Heating climate target into a room temperature anyway:

- The heat pump already shifts its heating curve by *room temperature impact factor × (RBE target − room)*. The integration adds *factor × (your target − RBE target)* through the **Target Temperature Correction** (P0001). Together the heat pump behaves as if the RBE dial were set to your target. (Here the factor is the impact factor as a fraction: 170 % = 1.7.)
- **The room temperature that counts is the RBE's own reading.** The heat pump measures the room with the RBE and applies the room correction itself. If you selected an **External indoor temperature sensor** in the options, it is only shown as the current temperature on the climate card; it is **not** used by this feature and does not affect the heating. Place the RBE in the room you want to control.
- P0001 only changes when your target, the RBE dial or the impact factor changes. There is no control loop on the room temperature, and if Home Assistant is down the last correction stays correct.
- Changing the **Target Temperature Correction** yourself (display, number entity, automation) moves the climate target accordingly.
- The attributes `room_target_rbe`, `correction` and `effective_room_target` show what the heat pump actually aims for; P0001 is written in 0.5 K steps, so the effective target can be up to 0.25 K ÷ factor off.

Limitations:

1. **Range:** P0001 is limited to ±5 K, so the target can be at most 5 K ÷ factor away from the RBE dial (±2.5 K at 200 %). Keep the dial near the temperatures you use.
2. **The RBE's own setback schedule is overridden:** when the dial target changes, Home Assistant rewrites P0001 to keep your target. Schedule a night setback in Home Assistant instead.
3. **Room far above the dial:** the controller limits its own room correction to about −2.1 K, but P0001 is added outside that limit. When the room is more than about 2.1 K ÷ factor above the RBE dial (1.2 K at 170 %), the curve is lowered less than a real RBE set to your target would.
4. **Proportional control only:** as with a native RBE, the room settles where the curve plus the room correction matches the heat loss, which can be slightly off the target if the heating curve is badly set.
5. **No room influence:** with the impact factor at 0 % the option cannot work; the climate entity then offers no target temperature.
6. **An external indoor sensor is display-only:** the regulation always follows the RBE's own room reading. The external indoor temperature sensor from the options changes only the current temperature shown on the card, never the correction written to the heat pump.

## COP Calculation and the External Power Sensor

The **Heating COP** and **DHW COP** sensors show an instantaneous coefficient of performance: current heat output divided by current power consumption. They only report a value while the heat pump is actively serving that circuit — otherwise they go `unavailable`, rather than show a stale or misleading ratio.

By default the power consumption figure (the denominator) comes from the heat pump's own reading, which is not always accurate. In **Integration Options** you can point the *external power consumption sensor* setting at a separate Home Assistant power sensor (e.g. a smart plug or clamp meter monitoring the outdoor unit) instead. Two things this does **not** do:
- It does not change what the regular "Current Power Consumption" sensor displays — only the COP calculation's denominator.
- It does not affect the heat output (numerator) side of the calculation, which always comes from the heat pump itself.

### SCOP and 30-day COP

Averaging the instantaneous COP over time does **not** give you a seasonal COP: the heat pump draws the most power exactly when its COP is lowest (cold days, high flow temperature), so a plain average comes out too high. A true SCOP is total heat delivered divided by total electricity consumed. The integration provides that as six sensors:

| Sensor | Device | Window |
|---|---|---|
| **SCOP** | Heating, Domestic water, Heat pump (both together) | rolling last 365 days |
| **COP 30 days** | Heating, Domestic water, Heat pump (both together) | rolling last 30 days |

They are computed from Home Assistant's long-term statistics of the heat pump's own energy counters (*Heat amount heating* / *DHW heat amount* for heat, *Heat energy input* / *DHW energy input* for electricity), refreshed once an hour. After a Home Assistant restart they show `unknown` for about a minute: the first refresh waits until the startup rush on the database is over. Things to know:

- **They need the recorder** and the counter sensors enabled and recorded, which is the default. Renaming those entities is fine. On a heating-only unit the heating pair is enough. If a counter a sensor needs is disabled, that sensor shows `unknown` and its `disabled_counters` attribute lists the counter's entity ID; enable it again to get the figure back. The heating sensors need the heating pair; the DHW and whole-unit sensors need all four counters.
- **They need history.** A value appears once there are 7 days (30-day sensor) or 30 days (SCOP) of usable data. Until then the sensor shows `unknown`. The `coverage_days` attribute always shows how many days the figure actually rests on, so on a young installation "SCOP" may cover fewer than 365 days.
- **They start when the electricity counters start.** On most controllers the energy input counters only began counting at a firmware update, years after the heat counters, so dividing the lifetime totals is meaningless. These sensors only use the period in which both counters run.
- **Counter glitches are skipped.** A counter that briefly drops to zero can show up in the statistics as a negative hour and a matching positive one (in older statistics, recorded before these counters became `total`, as its whole lifetime value consumed in one hour); such hours are left out for all counters.
- **External power sensor:** if you configured one (see above), its energy is used as the electricity figure. A power sensor (W/kW) and an energy meter (kWh) both work, as long as it has long-term statistics (a `state_class`). It measures the whole unit, so its energy is split over heating and DHW in proportion to the heat pump's own electricity counters for the same window; pool and cooling consumption are kept out of the split. The `electricity_source` attribute shows `external` or `controller`. Without long-term statistics on that sensor, the heat pump's own counters are used and a warning is logged once.
- **Not available** on series 1 controllers (they have no electricity counters), on twin-compressor units (the heat counters cover only one compressor), and for cooling (there is no heat counter for cooling).

## EVU / Grid-Lock Status

Many installations (mainly in Germany/Austria) let the electricity utility (EVU, *Energieversorgungsunternehmen*) force the compressor into a lockout for a period, in exchange for a cheaper tariff. When this happens, the **Status** sensor's text briefly shows a cryptic-looking suffix, e.g. `EVU until 42 min` while a lockout is active, or `EVU in 15 min` when one is about to start within the next 30 minutes. This is expected behavior, not a fault.

The integration learns these lockout windows by observing the heat pump's own operating-mode transitions over time (it does not read a pre-configured EVU schedule from the controller). The learned schedule and transition context survive Home Assistant restarts and integration reloads. The Status sensor exposes extra attributes: first/second daily start and end time, which days of the week a lockout has been observed on, and minutes until the next event. Once both daily windows are known, a new lockout updates the window whose start time is closest, so a day on which one window was missed (for example while Home Assistant was offline) leaves the other window as it was.

To replace incorrect or outdated EVU attributes, select the heat pump in an automation's **Device** action and choose **Recalculate EVU schedule from the last seven days**. This replays the Status sensor's recorded state changes in Home Assistant's local time zone, replacing the learned weekdays and the first two daily time windows with their latest observed times. It does not write anything to the heat pump.

The same action is available under **Developer Tools → Actions**:

```yaml
action: luxtronik2.recalculate_evu
target:
  entity_id: sensor.luxtronik2_status
```

Use your actual Status entity ID, which may have a different prefix or have been renamed. Recorder must be enabled and must include this sensor; only history retained within the last seven days can be used. Empty or entirely unavailable history raises an error and leaves the existing schedule unchanged. Valid history without EVU events clears the old schedule. Transitions across `unknown`/`unavailable` gaps are not inferred. The times are observations, limited by the polling interval, not exact switching times supplied by the utility. Different schedules on individual weekdays are represented by the same two time windows, as before.

**Smart Grid Status** is a related but separate sensor: it only reports a value while *Smart Grid mode* (see [Smart Grid & Power Limitation](#smart-grid--power-limitation) below) is set to something other than `Off`, and derives an SG-ready state from the heat pump's two EVU input signals. **Which state a given pair of signals means depends on the selected mode** — the controller keeps a separate state table for `+/-`, `SG 1.0` and `SG 1.1`, so for example both contacts closed is `Increased operation` under `+/-`, a `Start command` under `SG 1.0`, and `Power limitation` under `SG 1.1`.

The **EVU** and **EVU2** binary sensors show the raw utility contacts. The labels of the first depend on *Smart Grid mode*:

| Smart Grid mode | Sensor | `on` | `off` |
|---|---|---|---|
| `Off` | **EVU** | Released | Locked |
| anything else | **EVU1** (SG1) | Closed | Open |
| any | **EVU2** (SG2) | Closed | Open |

With Smart Grid on, one contact alone doesn't say whether the heat pump is locked, so look at Smart Grid Status for that. The entity ID (`binary_sensor.<prefix>_evu_unlocked`) and the `on`/`off` values used in automations are the same in both cases. After turning Smart Grid on or off, reload the integration: until then the sensor keeps its old labels, which can be wrong (for example "Released" while the contact now means a lock).

### EVU2 input (manual): MSW2-9S only

The **MSW2-9S** does not report its second SG contact (SG2) to the integration. The heat pump itself reacts to the contact normally, but the register the integration reads stays at 0 whatever SG2 does. Without help, the Smart Grid Status therefore always assumes SG2 is open and shows the wrong state whenever it is closed.

On this model, while **Smart Grid mode** is not `Off`, the integration adds an **EVU2 input (manual)** switch (config category, on the heat pump device). You tell the integration through it whether SG2 is closed:

- **On:** SG2 closed
- **Off:** SG2 open

Nothing is written to the heat pump. The switch only feeds the Smart Grid Status sensor and the **EVU2** binary sensor, which shows the same value so the two always agree. SG1 is read from the controller as before.

Like the Smart Grid offset numbers, the switch only exists while Smart Grid is on:

- **Smart Grid turned on after setup:** the switch appears after the integration is reloaded (*Settings → Devices & services → Luxtronik → Reload*) or Home Assistant restarts.
- **Smart Grid turned off:** the switch stops having an effect straight away, and the **EVU2** binary sensor goes back to the controller's reading. After the next reload the switch shows as no longer provided.
- **Smart Grid turned back on:** the switch returns with its old setting, as long as Home Assistant still remembers it. Home Assistant drops remembered states about a week after the entity was removed, once it has restarted since. After that the switch starts at off.

If you disable the switch, SG2 counts as open once Home Assistant has reloaded the integration, which it does about 30 seconds after you disable it.

**How to set it up**

1. Make sure Smart Grid mode is not `Off`, and find **EVU2 input (manual)** on the heat pump device. If it is missing, reload the integration.
2. Choose the case that matches your wiring:
   - **SG2 wired permanently closed** (a common way to get normal or increased operation without an energy manager): turn the switch on once. It keeps its setting across restarts.
   - **SG2 switched by a relay, energy manager or PV controller:** if Home Assistant knows that device's state, let an automation copy it onto the switch (example below). If Home Assistant cannot see the SG2 state, the integration cannot know it either, and the Smart Grid Status will be wrong while SG2 is closed.
3. Compare the **Smart Grid Status** with the operating state the controller display shows. If they disagree, check that the switch matches the actual SG2 contact.

<details>
<summary>⚙️ Example: copy an SG2 relay's state onto the switch</summary>

Replace `switch.sg2_relay` with the entity that drives your SG2 contact, and `switch.luxtronik_evu2_manual` with the switch's entity id. Newer installs include the heat pump's serial number in it, for example `switch.luxtronik_<serial>_evu2_manual`. The other two triggers re-sync in case the relay changed while the switch was not running: the start trigger after a normal restart, the `unavailable` one after a reload of the integration or a slow or retried setup. An unavailable relay changes nothing.

```yaml
alias: "Luxtronik: follow the SG2 relay"
triggers:
  - trigger: state
    entity_id: switch.sg2_relay
  - trigger: homeassistant
    event: start
  - trigger: state
    entity_id: switch.luxtronik_evu2_manual
    from: unavailable
actions:
  - choose:
      - conditions:
          - condition: state
            entity_id: switch.sg2_relay
            state: "on"
        sequence:
          - action: switch.turn_on
            target:
              entity_id: switch.luxtronik_evu2_manual
      - conditions:
          - condition: state
            entity_id: switch.sg2_relay
            state: "off"
        sequence:
          - action: switch.turn_off
            target:
              entity_id: switch.luxtronik_evu2_manual
mode: restart
```

</details>

If you own another model whose Smart Grid Status never shows SG2 closed, please [open an issue](REPORTING_ISSUES.md) with a diagnostics download taken while SG2 is closed. The switch is added per model, only after an owner confirms the model is affected.

## Domestic Water Status During Thermal Disinfection

The heat pump controller briefly reports `no_request` while switching from normal domestic-water heating into a thermal disinfection run, even though the hot water circulating pump (BUP) keeps running. To keep energy accounting (for example a utility meter split by operating mode) from attributing that gap to idle time, the **Status** sensor keeps reporting `domestic_water` for up to 5 minutes after a genuine domestic-water state, for as long as the hot water circulating pump (BUP) is still running.

Two limits are deliberate: the hold never *starts* a `domestic_water` state on its own — the pump running by itself is not enough, a real domestic-water state must have preceded it — and it never overrides a genuine switch to heating or cooling. It also ends as soon as the pump stops, so in practice it lasts only the couple of minutes the transition actually takes; the 5-minute cap is a backstop against an installation whose hot water circulating pump runs continuously.

A visible side effect: for up to 5 minutes after *any* domestic-water cycle ends, not just before a disinfection run, the Status sensor lingers on `domestic_water` while the pump is still circulating.

## Circulation Pump Control

The controller has no "circulation pump on" command; it runs the circulation pump (ZIP) from its own **timer schedule**, cycling it on and off inside each programmed window. The integration exposes that schedule and the cycle times on the *Hot water circulation* device (under the DHW device), so on-demand or presence-based circulation is a matter of rewriting the schedule from an automation. The entities, and what each value means, are described in [Timer Schedules: Circulation Pump](TIMER_SCHEDULES.md#circulation-pump-timer-schedule-release-times). The **Pump** binary sensor on that device shows whether the pump is actually running.

They only exist while the controller's *Warmwasser 2* setting is **ZIP**. If yours is set to BLP, the output charges the hot water tank and there is no circulation function to control.

> **⚠️ Do not write parameter 85 (`ID_Einst_BWZIP_akt`) to switch the pump.** It is the *Warmwasser 2* setting itself: it changes what the output *is* (circulation pump or tank charging pump), not whether it runs. Earlier advice in [#310](https://github.com/BenPru/luxtronik/issues/310) used it as an on/off switch. It looked like one because on BLP the output runs only while hot water is being heated (and 30 seconds after), which is also why the pump "still turned itself on" for long stretches.

### Presence- or demand-based circulation

Keep your normal schedule in a **Text helper** (for example `input_text.circulation_normal_schedule` holding `06:00-08:00/17:00-22:00`), clear the circulation schedule while the pump is not wanted, and write the helper back when it is. Restoring from the helper rather than from the schedule's own previous state means a re-triggered automation can never "restore" a temporary value.

The examples assume the *Whole week* program; with another shape, target that shape's entity. Entity IDs start with your integration's sensor prefix — `luxtronik_<serial>` on a new install — so copy the real ID from the entity's settings into the `schedule` variable.

```yaml
alias: Circulation follows presence
mode: restart
triggers:
  - trigger: state
    entity_id: zone.home
variables:
  schedule: text.luxtronik_<serial>_timer_circulation_schedule_week
actions:
  - action: text.set_value
    target:
      entity_id: "{{ schedule }}"
    data:
      value: >-
        {{ states('input_text.circulation_normal_schedule')
           if states('zone.home') | int(0) > 0 else '' }}
```

For a one-off run (a bathroom motion sensor, a button), release the pump all day, wait, and put the normal schedule back. With `mode: restart` a new trigger simply extends the run:

```yaml
alias: Run circulation pump now
mode: restart
sequence:
  - variables:
      schedule: text.luxtronik_<serial>_timer_circulation_schedule_week
  - action: text.set_value
    target:
      entity_id: "{{ schedule }}"
    data:
      value: "00:00-23:59"
  - delay: "00:05:00"
  - action: text.set_value
    target:
      entity_id: "{{ schedule }}"
    data:
      value: "{{ states('input_text.circulation_normal_schedule') }}"
```

Two things to keep in mind:

- **The pump still cycles inside the window.** At the factory 5/5 *Taktzeiten* it may be in its pause when you release it. Set **Circulation pump pause per cycle** to `0` once if you want it to run continuously whenever it is released.
- **Each schedule change is a controller write**, followed by a read-back to confirm it. Switch on presence or on demand, not every minute.

Older posts in #310 do the same with `luxtronik2.write` on the raw `ID_Einst_SuZIPWo_zeit_*` registers (seconds since midnight). That still works, but the schedule entities take `HH:MM` and validate the windows for you.

### Alternatives outside this integration

- **Luxtronik SHI (Modbus).** The community integration [Luxtronik SHI (Modbus)](https://github.com/Bankaifan/ha-luxtronik-shi) offers buttons to start and end a circulation run (firmware V3.92.0 or later; not accepted while the DHW mode is *Off* or *Holidays*). A run uses the run and pause times set on the controller, and ending it doesn't stop the pump while the controller's own schedule asks for circulation. Running it side by side with this integration hasn't been tested. If you try it, use SHI only for the circulation buttons and disable its other writing entities (#867).<br>
  **Note:** The Luxtronik SHI (Modbus) integration is not maintained or supported by us. Please ask any questions about it directly to [its author](https://github.com/Bankaifan/ha-luxtronik-shi/issues/new/choose).

- **Modbus (SHI interface).** Recent firmware also offers a Modbus TCP interface, and two owners on V3.92.1 report that holding register `10070` switches the circulation pump directly, using Home Assistant's own [Modbus integration](https://www.home-assistant.io/integrations/modbus/). Without `verify:` the pump was reported to stop again after about 10 minutes. This integration does not use the Modbus interface; that may change once the underlying [python-luxtronik](https://github.com/Bouni/python-luxtronik) library supports it.

  ```yaml
  modbus:
    - name: heatpump_modbus
      type: tcp
      host: 192.168.1.10  # your heat pump
      port: 502
      switches:
        - name: "Circulation pump"
          address: 10070
          verify:
  ```

- **A smart plug** in the pump's supply, switched by Home Assistant. Leave the controller's schedule released all day so the plug alone decides.

## Firmware Update Entity

The **Firmware** update entity checks Alpha Innotec's public download portal (once per hour) for a newer firmware build than the one currently installed, comparing versions semantically. If a newer version exists, its release notes panel shows: a link to the manufacturer's firmware page for your specific model, a direct download link, localized (German/English) update instructions, and the raw change log fetched from the portal.

This entity is informational only — applying a firmware update is a manual, out-of-band process on the physical controller (typically via USB); the integration does not push or install firmware itself.

Because many entities in this integration are only created when the connected hardware reports the corresponding feature as present, *or* when the firmware version meets that entity's minimum requirement, a firmware update can unlock previously-missing sensors and controls without any changes on the Home Assistant side. If an entity documented in README or here doesn't show up on your system, check whether a newer firmware version is available before assuming it isn't supported.

## Diagnostics Download

Home Assistant's built-in **Download diagnostics** action (from the integration's device page, or Settings → Devices & Services → Luxtronik → the "..." menu) produces a redacted dump containing:
- every currently-known `parameter`, `calculation`, and `visibility` value read from the heat pump (name + raw value),
- device info,
- a partially-masked MAC address (only the vendor prefix is kept),
- a `heatpump_id` standing in for your serial number (see below),
- the integration's own **recent log records** (see below).

This is the most useful thing to attach to a bug report or support request, since it captures the exact raw values the integration saw at that moment, without needing you to manually list them.

### Passwords, network settings and MAC address

These registers are blanked (`**REDACTED**`), so the dump keeps their names but not their values:

- **Controller passwords:** the web server password (parameters 755–760, one digit each), parameter 106 `ID_Timer_Password` and parameter 107 `ID_Einst_Zugangscode` (the access code).
- **Network settings:** parameters 750–753 (IP address, netmask, broadcast, gateway), 1127/1128 (primary and secondary DNS server), 766–771 (the IP addresses of follower controllers in a parallel setup) and 861 (the remote-maintenance server), and calculations 91–94, which report the IP address, netmask, broadcast and gateway again.
- **Other identifiers:** the second and third serial number (parameters 1026/1027 and 1054/1055; their index parts 1028 and 1056 stay readable, like 876) and parameter 1064 `ID_Einst_SmartHomeID`.

The MAC address keeps only its vendor prefix wherever the integration knows it, from its own lookup or from discovery: in `data.mac`, in the discovery record of a DHCP-discovered heat pump (where Home Assistant stores it without colons) and in the log records.

**Added by Home Assistant, not redacted:** the downloaded file wraps the integration's data in sections Home Assistant itself adds: `home_assistant` (version, installation type, operating system, timezone), `custom_components` (every custom integration you have installed, with its version), `integration_manifest`, `setup_times` and `issues`. The integration has no control over these. If you'd rather not share them, delete those sections before attaching the file; the integration's own data is under `data`.

### Serial number and `heatpump_id`

Your heat pump's serial number is not included. It is replaced by `heatpump_id`, a short hash of it, and the places it would otherwise appear are handled two ways:

- **Blanked** where the field holds nothing else: `unique_id`, the device `serial_number` and `identifiers`, and parameters 874/875. (Parameter 876 `ID_WP_SerienNummer_INDEX` is not part of the serial and stays readable.)
- **Swapped for `heatpump_id`** where the serial is embedded in a longer string: your `ha_sensor_prefix` (`luxtronik_<serial>` becomes `luxtronik_<heatpump_id>`), the config entry title, and any entity ids quoted in the embedded log records. This keeps those strings cross-referenceable — a log line about `select.luxtronik_<heatpump_id>_mode` is still recognisably about the same entity.

The same substitution runs over the whole download for your host/IP, so it is also removed from places that are easy to overlook: the entry title, the discovery record of a DHCP-discovered heat pump, and the log records. The controller's own copies of its IP address (parameter 750, calculation 91) are blanked outright, as listed above.

Your own Device Information page still shows the real serial; only the downloadable file is affected.

`heatpump_id` exists so dumps stay useful without the serial: the same unit always produces the same id, so several dumps can be recognised as coming from one heat pump, and two config entries can be told apart — which is what most register-level analysis depends on.

It is `sha256(unique_id)` truncated to 10 hex characters, where `unique_id` is the serial lowercased with `-` replaced by `_` — serial `330123-0145` hashes as the string `330123_0145`. That exact spelling matters if you want to re-key an older dump (one produced before this change, which still carries the serial) so it matches a newer one.

It is a pseudonym, not a secret. A serial is a six-digit date plus a short index, which is a small enough space that someone determined could enumerate it against the hash. This keeps the plate-readable number out of a file you attach to a public issue; it is not a cryptographic guarantee, and you should not treat it as one.

### Log records in diagnostics

The diagnostics dump also embeds the last ~1000 log lines this integration itself has logged (`log_records`), so you don't need to separately enable debug logging, reproduce, and download a system log file just to attach it to a bug report — one diagnostics download covers both.

This works by keeping an in-memory ring buffer attached directly to the integration's logger (see [log_capture.py](custom_components/luxtronik2/log_capture.py)), populated from the moment Home Assistant loads the integration. A few things worth knowing:
- It only ever contains what your logging configuration already let through. If you haven't enabled debug logging for this integration, the buffer mostly contains warnings/errors, not the detailed `LOGGER.debug(...)` trace most bug reports actually need — **enable debug logging, reproduce the issue, then download diagnostics**, in that order.
- Because a restart re-loads the integration (and the buffer) from scratch, this also captures **startup-time** problems, as long as debug logging was already enabled *before* the restart that reproduces them.
- The configured host/IP is scrubbed from log lines before being included (replaced with `**REDACTED_HOST**`), the same way the rest of the diagnostics payload is redacted. This is a best-effort, targeted substitution — not full log redaction — so still skim the download before posting it publicly if you're unsure.

## Away / Holiday Scheduling

Heating and DHW each have a pair of **Date** entities (Away/Holiday Start Date and End Date), settable independently for each circuit. The underlying firmware parameter names are symmetric — `Fstd` (*Ferien-Start-Datum*, holiday start date) and `Frkd` (*Ferien-Rückkehr-Datum*, holiday return date) — which means this isn't just an end-date safety net: you can set a **future** start date and the heat pump will switch itself into Holiday mode on that date and automatically switch back to Automatic on the return date, with no manual mode change needed on either end. This lets you pre-schedule an entire vacation period in advance.

This is in addition to the *Mode* select/water heater entities documented in README, which switch straight to Holiday mode immediately. Because heating and DHW have separate date pairs, you can schedule DHW's holiday period (e.g. while away) without also disabling space heating, or vice versa.

> **ℹ️ Note:** The exact interaction between an in-progress manual mode change and a still-pending scheduled date hasn't been verified against a physical unit; if you rely on this for unattended scheduling, check the *Mode* entity's actual state once the start date arrives.

## Second Heat Generator (Backup Electric Heater)

Two config entities (disabled by default, category *Configuration*) control when the secondary/backup heat generator — typically an electric immersion heater — is allowed to assist the heat pump:
- **Release Second Heat Generator**: the outdoor temperature (range −20…20 °C) below which the backup heater is allowed to engage.
- **Release Time Second Heat Generator**: how long (20–120 minutes) the heat pump must be unable to keep up before the backup heater is allowed to kick in.

The controller does not reliably report whether a second heat generator is fitted, so both entities exist on every unit; the **Additional Heat Generator** running-state binary sensor is enabled. Setting the temperature threshold too high, or the delay too short, causes the backup heater to engage more often than necessary, increasing electricity cost; setting them too conservatively risks insufficient heat output during cold snaps.

## Pump Venting

The controller has a venting program that runs a pump in on/off cycles to push trapped air out of its circuit — the same program as the venting menu on the controller display, typically used after filling or topping up the system. It is driven by three kinds of entities, all in the Config category of the Heating device:

- **Venting HUP** / **Venting ZUP** switches select which pump the program runs: the heating circulating pump (HUP) or the additional circulating pump (ZUP). *Venting ZUP* is **disabled by default**, because the controller does not report whether a ZUP is fitted — enable it from the entity registry if yours has one.
- **Venting runtime** (number, 1–6 h, **disabled by default**) sets how long the program runs.
- **Venting active** starts and stops the program.

To vent a pump: set *Venting runtime*, turn on the pump's switch, then turn on *Venting active*. Units differ in how they handle the gap between the last two steps:

- On some units the selection stays on by itself, and the selected pump may already start running before *Venting active* is on. The controller may not respond for a short while after each write, so if turning on *Venting active* doesn't take effect, wait about half a minute and try again.
- On at least one unit the selection was dropped when *Venting active* didn't follow within a few seconds. If the pump switch has flipped back off before you got there, repeat both steps more quickly.

While the program runs, **Heating circulating pump (HUP)** or **Additional circulating pump (ZUP)** shows the pump turning on and off — short pauses are part of the cycle, not a fault. Turn *Venting active* off to stop early.

The controller's menu also lists other pumps (BUP, ZIP, the brine/fan pump, mixer circuits). They are not exposed yet: which parameter selects which pump has only been confirmed on hardware for the HUP and ZUP ([#802](https://github.com/BenPru/luxtronik/discussions/802)).

## Defrost (De-icing)

Air-source heat pumps periodically defrost their outdoor unit by briefly reversing the refrigerant cycle. Two binary sensors reflect this: **Defrost Valve** (the reversing valve is open) and **Defrost end / brine pressure / flow OK** (the defrost cycle completed with acceptable flow). Seeing these toggle, or the heat pump's Status sensor briefly showing "Defrost", is normal periodic behavior on air/water systems — not a fault — and typically lasts a few minutes. Brine/water and water/water heat pumps don't defrost: most of them have no **Defrost Valve** sensor, and on them **Defrost end / brine pressure / flow OK** shows whether the brine pressure or flow is sufficient.

On series-3 (firmware V3.x) air inverters, **Defrost demand** shows how close the next defrost is, as the controller's web interface does: 0 % right after a defrost, rising to 100 % when the next one is due. It is computed from the controller's countdown to the next defrost, which starts at 3 hours on these units; its *Remaining time* attribute shows that countdown as h:mm. On every unit, the raw countdown in seconds is also the `Abtauen in ID_WEB_Time_AbtIn` attribute of the **Status time** sensor (hidden by default). These units also get a **Last defrost** timestamp sensor. If Defrost demand doesn't match your web interface, please report it in [#882](https://github.com/BenPru/luxtronik/issues/882).

## Solar Thermal Collector

If your system has an integrated **solar thermal collector** feeding the DHW tank (not to be confused with solar PV / electricity generation, which this integration doesn't monitor directly), several entities appear under the DHW device once the heat pump reports solar - its solar flag, solar operating hours, or a live solar buffer temperature:
- **Solar Collector** / **Solar Buffer** temperature sensors,
- **Solar Pump** running-state binary sensor and its operating-hours counter,
- Configuration numbers for the solar pump's on/off temperature-difference thresholds (collector vs. tank) and the maximum collector temperature.

## PV Mode Selector

The **PV Mode** select entity (disabled by default) controls how the heat pump reacts to a PV (solar electricity) surplus signal, with options `Automatic`, `PV Off`, `Pool Off`, `Pool Party`, and `Pool Holidays`. This is separate from the Heating/DHW *Mode* selects already documented in README, and separate from the Solar Thermal Collector entities above — it specifically governs pool behavior tied to a PV surplus input, not the heat pump's general operating mode.

## External Energy Source

If another heat source (such as a wood stove with a buffer tank) is connected to the controller's external energy source sensor input (TEE), the Heating device gets an **External energy source temperature** sensor. It shows the controller's *Externe Energ.Quelle* reading.

The sensor is only created when a temperature sensor is connected: without one the controller reports a constant 0 °C or 5 °C. If you connect it later, reload the integration to make the entity appear.

## Smart Grid & Power Limitation

- **Smart Grid mode** (select, config category): picks the SG-ready variant, mirroring the controller's own *Service → Einstellungen → System Einstellung → Smart Grid* menu — `Off` (Nein), `+/-`, `SG 1.0` or `SG 1.1`. With anything but `Off`, the **Smart Grid Status** sensor (see [EVU / Grid-Lock Status](#evu--grid-lock-status)) becomes available.

  The three on-modes are *not* interchangeable: each has its own state table, and `SG 1.1` in particular turns both contacts closed into a power limitation, which on a heat pump without a speed-controlled compressor can shut the unit down. Only change this if you know which variant your installation is wired for.

  On an **MSW2-9S**, also see [EVU2 input (manual)](#evu2-input-manual-msw2-9s-only): that model does not report the SG2 contact, so you have to tell the integration its state.

  This replaces the older *Smart Grid* switch entity (`switch.<prefix>_smartgrid`), which could only express on/off: toggling it off and on rewrote the mode to `+/-` and silently changed the setting on controllers running `SG 1.0` or `SG 1.1`.
- **Smart Grid heating reduction** / **Smart Grid heating increase** / **Smart Grid hot water increase** (numbers, config category): the setpoint offsets the controller applies in the SG operating states — the heating setpoint is lowered by the reduction in state 2 and raised by the increase in state 4, where the DHW setpoint is raised too. Which contacts produce those states depends on the mode: under `+/-` state 2 is both contacts open and state 4 is both closed, while `SG 1.0` and `SG 1.1` read both-open as normal operation and have no reduced state at all (`SG 1.1` has no state 4 either). Ranges follow the controller's own limits: −0.5 to −25 K, 0.5 to 5 K and 0.5 to 10 K respectively, all in 0.5 K steps, defaulting to −2 / +2 / +2 K.
  These three exist **only while Smart Grid mode above is not `Off`** — the controller hides them in its own service menu otherwise. Turning Smart Grid on makes them appear after the integration is reloaded (Settings → Devices & Services → Luxtronik → Reload) or Home Assistant restarts, not immediately. They are also absent on controllers whose firmware does not report these registers at all, and on V4.x controllers, which report them but never apply them.
- **Power limitation** / **Max. thermal power** (switches, disabled by default): turn on enforcement of the numeric power-limit entities below them (electrical power limit value; thermal power limits for heating/water/cooling) — the switches gate whether the limits are enforced at all, the number entities set the actual limit values.
  **Max. thermal power** and its three limits only exist on the newer inverter generation: LW 8, LW 12, LW V4, the LP…V air inverters (also sold as Hybrox) and the SP…V brine inverters. Other models, such as the LD9V and the MSW, accept the values but their compressor control never applies them ([#941](https://github.com/BenPru/luxtronik/issues/941)).
  **Power limitation** and its value don't exist on controllers with firmware V1.x or V2.x (Buderus B1.x included). V1.90 and V2.90 firmware report the registers, but no code reads them. The same goes for the **heating pump maximum speed** and **pump heat control** settings: V1 and V2 firmware only show them in a menu. The **heating pump maximum speed** is also missing on the LD9V, LW SEC, LW 8, LW 12, LW V4, LP…V and SP…V inverters, whose firmware always uses 100 %.
- **Efficiency pump** (switch, disabled by default): not present on inverter models, whose firmware ignores the setting.
- **Heat source input minimum** (number, disabled by default): the source temperature below which the controller stops a brine or water heat pump. Not present on air-source models, whose firmware never applies it.

Like the heating-curve parameters mentioned in README §3.2, these are typically set once during commissioning; avoid toggling them frequently via automations.
