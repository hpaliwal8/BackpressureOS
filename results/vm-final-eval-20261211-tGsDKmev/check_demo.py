"""Check the final study's numbers and animations through the local Firefox UI."""
import functools
import json
import shutil
import socket
import subprocess
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


OUT = Path(__file__).resolve().parent
SITE = OUT.parents[1] / 'output/sites/bpos-policy/dist'
EVIDENCE = json.loads((SITE / 'evidence.json').read_bytes())
HYPOTHESES = ('H1', 'H2_cost', 'H2_frozen', 'mechanism', 'H3')


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def exercise(driver, url):
    client = build_opener(ProxyHandler({}))

    def call(method, route, value=None):
        payload = None if value is None else json.dumps(value).encode()
        request = Request(driver + route, data=payload, method=method, headers={'Content-Type':'application/json'})
        try:
            with client.open(request, timeout=45) as response:
                return json.load(response)['value']
        except HTTPError as error:
            raise RuntimeError(error.read().decode()[:500]) from error

    for _ in range(100):
        try:
            if call('GET', '/status').get('ready'):
                break
        except URLError:
            time.sleep(.15)
    prefs = {'media.autoplay.default':0, 'datareporting.healthreport.uploadEnabled':False}
    session = call('POST','/session',{'capabilities':{'alwaysMatch':{'browserName':'firefox',
                   'moz:firefoxOptions':{'args':['-headless'],'prefs':prefs}}}})
    route = '/session/' + session['sessionId']

    def js(script, *args):
        return call('POST', route+'/execute/sync', {'script':script, 'args':list(args)})

    def wait(script):
        for _ in range(90):
            if js(script):
                return
            time.sleep(.2)
        raise RuntimeError('Browser timed out waiting for ' + script)

    report = {'browser': session['capabilities']['browserVersion']}
    try:
        call('POST',route+'/window/rect',{'width':1100,'height':840})
        call('POST',route+'/url',{'url':url})
        wait("return document.querySelectorAll('#effects-body tr').length === 5")
        assert set(EVIDENCE) == {'cpu','evaluation'} and js("return !document.getElementById('study')")
        assert js('return document.documentElement.scrollWidth <= innerWidth')
        comparison = EVIDENCE['evaluation']['effects']['queue_building']['H2_frozen']
        assert comparison['low'] > 0
        difference = comparison['mean'] / EVIDENCE['evaluation']['window_ms']
        finding = js("let e=document.querySelector('#study-finding');return e.hidden?'':e.textContent")
        assert f'{difference:.1f} fewer unfinished requests' in finding and '160 requests/s' in finding
        report['overall_finding'] = finding
        for regime, data in EVIDENCE['evaluation']['effects'].items():
            rows = js("""let menu=document.querySelector('#load'); menu.value=arguments[0];
                menu.dispatchEvent(new Event('change'));
                return [...document.querySelectorAll('#effects-body tr')].map(row=>[...row.cells].map(cell=>cell.textContent));""", regime)
            assert len(rows) == len(HYPOTHESES)
            for row, hypothesis in zip(rows,HYPOTHESES,strict=True):
                mean = float(row[1].replace(',',''))
                low, high = (float(value.replace(',','')) for value in row[2].split(' to '))
                assert all(abs(display-data[hypothesis][key]) <= .050001 for display,key in
                           zip((mean,low,high),('mean','low','high'),strict=True))
            assert str(EVIDENCE['evaluation']['rates'][regime]) in js("return document.querySelector('#effects-caption').textContent")
        report['final_paired_results_checked'] = 15
        for name, numbers in EVIDENCE['cpu']['trials'][0]['steps'].items():
            measured = js("""let e=document.querySelector('#allocation-step'); e.value=arguments[0];
                e.dispatchEvent(new Event('change'));return [...document.querySelector('#cpu-table').rows].map(row=>row.cells[2].textContent);""", name)
            assert measured == [f'{100*share:.3f}%' for share in numbers['measured']]
        report['allocation_cells_checked'] = 12
        assert js("document.querySelector('#use-queue').click(); return document.querySelector('#value-b').textContent") == '33.3%'
        assert js("document.querySelector('#use-queue').click(); return parseFloat(document.querySelector('#value-b').textContent)>45")
        films = js("return [...document.querySelectorAll('.film [data-case]')].map(s=>[...s.options].map(o=>o.value))")
        report['films'] = {}
        for figure, keys in enumerate(films):
            for key in keys:
                js("""let f=document.querySelectorAll('.film')[arguments[0]], menu=f.querySelector('[data-case]');
                   menu.value=arguments[1]; menu.dispatchEvent(new Event('change')); f.querySelector('[data-next]').click();""",figure,key)
                assert js("return document.querySelectorAll('.film')[arguments[0]].querySelector('[data-count]').textContent.startsWith('Step 2')",figure)
                js("document.querySelectorAll('.film')[arguments[0]].querySelector('[data-play]').click()",figure)
                wait("const v=document.querySelector('video'); return v && v.videoWidth>0 && v.currentTime>.06")
                media = js("const v=document.querySelector('video');return [v.videoWidth,v.videoHeight,v.duration,v.textTracks.length]")
                assert media[0:2] == [1008,420] and media[2] > 3 and media[3] == 1
                report['films'][key] = media
                js("document.querySelectorAll('.film')[arguments[0]].querySelector('[data-play]').click()",figure)
        js("let f=document.createElement('iframe'); f.width='390'; f.height='844'; f.style.border='0'; f.src=location.href; document.body.append(f);")
        wait("let d=document.querySelector('iframe').contentDocument; return d && d.querySelectorAll('#effects-body tr').length===5")
        mobile = js("""let w=document.querySelector('iframe').contentWindow, root=w.document.documentElement;
                    return {viewport:w.innerWidth,available:root.clientWidth,content:root.scrollWidth};""")
        assert mobile['viewport'] == 390 and mobile['content'] == mobile['available'], mobile
        report['mobile_widths'] = mobile
        return report
    finally:
        call('DELETE',route)


def main():
    handler = functools.partial(QuietHandler, directory=str(SITE))
    with ThreadingHTTPServer(('127.0.0.1',0), handler) as server:
        Thread(target=server.serve_forever,daemon=True).start()
        with socket.socket() as reserve:
            reserve.bind(('127.0.0.1',0))
            port = reserve.getsockname()[1]
        with (OUT/'site-browser.log').open('a') as log:
            service = subprocess.Popen([shutil.which('geckodriver'),'--host','127.0.0.1','--port',str(port)],
                                       stdout=log,stderr=subprocess.STDOUT)
            try:
                report = exercise(f'http://127.0.0.1:{port}', f'http://127.0.0.1:{server.server_port}/')
            finally:
                service.terminate()
                service.wait(timeout=15)
                server.shutdown()
    with (OUT/'site-browser.json').open('x') as stream:
        json.dump(report,stream,indent=2)
        stream.write('\n')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
