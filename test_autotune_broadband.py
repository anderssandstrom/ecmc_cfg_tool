import json
import unittest
from unittest.mock import patch
from threading import Event
import numpy as np
from autotune.broadband import broadband_response
from autotune.excitation import waveform
from autotune.central import select_axis, assert_axis
from autotune.live import run_sine, run_waveform
from test_autotune_live import Client

class BroadbandTests(unittest.TestCase):
    def capture(self, mode):
        fs=1000; duration=8; ramp=.5
        t,u=waveform("smooth" if mode=="step" else mode,fs,.01,duration,2,20,ramp_seconds=ramp)
        t=np.arange(len(t)+2)/fs
        u=np.r_[0,u,0]
        state=np.r_[0,np.where(t[1:-1]<=ramp,1,np.where(t[1:-1]<duration-ramp,2,3)),4]
        data={k:list(zip(t,v)) for k,v in (("mcu.exc.state",state),("ax2.traj.setpos",u),("ax2.enc.actpos",u))}
        settings=dict(Mode=1 if mode=="step" else 2, Amp=.01, Freq=2, EndFreq=20, Duration=duration, RampTime=ramp)
        return data,dict(rate=fs,missing=0,dropped=0),settings

    def test_step_metrics_and_raw_roundtrip(self):
        data,meta,settings=self.capture('step')
        result=broadband_response(data,meta,2,settings)
        self.assertGreater(result['metrics']['rise_time_s'],0)
        self.assertAlmostEqual(result['metrics']['overshoot_percent'],0)
        self.assertIsNotNone(result['metrics']['settling_time_s'])
        restored=json.loads(json.dumps(result,allow_nan=False))
        self.assertEqual(restored['raw_capture'],{k:[list(v) for v in rows] for k,rows in data.items()})

    def test_chirp_unity_transfer(self):
        data,meta,settings=self.capture('chirp')
        result=broadband_response(data,meta,2,settings)
        self.assertGreater(len(result['response']),3)
        for row in result['response']:
            self.assertAlmostEqual(row['gain'],1)
            self.assertAlmostEqual(row['phase_deg'],0)
            self.assertAlmostEqual(row['coherence'],1)
        json.dumps(result,allow_nan=False)

    def test_bad_capture_rejected(self):
        data,meta,settings=self.capture('step')
        with self.assertRaisesRegex(ValueError,'Incomplete'):
            broadband_response(data,dict(meta,missing=1),2,settings)
        data['ax2.enc.actpos'][50]=(999,0)
        with self.assertRaisesRegex(ValueError,'synchronized'):
            broadband_response(data,meta,2,settings)

    def test_smooth_preview(self):
        _,u=waveform('smooth',1000,1,3,ramp_seconds=.5)
        self.assertLess(np.max(np.abs(np.diff(u))),.004)
        self.assertEqual(u[0],0)
        self.assertLess(u[-1],1e-6)

    def test_selection_readback_and_race(self):
        client=Client()
        select_axis(client,'IOC:',2)
        self.assertEqual(client.writes[-1],('IOC:MCU-Excite-Axis',2))
        client.axis=3
        with self.assertRaisesRegex(RuntimeError,'changed'): assert_axis(client,'IOC',2)
        client.state=7
        with self.assertRaisesRegex(RuntimeError,'active'): select_axis(client,'IOC',2)

    def test_auto_ramp_written_before_execution(self):
        from test_autotune_live import SETTINGS
        for mode in (1,2):
            client=Client()
            def stream(sources, **kwargs):
                kwargs['on_update']({s:[(0.,0.)] for s in sources},
                                    dict(rate=1000,missing=0,dropped=0))
            with patch('autotune.live.FastSampler') as sampler:
                sampler.return_value.streaming_available.return_value=True
                sampler.return_value.stream.side_effect=stream
                with self.assertRaisesRegex(RuntimeError,'completion'):
                    run_waveform(client,'IOC',2,'IOC:M2',dict(SETTINGS,Mode=mode,MaxVel=20,MaxAcc=200),
                                 Event(),lambda *args:None)
            self.assertIn(('IOC:MCU-Excite-RampTime',2.5),client.writes)
            self.assertLess(client.writes.index(('IOC:MCU-Excite-RampTime',2.5)),
                            client.writes.index(('IOC:MCU-Excite-Execute',2)))

    def test_screenshot_chirp_rejected_before_writes(self):
        from test_autotune_live import SETTINGS
        client=Client()
        with self.assertRaisesRegex(ValueError,'acceleration bound 349.*MaxAcc 200'):
            run_waveform(client,'IOC',2,'IOC:M2',dict(SETTINGS,Mode=2,
                Freq=1,EndFreq=13,RampTime=1,MaxVel=20,MaxAcc=200),
                Event(),lambda *args:None)
        self.assertEqual(client.writes,[])

    def test_reference_step_timing_and_response(self):
        fs=1000; tau=.05
        t,u=waveform('step',fs,.0001,4)
        self.assertEqual(np.count_nonzero(np.diff(u)),2)
        y=np.zeros(len(u))
        for i in range(1,len(u)):
            y[i]=u[i-1]+(y[i-1]-u[i-1])*np.exp(-1/(fs*tau))
        states=np.where(t<1,1,np.where(t<3,2,3))
        tt=np.arange(len(t)+1)/fs
        data={k:list(zip(tt,np.r_[values,final])) for k,values,final in (
            ('mcu.exc.state',states,4),('ax2.traj.setpos',u,0),('ax2.enc.actpos',y,y[-1]))}
        result=broadband_response(data,dict(rate=fs,missing=0,dropped=0),2,
                                 dict(Mode=3,Amp=.0001))
        self.assertAlmostEqual(result['metrics']['rise_time_s'],tau*np.log(9),delta=.002)
        self.assertAlmostEqual(result['metrics']['settling_time_s'],-tau*np.log(.02),delta=.002)
        self.assertEqual(result['metrics']['step_time_s'],1)
        self.assertIn('Reference step',result['summary'])

    def test_step_does_not_apply_reference_derivative_limits(self):
        from test_autotune_live import SETTINGS
        for rate,accepted in ((1000,True),(2000,True)):
            client=Client()
            original_get=client.get
            client.get=lambda name,**kw: (3 if name.endswith(('Mode','Mode.DRVH')) else
                0 if name.endswith('Mode.SEVR') else original_get(name,**kw))
            def stream(sources,**kw):
                kw['on_update']({s:[(0.,0.)] for s in sources},
                                dict(rate=rate,missing=0,dropped=0))
            with patch('autotune.live.FastSampler') as sampler:
                sampler.return_value.streaming_available.return_value=True
                sampler.return_value.stream.side_effect=stream
                with self.assertRaisesRegex(RuntimeError if accepted else ValueError,
                                            'completion' if accepted else 'One-cycle step'):
                    run_waveform(client,'IOC',2,'IOC:M2',dict(SETTINGS,Mode=3,
                        Amp=.05,MaxVel=20,MaxAcc=200),Event(),lambda *args:None)
            if accepted: self.assertIn(('IOC:MCU-Excite-Mode',3),client.writes)
            else: self.assertEqual(client.writes,[])

    def test_old_ioc_cannot_silently_run_chirp_for_step(self):
        from autotune.central import assert_reference_step
        for values in ((2,2,0),(3,3,3),(3,2,0)):
            client=Client()
            fields=dict(zip(('Mode.DRVH','Mode','Mode.SEVR'),values))
            client.get=lambda name,**kw: fields[name.split('-')[-1]]
            with self.assertRaisesRegex(RuntimeError,'rebuild/restart'):
                assert_reference_step(client,'IOC')

    def test_sine_forces_mode(self):
        with patch('autotune.live.run_waveform') as worker:
            run_sine(None,'IOC',2,'IOC:M2',dict(Mode=2),None,None)
            self.assertEqual(worker.call_args.args[4]['Mode'],0)
