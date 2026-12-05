# Mixed EPICS and RT trend

Open an axis position trend, or a normal PV trend. Add EPICS PVs with Add PV. RT signals… opens the existing RT source picker and sampler configuration. Select the IOC, source names, divisor and publication rate, then Start (or Start RT in the trend). Live streaming switches to the common Trend plot. Stop RT stops only the sampler; CA PV monitors continue. The Motion… button controls the original axis, not an arbitrary capture source. Legacy finite capture retains its existing separate plot in RT settings.

RT series have an `RT <IOC>:<native source>` name in the signal table, CSV and DAQ export. This permits plotting a PV and the corresponding RT signal together. RT channels share exact sample spacing from the sampler frame metadata. The initial block is aligned approximately to local monotonic reception time; CA callbacks also use local monotonic reception time. There is no hardware timestamp synchronization across these two acquisition paths. Do not use mixed traces for precise cross-source latency or phase measurements. Missing RT samples and session boundaries create gaps. Freeze, scaling and export use the common trend buffers.

One IOC sampler session is used at a time in this window. Existing sampler ownership, cancellation and shutdown behavior are retained. No changes to the ECMC IOC sampler are required.
