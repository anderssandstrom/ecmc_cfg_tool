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
