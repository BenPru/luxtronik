# Timer Schedules

Several circuits on the heat pump controller can be programmed with a weekly schedule directly on the controller (or its firmware's built-in web interface). This integration exposes those schedules as editable Home Assistant entities so they can be read and changed without touching the physical controller.

Four circuits are wired up: **DHW (Bw)**, **heating (Hkr)**, the **ventilation module (Luf)** — as separate day and night schedules, see [Ventilation Timer Schedule](#ventilation-timer-schedule) — and the **DHW circulation pump (ZIP)**, plus an inverter's **silent mode**. The remaining timer-program circuits — mixing circuits 1/2/3 (Mk1/Mk2/Mk3), pool (Swb), and the combined "all circuits" block — are still deferred; see [Extending to other circuits](#extending-to-other-circuits) below.

**A schedule window does not mean the same thing on every circuit.** On DHW it *blocks* heating; on the heating circuit it *raises* the circuit into day mode; on ventilation it *releases* a fan stage; on the circulation pump it *releases* the pump. Read your circuit's section below before programming it.

## How a schedule is programmed

Every circuit works the same way, and each has two kinds of entity:

- One **timer program** select, which picks the schedule *shape*. The controller supports three mutually-exclusive shapes:
  - **Whole week** – one schedule applies to every day.
  - **Weekdays + weekend** ("5+2") – one schedule for Monday-Friday, a separate one for Saturday-Sunday.
  - **Per day** – an independent schedule for each individual day of the week.
- A set of **schedule** text entities, one per day or day-group of the active shape.

Each schedule entity holds that day's time windows as a single string of `HH:MM-HH:MM` pairs separated by `/`, for example:

```
12:00-13:00/22:00-23:30
```

Set the value to an empty string to clear all windows for that entity. How many windows fit per day differs per circuit (5 for DHW and the circulation pump, 3 for heating and ventilation), and times are always whole minutes — the controller cannot set seconds.

### What the times mean

**An end time of `00:00` means midnight**, not "unset". `18:00-00:00` is a window running from 18:00 until the end of the day, and it is how the controller itself writes such a window — `23:59` is not needed and leaves a one-minute hole. A start time of `00:00` is equally ordinary: `00:00-12:00` runs from midnight to noon.

**A window counts as unused only when *both* halves are `00:00`.** That is why `00:00-00:00` has its own meaning per circuit (see the heating warning below), while `18:00-00:00` is a perfectly normal window.

So to cover everything outside 12:00–18:00 on a five-window circuit like DHW, the value is:

```
00:00-12:00/18:00-00:00
```

> **ℹ️ Note:** the midnight reading of a trailing `00:00` is observed behaviour, not a documented one. The controller's manual (*Regelaar Deel 1*, document 83055200, revision iNL) covers `00:00-00:00` but says nothing about `HH:MM-00:00`. It is how real controllers store their schedules — including units whose active program uses such a window — so it is safe to rely on, but it is not quotable from the manual.

**A window whose end is earlier than its start crosses midnight, and it belongs to the day it starts on.** (An end of `00:00` is the exception above: that is plain midnight.) `15:30-12:30` on the *Monday* entity of a per-day schedule runs from Monday 15:30 until Tuesday 12:30. It does **not** mean "00:00-12:30 and 15:30-00:00 on Monday". So in a per-day schedule, to change what happens on Tuesday morning, edit Monday's window. On a *Whole week* schedule every day carries the same window, so the two readings come to the same thing. How *Weekdays + weekend* handles the Friday-to-Saturday and Sunday-to-Monday nights has not been observed yet. (Observed in per-day mode on a V3.92.3 controller in [#842](https://github.com/BenPru/luxtronik/issues/842): the display lists `15:30-12:30` under Monday and `16:00-13:00` under Tuesday, and hot water starts just after 12:30 on Tuesdays.)

#### `24:00` as an end time

Most controllers only let you enter times up to `23:59`, and reject `24:00` outright — on those units the manufacturer's own app and web portal will not offer it either. A few controllers do accept it and store it, spelling the end of the day as `24:00` instead of `00:00` (issue [#787](https://github.com/BenPru/luxtronik/issues/787)). The two spellings mean the same window.

The integration handles both without you having to configure anything:

- `24:00` is always accepted as an end time in the text field, on any heat pump.
- If your controller has never been seen holding a `24:00`, the integration writes `00:00` instead — the same window, in the spelling every controller stores. A `24:00` you type will therefore read back as `00:00`.
- The one exception is a whole-day window, `00:00-24:00`: respelled it would become `00:00-00:00`, which is the *unused* row, so on such a controller the integration refuses it instead. Use `00:00-23:59` there.
- The first time the integration reads a `24:00` out of one of your schedule registers, it takes that as proof your controller supports it and remembers it for that heat pump. From then on `24:00` is written through unchanged.

Since only the controller itself can put a `24:00` into a register, that observation is the evidence — there is nothing in the protocol that advertises the capability. If you want `24:00` on a controller that supports it, set it once on the controller or its web interface; the integration will pick it up from the next poll onwards.

> **ℹ️ Note:** the poll that first spots a `24:00` reloads the integration once, so the change takes effect everywhere. It happens at most once per heat pump.

**An empty schedule does not mean "no schedule".** What it does depends on the circuit's polarity, and the two are opposites: on DHW an empty schedule blocks nothing, so hot water follows the *Mode* setting alone; on heating it leaves the circuit lowered around the clock; on the circulation pump it keeps the pump off. Read your circuit's section below before clearing one.

The timer program can be switched from Home Assistant as well as on the physical controller (or its web interface), and both directions are picked up automatically.

### Only the active shape's entities are present

Only the schedule entities of the shape currently selected in that circuit's *timer program* exist as usable entities. The other shapes' entities are **disabled** rather than left permanently unavailable, so the device page collapses them behind a *"+N disabled entities"* button instead of listing them as broken. Each circuit is tracked independently — DHW being on *Per day* while heating is on *Whole week* is perfectly normal.

Changing a timer program — from Home Assistant or on the controller itself — swaps the entity set automatically within one polling interval; no restart or integration reload is needed. Because the entities are disabled rather than deleted, everything you attached to them survives the switch: a renamed entity ID, friendly name, icon, area, labels, and their recorder history all come back unchanged when that shape becomes active again.

> **ℹ️ Note:** Home Assistant reloads an integration ~30 seconds after any of its entities is re-enabled, so switching a timer program is followed by a brief reload of the Luxtronik integration. The new shape's schedule entities themselves appear immediately — the reload happens afterwards and needs no action from you.

Entities of an inactive shape keep a stale `unavailable` state in the state machine (Home Assistant's normal behaviour for a registered entity that no integration is currently providing). Nothing surfaces this in the UI, but a dashboard card that references such an entity by ID directly will show it as unavailable while its shape is inactive.

### Hiding a circuit's schedules

If you schedule from Home Assistant instead of the controller, you can hide a circuit's schedule entities: open the integration's options (the gear icon) and untick the circuit under **Timer schedules**. Only circuits this heat pump has are listed. After saving, the integration reloads and that circuit's schedule entities are removed; while they are hidden, automations, scripts and dashboard cards that use them stop working. The circuit's *timer program* select stays, so you can still tell the controller to ignore its own timer (for silent mode the Silent mode switch stays too). Ticking the circuit again brings the entities back with their entity IDs, names, icons and areas, so those automations and cards work again.

The away mode start and end dates can be hidden the same way, under **Away dates**.

## DHW Timer Schedule (Blocking Times)

**On the DHW device.** Up to **5 windows per day**, and each window is a **"do not heat" window**: during a configured time span, automatic DHW heating is switched off; outside those spans it runs normally according to the *Mode* setting (see [README § 2.4 DHW](README.md#24-dhw-domestic-hot-water)). This is the opposite polarity from the heating circuit below — the controller calls these windows *Sperrzeiten*, blocking times.

If you need hot water during an active blocking window, switch *Mode* to *Party* to override it temporarily (see the README's [Common Automations](README.md#31-common-automations) section, *Boost hot water* example).

| Name | Entity Type | Description |
| :--- | :--- | :--- |
| **Hot water timer program** | Select | Which schedule shape the controller uses: *Whole week*, *Weekdays + weekend*, or *Per day*. |
| **DHW Blocking Times (Week)** | Text | Exists while the *Week* shape is active. |
| **DHW Blocking Times (Weekdays)** | Text | Exists while *Weekday/Weekend* is active; covers Monday-Friday. |
| **DHW Blocking Times (Weekend)** | Text | Exists while *Weekday/Weekend* is active; covers Saturday-Sunday. |
| **DHW Blocking Times (Monday)** … **(Sunday)** | Text | One entity per day of the week, present while *Per day* is active. |

The example above (`12:00-13:00/22:00-23:30`) blocks DHW heating over lunch and late in the evening.

> **⚠️ Leave the field empty for "no restriction".** An empty schedule means DHW is never blocked. Entering a window that spans the whole day (for example `00:00-23:59`) does the opposite of what it looks like: it blocks automatic DHW heating around the clock.

## Heating Timer Schedule (Raise / Setback Times)

**On the Heating device.** Up to **3 windows per day**, and a window means the **opposite** of DHW's: inside a window the heating circuit is *raised* (day mode); outside every window it is *lowered* (night setback, by the amount set in the **Heating curve night reduction** number entity). Clearing a schedule therefore does not "disable" it — it leaves the circuit in night setback around the clock.

| Name | Entity Type | Description |
| :--- | :--- | :--- |
| **Heating timer program** | Select | Which schedule shape the controller uses: *Whole week*, *Weekdays + weekend*, or *Per day*. |
| **Heating Timer Schedule (Week)** | Text | Exists while the *Week* shape is active. |
| **Heating Timer Schedule (Weekdays)** | Text | Exists while *Weekday/Weekend* is active; covers Monday-Friday. |
| **Heating Timer Schedule (Weekend)** | Text | Exists while *Weekday/Weekend* is active; covers Saturday-Sunday. |
| **Heating Timer Schedule (Monday)** … **(Sunday)** | Text | One entity per day of the week, present while *Per day* is active. |

So `06:00-12:00/13:00-22:00` runs the heating raised in the morning and again from the afternoon into the evening, and in setback overnight and over lunch.

> **⚠️ A window of `00:00-00:00` does not mean "all day".** The controller reads it as *permanently lowered*: the circuit then runs in night mode only. This is firmware behaviour, documented in the controller's own manual (*Betriebsanleitung Heizungs- und Wärmepumpenregler 2.0/2.1*, document 83055200bDE, section "Einstellen der Schaltzeiten des Heizkreises"), not something this integration imposes.

The schedule only has an effect while the heating *Mode* is **Automatic** — *Party* holds day mode and *Holidays* holds setback regardless of the programmed times.

## Ventilation Timer Schedule (Day / Night Release Times)

**On the Ventilation device**, so it only exists if your unit has an integrated ventilation module (see [README § 2.5 Ventilation](README.md#25-ventilation)).

The ventilation circuit keeps **two schedules per shape**, matching the two pages the controller shows under *Lüftung → Zeitschaltprogramm*: one marked with a **sun symbol (day mode)** and one with a **moon symbol (night mode)**. Each page holds up to three windows, and the *Ventilation timer program* shape applies to both pages at once.

| Name | Entity Type | Description |
| :--- | :--- | :--- |
| **Ventilation timer program** | Select | Which schedule shape the controller uses: *Whole week*, *Weekdays + weekend*, or *Per day*. |
| **Ventilation Day Schedule (Week)** / **Ventilation Night Schedule (Week)** | Text | The sun and moon pages while the *Week* shape is active. |
| **Ventilation Day Schedule (Weekdays)** / **(Weekend)** and the **Night** counterparts | Text | Exist while *Weekday/Weekend* is active; *Weekdays* covers Monday-Friday, *Weekend* Saturday-Sunday. |
| **Ventilation Day Schedule (Monday)** … **(Sunday)** and the **Night** counterparts | Text | One day and one night entity per day of the week, present while *Per day* is active. |

The selector does **not** use the same codes as the other circuits: a KHZ LWC 60 with a module reports `3` for *Week*, `4` for *Weekdays + weekend* and `5` for *Per day* (issue #789); units without a module report `0`. The controller's own menu lists the three as *Woche (Mo-So)*, *5+2 (Mo-Fr, Sa-So)* and *Tage (Mo, Di, …)*.

**What a window does.** The windows are *release* times, like heating's, not blocking times like DHW's. Read off one LWC 407 with a 400 m³/h module (#729) while its mode was *Automatic*: inside a **day** window the fans ran at the *Nominal stage*, inside a **night** window at the *Reduced stage*, and outside every window they were off (the controller showed *Lüftung: Aus* and both fan setpoints read 0 %). *Party* runs the nominal stage and *Holidays* the humidity-protection stage continuously, regardless of the programmed times, and the *Intensive stage* is only reachable through the controller's separate *Intensivlüftung* menu, never through a schedule. This mapping rests on one unit's recorder history; if yours behaves differently, please say so in #789.

A night window may cross midnight: `22:00-05:00` is an ordinary entry on the moon page (the controller itself was programmed that way on the #789 unit), and `18:00-00:00` runs until the end of the day, as on the other circuits. `24:00` cannot be stored on this circuit at all — it is always written back as `00:00` — so `00:00-24:00` is refused, exactly as on a controller without `24:00` support.

> **ℹ️ Register layout, for the curious.** The ventilation time registers are stored differently from every other circuit: instead of one time per register, each register holds a whole `start-end` window (start minute in the low 16 bits, end minute in the high 16 bits — the layout the upstream `python-luxtronik` library calls `TimeOfDay2`). The decoding was confirmed minute for minute against photographs of the controller's pages. Releases 2026.08.15 to 2026.09.16 exposed these registers as if they were single times; on the reporting unit they rendered as `9284:21-5461:42/...`, and Home Assistant rejected the over-long state on every poll. Those entities were named without the day/night distinction and are removed automatically on the next start; the schedules above replace them under new names.

## Circulation Pump Timer Schedule (Release Times)

**On the Hot water circulation device** (a child of the DHW device, so it shares its area), and only if the controller drives its circulation output as a circulation pump: the setting *Warmwasser 2* (parameter 85) must be **ZIP**. On **BLP** that output charges the hot water tank instead, the controller hides its own *Zirkulation* menu, and these entities do not exist either.

Up to **5 windows per day**, and each window is a **release window**: the pump may run inside it and stays off outside every window. The controller manual describes the windows as "the times in which the circulation pump should run" (*Betriebsanleitung Heizungs- und Wärmepumpenregler 2.0/2.1*, document 83055200oDE, section "Zirkulation"), and owners on V2.88, V3.89 and V3.92 firmware confirmed it in [#310](https://github.com/BenPru/luxtronik/issues/310).

| Name | Entity Type | Description |
| :--- | :--- | :--- |
| **Timer program** | Select | Which schedule shape the controller uses: *Whole week*, *Weekdays + weekend*, or *Per day*. |
| **Release times (Week)** | Text | Exists while the *Week* shape is active. |
| **Release times (Weekdays)** / **(Weekend)** | Text | Exist while *Weekday/Weekend* is active. |
| **Release times (Monday)** … **(Sunday)** | Text | One entity per day of the week, present while *Per day* is active. |
| **Run time per cycle** | Number | Minutes the pump runs per cycle inside a window (controller: *Taktzeiten*, "Zeit ein"). 1-120, factory default 5. |
| **Pause per cycle** | Number | Minutes the pump pauses per cycle inside a window ("Zeit aus"). 0-120, factory default 5. **`0` runs the pump without a pause for the whole window.** |

**The pump cycles inside a window.** With the factory default of 5/5 it runs five minutes, pauses five, and so on until the window closes; set the pause to `0` for continuous running. The controller's own menu sets these in 1-minute steps up to 10 minutes and in 5-minute steps above that, so a value above 10 entered in Home Assistant is rounded to the nearest 5 before it is written.

What the common values do:

| Value | Effect |
| :--- | :--- |
| *(empty)* or `00:00-00:00` | Pump off around the clock — a row is unused only when both halves are `00:00`, so this is the same as clearing the field. |
| `00:00-23:59` | Pump released all day, with a one-minute gap before midnight. That gap is irrelevant for a pump that cycles anyway; on a controller that stores `24:00` (see [`24:00` as an end time](#2400-as-an-end-time)) `00:00-24:00` closes it. |
| `06:00-08:00/17:00-22:00` | Released in the morning and the evening only. |

> **ℹ️ Note:** `00:00-00:00` means *off* here, where on the heating circuit the same window means *permanently lowered*. Both follow from the same rule — the window is unused — but the result is the opposite of "all day" on both circuits.

Writing a schedule from an automation is how to switch the pump on demand — see [Advanced Features: Circulation Pump Control](ADVANCED_FEATURES.md#circulation-pump-control).

## Silent Mode Timer Schedule

**On the heat pump device**, and only on the inverters whose compressor control applies silent mode (Alpha Innotec LP…V/Hybrox, LD9V, LW SEC 2, LW 8, LW 12, LW V4, the SP…V brine inverters and their rebrands, recognised by model code). A unit whose model code the integration does not know yet gets them too, until the code is added. Other units, the MSW brine inverters included, also report these settings but ignore them, so the entities are not created there. In silent mode the controller limits the fan and compressor speed, so the unit runs quieter at lower output.

| Entity | Type | Description |
|---|---|---|
| **Silent mode** | Switch | Master enable for silent mode. The unit only runs quietly inside the windows below. |
| **Silent mode timer program** | Select | Which schedule shape the controller uses: *Whole week*, *Weekdays + weekend*, or *Per day*. |
| **Silent mode times (Week)** | Text | Up to **3 windows per day**. Exists while the *Week* shape is active. |
| **Silent mode times (Weekdays)** / **(Weekend)** | Text | Exist while *Weekday/Weekend* is active. |
| **Silent mode times (Monday)** … **(Sunday)** | Text | One entity per day of the week, present while *Per day* is active. |

Each window is a period in which the unit runs in silent mode; all three units this was read from use night windows. The switch and the windows work together: with the switch on, the unit goes quiet inside a window (fan and compressor drop after a short delay) and runs normally outside them; with the switch off, the windows are ignored. So silent mode never applies around the clock unless a window covers the whole day.

Unlike the other circuits, silent mode stores every shape in the same seven day slots, and the controller keeps a shared schedule as a copy in each day it covers. Writing the *Week* entity therefore writes all seven days, *Weekdays* writes Monday to Friday, and *Weekend* writes Saturday and Sunday. The day slots run Sunday first, as on the other circuits ([#842](https://github.com/BenPru/luxtronik/issues/842)); a "5+2" program with separate weekend times confirmed this on a real unit ([#882](https://github.com/BenPru/luxtronik/issues/882)). Units store a window that crosses midnight either as one window, such as `20:00-07:00`, or split in two, such as `00:00-05:30/22:30-00:00` for 22:30–05:30.

A shared entity shows the times of one day it covers: *Week* shows Sunday, *Weekdays* Monday and *Weekend* Saturday. Changing the timer program does not copy any times, so right after a change the other days may still hold the times of the previous program, while the controller runs each day on that day's own times. **After changing the program, save the times once** so every day the shape covers gets them. If the times shown are already the ones you want, send them again with the `text.set_value` action: the entity dialog only saves a value that changed.

## Extending to other circuits

The remaining timer-program circuits share the same underlying shape (mode selector + Week/5+2/Per-day time blocks), just with different parameter-name prefixes and row counts:

| Circuit | Mode selector | Prefixes (week / 5+2 / per day) | Rows/day |
| :--- | :--- | :--- | :--- |
| Mixing circuit 1 (Mk1) | `ID_Einst_SuMk1_akt` (283) | `SuMk1W0` / `SuMk125` / `SuMk1TG` | 3 |
| Mixing circuit 2 (Mk2) | `ID_Einst_SuMk2_akt2` (344) | `SuMk2Wo` / `SuMk225` / `SuMk2Tg` | 3 |
| Mixing circuit 3 (Mk3) | `ID_Einst_SuMk3_akt2` (788) | `SuMk3Wo` / `SuMk325` / `SuMk3Tg` | 3 |
| Pool (Swb) | *unknown* — see below | `SuSwbWo` / `SuSwb25` / `SuSwbTg` | 3 |
| All circuits combined (All) | `ID_Einst_SuAll_akt2` (161) | `SuAllWo` / `SuAll25` / `SuAllTg` | 3 |

> **⚠️ Several circuits expose *two* plausible selector parameters, an `_akt` and an `_akt2`, and the one that works is not always the first.** DHW's live selector is `ID_Einst_SUBW_akt2` (405), not `ID_Einst_SUBW_akt` (19); Mk2 and Mk3 and the combined block are the same way. The reliable rule in the library's parameter table is that a circuit's selector sits **immediately before its own time block** — 405 precedes the DHW block at 406, 222 precedes heating's 223, 895 precedes ventilation's 896. The selectors above were picked by that rule; confirm against a diagnostics dump before wiring one up. The pool circuit shows why: parameter 607 is named `ID_Einst_SuSwb_akt`, yet three units with a non-zero value there report a time of day (06:30, 07:00, 07:30), each followed by an end time in 608 — so it is a time slot and the integration types it as one. Where the pool selector actually lives is not known.

Adding one is additive: define a `_TimerCircuit` in `timer_schedule_entities_predefined.py` (mirroring `_HEATING_CIRCUIT`) with that circuit's selector name, row count, `WO`/`25`/`TG` parameter prefixes and name builder, then call `_build_circuit_entities` with a matching set of `SensorKey` entries and translations. No changes to `text.py` itself should be needed — its logic, including the per-circuit active-shape sync that enables and disables entities as a program changes, is already generic per `LuxtronikTimerScheduleTextDescription`. A select entity for the new circuit's own mode selector is one description in `select_entities_predefined.py`, reusing `raw_option_map` to map the HA option names onto the raw `week` / `5+2` / `days` values.

Three things do *not* generalise, and cost a bug each time they are assumed:

- **The parameter-name spelling is per circuit and must be copied verbatim from the library**, never derived: DHW uses `WO`/`TG`, heating uses `W0` (with a digit zero) and `TG`, ventilation uses `Wo`/`Tg`.
- **The storage layout can differ too.** DHW and heating name their parameters `<prefix>_zeit_<row>_<slot>` with one time per register; ventilation names them `<prefix>_zeit_<0|1>_<row>_<2*col>` and packs a whole window into each register (see above). `_TimerCircuit` takes a `name_builder` for the naming, and a row may be a `(start, end)` register pair or a single packed register — `text.py` handles both. Check the layout against a real diagnostics dump before wiring a circuit up — the ventilation guess cost a release.
- **The direction of a window is per circuit.** DHW blocks, heating raises, ventilation and the circulation pump release; no polarity can be assumed to carry over to the pool or the mixing circuits. Confirm each new circuit against the controller manual before documenting it.
