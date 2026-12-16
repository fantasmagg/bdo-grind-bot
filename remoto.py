"""
Panel para el celular: la interfaz levanta un pequeño servidor web en la PC y desde el
celular (en el mismo Wi-Fi) se abre http://IP-de-la-PC:8765/?t=CLAVE para ver el estado,
el mapa con el personaje, las vueltas, el registro y pausar/detener.
Opcional: avisos al celular con ntfy (app gratis) cuando el bot se detiene.
"""
import json
import sys
import secrets
import socket
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def ip_local():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # no envía nada: solo elige la interfaz de salida
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def asegurar_config(cfg):
    r = cfg.setdefault("remoto", {})
    r.setdefault("activar", True)
    r.setdefault("puerto", 8765)
    if not r.get("clave"):
        r["clave"] = f"{secrets.randbelow(10 ** 6):06d}"
    r.setdefault("ntfy_tema", "")
    return r


def avisar(cfg, titulo, texto, prioridad="high"):
    """Notificación al celular con ntfy.sh (si hay tema configurado). No bloquea."""
    tema = (cfg.get("remoto") or {}).get("ntfy_tema", "").strip()
    if not tema:
        return

    def enviar():
        try:
            req = urllib.request.Request(f"https://ntfy.sh/{tema}", data=texto.encode("utf-8"), method="POST",
                                         headers={"Title": titulo.encode("utf-8").decode("latin-1", "ignore"),
                                                  "Priority": prioridad, "Tags": "crossed_swords"})
            urllib.request.urlopen(req, timeout=8).read()
        except Exception as e:
            print(f"   (no pude mandar el aviso al celular: {e})")
    threading.Thread(target=enviar, daemon=True).start()


def iniciar_servidor(app):
    """app: la interfaz (gui.App). Devuelve la URL para el celular, o None si no se pudo."""
    r = asegurar_config(app.cfg)
    if not r.get("activar", True):
        return None
    clave = r["clave"]

    class Manejador(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _origen(self):
            return self.client_address[0]

        def _anotar(self, codigo):
            # cada visita que no sea de la propia PC sale en el registro (para saber si el celular llega)
            o = self._origen()
            if o not in ("127.0.0.1", "::1") and urlparse(self.path).path in ("/", "/api/ruta"):
                print(f"   📱 visita al panel desde {o}: {'OK' if codigo == 200 else codigo}")

        def _ok(self, cuerpo, tipo="application/json"):
            datos = cuerpo.encode("utf-8") if isinstance(cuerpo, str) else cuerpo
            self.send_response(200)
            self.send_header("Content-Type", tipo + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)

        def _clave_ok(self, q):
            return secrets.compare_digest(q.get("t", [""])[0], clave)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if not self._clave_ok(q):
                self._anotar(403)
                self.send_response(403)
                self.end_headers()
                self.wfile.write("Falta la clave (?t=...)".encode("utf-8"))
                return
            self._anotar(200)
            if u.path == "/":
                self._ok(PAGINA, "text/html")
            elif u.path == "/api/estado":
                self._ok(json.dumps(app.estado_remoto(), ensure_ascii=False))
            elif u.path == "/api/ruta":
                self._ok(json.dumps(app.ruta_remota(), ensure_ascii=False))
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if not self._clave_ok(q):
                self.send_response(403)
                self.end_headers()
                return
            accion = u.path.rsplit("/", 1)[-1]
            if accion in ("iniciar", "pausar", "detener"):
                app.comandos.put(accion)
                self._ok(json.dumps({"ok": True}))
            else:
                self.send_response(404)
                self.end_headers()

    class Servidor(ThreadingHTTPServer):
        # en Windows "reuse address" deja que DOS interfaces abiertas usen el mismo puerto y el
        # celular termina hablando con la vieja: así la segunda falla y lo dice
        allow_reuse_address = sys.platform != "win32"
        daemon_threads = True

    try:
        srv = Servidor(("0.0.0.0", int(r.get("puerto", 8765))), Manejador)
    except OSError as e:
        print(f">> No pude abrir el panel del celular en el puerto {r.get('puerto')}: {e}. "
              "¿Hay otra interfaz abierta? Ciérrala (o cierra python en el Administrador de tareas).")
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://{ip_local()}:{r.get('puerto', 8765)}/?t={clave}"


PAGINA = r"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0f1117">
<title>BDO Grind Bot</title>
<style>
:root{--f:#0f1117;--p:#171a23;--p2:#1e2230;--b:#2a2f40;--t:#d7dae0;--d:#7d8597;--a:#7c5cff;--v:#3ddc97;--r:#ff5c7a;--n:#ffb547;--c:#4cc9f0}
*{box-sizing:border-box;margin:0}
body{background:var(--f);color:var(--t);font:15px/1.4 -apple-system,Segoe UI,Roboto,sans-serif;padding:14px 12px 40px}
h1{font-size:18px;display:flex;align-items:center;gap:10px}
.pill{font-size:13px;padding:4px 10px;border-radius:20px;background:var(--p2);font-weight:600}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:12px 0}
.k{background:var(--p);border:1px solid var(--b);border-radius:12px;padding:10px 12px}
.k small{color:var(--d);font-size:12px}.k b{display:block;font-size:22px;margin-top:2px}
.card{background:var(--p);border:1px solid var(--b);border-radius:14px;padding:10px;margin:10px 0}
canvas{width:100%;height:260px;display:block;border-radius:10px;background:#0b0d13}
.btns{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin:10px 0}
button{border:0;border-radius:12px;padding:14px 0;font-size:15px;font-weight:700;color:#08130e;background:var(--v)}
button.s{background:var(--p2);color:var(--t)}button.x{background:#3a1f28;color:#ffd0d9}
#log{font:12px/1.5 ui-monospace,Consolas,monospace;max-height:320px;overflow:auto;white-space:pre-wrap}
.e{color:var(--r)}.o{color:var(--c)}.m{color:#b388ff}.h{color:var(--n)}.g{color:var(--v);font-weight:700}.y{color:#ffd166}.q{color:var(--d)}
#err{color:var(--r);font-size:13px;margin-top:6px}
</style></head><body>
<h1>⚔ BDO Grind Bot <span class="pill" id="estado">…</span></h1>
<div class="grid">
 <div class="k"><small>Vuelta actual</small><b id="va">—</b></div>
 <div class="k"><small>Vueltas (sesión)</small><b id="vs">—</b></div>
 <div class="k"><small>Promedio / vuelta</small><b id="pr">—</b></div>
 <div class="k"><small>Última vuelta</small><b id="ul">—</b></div>
 <div class="k" id="kobj" style="display:none;grid-column:1/3"><small id="osub">Objetos</small><b id="ov">—</b></div>
</div>
<div class="btns"><button onclick="cmd('iniciar')">▶ Iniciar</button><button class="s" onclick="cmd('pausar')">⏸ Pausar</button><button class="x" onclick="cmd('detener')">■ Detener</button></div>
<div class="card"><canvas id="mapa"></canvas></div>
<div class="card"><div id="log"></div></div>
<div id="err"></div>
<script>
const T=new URLSearchParams(location.search).get('t');let ruta=null;
const $=id=>document.getElementById(id);
async function api(p,m){const r=await fetch(p+'?t='+T,{method:m||'GET'});if(!r.ok)throw new Error(r.status);return r.json()}
async function cmd(c){if(c==='detener'&&!confirm('¿Detener el bot?'))return;try{await api('/api/'+c,'POST');setTimeout(tic,400)}catch(e){$('err').textContent='No pude mandar la orden'}}
function color(l){l=l.replace(/^\d\d:\d\d:\d\d /,'');if(l.startsWith('>>')||/error/i.test(l))return'e';if(l.startsWith('== Vuelta'))return'g';if(/vida bajó/.test(l))return'h';if(/micro-pausa/.test(l))return'm';if(/ojos/.test(l))return'o';if(/atasc|paso libre/.test(l))return'y';if(/^\s+punto/.test(l))return'q';return''}
function dibujar(s){const c=$('mapa'),x=c.getContext('2d'),W=c.width=c.clientWidth*devicePixelRatio,H=c.height=c.clientHeight*devicePixelRatio;x.clearRect(0,0,W,H);
 if(!ruta||!ruta.pos.length)return;const P=ruta.pos;let a=1e9,b=1e9,A=-1e9,B=-1e9;for(const p of P){a=Math.min(a,p[0]);b=Math.min(b,p[1]);A=Math.max(A,p[0]);B=Math.max(B,p[1])}
 const z=.86*Math.min(W/Math.max(A-a,1),H/Math.max(B-b,1)),ox=W/2-(a+A)/2*z,oy=H/2-(b+B)/2*z,f=p=>[ox+p[0]*z,oy+p[1]*z];
 x.strokeStyle='#4a5a8c';x.lineWidth=3*devicePixelRatio;x.beginPath();P.forEach((p,i)=>{const[q,r]=f(p);i?x.lineTo(q,r):x.moveTo(q,r)});x.closePath();x.stroke();
 P.forEach((p,i)=>{const[q,r]=f(p),pe=ruta.pelear[i];x.fillStyle=pe?'#ff5c7a':'#8892b0';x.beginPath();x.arc(q,r,(pe?5:2.5)*devicePixelRatio,0,7);x.fill();
  if(i===s.punto){x.strokeStyle='#ffb547';x.lineWidth=2*devicePixelRatio;x.beginPath();x.arc(q,r,10*devicePixelRatio,0,7);x.stroke()}});
 if(s.yo){const[q,r]=f(s.yo);x.fillStyle='#4cc9f0';x.strokeStyle='#fff';x.lineWidth=2*devicePixelRatio;
  if(s.rumbo!==null){const g=s.rumbo*Math.PI/180,k=devicePixelRatio;x.beginPath();x.moveTo(q+14*k*Math.cos(g),r+14*k*Math.sin(g));x.lineTo(q+8*k*Math.cos(g+2.5),r+8*k*Math.sin(g+2.5));x.lineTo(q+8*k*Math.cos(g-2.5),r+8*k*Math.sin(g-2.5));x.closePath();x.fill();x.stroke()}
  else{x.beginPath();x.arc(q,r,6*devicePixelRatio,0,7);x.fill();x.stroke()}}}
async function tic(){try{if(!ruta)ruta=await api('/api/ruta');const s=await api('/api/estado');$('err').textContent='';
 const e=$('estado');e.textContent=s.estado;e.style.color={trabajando:'#3ddc97',pausa:'#ffb547',listo:'#4cc9f0'}[s.clase]||'#7d8597';
 $('va').textContent=s.vuelta||'—';$('vs').textContent=s.vueltas;$('pr').textContent=s.promedio||'—';$('ul').textContent=s.ultima||'—';
 if(s.objetos&&s.objetos[0]){$('kobj').style.display='';$('ov').textContent=s.objetos[0];$('osub').textContent=s.objetos[1]||'Objetos'}
 const L=$('log'),abajo=L.scrollTop+L.clientHeight>=L.scrollHeight-20;L.innerHTML=s.log.map(l=>'<div class="'+color(l)+'">'+l.replace(/&/g,'&amp;').replace(/</g,'&lt;')+'</div>').join('');if(abajo)L.scrollTop=L.scrollHeight;
 dibujar(s)}catch(e){$('err').textContent='Sin conexión con la PC…'}}
tic();setInterval(tic,2000);
</script></body></html>"""
