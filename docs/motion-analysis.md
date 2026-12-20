# Phase 6: Motion analysis and tuning

Source baseline: anderssandstrom/ecmc_autotune @ 1b5d967030990b654f6253c546abbcaf2f65d271.
The offline excitation, sine fit, mechanical identification and PI design are
adapted from that source. No legacy GUI, pickle logs or CA setpoint streaming
is imported. No command writes or runtime dependencies on the old repository.

Roadmap: offline algorithms and tests; unified workspace; waveform preview;
native axis/PVT excitation; synchronized acquisition; FRF/coherence and step
metrics; mechanical model validation; gain recommendations; explicit apply
and rollback; simulation acceptance.

The new routines are experimental. Stepped sine uses explicit measurement
segments and excludes taper from the fit. Fit R² is not coherence. Physical
delay is not removed automatically. PI gains are continuous-time candidates,
not ECMC-ready parameters without checking units, loop mode and discretization.
No automatic gain application. No high-frequency CA streaming.

## Central commissioning interface

Matching autotune IOCs expose `<IOC>:MCU-Excite-*`; older per-axis excitation
IOCs are not used for motion by this GUI. The GUI selects and verifies the
intended axis, and sends its ID with Execute/Validate/Stop so the IOC rejects
a concurrent selection change. Motion sampler channels remain axis-specific;
lifecycle samples come from `mcu.exc.state`. Sine and every sweep point
explicitly select mode 0. PRBS is absent from the commissioning GUI.

Smooth step and linear chirp execute through the dedicated IOC generator.
Both require positive RampTime. Step timings include the commanded ramp;
unresolved rise/settling metrics are omitted. Chirp uses a Welch H1 estimate,
with input-power rejection, frequency resolution and coherence diagnostics.
Chirp coherence is exploratory for a nonstationary sweep. Confirm resonances
with stepped sine before preparing a notch. No tuning changes are automatic.

Broadband captures, metrics, settings and command/actual traces round-trip in
`.ecmcscan` alongside controller snapshots. Chirp spectra appear in comparison
overlays; step traces are available in waveform inspection. Existing sine
session files and their legacy per-axis state channel names remain readable.
