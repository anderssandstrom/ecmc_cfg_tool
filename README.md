# ECMC configuration and diagnostics tools

Qt desktop tools for commissioning, operating and diagnosing ECMC IOCs.
Available standalone or embedded in [ECMC Engineering Studio](https://github.com/anderssandstrom/ecmc_engineering).

## Quick start

Install Python with PyQt5 or PySide6 and, for live IOC access, PyEpics
(preferred) or EPICS `caget` / `caput` on PATH.

```bash
git clone https://github.com/anderssandstrom/ecmc_cfg_tool.git
cd ecmc_cfg_tool
./start_ioc.sh --demo
./start_ioc.sh IOC:ECMC
```

Optional SSH host: `./start_ioc.sh IOC:ECMC c6025a`.
Remote SDO tools require SSH and EtherCAT tools on the remote host.

## Tools

- IOC navigator: axes, EtherCAT, PLCs, sequences, plugins and data storage.
- Axis configuration, controller tuning, motion and ISO230 analysis. The
  controller view can read/apply ECMC's optional PID-feedback notch; stepped
  sine analysis only suggests a candidate when it resolves a clear resonance.
- Graphical motion sequence editor: Flow, Workflow and exact Instructions;
  drag-and-drop actions (including a structured If/Else template in the action list), contextual help, JSON files and online execution.
- Trends, waveform inspection, fast capture, DAQ/FFT and RT timing diagnostics.
- Hardware diagnostics and remote SDO access; optional caQtDM panels.

## Source layout

- `apps/`: IOC navigator and standalone Qt applications.
- `core/`: EPICS access, discovery and shared infrastructure.
- `motion/`, `hardware/`: axis and EtherCAT tools.
- `sequencer/`: sequence model, transport, editor and help.
- `analysis/`: acquisition, trends, waveforms and ISO230.
- `tuning/`, `autotune/`: controller tuning and identification tools.
- `widgets/`: reusable Qt components.
- `docs/`: technical documentation.

Root launch scripts, legacy Python module names, catalogs and test paths
are retained for compatibility with existing installations, caQtDM panels
and Engineering Studio. New implementation code belongs in the appropriate
package; root compatibility modules delegate to that implementation.

## Documentation and tests

- [Application guide and launch commands](README_qt_app.md)
- [Native hardware tools](README_native_hardware.md)
- [Mixed trends](docs/mixed-trend.md)
- [Motion analysis](docs/motion-analysis.md)

Run offline checks with Qt installed:

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -p 'test_*.py'
```

Live motion and hardware tests require an appropriate IOC and safe test setup.
