"""Exercise caller-isolated grants and read independent native toolkit results."""
from pathlib import Path
import os
import subprocess
import sys
import threading
import time
from desktop_control.compositor_trial import WindowGrant
from window_chooser_driver import select_in_chooser

lab, kwin = Path(sys.argv[1]), int(sys.argv[2])
if os.environ.get('WAYLAND_DISPLAY') != 'wayland-kde-lab' or os.environ.get('XDG_RUNTIME_DIR') != str(lab/'runtime'):
    raise RuntimeError('Use the private compositor fixture')

def wait(check, message):
    end = time.monotonic() + 6
    while time.monotonic() < end:
        if check(): return
        time.sleep(.05)
    raise RuntimeError(message)

def human(x,y, click=True):
    cmd = ['xdotool','mousemove',str(x),str(y)]
    if click: cmd.extend(['click','1'])
    subprocess.run(cmd,check=True)

def choose(grant, title):
    assert grant.call('Request') == (True,)
    select_in_chooser(kwin,title)
    wait(lambda: grant.call('State')==('approved',),'Selection failed')
    human(930,200)
    time.sleep(.35)

def frame(grant):
    value, = grant.call('Capture')
    assert value and value['width'] >= 100
    return value['frame']

def pointer_on_current_frame(grant, method, signature, *values):
    # GTK can still be redrawing its scrollbars or caret after the last input.
    # Obtain a fresh capture for the known fixture control after a refused frame.
    for _ in range(30):
        f = frame(grant)
        if grant.call(method, signature, (f, *values)) == (True,):
            return f
        time.sleep(.05)
    raise AssertionError(f"{method} could not act on a stable observed frame")

a,b,other = WindowGrant(),WindowGrant(),WindowGrant()
try:
    choose(a,'Approved A'); fa = frame(a)
    choose(b,'Approved B'); fb = frame(b)
    assert a.call('State')==b.call('State')==('approved',)
    assert other.call('SemanticTarget')==other.call('AccessibleTarget')==('','')
    assert other.call('WindowActions')==([],)
    assert b.call('Scroll','(siidd)',(fa,100,100,0.,2.))==(False,)
    assert a.call('Scroll','(siidd)',(fb,100,100,0.,2.))==(False,)
    for dx,dy in [(0.,0.),(.5,1.),(float('nan'),1.),(1.,11.)]:
        assert a.call('Scroll','(siidd)',(fa,100,100,dx,dy))==(False,)
    assert a.call('Scroll','(siidd)',(fa,-1,100,0.,2.))==(False,)
    assert a.call('Scroll','(siidd)',(fa,100,100,0.,2.))==(False,)
    assert a.call('Key','(s)',('Return',))==(False,)
    for g,tag in [(a,'A'),(b,'B')]:
        name,path = g.call('SemanticTarget')
        assert name.startswith(':') and f'/NativeWindow{tag}/window/' in path,(name,path)
        names, = g.call('WindowActions')
        assert 'mark' in names and not {'global','app.global','off','argument'}.intersection(names),names
        assert g.call('ActivateWindowAction','(s)',('global',))==(False,)
        assert g.call('ActivateWindowAction','(s)',('off',))==(False,)
        assert g.call('ActivateWindowAction','(s)',('argument',))==(False,)
        assert g.call('ActivateWindowAction','(s)',('mark',))==(True,)
        wait(lambda: (lab/f'marked-Approved {tag}').exists(),'Window-local action did not arrive')
    assert not (lab/'marked-Sibling A').exists()
    if os.environ.get('GTK_V7_LIBRARY_DIR'):
        sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'tests'/'compositor-seat'))
        from joint_semantics import verify
        verify(a, 'Mark Approved A', 'Mark Sibling A')
        wait(lambda: (lab/'clicked-Approved A').exists(),'Accessible button did not activate')
        assert not (lab/'clicked-Sibling A').exists()
    else:
        # GTK 4.18 publishes GActions but has no per-surface AT-SPI announcement.
        assert a.call('AccessibleTarget')==('','') and b.call('AccessibleTarget')==('','')
    text='human stays in notes. '*3
    operator = subprocess.Popen(['xdotool','type','--delay','60',text])
    errors=[]
    def scroll(g,tag):
        try:
            f = pointer_on_current_frame(g,'Scroll','(siidd)',120,160,2.,3.)
            assert g.call('Scroll','(siidd)',(f,120,160,2.,3.))==(False,)
            assert g.call('Type','(s)',('unfocused',))==(False,)
            for axis in 'xy':
                value=lab/f'scrolled-Approved {tag}-{axis}'
                wait(lambda: value.exists() and float(value.read_text() or '0')>0,'Missing native scroll '+str(value))
        except Exception as err: errors.append(err)
    workers=[threading.Thread(target=scroll,args=(g,t)) for g,t in [(a,'A'),(b,'B')]]
    for t in workers:t.start()
    for t in workers:t.join()
    if errors: raise errors[0]
    width, sx, sy, end_x = (int(v) for v in (lab/'slider-Approved B').read_text().split())
    assert 0 < sx < end_x < width
    shot, = b.call('Capture')
    assert b.call('Drag','(siiii)',(shot['frame'],sx,sy,shot['width'],sy)) == (False,)
    token = pointer_on_current_frame(b,'Drag','(siiii)',sx,sy,end_x,sy)
    assert b.call('Drag','(siiii)',(token,sx,sy,end_x,sy)) == (False,)
    assert b.call('Type','(s)',('forbidden',)) == (False,)
    wait(lambda: (lab/'dragged-Approved B').exists() and float((lab/'dragged-Approved B').read_text() or 0) > 75,
         'The native GTK slider did not move from its midpoint')
    assert not (lab/'dragged-Sibling A').exists() and not (lab/'dragged-Approved A').exists()
    keys = ('Return','BackSpace','Escape','Left','Right','Up','Down','Home','End','Delete',
            'Ctrl+a','Ctrl+z','Shift+Left','Shift+Right','Tab')
    pointer_on_current_frame(a,'Click','(sii)',120,14)
    for bad in ('Ctrl+c','Ctrl+v','Alt+F4','Ctrl+Alt+Delete'):
        assert a.call('Key','(s)',(bad,))==(False,)
    assert a.call('Type','(s)',('abcd',))==(True,)
    for key in ('Left','Shift+Left'):
        assert a.call('Key','(s)',(key,))==(True,)
    assert a.call('Type','(s)',('x',))==(True,)
    wait(lambda: (lab/'text-Approved A').exists() and (lab/'text-Approved A').read_text()=='abxd','Scoped selection/replacement did not reach GTK')
    assert a.call('Key','(s)',('Ctrl+a',))==(True,)
    assert a.call('Type','(s)',('replace',))==(True,)
    wait(lambda: (lab/'text-Approved A').exists() and (lab/'text-Approved A').read_text()=='replace','Ctrl+a did not select the approved entry')
    for bad in ('', 'do not type\n', 'do not type\u202e', 'a'*257):
        assert a.call('UnicodeType','(s)',(bad,)) == (False,)
    unicode_text = 'café Ελληνικά Nairobi ☃'
    if os.environ.get('GTK_V7_LIBRARY_DIR'):
        unicode_text += ' 🌍'
    else:
        assert a.call('UnicodeType','(s)',('untouched🌍',)) == (False,)
    # More than 26 distinct scalars forces a second temporary keymap.
    unicode_text += ' ' + ''.join(chr(0x410+i) for i in range(32))
    assert a.call('Key','(s)',('Ctrl+a',)) == (True,)
    assert a.call('UnicodeType','(s)',(unicode_text,)) == (True,)
    assert a.call('Type','(s)',(' X!',)) == (True,)
    wait(lambda: (lab/'text-Approved A').read_text() == unicode_text+' X!',
         'Unicode or subsequent restored-US keystrokes differed in the selected entry')
    for key in keys: assert a.call('Key','(s)',(key,))==(True,)
    wait(lambda: set(keys).issubset((lab/'keys-Approved A').read_text().splitlines()),'GTK did not receive every named key')
    assert (lab/'entered-Approved A').exists() and not (lab/'text-Sibling A').exists()
    assert operator.wait(timeout=10)==0
    wait(lambda: (lab/'peer-text').read_text()==text,'Physical text did not reach the peer')
    assert not (lab/'scrolled-Sibling A-y').exists()
    human(100,160)
    wait(lambda: a.call('State')==('closed',),'Human takeover did not revoke A')
    assert a.call('SemanticTarget')==('','') and a.call('WindowActions')==([],)
    assert a.call('ActivateWindowAction','(s)',('mark',))==(False,)
    assert b.call('State')==('approved',) and frame(b)
    select_in_chooser(kwin,'Stop window control')
    wait(lambda: b.call('State')==('closed',),'Native Stop did not revoke B')
    print('PASS: two concurrent native wheel grants, GTK slider drag, Unicode text, isolated editing keys, independent GTK action groups, physical typing, client-local takeover and visible Stop')
finally:
    for g in [a,b,other]:
        g.stop();g.bus.close_sync(None)
