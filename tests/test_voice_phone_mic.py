"""Android dictation must not ask the car for its microphone, including on retry/failure."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

PAGE = (Path(__file__).resolve().parent.parent / 'web/app.html').read_text()
HELPERS = PAGE[PAGE.index('function phoneDictationMic('):PAGE.index('async function micTap(')]
NODE = '/usr/bin/node' if Path('/usr/bin/node').exists() else shutil.which('node')


class PhoneMicrophone(unittest.TestCase):
    def run_js(self, script):
        if not NODE:
            self.skipTest('Node required for browser helper tests')
        # Node 21+ has a read-only navigator of its own: the tests' stand-in phone was silently ignored there (seen on
        # the Mac's Node 26: every Android case took the desktop path), so make it writable first
        shim = "Object.defineProperty(globalThis, 'navigator', {value: undefined, writable: true, configurable: true});\n"
        result = subprocess.run([NODE, '-e', shim + HELPERS + '\n' + script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_phone_wins_over_default_bluetooth_and_wired(self):
        result = self.run_js('''
const devices = [
 {kind:'audioinput',deviceId:'default',label:'Default'},
 {kind:'audioinput',deviceId:'bt',label:'Bluetooth headset'},
 {kind:'audioinput',deviceId:'usb',label:'USB microphone'},
 {kind:'audioinput',deviceId:'ear',label:'Headset earpiece'},
 {kind:'audioinput',deviceId:'phone',label:'Speakerphone'}];
console.log(JSON.stringify(phoneDictationMic(devices)));
''')
        self.assertEqual(result['deviceId'], 'phone')

    def test_unknown_blank_and_only_car_do_not_fall_back(self):
        result = self.run_js('''
const sets = [[], [{kind:'audioinput',deviceId:'default',label:''}],
 [{kind:'audioinput',deviceId:'bt',label:'Bluetooth Speakerphone'}],
 [{kind:'audioinput',deviceId:'car',label:'car'}],
 [{kind:'audiooutput',deviceId:'out',label:'Speakerphone'}]];
console.log(JSON.stringify(sets.map(ds=>phoneDictationMic(ds)||null)));
''')
        self.assertEqual(result, [None] * 5)

    def test_android_exact_device_and_all_processing_off_each_time(self):
        result = self.run_js('''
let id='first'; let reads=0;
globalThis.navigator={userAgent:'Android',mediaDevices:{enumerateDevices:async()=>{
 reads++; return [{kind:'audioinput',deviceId:id,label:'Speakerphone'}];}}};
(async()=>{const a=await dictationAudio();id='after-reconnect';const b=await dictationAudio();
console.log(JSON.stringify({a,b,reads}));})();
''')
        self.assertEqual(result['reads'], 2)
        for name, device in [('a', 'first'), ('b', 'after-reconnect')]:
            self.assertEqual(result[name], {'deviceId': {'exact': device}, 'echoCancellation': False,
                                           'noiseSuppression': False, 'autoGainControl': False})

    # Chrome before the site may use the mic: one entry per kind, no deviceId, no label
    HIDDEN = "[{kind:'audioinput',deviceId:'',label:''},{kind:'audiooutput',deviceId:'',label:''}]"

    def fake_android(self, after, ask):
        """navigator whose mic names stay hidden until getUserMedia runs `ask` (returns or throws)."""
        return f'''
const log=[]; let granted=false;
globalThis.navigator={{userAgent:'Android',mediaDevices:{{
 enumerateDevices:async()=>{{log.push('list'); return granted ? {after} : {self.HIDDEN};}},
 getUserMedia:async(c)=>{{log.push(['ask',c]); await ({ask})(); granted=true;
   return {{getTracks:()=>[{{stop:()=>log.push('stopped')}}]}};}}}}}};
const report=p=>p.then(x=>console.log(JSON.stringify({{x,log}}))).catch(e=>console.log(JSON.stringify({{error:e.name,log}})));
'''

    def test_first_time_asks_once_then_opens_the_phone_mic(self):
        # no permission yet: refusing outright left a dead mic button on a new phone or origin (review, 2026-11-15)
        result = self.run_js(self.fake_android("[{kind:'audioinput',deviceId:'phone',label:'Speakerphone'}]",
                                               "async()=>{}") + 'report(dictationAudio());')
        no_processing = {'echoCancellation': False, 'noiseSuppression': False, 'autoGainControl': False}
        self.assertEqual(result['x'], {'deviceId': {'exact': 'phone'}, **no_processing})
        self.assertEqual(result['log'], ['list', ['ask', {'audio': no_processing}], 'stopped', 'list'])

    def test_first_time_refused_is_not_allowed_and_opens_nothing(self):
        result = self.run_js(self.fake_android("[]", "async()=>{const e=new Error('no');e.name='NotAllowedError';throw e;}")
                             + 'report(dictationAudio());')
        self.assertEqual(result['error'], 'NotAllowedError')
        self.assertEqual(result['log'][-1][0], 'ask')

    def test_names_visible_but_no_phone_mic_refuses_without_asking(self):
        result = self.run_js('''
const log=[];
globalThis.navigator={userAgent:'Android',mediaDevices:{
 enumerateDevices:async()=>[{kind:'audioinput',deviceId:'default',label:'Default'},
                            {kind:'audioinput',deviceId:'bt',label:'Bluetooth headset'}],
 getUserMedia:async()=>{log.push('ask');}}};
dictationAudio().then(()=>console.log('"unexpected"')).catch(e=>console.log(JSON.stringify([e.name,log])));
''')
        self.assertEqual(result, ['PhoneMicrophoneUnavailable', []])

    def test_names_still_hidden_after_asking_refuses(self):
        result = self.run_js(self.fake_android(self.HIDDEN, "async()=>{}") + 'report(dictationAudio());')
        self.assertEqual(result['error'], 'PhoneMicrophoneUnavailable')

    def test_desktop_keeps_existing_processing_without_enumerating(self):
        result = self.run_js('''
globalThis.navigator={userAgent:'Macintosh',mediaDevices:{enumerateDevices:()=>{throw Error('must not enumerate')}}};
dictationAudio().then(x=>console.log(JSON.stringify(x)));
''')
        self.assertEqual(result, {'echoCancellation': True, 'noiseSuppression': True})

    def test_android_platform_hint_survives_a_desktop_user_agent(self):
        result = self.run_js('''
globalThis.navigator={userAgent:'X11; Linux x86_64',userAgentData:{platform:'Android'},
 mediaDevices:{enumerateDevices:async()=>[{kind:'audioinput',deviceId:'phone',label:'Speakerphone'}]}};
dictationAudio().then(x=>console.log(JSON.stringify(x)));
''')
        self.assertEqual(result['deviceId'], {'exact': 'phone'})
        self.assertFalse(result['echoCancellation'])

    def test_real_mic_entry_uses_the_constraints(self):
        self.assertIn('getUserMedia({audio: await dictationAudio()})', PAGE)
        self.assertIn('e?.name === "PhoneMicrophoneUnavailable" ? e.message', PAGE)


if __name__ == '__main__':
    unittest.main()
