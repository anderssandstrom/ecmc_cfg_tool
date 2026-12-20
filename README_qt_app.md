# ecmc Qt config/tuning tools

This folder now contains:

- `build_ecmc_command_catalog.py` (extracts commands from `ecmcCmdParser.c` + all `devEcmcSup/**/*.h` header docs)
- `build_cntrl_command_catalog.py` (controller-focused command catalog generator)
- `ecmc_commands.json` (generated command catalog)
- `ecmc_commands_cntrl.json` (generated controller command catalog)
- `ecmc_stream_qt.py` / `start.sh` (generic command/stream GUI)
- `ecmc_axis_cfg.py` / `start_axis.sh` (axis YAML config app)
- `ecmc_cntrl_qt.py` / `start_cntrl.sh` (controller tuning/config app)
- `ecmc_mtn_qt.py` / `start_mtn.sh` (motor-record motion app)
- `ecmc_iso230_qt.py` / `start_iso230.sh` / `start_iso230_standalone.sh` (ISO 230-style bidirectional test app)
- `ecmc_daq_qt.py` / `start_daq.sh` (timestamp-derived DAQ viewer for numeric PVs with FFT analysis)
- `ecmc_sdo_qt.py` / `start_sdo.sh` (remote EtherCAT SDO browser over SSH)
- `ecmc_ioc_navigator.py` / `start_ioc.sh` (live IOC object tree and app launcher)

## Applications

### IOC navigator

The IOC navigator follows the configuration PV linked lists and presents
Hardware, Motion, PLCs, Sequences, Plugins, Data Storage, CppLogic, and SafetyPlugin in one
filterable tree. Double-click opens the default tool; right-click exposes all
actions valid for that object.
When present, Axis Groups and Master/Slave State Machines are shown as their own
branches with overview and panel launch actions.
Context menus list Python apps first, then caQtDM panels after a separator, and
use user-facing panel names instead of raw `.ui` filenames.

```bash
./start_ioc.sh <ioc-prefix> [ssh-host]
./start_ioc.sh IOC:ECMC c6025a
./start_ioc.sh --demo
```

Axis actions open the motion, axis configuration, controller, ISO230, or caQtDM
axis tools, including `ecmcAxis.ui` and `ecmcAxisExpert.ui`. The `ecmc / IOC`
node summarizes the main-panel PVs, including version, thread, object count,
and status information, and can open `ecmcMain.ui` or the command parser from
its right-click menu.
Right-click a motion axis and choose **Open Axis Hardware Overview** to see its
encoder, drive, limit, and home-switch EtherCAT panels together in caQtDM.
Slaves shared by several signals appear once, with all linked roles shown.
Right-click a slave under Hardware and choose **Open EtherCAT Tool** to open
the Python panel with that slave selected. It uses the IOC's master-level
`EcTool` PVs for master information, slave listing, hardware diagnostics,
state changes, and EL7062 tuning. Status, progress, and output come from
the IOC. Opening the tool runs hardware diagnostics for the selected slave
as soon as the IOC tool is ready. The output area shows the request status
while waiting for a fresh result. The same menu also opens the configured caQtDM slave panel or the
remote SDO browser. PLC and plugin actions open their caQtDM panels.
The Motion group opens a compact caQtDM grid of all discovered axes. The
Hardware group opens a caQtDM overview of all discovered EtherCAT slaves,
using the IOC's configured row count. The Navigator generates both displays
locally from its discovery results.
With `Open Python tools in tabs` checked, the navigator stays visible on the
left and the EtherCAT tool, command parser, SDO browser, motion, controller, ISO230, DAQ/FFT,
and RT log apps open in a tabbed workspace on the right. Uncheck it to launch
those Python tools as separate windows instead. caQtDM panels still open as
external windows.
If a live EPICS connection is unavailable, embedded tool launch errors are shown
in the workspace rather than opening an unexpected separate window.
Thread timing under `ecmc / IOC` is grouped into Period, Send, Execute, and
Latency PVs. Right-click the Thread heading to print all thread PVs, a subgroup
to open a simple rolling min/max trend, or one PV to graph only that signal.
Demo mode populates every navigator branch without reading any PVs.
When the remote SDO browser is opened from a hardware row, the navigator asks
for the SSH server/host and pre-fills it from the optional hostname PV or the
last used value. The default hostname PV suffix is `MCU-Cfg-Hostname`; change it in
the window if another name is introduced later. A missing hostname PV does not
prevent IOC discovery.

### Motion sequence editor

Open a sequence under **Sequences** in the IOC navigator (also available in
Engineering Studio). The IOC must expose the ECMC motion sequence PVs.

- **Flow** (default): graphical actions, side-by-side True/False paths for
  recognized If/Else blocks, drag-and-drop insertion and reordering, and live
  execution highlighting.
- **Workflow**: nested action tree; **Instructions**: exact ECMC step IDs and
  jump destinations.
- Select an action for its parameters and contextual help, including when the
  step completes. Data-item suggestions are available for supported sources.
- Add If/Else blocks with the toolbar. Internal skip/join instructions and
  branch entry targets are protected during Flow drag-and-drop. Existing
  actions cannot be dragged across branch boundaries; arbitrary control flow
  may use the detailed diagram instead.

Use **Read IOC** to load the configured sequence, edit locally or load/save a
JSON file, then **Apply**, **Compile**, **Arm** and **Start**. Apply changes the
IOC configuration; it does not start execution. Review the exact Instructions
before applying motion changes. Online writes require write access.

**Edit mode** disables live node/edge highlighting and automatic scrolling,
and enables local draft editing even while the IOC executes its unchanged
sequence. Start normally switches to monitoring; normal completion or Stop
restores Edit mode. After an error, select Edit mode to clear highlighting and
edit. Apply, Compile, Arm and Start remain unavailable during execution.

**Export IOC commands** previews the current draft and can copy or save a `.cmd`
file. Replace the existing definition of that sequence ID before application
mode; the export does not compile, arm or start motion. Empty name, transition
and error labels use conventional defaults. Unsupported text delimiters are
rejected rather than silently corrupted. JSON/YAML remains the lossless format.

**Move velocity** normally advances after issuing the command; with Wait for
target velocity enabled it waits for the actual velocity within tolerance.
Motion continues afterwards. **Arm time trigger** and **Arm position trigger**
advance after arming; use **Wait trigger done** with the same trigger ID to
wait for all pulses and the final pulse end. Outstanding triggers are cleared
when the sequence finishes. Use an explicit Halt when the axis should stop.

### Stream

Use the stream app when you want a generic command console against the ecmc `CMD` / `QRY` PVs.

- Browses the generated command catalog and filters by command text, description, and category.
- Sends ad-hoc commands, triggers `PROC + Read QRY`, and shows the latest readback/result.
- Marks blocked commands from the local blocklist and can decode local error names when an error DB is present.
- Includes a multi-command editor for repeated command sequences.
- Opens the axis, Cntrl, and motion apps with the same IOC prefix.

### Axis

Use the axis app when you want to compare a YAML template with the live axis and push selected settings back to the IOC.

- Loads `axis_template.yaml` plus the command-map CSV and maps YAML leaves to ecmc axis commands.
- Reads and writes individual values, or uses `Read All`, `Write Filled`, and `Copy Read->Set` for bulk work.
- Tracks session changes and exports either changed values or current session-known values as YAML text.
- Opens selected rows in a popup where values can be polled and plotted over time.
- Opens the related Cntrl and motion windows for the same axis.

### Cntrl

Use the Cntrl app when tuning controller-related parameters for a real axis.

- Uses the filtered controller catalog so the table only shows controller-relevant command pairs.
- Supports multiple views: `Flat`, `Schematic`, `Diagram`, and `Controller Sketch`.
- Reads and writes paired set/read controller values and supports `Read All` plus `Copy Read->Set`.
- Exports changed controller values or current session-known values as YAML.
- The default Controller Sketch is a native, automatically scaled, interactive Qt graphics scene; no image or calibration is needed.
- The modeless Tuning popup runs repeating A/B step scans with optional snake traversal and plots CA monitor samples of PosSet, PosAct and PosErr. Endpoints and plots use native ECMC engineering coordinates. The popup monitors AutoExecuteOnTargetPos-RB and status bit 24, writes native ABS motion commands, and uses Busy/Moving for completion. STOP cancels the scan and requests StpCmd; KILL also requests EnaCmd=0 and waits for disable readback. Both native soft limits must be enabled. Native acceleration/deceleration PVs require engineering mode. The popup stays bound to the axis selected when opened.
- Only supports `REAL` axes; virtual axes are rejected.

### Motion

Use the motion app when driving the motor record directly for quick motion checks and small test sequences.

- Resolves the selected axis to its motor record and reads live motor status.
- Provides `Move To Position`, `Tweak`, endless `Jog`, and `Sequence/Scan (A<->B)` workflows.
- Shares VELO/ACCL/VMAX/ACCS settings across motion actions.
- Provides `Stop` and `Kill` controls for active motion.
- Can show compact trend graphs for `PosAct`, `PosSet`, and `PosErr`.

### ISO230

Use the ISO230 app when running an automated bidirectional positioning test against one or more reference PVs.

- Resolves the motor record, accepts up to five reference PVs, and lets one reference be selected for report calculations.
- Configures range, point count, cycles, settle time, samples per point, decimals, and approach margin.
- Estimates run duration before the test starts and executes the sweep automatically.
- Calculates ISO 230-style positioning metrics such as bidirectional accuracy, repeatability, and reversal values.
- Shows lower tabs for `Live graph progress`, `ISO230 summary`, and `Live status` during setup and execution.
- Overlays live actual motion and current target on the sweep schematic while the sequence runs.
- Previews and exports a Markdown report, exports CSV data, and saves or reloads full session files.
- Tools tab can open exported ISO230 Markdown reports directly back into the app for further analysis.
- Preview Report uses the currently loaded/measured dataset and does not auto-load demo data.
- Saved session loading also accepts older JSON session files that contain compatible `settings` / `measurements` payloads.
- Supports demo data loading and CLI demo report generation.
- Standalone mode starts without EPICS access and is intended for report/session-file analysis only.
- Default settle time is `0 s`.

#### Checking axes with a stepper motor and a linear encoder

For these axes, it is possible to measure the mechanical performance between the motor and the encoder:

1. Run the axis in open loop mode. This can be selected in the `ecmc` expert panels.
2. Calibrate/reference the open loop counter by setting it to the same value as the encoder in the expert panel.
3. Start the ISO230 app and configure the scan, PVs, and motion parameters.
4. Select the encoder as the reference.
5. Run the sequence.

Important:
This measures the difference between the open loop counter and the encoder, not the accuracy of the complete system. It can still be useful when you want to evaluate the mechanical performance of the chain between the motor and the encoder. To judge the overall system performance, an external sensor must be used as the reference; see the next section for one example.


#### Using a Micro-Epsilon ILD2300 as the reference

**Warning: the sensor is equipped with a laser that can cause eye injuries. Do not look into the beam, and add covers to avoid reflections.**

1. Connect the sensor to the EtherCAT chain.
2. Add the following slave to the startup script:

```
${SCRIPTEXEC} ${ecmccfg_DIR}addSlave.cmd "HW_DESC=OptoILD2300_50mm, SLAVE_ID=<XX>"
```

Alternatively, you can use a compact controller and create a dedicated IOC just for the sensor.

For older versions of `ecmc`, add the following line to the startup script to get the correct panel in the hw overview:

```bash
# Example for master 0 and slave 21
afterInit("dbpf c6025a-0:m0s021-PnlTyp OptoILD2300_XXmm")
```

### DAQ

Use the DAQ app when you want to capture one or more scalar numeric PVs and inspect both the time-domain signal and its frequency content.

- Captures a configurable number of samples per PV.
- Derives the effective sample rate from the captured timestamps instead of assuming a fixed rate.
- Uses EPICS monitor callbacks when `pyepics` is available, with a timer-poll fallback for slower environments.
- Shows the time-domain traces in the main window and the FFT spectrum in a separate frequency window.
- Displays per-PV capture span, effective sample rate, FFT size, and dominant spectral peak.

## Generate/update command catalog

Run from this repo root:

```bash
./build_ecmc_command_catalog.py --repo-root <path-to-ecmc-repo> --out ./ecmc_commands.json
```

## Run GUIs

### Generic stream GUI

```bash
./start.sh IOC:ECMC
```

This sets:

- Command PV: `<prefix>:MCU-Cmd.AOUT`
- Readback PV: `<prefix>:MCU-Cmd.AINP`

Example: `./start.sh MYIOC:SYS1` uses `MYIOC:SYS1:MCU-Cmd.AOUT` and `MYIOC:SYS1:MCU-Cmd.AINP`.

### Axis / Controller / Motion / ISO230 apps

All four app launchers accept:

- `./start_*.sh <IOC prefix> <axis id>`
- `./start_*.sh <IOC prefix> <motor name>`

Examples:

```bash
./start_axis.sh IOC:ECMC 3
./start_cntrl.sh IOC:ECMC M1
./start_mtn.sh IOC:ECMC Axis1
./start_iso230.sh IOC:ECMC 3
```

The apps resolve axis IDs from IOC config PVs when a motor name/full motor PV is provided.

### ISO230 standalone analysis mode

Use the standalone launcher when you want to inspect saved ISO230 reports or session files without any EPICS connection.

Examples:

```bash
./start_iso230_standalone.sh
./start_iso230_standalone.sh "" 3
```

In standalone mode:

- EPICS startup probing, status polling, and live test execution are disabled.
- `Open Report (.md)`, `Open Data...`, `Load Demo Data`, report preview, CSV export, and Markdown export remain available.
- The existing `start_iso230.sh` launcher still opens the normal EPICS-connected app.

### DAQ app

DAQ launcher accepts:

- `./start_daq.sh <IOC prefix>`
- `./start_daq.sh <IOC prefix> <pv1> <pv2> ...`

Example:

```bash
./start_daq.sh IOC:ECMC AXIS7-PosAct AXIS7-Enc01-PosAct
```

### Remote EtherCAT SDO browser

The SDO browser reads a slave's object dictionary over SSH and presents its
indexes and subindexes as a searchable tree. Readable entries can be uploaded;
writable entries can be downloaded after confirmation.

Select an index and use `Read Selected` to read all readable subindexes. Select
an individual subindex to operate on only that entry. `Write Selected` writes
the filled values below the selected index or subindex after confirmation.
The details pane shows the selected SDO metadata, value, raw upload data, and
the exact upload/download commands. The report dialog can export Markdown, CSV,
or JSON.
`Report / ecmc Snippet` previews, copies, or saves a Markdown report for all
session-known values or the current selection, including generated
`ecmcConfigOrDie "Cfg.EcAddSdo(...)"` commands where the value is representable.

```bash
./start_sdo.sh <ssh-host> <master-id> <slave-position>
./start_sdo.sh c6025a 0 3
./start_sdo.sh --demo
```

The host may also be supplied through `ETHERCAT_HOST`. Master and slave default
to `0` and can be changed in the window before refreshing. OpenSSH connection
multiplexing keeps the authenticated SSH session alive for 10 minutes after the
last command, so repeated reads and writes do not prompt for the password again.
The remote executable defaults to `/opt/etherlab/bin/ethercat` and can be changed
in the window. SSH password and key-passphrase requests appear in the SDO
browser's own Qt window through a private local socket. The
default command timeout is 120 seconds to allow time for authentication.
Connection establishment has a 10-second timeout, and an in-progress command
can be stopped with `Cancel` (including a selected-index read or write sequence).
Demo mode loads a bundled object dictionary and does not make an SSH connection.

## Axis selection behavior (axis / controller / motion / ISO230 apps)

- Top-right axis selector is a dropdown populated from IOC axis config:
  - `<prefix>:MCU-Cfg-AX-FrstObjId`
  - `<prefix>:MCU-Cfg-AX<id>-NxtObjId`
  - axis motor info from `-Pfx` and `-Nam`
- The first dropdown item is a checkable `Open New Instance`
  - unchecked: apply selected axis in current window
  - checked: open a new app instance for selected axis
- Axis ID edit + `Apply Axis` are in each app's expandable config section
- On startup, apps first probe one PV (`...AX<axis>-Pfx`) before doing heavier startup actions
  - if probe fails/empty, the app prompts axis selection via the dropdown

Controller app specifics:

- Controller commands are only valid for `REAL` axes
- Virtual axes are blocked in controller axis selection
- If controller app starts on a virtual axis, the classic axis picker dialog opens

## caQtDM buttons

- `caqtdm Main` button in the config section of the axis, controller, and motion apps:
  - launches `ecmcMain.ui` with macro `IOC=<IOC prefix>`
- `caqtdm Axis` button:
  - in motion app (below axis selector)
  - in controller app (next to `Copy Read->Set`)
  - launches `ecmcAxis.ui` with macros:
    - `DEV=<motor prefix>` (trailing `:` removed)
    - `IOC=<IOC prefix>`
    - `Axis=<axis name>`
    - `AX_ID=<axis id>`

## Dependencies

One Qt binding:

- `PyQt5` or `PySide6`

One EPICS client backend for live-connected apps:

- `pyepics` (preferred), or
- EPICS CLI tools in PATH: `caput` and `caget`

Standalone ISO230 analysis mode does not require an EPICS backend.

## Notes

- `CMD` PV is used to send arbitrary command strings.
- Readback PV is read after triggering the parent record `.PROC` (works for field PVs like `.AINP`).
- The command browser templates are extracted from `devEcmcSup/com/ecmcCmdParser.c`.
- Descriptions are matched from all header doc blocks under `devEcmcSup/` when available.
- caQtDM launchers use `bash -lc` to avoid wrapper-script `Exec format error` on some systems.

### Recovering a sampler after a GUI crash

The IOC sampler can continue running if its GUI process exits unexpectedly.
In Excitation, **Setup / recovery… → Recover sampler…** explicitly stops and resets the sampler
session shown in the confirmation. It does not enable, move or reset the axis.
Recovery is refused while central excitation is active or its status cannot
be read, and if the sampler session changes. Do not confirm recovery while
another client intentionally owns the IOC sampler. Normal Start never takes
over a running sampler automatically.

Failed-run messages remain visible after the worker finishes. A previous
Following error abort is retained as the last excitation result; resetting
the sampler does not clear or bypass motion protections.

The main GUI launchers also enable persistent native-fault Python stacks.
The terminal prints `ECMC crash diagnostics: <path>` at startup. Logs are kept
under Qt's generic cache directory in `ecmc_cfg_tool/crashes/fault-<pid>.log`.
They include Python version, interpreter path and exception/thread stacks,
which help diagnose native Qt crashes that have no ordinary traceback.


### Additional step-response measurements

Completed steps show steady-state error (command minus actual, positive for
undershoot) in EGU, response onset, and an indicative damping ratio in Analysis.
Percent error and the onset threshold are retained in the saved metrics.
Reanalyse selected step recalculates these from a loaded capture without IOC
writes or another motion. Captures are rechecked for synchronization and normal
completion; aborted/incomplete data remain rejected.

Steady-state error uses the final 20% of the plateau (at least 0.1 seconds),
provided its noise and drift checks pass. Response onset is a sustained crossing
of the greater of 2% of amplitude or five baseline noise standard deviations;
it is not a pure transport-delay estimate. Damping is only estimated for a true
reference step with stable final output and a resolved overshoot, relative to
that measured final change. Monotonic, noisy or unsettled responses report an
unresolved estimate, with the reason in the summary tooltip. Smooth moves do
not get step-onset or damping estimates.

Damping uses the standard dominant second-order overshoot relation
zeta = -ln(Mp)/sqrt(pi^2 + ln(Mp)^2), with Mp as a fraction. This is an indicative
model assumption, not an automatic PID-gain recommendation; see the University
of Michigan [system-analysis tutorial](https://ctms.engin.umich.edu/CTMS/index.php?example=Introduction&section=SystemAnalysis).


### Compact motion-test layout

Excitation shows the selected test's essential inputs, one plot area with
Command preview / Measured motion tabs, and always-visible motion limits.
More settings exposes preview sampling and sweep timing; suggestions and
technical explanations stay out of the basic view. Setup / recovery contains
presets, saved setups and sampler recovery. Start, STOP and Disable drive
remain separate visible controls, with the same motion behavior as before.

Step Analysis shows six metric cards above the measured trace. Show details
opens full notes, the measurement table and Reanalyse selected step. Frequency
controls are hidden when viewing a step; smooth-move results explicitly state
that their timings include the ramp.
