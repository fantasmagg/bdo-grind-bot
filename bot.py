"""
Grind bot para Black Desert con ruta guiada por el minimapa.
Windows 10/11. Lo normal es usarlo desde la interfaz: doble clic en "Abrir interfaz.bat"
(pide administrador e instala lo que falta). Todo se calibra y configura desde ahí.

También funciona por consola (como administrador):
    python bot.py --calibrar            F7 = posición/color bajo el mouse (barra de HP y minimapa)
    python bot.py --probar-minimapa     comprueba que el minimapa se lee bien
    python bot.py --calibrar-giro       mide cuánto gira la cámara por pixel de mouse
    python bot.py --grabar              recorre tu ruta: F6 = punto, F5 = punto de pelea, F9 = guardar
    python bot.py                       F8 = iniciar/pausar, F9 = detener

Sin ruta grabada se queda quieto repitiendo la rotación.
"""
import argparse
import datetime
import json
import math
import random
import statistics
import sys
import threading
import time
from pathlib import Path

import cv2
import mss
import numpy as np

import hpnum
import vision as V

if sys.platform == "win32":
    import ctypes

    import keyboard
    import pydirectinput as pdi

    pdi.PAUSE = 0
    pdi.FAILSAFE = False
    user32 = ctypes.windll.user32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        user32.SetProcessDPIAware()

NUEVO_MSS = getattr(mss, "MSS", None) or mss.mss  # mss nuevo usa MSS
VK_F = {f"f{i}": 0x6F + i for i in range(1, 13)}  # F1..F12
MOUSE = {"lmb": "left", "rmb": "right", "mmb": "middle"}
AQUI = Path(__file__).resolve().parent


# ---------- Windows ----------

def posicion_cursor():
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    p = POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def titulo_ventana_activa():
    hwnd = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


# La interfaz lo activa para cancelar una grabación de ruta o la calibración del giro sin guardar.
CANCELAR = threading.Event()


def tecla_pulsada(nombre):
    return bool(user32.GetAsyncKeyState(VK_F[nombre]) & 0x8000)


def es_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ---------- config y ruta ----------

def cargar_config(ruta):
    return json.loads(Path(ruta).read_text(encoding="utf-8"))


def guardar_config(ruta, cfg):
    Path(ruta).write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def carpeta_ruta(cfg):
    return (AQUI / cfg["carpeta_ruta"]).resolve()


def cargar_ruta(cfg, mm):
    carpeta = carpeta_ruta(cfg)
    archivo = carpeta / "ruta.json"
    if not archivo.exists():
        return []
    puntos = json.loads(archivo.read_text(encoding="utf-8"))
    for i, p in enumerate(puntos):
        p["i"] = i
        gris = cv2.imread(str(carpeta / p["img"]), cv2.IMREAD_GRAYSCALE)
        p["gris"] = gris
        p["feats"] = mm.features(gris)
    return puntos


def guardar_ruta(cfg, puntos):
    carpeta = carpeta_ruta(cfg)
    archivo = carpeta / "ruta.json"
    copia = carpeta / "ruta_original.json"
    if archivo.exists() and not copia.exists():
        copia.write_text(archivo.read_text(encoding="utf-8"), encoding="utf-8")
    limpio = [{k: v for k, v in p.items() if k not in ("feats", "i", "gris", "paso_px", "correr")} for p in puntos]
    archivo.write_text(json.dumps(limpio, indent=2), encoding="utf-8")


# ---------- bot ----------

class Bot:
    def __init__(self, cfg):
        self.cfg = cfg
        self.sct = NUEVO_MSS()
        mmc = cfg["minimapa"]
        self.mm = (V.Minimapa(mmc["ancho"], mmc["alto"], cfg["minimapa_circular"],
                              cfg.get("minimapa_ignorar", [])) if mmc["ancho"] else None)
        self.activo = False
        self.salir = False
        self.pulsadas = set()
        self.ultima_pocion = 0.0
        self.ultima_lectura = 0.0
        self.ultimo_hp = 1.0
        self.critico_desde = None
        self.inicio = None
        self.rumbo_est = None   # rumbo estimado (minimapa fijo), se conserva entre tramos
        self.velocidad = None   # px de minimapa por segundo al caminar
        self.desvio = None      # captura del último desatasco del tramo actual
        self.desvio_pelea = np.zeros(2)  # dónde pararse respecto al punto de pelea original
        self.corriendo = False  # Shift pulsado ahora mismo
        self.saltos_seguidos = 0  # puntos saltados seguidos por no poder llegar
        self.punto_vacio = False  # el punto de pelea actual no tenía mobs al acercarse
        self.vuelta = None        # estadísticas de la vuelta en curso
        self.n_vuelta = 0
        self.puntos_stats = cargar_stats_puntos()
        historial_busquedas(self.puntos_stats)
        historial_distancias(self.puntos_stats)
        self.tramo = None          # medidas del tramo (de un punto al siguiente) en curso
        self.traza = None          # archivo traza_*.csv (una fila por lectura del minimapa)
        self.mobs_al_llegar = None
        self.sigue_de_largo = False  # el último tramo acabó en un punto de paso sin soltar teclas
        self.retraso_medido = None   # lo que tarda el minimapa en mostrar un giro (medido al arrancar)
        self.punto_actual = None     # punto de pelea en el que estamos (para que los ojos aprendan)
        self.reubicaciones = []      # horas en que tuvo que reubicarse (tope por si no hay salida)
        self.ultimo_lado = None      # lado (a/d) del último desatasco, para recordar si funcionó
        self.punto_sig = None        # punto que viene después del actual (para soltar Shift antes)
        self.tramo_atascos_ultimo = 0
        self.pos_gui = None          # (punto, vector jugador->punto, hora) para el mapa de la interfaz
        self.vida_llegada = None     # lectura de la vida al llegar al punto (antes de pegar)
        self.vida_ref = None         # última lectura del número de vida (seguro de vida)
        self.vias_olvidadas = set()  # puntos de navegacion.olvidar_vias ya limpiados en esta sesión
        self.limite_tramo = None     # hora límite para el tramo en curso (cazar packs)
        self.candidatos_caza = []    # packs vistos durante la pelea (vector desde el jugador, mobs)
        self.via_offset = None       # desvío virtual en curso (posición libre respecto al punto)
        self.pos_atasco = None       # dónde estaba (respecto al punto) al atascarse
        self.llegada = None          # datos de la llegada a un punto de pelea (llegadas.csv)
        self.golpe_antes = None      # mobs del pack justo antes del golpe (para evaluar el golpe)
        self.quieto = False          # si la última espera terminó con el personaje parado
        self.giros_recientes = []  # (hora, grados): giros que el minimapa quizá aún no muestra
        self.t_solto_shift = 0.0
        self.vel_corriendo = None  # px de minimapa por segundo corriendo
        self.n_capturas = None  # capturas de pantalla guardadas (para el detector de mobs)
        self.ultimo_temporizado = {i: 0.0 for i in range(len(cfg.get("temporizados", [])))}
        self.casts_desde_pausa = 0
        self.proxima_pausa = None
        self.puntos_desde_izq = 0   # puntos de pelea desde los últimos clics izquierdos
        self.proximo_izq = None

    # --- control ---
    def alternar(self):
        self.activo = not self.activo
        if self.activo:
            self.inicio = self.inicio or time.time()
            print(f">> Iniciado [{datetime.datetime.now():%H:%M:%S}]")
        else:
            self.soltar_todo()
            print(f">> Pausado [{datetime.datetime.now():%H:%M:%S}]")

    def detener(self, motivo="tecla de pánico"):
        ya = self.salir
        self.activo = False
        self.salir = True
        self.soltar_todo()
        print(f">> Detenido ({motivo}) [{datetime.datetime.now():%H:%M:%S}]")
        if not ya and "perdió la ruta" not in motivo:
            self.cerrar_vuelta(parcial=True)

    def vigilar_teclas(self):
        """F8/F9. Mientras el bot trabaja, la tecla tiene que mantenerse pulsada
        'seg_tecla_sostenida' (0.3 s) para contar: así un toque fantasma de F9 (otro programa
        con ese atajo, un pico del teclado) no lo detiene ni lo pausa estando solo."""
        sostener = self.cfg.get("seg_tecla_sostenida", 0.3)
        desde, hecho = {}, {}
        acciones = ((self.cfg["tecla_iniciar"], self.alternar),
                    (self.cfg["tecla_salir"], lambda: self.detener(f"{self.cfg['tecla_salir'].upper()} pulsada")))
        while not self.salir:
            ahora = time.time()
            for nombre, accion in acciones:
                if tecla_pulsada(nombre):
                    desde.setdefault(nombre, ahora)
                    # en pausa, F8 basta con un toque para arrancar
                    necesita = 0.0 if (nombre == self.cfg["tecla_iniciar"] and not self.activo) else sostener
                    if not hecho.get(nombre) and ahora - desde[nombre] >= necesita:
                        hecho[nombre] = True
                        accion()
                else:
                    if nombre in desde and not hecho.get(nombre) and ahora - desde[nombre] > 0:
                        print(f"   (ignoré un toque corto de {nombre.upper()}: mantenla pulsada para que cuente)")
                    desde.pop(nombre, None)
                    hecho[nombre] = False
            time.sleep(0.03)

    # --- input ---
    def bajar(self, t):
        if t in MOUSE:
            pdi.mouseDown(button=MOUSE[t])
        else:
            pdi.keyDown(t)
        self.pulsadas.add(t)

    def subir(self, t):
        if t in MOUSE:
            pdi.mouseUp(button=MOUSE[t])
        else:
            pdi.keyUp(t)
        self.pulsadas.discard(t)

    def soltar_todo(self):
        for t in list(self.pulsadas):
            self.subir(t)
        self.corriendo = False

    def tocar(self, t, seg=0.05):
        self.bajar(t)
        time.sleep(seg)
        self.subir(t)

    def mover_mouse(self, dx):
        pdi.moveRel(dx, 0, relative=True)

    def girar(self, grados):
        """Gira la cámara (y el personaje al caminar). Positivo = a la derecha."""
        if self.tramo is not None:
            self.tramo["giros"] += abs(grados)
            self.tramo["giro_max"] = max(self.tramo["giro_max"], abs(grados))
        px = grados / self.cfg["grados_por_px"]
        paso = 40 if px > 0 else -40
        while abs(px) > 1:
            d = paso if abs(px) > abs(paso) else px
            self.mover_mouse(int(round(d)))
            px -= d
            time.sleep(0.004)
        # se anota al terminar de mover el mouse: desde aquí cuenta el retraso del minimapa
        self.giros_recientes.append((time.time(), grados))

    # --- pantalla ---
    def capturar(self, r):
        return np.asarray(self.sct.grab(
            {"left": r["x"], "top": r["y"], "width": r["ancho"], "height": r.get("alto", 1)}))[:, :, :3]

    def guardar_minimapa(self, etapa, bgr=None):
        """Diagnóstico: guarda el minimapa (recorte pequeño) en cada etapa de la pelea de cada punto
        (al llegar, tras el golpe, tras cada giro de mirar alrededor, al irse) y anota en
        minimapas.csv cuántos puntos rojos ve en total y cerca del punto."""
        d = self.cfg.get("diagnostico_minimapa", {})
        p = self.punto_actual
        if not d.get("activar") or p is None:
            return
        try:
            if bgr is None:
                bgr = self.capturar_minimapa_bgr()
            carpeta = AQUI / d.get("carpeta", "minimapas")
            carpeta.mkdir(parents=True, exist_ok=True)
            self.n_minimapas = getattr(self, "n_minimapas", 0) + 1
            if self.n_minimapas % 50 == 1:  # de vez en cuando borra las más viejas
                viejas = sorted(carpeta.glob("*.png"))
                for f in viejas[:max(0, len(viejas) - d.get("max", 3000))]:
                    try:
                        f.unlink()
                    except Exception:
                        pass
            ahora = datetime.datetime.now()
            img = p.get("img", f"p{p['i']}").replace(".png", "")
            nombre = f"{ahora:%Y%m%d_%H%M%S}_{ahora.microsecond // 1000:03d}_v{self.n_vuelta}_{img}_{etapa}.png"
            cv2.imwrite(str(carpeta / nombre), bgr)
            mobs = V.detectar_mobs(bgr, self.cfg.get("minimapa_ignorar", []))
            total = sum(n for _, n in mobs)
            cerca = ""
            try:
                r = self.mm.localizar(p["feats"], V.Minimapa.gris(bgr))
                if r is not None:
                    radio = self.cfg.get("ojos", {}).get("centrar_pack", {}).get("radio_px", 10)
                    cerca = sum(n for m, n in mobs if math.hypot(*(np.asarray(m) - np.asarray(r[0]))) <= radio)
            except Exception:
                pass
            rumbo = "" if self.rumbo_est is None else f"{self.rumbo_est:.0f}"
            escribir_csv("minimapas.csv", ["fecha", "vuelta", "punto", "img", "etapa", "rojos_total",
                                           "rojos_cerca_punto", "rumbo", "archivo"],
                         [f"{ahora:%Y-%m-%d %H:%M:%S}", self.n_vuelta, p["i"], p.get("img", ""), etapa, total,
                          cerca, rumbo, nombre])
        except Exception as e:
            print(f"   (no pude guardar el minimapa: {e})")

    def guardar_captura(self, etiqueta):
        """Guarda la pantalla completa (para entrenar el detector de mobs). Solo si
        "capturas.activar" es true en config, y hasta "capturas.max" imágenes."""
        c = self.cfg.get("capturas", {})
        if not c.get("activar"):
            return
        solo = c.get("puntos")  # si hay lista, solo en esos puntos (para revisar un sitio concreto)
        p = self.punto_actual
        if solo and (p is None or p.get("img") not in solo):
            return
        if p is not None:
            etiqueta = f"{p.get('img', p['i']).replace('.png', '')}_v{self.n_vuelta}_{etiqueta}"
        carpeta = AQUI / c.get("carpeta", "capturas")
        if self.n_capturas is None:
            carpeta.mkdir(parents=True, exist_ok=True)
            self.n_capturas = len(list(carpeta.glob("*.jpg")))
        if self.n_capturas >= c.get("max", 400):
            return
        try:
            img = np.asarray(self.sct.grab(self.sct.monitors[c.get("monitor", 1)]))[:, :, :3]
            nombre = f"{datetime.datetime.now():%Y%m%d_%H%M%S}_{self.n_capturas:04d}_{etiqueta}.jpg"
            cv2.imwrite(str(carpeta / nombre), np.ascontiguousarray(img), [cv2.IMWRITE_JPEG_QUALITY, 90])
            self.n_capturas += 1
            print(f"   captura {self.n_capturas}/{c.get('max', 400)} ({etiqueta})")
            if self.n_capturas == c.get("max", 400):
                print(f"   capturas: llegué a {self.n_capturas}, dejo de guardar")
        except Exception as e:  # una captura fallida no debe parar el bot
            print(f"   (no pude guardar captura: {e})")

    def capturar_minimapa_bgr(self):
        return np.ascontiguousarray(self.capturar(self.cfg["minimapa"]))

    def capturar_minimapa(self):
        return V.Minimapa.gris(self.capturar_minimapa_bgr())

    def retraso_minimapa(self):
        r = self.cfg["navegacion"].get("retraso_minimapa_seg", "auto")
        if isinstance(r, (int, float)):
            return float(r)
        return self.retraso_medido if self.retraso_medido is not None else 0.12

    def medir_retraso(self, veces=6, grados=45):
        """Con el personaje quieto, gira la cámara a un lado y al otro y cronometra cuánto tarda
        el cono del minimapa en mostrarlo. Ese tiempo se usa para no corregir dos veces el mismo
        giro (lo que hace zigzaguear). Termina mirando hacia donde empezó."""
        nav = self.cfg["navegacion"]
        if (self.cfg["minimapa_gira"] or not nav.get("rumbo_por_cono", True)
                or nav.get("retraso_minimapa_seg", "auto") != "auto"):
            return
        ign = self.cfg.get("minimapa_ignorar", [])
        medidas = []
        try:
            for k in range(veces):
                g = grados if k % 2 == 0 else -grados
                a0, c0 = V.rumbo_cono(self.capturar_minimapa_bgr(), ign)
                if a0 is None or c0 < nav.get("cono_contraste_min", 15):
                    break
                self.girar(g)
                t0 = time.time()  # el mouse ya terminó de moverse
                while time.time() - t0 < 0.6:
                    a, _ = V.rumbo_cono(self.capturar_minimapa_bgr(), ign)
                    if a is not None and abs(V.envolver(a - a0)) >= 0.8 * abs(g):
                        medidas.append(time.time() - t0)
                        break
                    time.sleep(0.008)
                if not self.esperar(0.12):
                    return
        except Exception as e:
            print(f"   (no pude medir el retraso del minimapa: {e})")
        self.giros_recientes = []
        if len(medidas) >= 3:
            self.retraso_medido = min(0.4, statistics.median(medidas))
            print(f"Retraso del minimapa: {self.retraso_medido:.2f} s (medido {len(medidas)} veces:"
                  f" {', '.join(f'{m:.2f}' for m in medidas)})")
        else:
            print("Retraso del minimapa: no se pudo medir (¿minimapa tapado?); uso 0.12 s")
            self.retraso_medido = 0.12

    def leer_rumbo_cono(self, bgr):
        """Rumbo de la cámara leído del cono del minimapa (solo minimapa fijo, norte arriba).
        Si se lee bien, actualiza rumbo_est y lo devuelve; si no, None."""
        nav = self.cfg["navegacion"]
        if self.cfg["minimapa_gira"] or not nav.get("rumbo_por_cono", True):
            return None
        ang, contraste = V.rumbo_cono(bgr, self.cfg.get("minimapa_ignorar", []))
        if ang is None or contraste < nav.get("cono_contraste_min", 15):
            return None
        # el minimapa muestra lo de hace un instante: suma los giros que ya mandamos y que
        # todavía no se ven (si no, corrige dos veces el mismo error y zigzaguea)
        ahora = time.time()
        retraso = self.retraso_minimapa()
        self.giros_recientes = [(t, g) for t, g in self.giros_recientes if ahora - t < retraso]
        ang = V.envolver(ang + sum(g for _, g in self.giros_recientes))
        self.rumbo_est = ang
        return ang

    def leer_hp(self):
        b = self.cfg["barra_hp"]
        fila = self.capturar(b)[0].astype(int)
        r, g, bl = self.cfg["color_hp"]
        tol = self.cfg["tolerancia_color"]
        llenos = ((abs(fila[:, 2] - r) <= tol) & (abs(fila[:, 1] - g) <= tol)
                  & (abs(fila[:, 0] - bl) <= tol))
        idx = np.flatnonzero(llenos)
        return 0.0 if idx.size == 0 else (idx[-1] + 1) / b["ancho"]

    def ventana_ok(self):
        return self.cfg["titulo_ventana"].lower() in titulo_ventana_activa().lower()

    # --- vigilancia: HP, pociones, buffs, paradas ---
    def revisar(self):
        ahora = time.time()
        if ahora - self.ultima_lectura < 0.25:
            return
        self.ultima_lectura = ahora
        c = self.cfg

        if not self.ventana_ok():
            print(">> La ventana del juego no está activa; pausando.")
            self.activo = False
            self.soltar_todo()
            return

        if c["max_minutos"] and ahora - self.inicio > c["max_minutos"] * 60:
            self.detener("tiempo máximo alcanzado")
            return

        hp = self.ultimo_hp = self.leer_hp()
        if hp < c["hp_pocion"] and ahora - self.ultima_pocion > c["cooldown_pocion"]:
            self.tocar(c["tecla_pocion"])
            self.ultima_pocion = ahora
            print(f"   HP {hp:.0%} -> poción")

        if hp < c["hp_critico"]:
            self.critico_desde = self.critico_desde or ahora
            if ahora - self.critico_desde > c["segundos_critico"]:
                self.detener(f"HP bajo {c['hp_critico']:.0%} por {c['segundos_critico']} s "
                             "(o barra no visible: ¿muerto o mala calibración?)")
                return
        else:
            self.critico_desde = None

        for i, t in enumerate(c.get("temporizados", [])):
            if ahora - self.ultimo_temporizado[i] > t["cada_min"] * 60:
                self.tocar(t["tecla"])
                self.ultimo_temporizado[i] = ahora
                print(f"   {t['nombre']} ({t['tecla']})")

    def esperar(self, segundos):
        fin = time.time() + segundos
        while time.time() < fin:
            if not self.activo or self.salir:
                return False
            self.revisar()
            time.sleep(0.02)
        return self.activo and not self.salir

    # --- combate ---
    def jitter(self, base, minimo=None):
        """Variación humana de un tiempo: gauss(0, jitter), entre 0.6x y 1.8x de la base.
        Con 'minimo' nunca baja de ese valor (para no cortar la animación de la skill)."""
        j = self.cfg.get("combate", {}).get("jitter", 0.0)
        if base <= 0 or j <= 0:
            return base
        v = min(max(base * (1 + random.gauss(0, j)), 0.6 * base), 1.8 * base)
        return v if minimo is None else max(v, minimo)

    def ejecutar_paso(self, paso):
        for t in paso["teclas"]:
            self.bajar(t)
            time.sleep(0.03)
        ok = self.esperar(self.jitter(paso["mantener"]))
        for t in reversed(paso["teclas"]):
            self.subir(t)
        return ok and self.esperar(self.jitter(paso["espera"], minimo=paso["espera"]))

    def ciclo_rotacion(self):
        for paso in self.cfg["rotacion"]:
            if not self.ejecutar_paso(paso):
                return False
        return True

    def casts_de_un_punto(self):
        """1, 2 o 3 casts según los pesos de config (por defecto 15/55/30 %)."""
        pesos = self.cfg["combate"]["casts_por_punto"]
        return random.choices(range(1, len(pesos) + 1), weights=pesos)[0]

    # --- estadísticas por vuelta ---
    def nueva_vuelta(self):
        self.n_vuelta += 1
        self.vuelta = {"n": self.n_vuelta, "inicio": datetime.datetime.now(), "caminando": 0.0,
                       "peleando": 0.0, "desatascando": 0.0, "peleas": 0, "vacios": 0, "casts": 0,
                       "extra": 0, "por_giro": 0, "giros": 0, "atascos": 0, "peleas_bloqueo": 0,
                       "reubicaciones": 0, "saltos": 0, "alcanzados": 0, "dejados": 0,
                       "sin_cambio": 0, "centrados": 0, "encarados": 0, "cazas": 0, "seg_cazando": 0.0, "miradas_pausa": 0, "miradas_vida": 0, "golpes": 0, "golpes_limpios": 0, "llegadas": 0, "pasados": 0, "seg_volver": 0.0, "px_pasado": 0.0,
                       "por_punto": {}, "tramos": []}

    def anotar(self, clave, valor=1):
        if self.vuelta is not None:
            self.vuelta[clave] += valor

    def mobs_a_la_vista(self, radio):
        try:
            bgr = self.capturar_minimapa_bgr()
            return sum(n for v, n in V.detectar_mobs(bgr, self.cfg.get("minimapa_ignorar", []))
                       if math.hypot(*v) <= radio)
        except Exception:
            return 0

    def cerrar_vuelta(self, parcial=False):
        v = self.vuelta
        if v is None:
            return
        total = v["caminando"] + v["peleando"]
        if total < 1:
            return

        def mmss(x):
            return f"{int(x // 60)}:{int(x % 60):02d}"

        def pct(x):
            return f"{100 * x / total:.0f}%"

        lentos = sorted(v["por_punto"].items(), key=lambda kv: -kv[1])[:3]
        print(f"== Vuelta {v['n']}{' (incompleta)' if parcial else ''}: {mmss(total)} | caminando "
              f"{mmss(v['caminando'] - v['desatascando'])} ({pct(v['caminando'] - v['desatascando'])}), "
              f"peleando {mmss(v['peleando'])} ({pct(v['peleando'])}), desatascando "
              f"{mmss(v['desatascando'])} ({pct(v['desatascando'])})")
        print(f"   peleas {v['peleas']} + {v['vacios']} vacíos saltados | casts {v['casts']} + {v['extra']} extra (ojos;"
              f" {v['por_giro']} gracias a mirar alrededor, {v['giros']} giros)"
              f" | mobs dejados a la vista {v['dejados']} | atascos {v['atascos']}, saltos {v['saltos']},"
              f" dados por alcanzados {v['alcanzados']}, peleas por bloqueo {v['peleas_bloqueo']},"
              f" reubicaciones {v['reubicaciones']}")
        if lentos:
            print("   puntos más lentos: " + ", ".join(f"{k} ({t:.0f} s)" for k, t in lentos))
        if v["llegadas"]:
            f = self.puntos_stats.get("_frenada", {})
            print(f"   llegadas a peleas: {v['llegadas']}, me pasé en {v['pasados']}"
                  + (f" (media {v['px_pasado'] / v['pasados']:.1f} px, {v['seg_volver']:.1f} s en volver)"
                     if v["pasados"] else "")
                  + (f" | frenada aprendida: sprint {f.get('sprint', '-')} s, caminando {f.get('camina', '-')} s"
                     if self.cfg["navegacion"].get("aprender_frenada") else "")
                  + (f" | {v['sin_cambio']} veces dejé puntos rojos que no morían" if v["sin_cambio"] else "")
                  + (f" | me acerqué al pack en {v['centrados']} puntos" if v["centrados"] else "")
                  + (f" | me giré hacia el punto (había quedado detrás) en {v['encarados']}" if v["encarados"] else "")
                  + (f" | golpes que dejaron el pack limpio: {v['golpes_limpios']}/{v['golpes']}" if v["golpes"] else "")
                  + (f" | packs cazados fuera de la ruta: {v['cazas']} ({v['seg_cazando']:.0f} s)" if v["cazas"] else "")
                  + (f" | la vida bajó y miré alrededor: {v['miradas_vida']}" if v["miradas_vida"] else ""))
        tr = [x for x in v["tramos"] if x[1] == "llego"]
        if tr:
            dur = sum(x[2] for x in tr)
            corr = sum(x[3] for x in tr)
            errs = [x[5] for x in tr if x[0] == "pelea" and x[5] is not None]
            lect = sum(x[6] for x in tr)
            print(f"   movimiento: camina {fmt(self.velocidad, 0)} px/s, corre {fmt(self.vel_corriendo, 0)} px/s, "
                  f"corriendo {100 * corr / dur:.0f}% del tiempo | giros {sum(x[4] for x in tr) / len(tr):.0f}°/tramo"
                  f" | llegada a peleas: {fmt(sum(errs) / len(errs) if errs else None)} px de media | "
                  f"{lect / dur:.0f} lecturas/s | retraso minimapa {self.retraso_minimapa():.2f} s")
        guardar_vuelta_csv(v, total, parcial)
        guardar_stats_puntos(self.puntos_stats)
        if self.traza is not None:
            self.traza.flush()

    def trazar(self, fase, punto, v):
        """Una fila de traza: dónde está el punto respecto al jugador en este instante."""
        if not self.cfg.get("estadisticas", {}).get("traza", True):
            return
        try:
            if self.traza is None:
                CARPETA_STATS.mkdir(exist_ok=True)
                f = CARPETA_STATS / f"traza_{datetime.datetime.now():%Y%m%d_%H%M%S}.csv"
                self.traza = f.open("w", encoding="utf-8")
                self.traza.write("t,vuelta,punto,tipo,fase,vx,vy,dist,rumbo,shift,w\n")
            tipo = ("caza" if punto.get("caza") else "desvio" if punto.get("via") else "pelea" if punto["pelear"]
                    else "aprendido" if punto.get("aprendido") else "paso")
            avanzar = self.cfg["navegacion"]["tecla_avanzar"]
            rumbo = "" if self.rumbo_est is None else f"{self.rumbo_est:.1f}"
            self.traza.write(f"{time.time():.3f},{self.n_vuelta},{punto['i']},{tipo},{fase},{v[0]:.2f},{v[1]:.2f},"
                             f"{math.hypot(*v):.2f},{rumbo},{int(self.corriendo)},{int(avanzar in self.pulsadas)}\n")
        except Exception as e:
            print(f"   (traza desactivada: {e})")
            self.cfg.setdefault("estadisticas", {})["traza"] = False

    def abrir_tramo(self, punto):
        self.tramo = {"t0": time.time(), "punto": punto["i"], "img": punto.get("img", ""),
                      "tipo": ("caza" if punto.get("caza") else "desvio" if punto.get("via") else "pelea" if punto["pelear"]
                               else "aprendido" if punto.get("aprendido") else "paso"),
                      "dist_ini": None, "lecturas": 0, "t_shift": 0.0, "t_prev": None, "giros": 0.0,
                      "giro_max": 0.0, "atascos": 0, "dist_suelta_w": None, "dist_final": None,
                      "ajustes": 0, "vacio": False}

    def cerrar_tramo(self, resultado):
        t = self.tramo
        self.tramo = None
        self.tramo_atascos_ultimo = t["atascos"] if t is not None else 0
        if t is None or not self.cfg.get("estadisticas", {}).get("activar", True):
            return
        dur = time.time() - t["t0"]
        res = {True: "llego", False: "fallo", None: "pausa"}.get(resultado, str(resultado))
        tipo = "vacio" if t["vacio"] else t["tipo"]
        fila = [f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}", self.n_vuelta, t["punto"], t["img"], tipo, res,
                f"{dur:.2f}", fmt(t["dist_ini"]), f"{t['t_shift']:.2f}", f"{t['t_shift'] / dur if dur else 0:.2f}",
                fmt(self.velocidad), fmt(self.vel_corriendo), f"{t['giros']:.0f}", f"{t['giro_max']:.0f}",
                t["atascos"], fmt(t["dist_suelta_w"]), fmt(t["dist_final"]), t["ajustes"], t["lecturas"],
                f"{t['lecturas'] / dur if dur else 0:.1f}"]
        escribir_csv("tramos.csv", ["fecha", "vuelta", "punto", "img", "tipo", "resultado", "segundos",
                                     "dist_inicial", "seg_corriendo", "frac_corriendo", "vel_camina",
                                     "vel_corre", "grados_girados", "giro_max", "atascos", "dist_al_soltar_w",
                                     "dist_final", "ajustes", "lecturas", "lecturas_por_seg"], fila)
        if self.vuelta is not None:
            self.vuelta["tramos"].append((tipo, res, dur, t["t_shift"], t["giros"], t["dist_final"], t["lecturas"]))
        # distancia típica con la que arranca cada tramo (para soltar Shift antes de puntos pegados)
        if res == "llego" and t["dist_ini"] is not None and t["atascos"] == 0 and t["tipo"] not in ("desvio", "caza"):
            sp = self.puntos_stats.get(t["img"] or f"p{t['punto']}")
            if sp is not None:
                d0 = sp.get("dist_ini_med")
                sp["dist_ini_med"] = round(t["dist_ini"] if d0 is None else 0.7 * d0 + 0.3 * t["dist_ini"], 1)

    def stats_punto(self, punto):
        return self.puntos_stats.setdefault(punto.get("img", f"p{punto['i']}"), {"visitas": 0, "vacios": 0, "extra": 0,
                                                            "segundos": 0.0, "dejados": 0})

    # --- ojos: mobs en el minimapa ---
    def mobs_cerca(self, bgr=None, radio=None):
        """Mobs (puntos rojos del minimapa) a menos de ojos.radio_px, del más cercano al más lejano:
        [(distancia, vector, cantidad estimada)]."""
        o = self.cfg.get("ojos", {})
        try:
            if bgr is None:
                bgr = self.capturar_minimapa_bgr()
            mobs = V.detectar_mobs(bgr, self.cfg.get("minimapa_ignorar", []))
        except Exception as e:  # una lectura fallida no debe parar el bot: pelea a ciegas
            print(f"   (ojos: no pude leer el minimapa: {e})")
            return []
        radio = o.get("radio_px", 25) if radio is None else radio
        cerca = [(math.hypot(*v), v, n) for v, n in mobs if math.hypot(*v) <= radio]
        return sorted(cerca, key=lambda m: m[0])

    def plan_busqueda(self, paso):
        """Cómo mirar alrededor en este punto, según lo aprendido en visitas anteriores.
        Devuelve (sentido del primer giro: +1 derecha / -1 izquierda, mirar: bool, motivo)."""
        o = self.cfg.get("ojos", {})
        p = self.punto_actual
        if p is None or paso <= 0:
            return 1, True, ""
        sp = self.stats_punto(p)
        der, izq = sp.get("hallazgo_der", 0), sp.get("hallazgo_izq", 0)
        sentido = -1 if izq > der else 1
        busquedas = sp.get("busquedas", 0)
        hallazgos = der + izq + sp.get("hallazgos_sin_lado", 0)
        tasa = hallazgos / busquedas if busquedas else 0.0
        tranquilo = (busquedas >= o.get("tranquilo_tras_visitas", 4)
                     and (hallazgos == 0 or (busquedas >= 8 and tasa < o.get("tasa_tranquilo", 0.12))))
        if tranquilo and random.random() > o.get("revisar_tranquilos", 0.34):
            return sentido, False, (f"punto tranquilo (al mirar alrededor casi nunca hay nada: {hallazgos} mobs en "
                                    f"{busquedas} búsquedas): hoy no miro")
        return sentido, True, ""

    def leer_vida(self):
        """Lee el número de vida ("3716 / 3716"). None si no se pudo leer."""
        c = self.cfg.get("vida_numero", {})
        if not c.get("activar"):
            return None
        # dos lecturas seguidas: la barra tiene brillos que se mueven y a veces tocan los números;
        # si cualquiera de las dos ve la vida llena, está llena
        lecturas = []
        for k in range(2):
            try:
                r = hpnum.leer(np.ascontiguousarray(self.capturar(c)))
            except Exception:
                r = None
            if r is not None:
                if r["llena"]:
                    return r
                lecturas.append(r)
            if k == 0:
                time.sleep(0.05)
        if len(lecturas) < 2:
            return lecturas[0] if lecturas and c.get("una_lectura_basta") else None
        a, b = lecturas
        # para comparar entre puntos vale la que coincide con la otra; si no coinciden, la 2.ª
        return b

    def vida_bajo(self, antes, ahora):
        """True si la vida bajó entre dos lecturas. Sin leer los dígitos: si ahora está llena no
        bajó; si antes estaba llena y ahora no, bajó; si ninguna está llena y el número cambió,
        se toma como que bajó (más vale mirar de más)."""
        if antes is None or ahora is None or ahora["llena"]:
            return False
        if antes["llena"]:
            return True
        return not hpnum.mismo_numero(antes["actual"], ahora["actual"])

    def seguro_vida(self):
        """Tras el golpe del punto: si la vida bajó desde el punto anterior, mira alrededor (sin
        moverse) y, si hay alguien pegado, le tira UN golpe. Devuelve (miró, ok)."""
        c = self.cfg.get("vida_numero", {})
        ahora = self.leer_vida()
        llegada, self.vida_llegada = self.vida_llegada, None
        antes, self.vida_ref = self.vida_ref, ahora
        # la vida se recupera rápido (al pegar se cura): se mira tanto lo que pasó por el camino
        # (punto anterior -> llegada) como durante el golpe (llegada -> ahora)
        bajo = self.vida_bajo(antes, llegada) or self.vida_bajo(llegada or antes, ahora)
        if not bajo:
            return False, True
        print("   la vida bajó (me están pegando): miro alrededor, 1 golpe si hay alguien pegado")
        self.anotar("miradas_vida")
        ok = self.limpiar_con_ojos(giro_forzado=c.get("giro", 120), max_golpes=c.get("golpes", 1))
        self.vida_ref = self.leer_vida() or self.vida_ref
        return True, ok

    def limpiar_con_ojos(self, giro_forzado=0, max_golpes=None):
        """Después de los casts: mientras queden mobs cerca, gira hacia el más cercano y vuelve a
        pegar desde el mismo sitio (hasta ojos.max_extra veces). Con ojos.acercarse = true además
        camina hacia los que están más lejos que ojos.alcance_px (se sale un poco de la ruta). El minimapa solo muestra los
        mobs dentro del cono de la cámara, así que si al frente no hay nada mira alrededor
        (giros de ojos.giro_busqueda grados). False = pausado/detenido."""
        o = self.cfg.get("ojos", {})
        if not o.get("activar"):
            return True
        avanzar = self.cfg["navegacion"]["tecla_avanzar"]
        gira = self.cfg["minimapa_gira"]
        max_extra = o.get("max_extra", 4) if max_golpes is None else max_golpes
        paso_busqueda = giro_forzado or o.get("giro_busqueda", 120)
        busquedas = int(360 // paso_busqueda) - 1 if paso_busqueda > 0 else 0
        extra = mirados = giros_total = 0
        acaba_de_pegar = not giro_forzado  # venimos de los casts del punto
        sentido, mirar, motivo = self.plan_busqueda(paso_busqueda)
        if giro_forzado:
            mirar = True  # p. ej. tras la micro-pausa: siempre da la vuelta
        if self.cfg.get("diagnostico_minimapa", {}).get("forzar_mirar") and not mirar:
            mirar = True  # diagnóstico: siempre da la vuelta completa antes de irse
        if not mirar:
            busquedas = 0
            print(f"   ojos: {motivo}")
        sp = self.stats_punto(self.punto_actual) if self.punto_actual is not None else None
        busco_esta_vez = False
        # puntos rojos que no cambian aunque les pegue (no se pueden matar desde aquí, o no son
        # mobs): tras ojos.max_golpes_sin_cambio golpes iguales, deja de pegar y sigue la ruta
        max_iguales = o.get("max_golpes_sin_cambio", 2)
        firma_prev, iguales = None, 0
        evaluado = False
        giro_pendiente = 0

        def girar_camara(grados):
            self.girar(grados)
            if not gira and self.rumbo_est is not None:
                self.rumbo_est = V.envolver(self.rumbo_est + grados)

        while extra < max_extra:
            # tras un golpe, dar tiempo a que el mob muera y desaparezca del minimapa;
            # tras un giro basta con que el minimapa se actualice
            # tras un giro basta con el retraso medido del minimapa (+ margen)
            espera = (o.get("espera_tras_cast", 0.5) if acaba_de_pegar
                      else max(0.06, self.retraso_minimapa() + o.get("margen_tras_giro", 0.04)))
            if not self.esperar(espera):
                return False
            acaba_de_pegar_antes = acaba_de_pegar and extra > 0  # lectura justo tras un golpe extra
            acaba_de_pegar = False
            try:
                bgr = self.capturar_minimapa_bgr()
            except Exception:
                bgr = None
            mobs = self.mobs_cerca(bgr)
            self.anotar_candidatos(bgr)
            if giro_pendiente and bgr is not None:
                self.guardar_minimapa(f"3_giro{giro_pendiente}", bgr)
                giro_pendiente = 0
            if not giro_forzado and acaba_de_pegar_antes is False and extra == 0 and mirados == 0 and not evaluado:
                evaluado = True
                self.evaluar_golpe(bgr)
            if bgr is not None:
                self.leer_rumbo_cono(bgr)
            if not mobs:
                # tras cada pelea puede volver a mirar alrededor; tope total por punto
                if mirados < busquedas and giros_total < 3 * busquedas:
                    mirados += 1
                    giros_total += 1
                    busco_esta_vez = True
                    lado = "derecha" if sentido > 0 else "izquierda"
                    print(f"   ojos: nada al frente, miro alrededor (giro {sentido * paso_busqueda:+d}°"
                          f"{', primero a la ' + lado if mirados == 1 else ''})")
                    self.anotar("giros")
                    girar_camara(sentido * paso_busqueda)
                    giro_pendiente = mirados
                    continue
                if sp is not None and busco_esta_vez:
                    sp["busquedas"] = sp.get("busquedas", 0) + 1
                if extra or mirados:
                    print("   ojos: limpio")
                return True
            dist, v, _ = mobs[0]
            total = sum(n for _, _, n in mobs)
            if acaba_de_pegar_antes and firma_prev is not None:
                t_prev, v_prev = firma_prev
                if total >= t_prev and math.hypot(*(np.asarray(v) - v_prev)) <= o.get("tolerancia_iguales_px", 1.5):
                    iguales += 1
                else:
                    iguales = 0
            if max_iguales and iguales >= max_iguales:
                print(f"   ojos: los mismos {total} puntos rojos siguen ahí tras {iguales} golpes "
                      f"(a {dist:.0f} px); no se mueren, sigo la ruta")
                self.anotar("sin_cambio")
                if sp is not None:
                    sp["sin_cambio"] = sp.get("sin_cambio", 0) + 1
                    if busco_esta_vez:
                        sp["busquedas"] = sp.get("busquedas", 0) + 1
                return True
            firma_prev = (total, np.asarray(v, float))
            accion = []
            rumbo = -90.0 if gira else self.rumbo_est
            if dist > 3 and rumbo is not None:  # encima del personaje no hace falta girar
                error = V.envolver(V.angulo(v) - rumbo)
                if abs(error) >= o.get("giro_min_grados", 20):
                    girar_camara(error)
                    accion.append(f"giro {error:+.0f}°")
            if o.get("acercarse", False) and dist > o.get("alcance_px", 6):
                paso = min(o.get("max_paso_seg", 0.8),
                           (dist - o.get("alcance_px", 6)) / (self.velocidad or 40.0))
                self.bajar(avanzar)
                ok = self.esperar(paso)
                self.subir(avanzar)
                if not ok:
                    return False
                accion.append(f"me acerco {paso:.1f}s")
            print(f"   ojos: {total} mob{'s' if total > 1 else ''} cerca (el más cercano a {dist:.0f} px)"
                  f" -> {', '.join(accion + ['pego'])}")
            if not self.ciclo_rotacion():
                return False
            self.casts_desde_pausa += 1
            self.anotar("extra")
            if mirados:
                self.anotar("por_giro")  # este mob solo se vio al mirar alrededor
                if sp is not None:
                    # 1.ª vista girada = lado del primer giro; 2.ª = el lado contrario
                    lado_visto = sentido if mirados == 1 else -sentido
                    clave = "hallazgo_der" if lado_visto > 0 else "hallazgo_izq"
                    sp[clave] = sp.get(clave, 0) + 1
            extra += 1
            acaba_de_pegar = True
            mirados = 0  # se movió y mató algo: lo de alrededor cambió
        print(f"   ojos: hice {max_extra} casts extra (el máximo); sigo la ruta")
        if sp is not None and busco_esta_vez:
            sp["busquedas"] = sp.get("busquedas", 0) + 1
        return True

    def toca_click_izquierdo(self):
        """¿En este punto de pelea van los clics izquierdos? (cada N puntos según config)"""
        ci = self.cfg["combate"].get("click_izquierdo")
        if not ci:
            return False
        if self.proximo_izq is None:
            self.proximo_izq = random.randint(*ci["cada_n_puntos"])
        return self.puntos_desde_izq + 1 >= self.proximo_izq

    def clicks_izquierdos(self):
        ci = self.cfg["combate"]["click_izquierdo"]
        n = random.randint(*ci["clics"])
        print(f"   {n} click{'s' if n > 1 else ''} izquierdo{'s' if n > 1 else ''}")
        paso = {"teclas": ["lmb"], "mantener": ci["mantener"], "espera": ci["espera"]}
        for _ in range(n):
            if not self.ejecutar_paso(paso):
                return False
        return True

    @staticmethod
    def agrupar_packs(mobs, juntar_px=8.0):
        """Junta puntos rojos cercanos en packs: [(centro, mobs)] del más grande al más chico."""
        restantes = sorted(((np.asarray(m, float), n) for m, n in mobs), key=lambda x: -x[1])
        packs = []
        while restantes:
            # alrededor del punto más grande, sin encadenar (si no, los mobs del punto y un pack
            # vecino acaban siendo un solo "pack" a mitad de camino)
            semilla = restantes.pop(0)
            grupo = [semilla]
            quedan = []
            for item in restantes:
                if math.hypot(*(item[0] - semilla[0])) <= juntar_px:
                    grupo.append(item)
                else:
                    quedan.append(item)
            restantes = quedan
            total = sum(n for _, n in grupo)
            centro = sum(m * n for m, n in grupo) / total
            packs.append((centro, total))
        return sorted(packs, key=lambda x: -x[1])

    def anotar_candidatos(self, bgr):
        """Durante la pelea (el jugador está quieto) guarda los packs que se ven a distancia de caza."""
        c = self.cfg.get("ojos", {}).get("cazar", {})
        if not c.get("activar") or bgr is None:
            return
        try:
            mobs = V.detectar_mobs(bgr, self.cfg.get("minimapa_ignorar", []))
        except Exception:
            return
        for centro, total in self.agrupar_packs(mobs):
            d = math.hypot(*centro)
            if c.get("min_px", 12) <= d <= c.get("max_px", 35) and total >= c.get("min_mobs", 2):
                self.candidatos_caza.append((centro, total))

    def cazar_packs(self, punto):
        """Después de pelear en un punto: si hay un pack a 12-35 px (visto durante la pelea, o
        donde suele haber uno en este punto), va hasta él, pega y sigue la ruta desde ahí.
        Devuelve False solo si se pausó."""
        c = self.cfg.get("ojos", {}).get("cazar", {})
        candidatos, self.candidatos_caza = self.candidatos_caza, []
        if not c.get("activar") or not self.cfg.get("ojos", {}).get("activar"):
            return True
        sp = self.stats_punto(punto)
        aprendidos = sp.setdefault("packs", [])
        try:
            bgr = self.capturar_minimapa_bgr()
            r = self.mm.localizar(punto["feats"], V.Minimapa.gris(bgr))
        except Exception:
            return True
        if r is None:
            return True
        v_punto = np.asarray(r[0], float)  # del jugador al punto
        self.leer_rumbo_cono(bgr)
        self.anotar_candidatos(bgr)
        candidatos += self.candidatos_caza
        self.candidatos_caza = []
        # posición de cada pack respecto al PUNTO (así sirve en otras vueltas), juntando repetidos
        vistos = self.agrupar_packs([(cand - v_punto, n) for cand, n in candidatos], juntar_px=6.0)
        gira = self.cfg["minimapa_gira"]
        if not vistos and aprendidos and self.rumbo_est is not None and not gira:
            # no vio nada: mira hacia donde suele haber un pack en este punto
            pk = max(aprendidos, key=lambda p: p.get("cazados", 0) - p.get("fallos", 0))
            vec = np.asarray(pk["off"], float) + v_punto
            error = V.envolver(V.angulo(vec) - self.rumbo_est)
            if abs(error) > 50:
                print(f"   miro hacia donde suele haber un pack junto al punto {punto['i']} ({error:+.0f}°)")
                self.girar(error)
                self.rumbo_est = V.envolver(self.rumbo_est + error)
                if not self.esperar(self.retraso_minimapa() + 0.15):
                    return False
                self.anotar_candidatos(self.capturar_minimapa_bgr())
                vistos = self.agrupar_packs([(cand - v_punto, n) for cand, n in self.candidatos_caza], juntar_px=6.0)
                self.candidatos_caza = []
        hechos = 0
        for off, total in vistos:
            if hechos >= c.get("max_por_punto", 1):
                break
            if total < c.get("min_mobs", 2) or not (c.get("min_px", 12) <= math.hypot(*off) <= c.get("max_px", 35) + 5):
                continue
            pk = next((p for p in aprendidos if math.hypot(*(np.asarray(p["off"]) - off)) <= 8), None)
            if pk is None:
                pk = {"off": [round(float(off[0]), 1), round(float(off[1]), 1)], "vistos": 0, "cazados": 0, "fallos": 0}
                aprendidos.append(pk)
            pk["vistos"] = pk.get("vistos", 0) + 1
            if pk.get("fallos", 0) >= c.get("max_fallos", 2):
                continue  # ese pack no se puede alcanzar (cerca, barranco): ya no se intenta
            res = self.ir_a_cazar(punto, off, total, pk)
            if res is None:
                return False
            hechos += 1
        return True

    def ir_a_cazar(self, punto, off, total, pk):
        c = self.cfg.get("ojos", {}).get("cazar", {})
        nav = self.cfg["navegacion"]
        avanzar = nav["tecla_avanzar"]
        dist = math.hypot(*off)
        print(f"   pack de ~{total} mobs a {dist:.0f} px del punto {punto['i']}: voy a cazarlo")
        t0 = time.time()
        p2 = dict(punto, pelear=False, via=True, caza=True)
        self.via_offset = np.asarray(off, float)
        self.limite_tramo = t0 + c.get("max_seg", 6.0)
        try:
            res = self.ir_a(p2)
        finally:
            self.via_offset = None
            self.limite_tramo = None
            self.correr_off()
            self.subir(avanzar)
        if res is None:
            return None
        resultado = "cazado"
        vivos = ""
        if res is False or self.tramo_atascos_ultimo:
            pk["fallos"] = pk.get("fallos", 0) + 1
            resultado = "atasco" if res is not False else "no_llegue"
            print(f"   no pude llegar bien al pack ({pk['fallos']} fallos)")
        if res is not False:
            if not self.esperar(nav.get("asentar_seg", 0.12)):
                return None
            # golpe + remates rápidos a lo que quede pegado (sin mirar alrededor)
            if not self.ciclo_rotacion():
                return None
            self.anotar("casts")
            for _ in range(c.get("max_extra", 2)):
                if not self.esperar(self.cfg["ojos"].get("espera_tras_cast", 0.35)):
                    return None
                mobs = self.mobs_cerca(radio=self.cfg["ojos"].get("radio_px", 8))
                if not mobs:
                    break
                _, v, _ = mobs[0]
                if self.rumbo_est is not None and not self.cfg["minimapa_gira"]:
                    err = V.envolver(V.angulo(v) - self.rumbo_est)
                    if abs(err) > self.cfg["ojos"].get("giro_min_grados", 20):
                        self.girar(err)
                        self.rumbo_est = V.envolver(self.rumbo_est + err)
                if not self.ciclo_rotacion():
                    return None
                self.anotar("extra")
            vivos = sum(n for _, _, n in self.mobs_cerca(radio=10))
            if resultado == "cazado":
                pk["cazados"] = pk.get("cazados", 0) + 1
                pk["fallos"] = max(0, pk.get("fallos", 0) - 1)
            print(f"   pack cazado: quedaron ~{vivos} puntos rojos cerca")
        seg = time.time() - t0
        self.anotar("cazas")
        self.anotar("seg_cazando", seg)
        if self.cfg.get("estadisticas", {}).get("activar", True):
            escribir_csv("cazas.csv", ["fecha", "vuelta", "punto", "img", "off_x", "off_y", "dist", "mobs_vistos",
                                       "resultado", "vivos_despues", "segundos"],
                         [f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}", self.n_vuelta, punto["i"],
                          punto.get("img", ""), f"{off[0]:.1f}", f"{off[1]:.1f}", f"{dist:.1f}", total,
                          resultado, vivos, f"{seg:.2f}"])
        return True

    def centrar_en_pack(self, punto):
        """Ya en el punto de pelea: si el pack (puntos rojos cerca del punto) está corrido unos px,
        da un pasito hacia su centro para que el golpe los agarre a todos. Nunca se aleja más de
        centrar_pack.max_desvio_px del punto de la ruta, y no lo hace por un solo punto rojo
        pequeño (puede ser un mob que lo viene persiguiendo: de esos se encargan los ojos).
        False = pausado."""
        o = self.cfg.get("ojos", {})
        c = o.get("centrar_pack", {})
        self.golpe_antes = None
        if not o.get("activar") or not c.get("activar", True):
            return True
        try:
            bgr = self.capturar_minimapa_bgr()
            r = self.mm.localizar(punto["feats"], V.Minimapa.gris(bgr))
            mobs = V.detectar_mobs(bgr, self.cfg.get("minimapa_ignorar", []))
        except Exception:
            return True
        if r is None:
            return True
        self.leer_rumbo_cono(bgr)
        v_punto = np.asarray(r[0], float)  # del jugador al punto ORIGINAL de la ruta
        gira = self.cfg["minimapa_gira"]
        rumbo = -90.0 if gira else self.rumbo_est
        v_obj = np.asarray(self.objetivo(r), float)  # el sitio elegido para esta visita (con su desvío)
        if (rumbo is not None and math.hypot(*v_obj) >= c.get("encarar_desde_px", 1.5)
                and abs(V.envolver(V.angulo(v_obj) - rumbo)) > c.get("encarar_grados", 60)):
            # se pasó: el punto (y el pack) quedó a la espalda, fuera del cono del minimapa.
            # Se da la vuelta hacia el punto antes de pegar, y vuelve a mirar los mobs.
            error = V.envolver(V.angulo(v_obj) - rumbo)
            print(f"   el punto {punto['i']} quedó detrás ({error:+.0f}°): me giro hacia él antes de pegar")
            self.anotar("encarados")
            self.girar(error)
            if not gira:
                self.rumbo_est = V.envolver(rumbo + error)
            if not self.esperar(self.retraso_minimapa() + 0.15):
                return False
            try:
                bgr = self.capturar_minimapa_bgr()
                mobs = V.detectar_mobs(bgr, self.cfg.get("minimapa_ignorar", []))
            except Exception:
                return True
            if not mobs:
                return True
        cerca = [(np.asarray(m, float), n) for m, n in (mobs or [])
                 if math.hypot(*(np.asarray(m) - v_punto)) <= c.get("radio_px", 10)]
        total = sum(n for _, n in cerca)
        self.golpe_antes = total
        if total < c.get("min_mobs", 2):
            return True
        centro = sum(m * n for m, n in cerca) / total  # del jugador al centro del pack
        desvio = centro - v_punto
        max_d = c.get("max_desvio_px", 4)
        nd = math.hypot(*desvio)
        if nd > max_d:
            centro = v_punto + desvio * (max_d / nd)
        d = math.hypot(*centro)
        if d < c.get("min_px", 2.5):
            return True
        rumbo = -90.0 if gira else self.rumbo_est
        if rumbo is None:
            return True
        error = V.envolver(V.angulo(centro) - rumbo)
        self.girar(error)
        if not gira:
            self.rumbo_est = V.envolver(rumbo + error)
        avanzar = self.cfg["navegacion"]["tecla_avanzar"]
        paso = max(0.06, min(c.get("max_paso_seg", 0.5), (d - 0.5) / (self.velocidad or 40.0)))
        print(f"   pack de ~{total} mobs corrido {math.hypot(*(centro - v_punto)):.1f} px del punto: "
              f"me acerco {d:.1f} px ({error:+.0f}°)")
        self.anotar("centrados")
        self.bajar(avanzar)
        ok = self.esperar(paso)
        self.subir(avanzar)
        if not ok:
            return False
        return self.esperar(self.cfg["navegacion"].get("asentar_seg", 0.12))

    def evaluar_golpe(self, bgr):
        """Justo después del golpe principal: cuenta los puntos rojos que siguen vivos cerca del
        punto. Si quedaron, mueve un poco el sitio de pelea de ESTE punto hacia ellos para la
        próxima vuelta (así, vuelta a vuelta, se para donde el golpe agarra a todo el pack)."""
        o = self.cfg.get("ojos", {})
        a = o.get("aprender_sitio", {})
        p = self.punto_actual
        if bgr is None or p is None or not a.get("activar", True):
            return
        try:
            r = self.mm.localizar(p["feats"], V.Minimapa.gris(bgr))
            mobs = V.detectar_mobs(bgr, self.cfg.get("minimapa_ignorar", []))
        except Exception:
            return
        if r is None:
            return
        v_punto = np.asarray(r[0], float)
        pos = -v_punto  # dónde está el jugador respecto al punto
        radio = o.get("centrar_pack", {}).get("radio_px", 10)
        vivos = [(np.asarray(m, float) - v_punto, n) for m, n in mobs
                 if math.hypot(*(np.asarray(m) - v_punto)) <= radio]  # respecto al punto
        n_vivos = sum(n for _, n in vivos)
        sp = self.stats_punto(p)
        sitio = np.array(sp.get("sitio", [0.0, 0.0]), float)
        nuevo = sitio
        antes = self.golpe_antes
        # se aprende solo si había un pack delante al pegar y quedó más de un punto rojo chico
        # (uno solo suele ser un mob que viene persiguiendo: de esos se encargan los ojos)
        aprende = antes is not None and antes >= 1 and n_vivos >= a.get("min_vivos", 2)
        if aprende:
            centro = sum(m * n for m, n in vivos) / n_vivos
            # ganancia que baja con la experiencia (aproximación estocástica): al principio corrige
            # rápido y después se asienta en el mejor sitio sin bailar de vuelta en vuelta
            n_prev = sp.get("golpes", 0)
            g = a.get("ganancia", 0.3) * max(0.3, 1.0 / math.sqrt(1.0 + n_prev / 10.0))
            nuevo = sitio + g * (centro - pos)
            max_s = a.get("max_px", 4.0)
            if math.hypot(*nuevo) > max_s:
                nuevo = nuevo * (max_s / math.hypot(*nuevo))
            sp["sitio"] = [round(float(nuevo[0]), 2), round(float(nuevo[1]), 2)]
            print(f"   golpe en el punto {p['i']}: antes ~{self.golpe_antes if self.golpe_antes is not None else '?'}"
                  f" mobs, quedaron ~{n_vivos} -> para la próxima me paro "
                  f"{math.hypot(*(nuevo - sitio)):.1f} px más hacia ellos")
        self.guardar_captura("tras_golpe")
        self.guardar_minimapa("2_tras_golpe", bgr)
        solo = self.cfg.get("capturas", {}).get("puntos") or []
        if p.get("img") in solo:
            print(f"   verificación punto {p['i']}: antes del golpe ~{antes if antes is not None else '?'} mobs en el "
                  f"minimapa, después ~{n_vivos} (fotos en capturas/)")
        sp["golpes"] = sp.get("golpes", 0) + 1
        limpio = n_vivos < a.get("min_vivos", 2)
        sp["golpes_limpios"] = sp.get("golpes_limpios", 0) + (1 if limpio else 0)
        self.anotar("golpes")
        self.anotar("golpes_limpios", 1 if limpio else 0)
        if self.cfg.get("estadisticas", {}).get("activar", True):
            escribir_csv("golpes.csv", ["fecha", "vuelta", "punto", "img", "mobs_antes", "vivos_despues",
                                        "pos_x", "pos_y", "sitio_x", "sitio_y"],
                         [f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}", self.n_vuelta, p["i"], p.get("img", ""),
                          "" if self.golpe_antes is None else self.golpe_antes, n_vivos,
                          f"{pos[0]:.1f}", f"{pos[1]:.1f}", f"{nuevo[0]:.2f}", f"{nuevo[1]:.2f}"])

    def combatir_punto(self):
        """Pelea en un punto: cada N puntos da clics izquierdos primero; luego repite la
        rotación 1-3 veces al azar y, cada tantos casts, hace una micro-pausa (como cuando
        uno recoge loot). False = pausado/detenido (el punto se repite al reanudar)."""
        mp = self.cfg["combate"]["micro_pausa"]
        if self.proxima_pausa is None:
            self.proxima_pausa = random.randint(*mp["cada_n_casts"])
        self.guardar_captura("antes")  # mobs vivos al llegar
        self.guardar_minimapa("1_llegada")
        self.vida_llegada = self.leer_vida()
        izquierdo = self.toca_click_izquierdo()
        if izquierdo and not self.clicks_izquierdos():
            return False
        n = self.casts_de_un_punto()
        print(f"   {n} cast{'s' if n > 1 else ''}")
        for _ in range(n):
            if not self.ciclo_rotacion():
                return False
            self.casts_desde_pausa += 1
            self.anotar("casts")
        miro, ok = self.seguro_vida()
        if not ok:
            return False
        if not miro and not self.limpiar_con_ojos():
            return False
        self.guardar_captura("despues")  # lo que queda vivo al irse
        self.guardar_minimapa("9_al_irme")
        # punto terminado: cuenta para los clics izquierdos
        if izquierdo:
            self.puntos_desde_izq = 0
            self.proximo_izq = random.randint(*self.cfg["combate"]["click_izquierdo"]["cada_n_puntos"])
        else:
            self.puntos_desde_izq += 1
        if self.casts_desde_pausa >= self.proxima_pausa:
            self.casts_desde_pausa = 0
            self.proxima_pausa = random.randint(*mp["cada_n_casts"])
            dur = random.uniform(*mp["segundos"])
            t_pausa = time.time()
            print(f"   micro-pausa de {dur:.1f} s (recojo loot); mientras, miro alrededor")
            giro = mp.get("mirar_alrededor_giro", 120)
            if giro and self.cfg.get("ojos", {}).get("activar"):
                # la pausa se aprovecha: da la vuelta con la cámara (sin moverse) y mata lo que
                # esté pegado; después solo espera lo que falte de la pausa
                self.anotar("miradas_pausa")
                if not self.limpiar_con_ojos(giro_forzado=giro):
                    return False
            resto = dur - (time.time() - t_pausa)
            if resto > 0 and not self.esperar(resto):
                return False
        return True

    # --- navegación ---
    def pelear_bloqueo(self):
        """Atascado: ¿hay mobs pegados (bloqueando o aturdiendo)? Si hay, gira hacia el más
        cercano y pega. True = peleó (y hay que reintentar el tramo)."""
        o = self.cfg.get("ojos", {})
        if not o.get("activar"):
            return False
        mobs = self.mobs_cerca(radio=o.get("radio_bloqueo_px", 12))
        if not mobs:
            return False
        dist, v, _ = mobs[0]
        rumbo = -90.0 if self.cfg["minimapa_gira"] else self.rumbo_est
        if dist > 3 and rumbo is not None:
            error = V.envolver(V.angulo(v) - rumbo)
            if abs(error) >= 20:
                self.girar(error)
                if not self.cfg["minimapa_gira"]:
                    self.rumbo_est = V.envolver(rumbo + error)
        total = sum(n for _, _, n in mobs)
        print(f"   atascado con {total} mob{'s' if total > 1 else ''} pegado{'s' if total > 1 else ''}"
              f" (a {dist:.0f} px): peleo")
        self.anotar("peleas_bloqueo")
        for _ in range(o.get("casts_bloqueo", 2)):
            if not self.ciclo_rotacion():
                return True
            self.anotar("extra")
        return True

    def foto_atasco(self, punto, intento):
        """Guarda la pantalla al atascarse (estadisticas/atascos), para ver qué lo bloquea."""
        e = self.cfg.get("estadisticas", {})
        if not e.get("fotos_atascos", True):
            return
        try:
            carpeta = CARPETA_STATS / "atascos"
            carpeta.mkdir(parents=True, exist_ok=True)
            fotos = sorted(carpeta.glob("*.jpg"))
            for vieja in fotos[:max(0, len(fotos) - e.get("max_fotos_atascos", 150) + 1)]:
                try:
                    vieja.unlink()  # se queda con las más nuevas
                except Exception:
                    pass
            img = np.asarray(self.sct.grab(self.sct.monitors[1]))[:, :, :3]
            nombre = f"{datetime.datetime.now():%Y%m%d_%H%M%S}_{punto.get('img', punto['i'])}_intento{intento}.jpg"
            cv2.imwrite(str(carpeta / nombre.replace('.png', '')), np.ascontiguousarray(img),
                        [cv2.IMWRITE_JPEG_QUALITY, 85])
        except Exception:
            pass

    def reubicarse(self, ruta, evitar):
        """Perdido: busca qué puntos de la ruta se ven en el minimapa y devuelve el más cercano
        (sin contar los de 'evitar', donde acaba de atascarse), o None."""
        try:
            gris = self.capturar_minimapa()
        except Exception:
            return None
        vistos = []
        for k, p in enumerate(ruta):
            if k in evitar:
                continue
            r = self.mm.localizar(p["feats"], gris)
            if r is not None:
                vistos.append((math.hypot(*r[0]), k))
        if not vistos:
            return None
        return min(vistos)[1]

    def desatascar(self, intento, punto, dist):
        nav = self.cfg["navegacion"]
        print(f"   atascado yendo al punto {punto['i']} (a {dist:.0f} px), intento {intento}")
        self.subir(nav["tecla_avanzar"])
        self.bajar("s")
        self.esperar(0.5)
        self.subir("s")
        # empieza por el lado que funcionó la última vez en este punto; luego alterna
        bueno = self.stats_punto(punto).get("lado_ok")
        if bueno in ("a", "d"):
            otro = "d" if bueno == "a" else "a"
            lado = bueno if intento % 2 else otro
        else:
            lado = "a" if intento % 2 else "d"
        self.ultimo_lado = lado
        print(f"   desatasco por la {'izquierda' if lado == 'a' else 'derecha'}"
              f"{' (la que funcionó antes aquí)' if lado == bueno else ''}")
        self.bajar(lado)
        self.esperar(0.7)
        self.subir(lado)
        desvio = self.capturar_minimapa()  # desde aquí intenta pasar: candidato a punto nuevo
        self.bajar(nav["tecla_avanzar"])
        self.tocar("space")
        return desvio

    # --- correr (Shift) en tramos largos ---
    def preparar_carreras(self, ruta):
        """Marca hacia qué puntos se corre: los del camino a un punto de pelea que queda más
        lejos de lo normal (factor x la mediana de los tramos entre peleas), soltando Shift
        'soltar_antes_px' antes de llegar para que frene y se ajuste a velocidad normal."""
        for p in ruta:
            p["correr"] = False
        c = self.cfg["navegacion"].get("correr")
        if c and c.get("modo") == "siempre":
            print(f"Correr ({c['tecla']}+{self.cfg['navegacion']['tecla_avanzar']}): siempre; suelta "
                  f"{c['tecla']} a {c.get('soltar_antes_pelea_px', 12)} px de cada punto de pelea.")
            return
        n = len(ruta)
        peleas = [k for k, p in enumerate(ruta) if p["pelear"]]
        if not c or n < 3 or len(peleas) < 2:
            return
        # largo de cada paso: del punto k-1 al k, medido con las capturas del minimapa
        for k, p in enumerate(ruta):
            r = self.mm.localizar(p["feats"], ruta[k - 1]["gris"])
            p["paso_px"] = math.hypot(*r[0]) if r else float(self.cfg["navegacion"]["auto_punto_px"])
        tramos = []  # (índices del tramo, largo) desde la pelea anterior hasta esta pelea
        for j, f in enumerate(peleas):
            prev = peleas[j - 1]
            idx = [(prev + 1 + m) % n for m in range((f - prev - 1) % n + 1)]
            tramos.append((idx, sum(ruta[k]["paso_px"] for k in idx)))
        normal = float(np.median([largo for _, largo in tramos]))
        largos = 0
        for idx, largo in tramos:
            if largo <= c["factor"] * normal:
                continue
            largos += 1
            restante = 0.0  # lo que falta hasta la pelea al llegar a cada punto
            for k in reversed(idx):
                ruta[k]["correr"] = restante >= c["soltar_antes_px"]
                restante += ruta[k]["paso_px"]
        marcados = [p["i"] for p in ruta if p["correr"]]
        print(f"Correr ({c['tecla']}+{self.cfg['navegacion']['tecla_avanzar']}): tramo normal entre peleas "
              f"~{normal:.0f} px; corre si pasa de {c['factor'] * normal:.0f} px y suelta "
              f"{c['soltar_antes_px']} px antes de la pelea.")
        if marcados:
            print(f"   corre hacia los puntos {marcados}")
        else:
            print(f"   con esta ruta no corre en ningún tramo ({largos} pasan de {c['factor'] * normal:.0f} px, "
                  f"pero ninguno es tan largo como para correr y soltar {c['soltar_antes_px']} px antes)")

    def correr_on(self):
        """Shift + W como lo hace uno: suelta W, pulsa Shift y vuelve a pulsar W."""
        c = self.cfg["navegacion"].get("correr")
        if c and not self.corriendo:
            avanzar = self.cfg["navegacion"]["tecla_avanzar"]
            w_pulsada = avanzar in self.pulsadas
            if w_pulsada:
                self.subir(avanzar)
                time.sleep(0.03)
            self.bajar(c["tecla"])
            time.sleep(0.03)
            if w_pulsada:
                self.bajar(avanzar)
            self.corriendo = True

    def correr_off(self):
        c = self.cfg["navegacion"].get("correr")
        if c and self.corriendo:
            self.subir(c["tecla"])
            self.t_solto_shift = time.time()  # unos instantes sigue yendo rápido
        self.corriendo = False

    def apuntar_antes_de_arrancar(self, punto):
        """Parado (p. ej. después de pelear, con la cámara girada por los ojos): apunta la cámara
        al punto ANTES de pulsar W, para no salir corriendo en mala dirección."""
        if self.cfg["minimapa_gira"]:
            return
        try:
            bgr = self.capturar_minimapa_bgr()
            rumbo = self.leer_rumbo_cono(bgr)
            r = self.mm.localizar(punto["feats"], V.Minimapa.gris(bgr))
        except Exception:
            return
        if r is None or rumbo is None:
            return
        v = r[0] if not punto["pelear"] else self.objetivo(r)
        if self.via_offset is not None:
            v = r[0] + self.via_offset
        if math.hypot(*v) < 3:
            return
        error = V.envolver(V.angulo(v) - rumbo)
        nav = self.cfg["navegacion"]
        if abs(error) >= nav.get("apuntar_si_error_grados", 25):
            self.girar(error)
            esperado = V.envolver(rumbo + error)
            self.rumbo_est = esperado
            if self.tramo is not None:
                self.tramo["apuntado"] = round(error)
            # el cono del minimapa tarda en mostrar un giro grande (gira poco a poco): si se
            # arranca antes, el bot cree que va torcido, "corrige" al revés y sale alejándose
            # del punto. Espera a ver el giro en el cono antes de pulsar W.
            max_seg = nav.get("max_seg_confirmar_giro", 0.6)
            if max_seg <= 0:
                return
            t0 = time.time()
            visto = None
            while time.time() - t0 < max_seg:
                if not self.esperar(0.04):
                    return
                try:
                    ang, contraste = V.rumbo_cono(self.capturar_minimapa_bgr(), self.cfg.get("minimapa_ignorar", []))
                except Exception:
                    break
                if (ang is not None and contraste >= nav.get("cono_contraste_min", 15)
                        and abs(V.envolver(ang - esperado)) <= nav.get("confirmar_giro_grados", 15)):
                    visto = ang
                    break
            seg = time.time() - t0
            if visto is not None:
                self.giros_recientes = []  # el giro ya se ve en el cono
                self.rumbo_est = visto
            if self.tramo is not None:
                self.tramo["seg_apuntar"] = seg
            if visto is None or seg > 0.3:
                print(f"   apunté {error:+.0f}° hacia el punto {punto['i']}: el cono tardó "
                      f"{'más de ' if visto is None else ''}{seg:.2f} s en mostrarlo")

    def nuevo_desvio_pelea(self):
        """Desvío al azar (en px de minimapa) para esta visita, dentro de un círculo de radio
        navegacion.variacion_pelea_px alrededor del punto ORIGINAL (no se acumula)."""
        r_max = self.cfg["navegacion"].get("variacion_pelea_px", 0)
        if r_max <= 0:
            return np.zeros(2)
        ang = random.uniform(0, 2 * math.pi)
        rad = r_max * math.sqrt(random.random())  # reparto parejo en el círculo
        return np.array([rad * math.cos(ang), rad * math.sin(ang)])

    def objetivo(self, r):
        """Vector del jugador al sitio donde hay que pararse: el punto grabado + el desvío
        de esta visita (girado igual que el minimapa, por si el minimapa gira)."""
        v, rot, _ = r
        if self.via_offset is not None:
            v = v + self.via_offset  # yendo al sitio libre junto al punto (minimapa fijo)
        dx, dy = self.desvio_pelea
        if not dx and not dy:
            return v
        c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        return v + np.array([c * dx - s * dy, s * dx + c * dy])

    def modo_frenada(self):
        """'sprint' si va con Shift o lo soltó hace poco (todavía va rápido), si no 'camina'."""
        if self.corriendo or time.time() - self.t_solto_shift < 0.8:
            return "sprint"
        return "camina"

    def t_frenada(self, modo):
        """Segundos de 'patinada' tras soltar W (aprendidos; al principio, anticipo_seg)."""
        nav = self.cfg["navegacion"]
        base = nav["anticipo_seg"]
        if not nav.get("aprender_frenada", False):
            return base
        return self.puntos_stats.get("_frenada", {}).get(modo, base)

    def aprender_frenada(self, modo, delante, vel):
        """Corrige el tiempo de frenada según cómo quedó: si se pasó, suelta W antes la próxima
        vez; si se quedó corto, un poco después. Busca quedar ~0.75 px antes del punto."""
        nav = self.cfg["navegacion"]
        if not nav.get("aprender_frenada", False) or vel <= 3:
            return
        f = self.puntos_stats.setdefault("_frenada", {})
        t = f.get(modo, nav["anticipo_seg"])
        error = delante - 0.75  # >0 corto, <0 pasado
        t -= 0.5 * error / vel
        f[modo] = round(max(0.03, min(0.6, t)), 3)

    def aprender_frenada_punto(self, punto, delante, L):
        """Cada punto aprende cuánto antes (o después) tiene que soltar W: si se pasó, la próxima
        vez suelta antes; si se quedó corto, un poco después. Cada punto se llega siempre igual
        (misma dirección, mismo tirón de la zancada), así que lo aprendido sirve la vuelta siguiente."""
        nav = self.cfg["navegacion"]
        if not nav.get("aprender_frenada_punto", True):
            return
        sp = self.stats_punto(punto)
        viejo = sp.get("frenada_extra_px", 0.0)
        error = delante - nav.get("apuntar_parada_px", 0.5)   # <0: se pasó; >0: se quedó corto
        if L["ya_paso"]:
            error = min(error, -1.0)   # soltó con el punto ya pasado: seguro que soltó tarde
        g = nav.get("ganancia_frenada_punto", 0.5)
        nuevo = max(nav.get("min_frenada_extra_px", -2.0), min(nav.get("max_frenada_extra_px", 6.0), viejo - g * error))
        sp["frenada_extra_px"] = round(nuevo, 2)
        if abs(nuevo - viejo) >= 0.5:
            print(f"   punto {punto['i']}: aprendo a soltar W {abs(nuevo):.1f} px "
                  f"{'antes' if nuevo > 0 else 'después'} (quedé {'pasado' if error < 0 else 'corto'} {abs(delante):.1f} px)")

    def esperar_parado(self, punto, minimo_seg, max_seg=0.7):
        """Espera a que el personaje deje de patinar (dos lecturas seguidas casi iguales).
        Devuelve (r, bgr) de la última lectura, o None si se pausó."""
        t0 = time.time()
        prev, r, bgr = None, None, None
        self.quieto = False
        while True:
            if not self.esperar(0.05):
                return None
            try:
                bgr = self.capturar_minimapa_bgr()
                r = self.mm.localizar(punto["feats"], V.Minimapa.gris(bgr))
            except Exception:
                r = None
            if r is not None:
                v = self.objetivo(r)
                self.trazar("frena", punto, v)
                quieto = prev is not None and math.hypot(*(v - prev)) < self.cfg["navegacion"].get("quieto_px", 0.6)
                prev = v
                if quieto and time.time() - t0 >= minimo_seg:
                    self.quieto = True
                    break
            if time.time() - t0 >= max_seg:
                break
        return r, bgr

    def soltar_px(self, punto):
        """A cuántos px de este punto de pelea suelta Shift (aprendido por punto)."""
        cc = self.cfg["navegacion"].get("correr") or {}
        base = cc.get("soltar_antes_pelea_px", 12)
        if not cc.get("aprender_soltar", True):
            return base
        sp = self.stats_punto(punto)
        if sp.get("dist_ini_med") is not None and sp["dist_ini_med"] <= base + 2:
            return base  # punto pegado al anterior (p. ej. p016 -> p017): ahí no corre, no aplica
        return sp.get("soltar_px", base)

    def aprender_soltar(self, punto, L, pasado):
        """Ajusta, para este punto, dónde soltar Shift: lo justo para llegar ya caminando (sin el
        tirón de la zancada) pero sin caminar de más. Con datos de hoy: soltarlo 0.6-1.0 s antes de
        llegar casi nunca se pasa; menos de 0.6 s se pasa 1 de cada 4; más de 1 s es tiempo perdido."""
        cc = self.cfg["navegacion"].get("correr") or {}
        if not cc.get("aprender_soltar", True) or cc.get("modo") != "siempre":
            return
        t = self.tramo
        if t is None or t.get("atascos") or t.get("tipo") != "pelea":
            return
        sp = self.stats_punto(punto)
        base = cc.get("soltar_antes_pelea_px", 12)
        actual = sp.get("soltar_px", base)
        di = t.get("dist_ini")
        if di is not None and di <= actual + 2:
            return  # tramo corto: casi no corre, no hay nada que aprender
        seg = L.get("seg_shift", 0.0)
        lo, hi = cc.get("objetivo_seg_soltar", [0.6, 1.0])
        if L.get("shift") or pasado > 1.0:
            nuevo = actual + 1.5        # llegó con el tirón: soltar antes
        elif seg < lo:
            nuevo = actual + 0.5
        elif seg > hi and pasado <= 0.5:
            if di is not None and di <= actual + 2:
                return  # tramo corto: casi no corre, no hay nada que aprender
            nuevo = actual - (1.5 if seg > 2 * hi else 0.75)  # caminó de más: soltar más tarde
        else:
            return
        nuevo = min(cc.get("max_soltar_px", 20), max(cc.get("min_soltar_px", 9), nuevo))
        if abs(nuevo - actual) >= 0.01:
            sp["soltar_px"] = round(nuevo, 2)

    def cerrar_llegada(self, punto, dist_final, ajustes):
        """Anota cómo fue la llegada a un punto de pelea (llegadas.csv) y avisa si se pasó."""
        L, self.llegada = self.llegada, None
        if L is None or "parado" not in L:
            return
        seg = time.time() - L["t0"]
        pasado = L["pasado"]
        mobs = None
        try:
            ojos = self.cfg.get("ojos", {})
            if ojos.get("activar"):
                lista = self.mobs_cerca(radio=ojos.get("radio_pack_px", 20))
                mobs = sum(n for _, _, n in lista)
        except Exception:
            mobs = None
        self.anotar("llegadas")
        self.aprender_soltar(punto, L, pasado)
        if pasado > self.cfg["navegacion"].get("aviso_pasado_px", 2.5):
            self.anotar("pasados")
            self.anotar("px_pasado", pasado)
            self.anotar("seg_volver", seg)
            print("   <- volví al punto %d: %.2f s desde que solté W, %d ajuste%s, quedé a %s px%s"
                  % (punto["i"], seg, ajustes, "" if ajustes == 1 else "s", fmt(dist_final),
                     "" if mobs is None else ", mobs alrededor: %d" % mobs))
        if not self.cfg.get("estadisticas", {}).get("activar", True):
            return
        fila = [f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}", self.n_vuelta, punto["i"], punto.get("img", ""),
                L["modo"], int(L["shift"]), f"{L['seg_shift']:.2f}", fmt(L["vel"]), fmt(L["dist"]),
                f"{L['frenada']:.1f}", int(L["ya_paso"]), fmt(L["patinada"]), f"{L['t_patina']:.3f}",
                fmt(L["parado"]), fmt(pasado), fmt(L["corto"]), ajustes, f"{seg:.2f}", fmt(dist_final),
                "" if mobs is None else mobs]
        escribir_csv("llegadas.csv", ["fecha", "vuelta", "punto", "img", "modo", "shift_al_soltar",
                                       "seg_desde_shift", "vel_al_soltar", "dist_al_soltar", "frenada_px",
                                       "ya_habia_pasado", "patinada_px", "seg_patinada", "dist_al_parar",
                                       "pasado_px", "corto_px", "ajustes", "seg_hasta_quedar", "dist_final",
                                       "mobs_alrededor"], fila)

    def ajuste_fino(self, punto):
        """Ya parado cerca de un punto de pelea: corrige con pasitos cortos hasta quedar encima."""
        nav = self.cfg["navegacion"]
        avanzar = nav["tecla_avanzar"]
        gira = self.cfg["minimapa_gira"]
        ajustes = 0
        res = self._ajuste_fino(punto)
        if self.tramo is not None:
            ajustes = self.tramo["ajustes"]
            self.cerrar_llegada(punto, self.tramo.get("dist_final"), ajustes)
        else:
            self.llegada = None
        return res

    def _ajuste_fino(self, punto):
        nav = self.cfg["navegacion"]
        avanzar = nav["tecla_avanzar"]
        gira = self.cfg["minimapa_gira"]
        for n_aj in range(nav["ajustes_finos"]):
            # deja que el personaje se pare del todo; con traza, mide cómo frena mientras tanto
            asentar = nav.get("asentar_seg", 0.12)
            if n_aj == 0 and self.llegada is not None:
                # la primera vez espera a que deje de patinar de verdad: así se mide bien
                # cuánto se pasó y el ajuste no se hace con el personaje todavía en marcha
                got = self.esperar_parado(punto, asentar, nav.get("max_seg_parar", asentar))
                if got is None:
                    return None
                r0, bgr0 = got
                L = self.llegada
                if r0 is not None:
                    v0 = self.objetivo(r0)
                    # hacia dónde se movía: lo que patinó; si casi no se movió, hacia el punto
                    mov = L["v"] - v0
                    u = mov if np.hypot(*mov) > 0.5 else L["v"]
                    u = u / (np.linalg.norm(u) or 1.0)
                    delante = float(np.dot(v0, u))  # >0: el punto sigue delante; <0: me pasé
                    L["parado"] = float(np.hypot(*v0))
                    L["pasado"] = max(0.0, -delante)
                    L["corto"] = max(0.0, delante)
                    L["patinada"] = float(np.hypot(*(L["v"] - v0)))
                    L["t_patina"] = L["patinada"] / L["vel"] if L["vel"] > 3 else 0.0
                    if self.quieto and not L["ya_paso"]:  # solo si de verdad terminó de patinar
                        self.aprender_frenada(L["modo"], delante, L["vel"])
                    self.aprender_frenada_punto(punto, delante, L)
                    if L["pasado"] > nav.get("aviso_pasado_px", 2.5):
                        como = ("con Shift" if L["shift"]
                                else "Shift suelto hace %.2f s" % L["seg_shift"])
                        print("   >> me pasé del punto %d %.1f px: solté W a %.1f px yendo a %.0f px/s (%s),"
                              " patiné %.1f px y esperaba %.1f%s"
                              % (punto["i"], L["pasado"], L["dist"], L["vel"], como, L["patinada"],
                                 L["frenada"], " (ya lo había pasado al soltar)" if L["ya_paso"] else ""))
                if not self.quieto and nav.get("max_seg_parar_extra", 0):
                    # todavía patinaba: espera a que pare antes de decidir si ajusta
                    if self.esperar_parado(punto, 0.0, nav["max_seg_parar_extra"]) is None:
                        return None
            elif self.cfg.get("estadisticas", {}).get("traza", True):
                fin = time.time() + asentar
                while time.time() < fin:
                    if not self.esperar(0.05):
                        return None
                    try:
                        r0 = self.mm.localizar(punto["feats"], self.capturar_minimapa())
                    except Exception:
                        r0 = None
                    if r0 is not None:
                        self.trazar("frena", punto, self.objetivo(r0))
            elif not self.esperar(asentar):
                return None
            bgr = self.capturar_minimapa_bgr()
            self.leer_rumbo_cono(bgr)
            r = self.mm.localizar(punto["feats"], V.Minimapa.gris(bgr))
            if r is None:
                return True
            v = self.objetivo(r)
            dist = math.hypot(*v)
            if self.tramo is not None:
                self.tramo["dist_final"] = dist
            if dist <= nav["llegada_pelea_px"]:
                return True
            rumbo = -90.0 if gira else self.rumbo_est
            if rumbo is None:
                return True
            error = V.envolver(V.angulo(v) - rumbo)
            if abs(error) > 100 and dist <= nav.get("tolerancia_atras_px", 6):
                return True  # se pasó un poquito: no da media vuelta por unos pocos px
            self.girar(error)
            if not gira:
                self.rumbo_est = V.envolver(self.rumbo_est + error)
            paso = max(0.08, min(0.6, dist / (self.velocidad or 40.0)))
            print(f"   ajuste: a {dist:.0f} px del punto {punto['i']}")
            if self.tramo is not None:
                self.tramo["ajustes"] += 1
            self.bajar(avanzar)
            ok = self.esperar(paso)
            self.subir(avanzar)
            if not ok:
                return None
        return True

    def aprender_via(self, punto, sp, libre):
        """Tras rodear un obstáculo: guarda un sitio libre junto al punto (relativo al punto,
        en px de minimapa) para ir primero allí la próxima vez y no chocar."""
        nav = self.cfg["navegacion"]
        if not nav.get("desvios_virtuales", True) or self.pos_atasco is None:
            return
        S = self.pos_atasco
        hacia = -S / (np.linalg.norm(S) or 1.0)       # dirección en que iba hacia el punto
        lateral = (libre - S) - np.dot(libre - S, hacia) * hacia
        nl = np.linalg.norm(lateral)
        via = libre + (lateral / nl) * nav.get("margen_via_px", 2.0) if nl > 1 else libre
        if not (2.5 <= np.linalg.norm(via) <= nav.get("max_via_px", 25)):
            return
        if sp.get("via") is not None and sp.get("via_fallos", 0) < 2:
            return  # ya hay uno que funciona
        sp["via"] = [round(float(via[0]), 1), round(float(via[1]), 1)]
        sp["via_fallos"] = 0
        print(f"   aprendí un paso libre junto al punto {punto['i']}: a {np.linalg.norm(via):.0f} px del punto"
              f" (atascado en {np.linalg.norm(S):.0f} px); la próxima vez voy primero por ahí")

    def ir_por_via(self, punto):
        """Si el punto tiene un paso libre aprendido, va primero allí (sin frenar) y devuelve
        None si se pausó; True/False según llegó."""
        sp = self.stats_punto(punto)
        nav = self.cfg["navegacion"]
        if punto.get("img") in nav.get("olvidar_vias", []) and punto.get("img") not in self.vias_olvidadas:
            self.vias_olvidadas.add(punto.get("img"))
            if sp.pop("via", None) is not None:
                sp["via_fallos"] = 0
                print(f"   olvido el paso libre del punto {punto['i']} (config olvidar_vias)")
        via = sp.get("via")
        if via is None or not nav.get("desvios_virtuales", True):
            return True
        if sp.get("via_fallos", 0) >= self.cfg["navegacion"].get("max_fallos_via", 2):
            # el paso libre ya no sirve (se atasca en él o igual choca después): se olvida y,
            # si vuelve a atascarse en este punto, aprende otro
            sp.pop("via", None)
            sp["via_fallos"] = 0
            print(f"   olvido el paso libre del punto {punto['i']}: falló varias veces")
            return True
        print(f"   voy primero por el paso libre junto al punto {punto['i']}")
        p2 = dict(punto, pelear=False, via=True)
        self.via_offset = np.array(via, float)
        t_via = time.time()
        try:
            res = self.ir_a(p2)
        finally:
            self.via_offset = None
        lento = res is True and time.time() - t_via > nav.get("max_seg_via", 3.0)
        if lento:
            print(f"   el paso libre del punto {punto['i']} tardó {time.time() - t_via:.1f} s: cuenta como fallo")
        if res is False or lento or (res is True and self.tramo_atascos_ultimo):
            sp["via_fallos"] = sp.get("via_fallos", 0) + 1
            print(f"   me atasqué en el paso libre del punto {punto['i']} ({sp['via_fallos']} fallos)")
            return True  # sigue al punto igual
        return res

    def ir_a(self, punto):
        """Camina hasta el punto. True = llegó, False = perdido/atascado, None = pausado.
        Corre (Shift) si el punto está marcado; siempre suelta Shift al salir."""
        self.abrir_tramo(punto)
        res = "error"
        try:
            res = self._ir_a(punto)
            return res
        finally:
            # en un punto de paso sigue de largo: W (y Shift si corre) quedan pulsadas para el
            # tramo siguiente; soltarlas aquí hacía perder el sprint en cada punto
            if not (res is True and self.sigue_de_largo):
                self.correr_off()
            self.cerrar_tramo(res)

    def _ir_a(self, punto):
        nav = self.cfg["navegacion"]
        avanzar = nav["tecla_avanzar"]
        gira = self.cfg["minimapa_gira"]
        if avanzar not in self.pulsadas:
            self.apuntar_antes_de_arrancar(punto)
        self.bajar(avanzar)
        mejor, t_progreso, intentos, perdido = math.inf, time.time(), 0, 0
        minimo = math.inf  # distancia más corta vista en este tramo (exacta)
        peleas_bloqueo = 0  # veces que peleó por estar bloqueado por mobs en este tramo
        dist_atasco = math.inf
        self.ultimo_lado = None
        feats_prev, t_prev, giros_ventana = None, 0.0, 0.0
        dist_prev, t_dist_prev = None, 0.0
        vel_ahora = None  # última velocidad medida en este tramo (caminando, corriendo o frenando)
        pelea = punto["pelear"]
        self.punto_vacio = False
        self.mobs_al_llegar = None
        self.sigue_de_largo = False
        ojos = self.cfg.get("ojos", {})
        mirar_vacio = pelea and ojos.get("activar") and ojos.get("saltar_vacios", True)
        if pelea:
            umbral = nav["llegada_pelea_px"]
        elif punto.get("via"):
            umbral = nav.get("llegada_via_px", 3)  # el paso libre hay que pisarlo: si no, vuelve a chocar
        elif punto.get("aprendido") or punto.get("img") in nav.get("puntos_precisos", []):
            # desvíos aprendidos y puntos junto a obstáculos (tienda, empalizada): se pisan bien,
            # sin cortar la curva
            umbral = nav["llegada_px"]
        else:
            # puntos de paso: no hace falta pisarlos, pasa al siguiente al estar cerca (curva suave)
            umbral = nav.get("llegada_paso_px", nav["llegada_px"])
        hp_tramo = self.ultimo_hp
        # cada visita a un punto de pelea elige un sitio nuevo cerca del punto original
        self.desvio_pelea = self.nuevo_desvio_pelea() if pelea else np.zeros(2)
        sitio = self.stats_punto(punto).get("sitio") if pelea else None
        if sitio is not None and self.cfg.get("ojos", {}).get("aprender_sitio", {}).get("activar", True):
            # sitio aprendido (donde el golpe deja menos mobs vivos) + la variación de siempre
            self.desvio_pelea = self.desvio_pelea + np.array(sitio, float)
        if self.desvio_pelea.any():
            print(f"   punto {punto['i']}: me paro a {math.hypot(*self.desvio_pelea):.1f} px del original"
                  f"{' (sitio aprendido)' if sitio is not None else ''}")
        cc = nav.get("correr") or {}
        siempre = cc.get("modo") == "siempre"
        correr = siempre or punto.get("correr", False)
        soltar_pelea = cc.get("soltar_antes_pelea_px", 12)
        if correr and not siempre:
            print(f"   corriendo (Shift+W) hacia el punto {punto['i']}")

        while True:
            if not self.activo or self.salir:
                self.subir(avanzar)
                return None
            self.revisar()
            ahora = time.time()
            if self.limite_tramo is not None and ahora > self.limite_tramo:
                self.correr_off()
                self.subir(avanzar)
                print(f"   se acabó el tiempo para llegar (yendo al pack junto al punto {punto['i']})")
                return False
            bgr = self.capturar_minimapa_bgr()
            gris = V.Minimapa.gris(bgr)
            r = self.mm.localizar(punto["feats"], gris)
            if r is None:
                perdido += 1
                if perdido > nav["max_lecturas_perdido"]:
                    self.subir(avanzar)
                    print(f">> No reconozco el punto {punto['i']} en el minimapa.")
                    return False
                time.sleep(0.1)
                continue
            perdido = 0
            self.pos_gui = (punto["i"], (float(r[0][0]), float(r[0][1])), ahora)  # para el mapa de la interfaz
            v = self.objetivo(r)
            dist = math.hypot(*v)
            tr = self.tramo
            if tr is not None:
                if tr["dist_ini"] is None:
                    tr["dist_ini"] = dist
                if tr["t_prev"] is not None and self.corriendo:
                    tr["t_shift"] += ahora - tr["t_prev"]
                tr["t_prev"] = ahora
                tr["lecturas"] += 1
            self.trazar("ir", punto, v)

            # ¿hay mobs en el punto de pelea? Se mira una vez al acercarse, con el punto dentro
            # del cono de la cámara (fuera del cono el minimapa no muestra mobs)
            if mirar_vacio and dist <= ojos.get("mirar_antes_px", 30):
                rumbo_v = -90.0 if gira else self.rumbo_est
                if rumbo_v is not None and (dist < 4 or abs(V.envolver(V.angulo(v) - rumbo_v)) <= 45):
                    mirar_vacio = False
                    try:
                        mobs = V.detectar_mobs(bgr, self.cfg.get("minimapa_ignorar", []))
                    except Exception:
                        mobs = None
                    radio_pack = ojos.get("radio_pack_px", 20)
                    if mobs is not None:
                        self.mobs_al_llegar = sum(n for m, n in mobs if math.hypot(*(m - v)) <= radio_pack)
                    # con menos de ojos.min_mobs_parar mobs (1 = solo si está vacío) no vale la pena
                    # frenar, pegar y mirar alrededor: sigue de largo
                    min_mobs = ojos.get("min_mobs_parar", 1)
                    if mobs is not None and self.mobs_al_llegar < min_mobs:
                        self.punto_vacio = True
                        if self.tramo is not None:
                            self.tramo["vacio"] = True
                        pelea = False  # se trata como punto de paso: no frena
                        umbral = nav.get("llegada_paso_px", nav["llegada_px"])
                        if self.mobs_al_llegar:
                            print(f"   punto {punto['i']}: solo {self.mobs_al_llegar} mob, no me paro")
                        else:
                            print(f"   punto {punto['i']}: sin mobs, no me paro")

            # Shift: corre, salvo en el último tramo hacia un punto de pelea (llega caminando
            # para frenar bien y hacer el ajuste fino)
            if correr:
                quiere = not (pelea and dist <= self.soltar_px(punto))
                # punto de paso pegado a un punto de pelea (p. ej. p009 -> p010): suelta Shift ya
                # aquí, contando lo que falta hasta la pelea, para no llegar a ella a todo sprint
                sig = self.punto_sig
                if not pelea and sig is not None and sig.get("pelear"):
                    d_sig = self.stats_punto(sig).get("dist_ini_med")
                    if d_sig is not None and max(dist - umbral, 0) + d_sig <= self.soltar_px(sig):
                        quiere = False
                if quiere and not self.corriendo:
                    self.correr_on()
                elif not quiere and self.corriendo:
                    self.correr_off()

            # velocidad de marcha (para frenar a tiempo), aparte caminando y corriendo; justo
            # después de soltar Shift todavía va rápido y no cuenta para ninguna
            if dist_prev is not None and ahora - t_dist_prev > 0.15:
                vel = (dist_prev - dist) / (ahora - t_dist_prev)
                vel_ahora = vel if vel > 3 else vel_ahora
                if vel > 3:
                    if self.corriendo:
                        self.vel_corriendo = vel if self.vel_corriendo is None else 0.7 * self.vel_corriendo + 0.3 * vel
                    elif ahora - self.t_solto_shift > 0.6:
                        self.velocidad = vel if self.velocidad is None else 0.7 * self.velocidad + 0.3 * vel
                dist_prev, t_dist_prev = dist, ahora
            elif dist_prev is None:
                dist_prev, t_dist_prev = dist, ahora

            # en los puntos de pelea suelta la W un poco antes: el personaje sigue de largo.
            # Corriendo hacia un punto normal, el margen crece para no pasarse entre dos lecturas
            if pelea:
                # con la velocidad que lleva AHORA: tras soltar Shift todavía va más rápido.
                # El tiempo de frenada se aprende de las llegadas anteriores (cuánto patina)
                vel_f = vel_ahora or self.velocidad or 0.0
                if vel_f >= nav.get("vel_rapida_px_s", 18):
                    # todavía en el impulso de la zancada (Shift+W): el tirón no se corta al soltar
                    # W y además entre lectura y lectura avanza ~3-4 px: hay que soltar antes
                    frenada = vel_f * nav.get("anticipo_rapido_seg", 0.2)
                else:
                    frenada = vel_f * self.t_frenada(self.modo_frenada())
                if nav.get("aprender_frenada_punto", True):
                    frenada = max(0.0, frenada + self.stats_punto(punto).get("frenada_extra_px", 0.0))
            elif punto.get("caza"):
                # yendo a cazar un pack: suelta un poco antes para no pasarse del pack
                frenada = (vel_ahora or self.velocidad or 0.0) * nav.get("anticipo_seg", 0.11)
            elif self.corriendo and not punto.get("via"):
                frenada = (self.vel_corriendo or 0.0) * 0.1
            else:
                frenada = 0.0
            # punto de paso ya pasado: se acercó y ahora se aleja -> no vuelve atrás por él
            # (solo si de verdad se acercó en este tramo; los desvíos aprendidos sí se pisan)
            if (not pelea and not punto.get("aprendido") and punto.get("img") not in nav.get("puntos_precisos", [])
                    and mejor <= 1.5 * umbral and dist > mejor + 3
                    and self.tramo is not None and self.tramo["dist_ini"] is not None
                    and self.tramo["dist_ini"] - mejor >= 4):
                if self.tramo is not None:
                    self.tramo["dist_final"] = mejor
                    self.tramo["pasado"] = True
                self.sigue_de_largo = True
                return True
            # en las peleas apunta a parar cerca del centro (no al borde del umbral: quedaba a
            # ~3.1 px y casi siempre tenía que ajustar); si ya pasó por lo más cerca, frena ahí
            objetivo_parada = min(umbral, nav.get("apuntar_parada_px", 1.5)) if pelea else umbral
            minimo = min(minimo, dist)
            ya_paso = pelea and minimo <= umbral + frenada + 1 and dist > minimo + 0.8
            if dist <= objetivo_parada + frenada or ya_paso:
                if self.tramo is not None:
                    self.tramo["dist_final"] = dist
                if not pelea:
                    self.sigue_de_largo = True  # no suelta nada: el tramo siguiente arranca en marcha
                    return True
                modo = self.modo_frenada()
                self.llegada = {"t0": ahora, "v": np.array(v, float), "dist": dist,
                                "vel": vel_ahora or self.velocidad or 0.0, "modo": modo,
                                "shift": self.corriendo,
                                "seg_shift": 0.0 if self.corriendo else ahora - self.t_solto_shift,
                                "frenada": frenada, "ya_paso": bool(ya_paso), "minimo": minimo}
                self.correr_off()
                self.subir(avanzar)
                if self.tramo is not None:
                    self.tramo["dist_suelta_w"] = dist
                return self.ajuste_fino(punto)

            # ¿avanzamos?
            if dist < mejor - 2:
                if self.ultimo_lado and intentos and dist < dist_atasco - 4 and not punto.get("via"):
                    sp = self.stats_punto(punto)
                    sp["lado_ok"] = self.ultimo_lado
                    sp["atascos_hist"] = sp.get("atascos_hist", 0) + intentos
                    self.ultimo_lado = None
                    self.aprender_via(punto, sp, -np.asarray(r[0], float))
                mejor, t_progreso = dist, ahora
            elif ahora - t_progreso > (nav.get("seg_sin_progreso_conocido", 0.9)
                                       if self.stats_punto(punto).get("lado_ok") else nav["seg_sin_progreso"]):
                # ¿lo bloquean (o aturden) mobs? entonces no es el terreno: pelea y reintenta
                if peleas_bloqueo < self.cfg.get("ojos", {}).get("max_peleas_bloqueo", 3):
                    self.correr_off()
                    self.subir(avanzar)
                    if self.pelear_bloqueo():
                        peleas_bloqueo += 1
                        if not self.activo or self.salir:
                            return None
                        self.bajar(avanzar)
                        mejor, t_progreso, feats_prev = math.inf, time.time(), None
                        continue
                    self.bajar(avanzar)
                intentos += 1
                dist_atasco = dist
                if intentos == 1:
                    self.pos_atasco = -np.asarray(r[0], float)  # jugador respecto al punto (sin desvíos)
                self.foto_atasco(punto, intentos)
                if intentos > nav["intentos_desatascar"]:
                    self.subir(avanzar)
                    if dist <= nav.get("dar_por_llegado_px", 15):
                        # algo tapa el punto (piedra, mob...) pero ya está al lado: vale
                        print(f"   no logro pisar el punto {punto['i']} (a {dist:.0f} px): lo doy por alcanzado")
                        self.anotar("alcanzados")
                        self.desvio = None  # no hubo desvío que funcionara: nada que aprender
                        return True
                    print(f">> Atascado yendo al punto {punto['i']} (a {dist:.0f} px).")
                    return False
                self.correr_off()  # Shift + espacio/S/A/D podría lanzar skills
                t_des = time.time()
                self.desvio = self.desatascar(intentos, punto, dist)
                self.anotar("desatascando", time.time() - t_des)
                self.anotar("atascos")
                if self.tramo is not None:
                    self.tramo["atascos"] += 1
                if correr:
                    self.correr_on()
                t_progreso, feats_prev = time.time(), None
                continue

            # rumbo actual
            if gira:
                rumbo = -90.0  # el minimapa gira con la cámara: "adelante" siempre es arriba
            elif (rumbo := self.leer_rumbo_cono(bgr)) is not None:
                feats_prev = None  # el cono da el rumbo al instante; no hace falta estimarlo
            else:
                # minimapa fijo: se mide el rumbo por cómo se movió el terreno y, entre
                # mediciones, se estima sumando los giros que mandamos
                if feats_prev is None:
                    feats_prev, t_prev, giros_ventana = self.mm.features(gris), ahora, 0.0
                elif ahora - t_prev >= nav["seg_medir_rumbo"]:
                    rp = self.mm.localizar(feats_prev, gris)
                    if rp is not None and math.hypot(*rp[0]) >= 1.5:
                        # la medición es el promedio de la ventana: sumar la mitad de lo girado
                        self.rumbo_est = V.rumbo_por_movimiento(rp[0]) + giros_ventana / 2
                    feats_prev, t_prev, giros_ventana = self.mm.features(gris), ahora, 0.0
                rumbo = self.rumbo_est

            if rumbo is not None:
                error = V.envolver(V.angulo(v) - rumbo)
                tope = nav.get("giro_max_por_lectura", 35) if (self.corriendo or not pelea) else 90.0
                giro = max(-tope, min(tope, error * nav["ganancia"]))
                if abs(giro) > 2:
                    self.girar(giro)
                    if not gira:
                        self.rumbo_est += giro
                        giros_ventana += giro

            # si te pegan por el camino, pelea
            if hp_tramo - self.ultimo_hp > nav["pelear_si_pierde_hp"]:
                self.correr_off()  # Shift + clic sería otra skill
                self.subir(avanzar)
                print("   me atacan en el camino -> rotación")
                if not self.ciclo_rotacion():
                    return None
                hp_tramo = self.ultimo_hp
                self.bajar(avanzar)
                if correr:
                    self.correr_on()
                feats_prev = None

            time.sleep(0.06)

    # --- aprendizaje de atascos ---
    def aprender(self, ruta, i, gris):
        """Mete un punto nuevo antes de ruta[i] en el sitio desde donde se pudo pasar."""
        nav = self.cfg["navegacion"]
        if sum(1 for p in ruta if p.get("aprendido")) >= nav["max_puntos_aprendidos"]:
            print("   (no aprendí el desvío: ya hay el máximo de puntos aprendidos)")
            return False
        destino, previo = ruta[i], ruta[i - 1]
        r_dest = self.mm.localizar(destino["feats"], gris)
        r_prev = self.mm.localizar(previo["feats"], gris)
        if r_dest is None or r_prev is None:
            print("   (no aprendí el desvío: no se ven bien los puntos vecinos desde ahí)")
            return False
        d_dest, d_prev = math.hypot(*r_dest[0]), math.hypot(*r_prev[0])
        if d_dest < 2 or d_prev < 2:
            print(f"   (no aprendí el desvío: quedó pegado a un punto existente, "
                  f"{d_prev:.0f} px del anterior y {d_dest:.0f} px del siguiente)")
            return False
        carpeta = carpeta_ruta(self.cfg)
        n = 0
        while (carpeta / f"a{n:03d}.png").exists():
            n += 1
        nombre = f"a{n:03d}.png"
        cv2.imwrite(str(carpeta / nombre), gris)
        ruta.insert(i, {"img": nombre, "pelear": False, "aprendido": True,
                        "gris": gris, "feats": self.mm.features(gris)})
        for k, p in enumerate(ruta):
            p["i"] = k
        guardar_ruta(self.cfg, ruta)
        self.preparar_carreras(ruta)
        print(f"   ** aprendí un desvío antes del punto {i + 1} (la ruta ahora tiene {len(ruta)} puntos)")
        return True

    def paso_ruta(self, ruta, i):
        """Va al punto i, pelea si toca y devuelve el siguiente índice (None = detenerse)."""
        if self.retraso_medido is None:
            self.medir_retraso()
            if self.retraso_medido is None:
                self.retraso_medido = self.retraso_minimapa()
        if self.vuelta is None:
            self.nueva_vuelta()
        self.desvio = None
        self.punto_sig = ruta[(i + 1) % len(ruta)]
        t0 = time.time()
        self.pos_atasco = None
        tenia_via = self.stats_punto(ruta[i]).get("via") is not None
        res = self.ir_por_via(ruta[i])
        if res is None:
            self.anotar("caminando", time.time() - t0)
            return i
        res = self.ir_a(ruta[i])
        if tenia_via:
            sp = self.stats_punto(ruta[i])
            if sp.get("via") is not None:
                if self.tramo_atascos_ultimo:
                    sp["via_fallos"] = sp.get("via_fallos", 0) + 1
                else:
                    sp["via_fallos"] = max(0, sp.get("via_fallos", 0) - 0.5)  # funcionó
        t_nav = time.time() - t0
        if res is None:
            return i  # pausado: retoma el mismo punto
        self.anotar("caminando", t_nav)
        if res is False:
            # antes de rendirse: si el punto siguiente se ve desde aquí, salta a él
            j = (i + 1) % len(ruta)
            max_saltos = self.cfg["navegacion"].get("max_saltos_seguidos", 2)
            if self.saltos_seguidos < max_saltos:
                try:
                    visible = self.mm.localizar(ruta[j]["feats"], self.capturar_minimapa()) is not None
                except Exception:
                    visible = False
                if visible:
                    self.saltos_seguidos += 1
                    self.anotar("saltos")
                    print(f"   no pude llegar al punto {i}: salto al punto {j}")
                    return self.siguiente(ruta, i, j)
            # último recurso: buscar en el minimapa cualquier punto de la ruta y seguir desde ahí
            ahora = time.time()
            self.reubicaciones = [t for t in self.reubicaciones if ahora - t < 180]
            if len(self.reubicaciones) < self.cfg["navegacion"].get("max_reubicaciones", 3):
                evitar = {(i - k) % len(ruta) for k in range(self.saltos_seguidos + 1)}
                k = self.reubicarse(ruta, evitar)
                if k is not None:
                    self.reubicaciones.append(ahora)
                    self.saltos_seguidos = 0
                    self.anotar("reubicaciones")
                    print(f"   me perdí cerca del punto {i}: me reubico en el punto {k} (lo veo en el minimapa)")
                    self.vuelta["por_punto"][i] = self.vuelta["por_punto"].get(i, 0.0) + t_nav
                    return k
            self.detener("se perdió la ruta; ponte cerca del primer punto y vuelve a iniciar")
            self.cerrar_vuelta(parcial=True)
            return None
        self.saltos_seguidos = 0
        if self.desvio is not None and self.cfg["navegacion"]["aprender_atascos"]:
            if self.aprender(ruta, i, self.desvio):
                i += 1  # el punto al que acabamos de llegar se corrió una posición
        p = ruta[i]
        sp = self.stats_punto(p) if p["pelear"] else None
        t_pelea = 0.0
        if p["pelear"] and self.punto_vacio:
            self.anotar("vacios")
            sp["vacios"] += 1
            sp["visitas"] += 1
        else:
            print(f"   punto {i}{'  -> pelea' if p['pelear'] else ''}")
            if p["pelear"]:
                t1 = time.time()
                antes = {k: self.vuelta[k] for k in ("casts", "extra", "por_giro", "giros")}
                extra0 = self.vuelta["extra"]
                izq = self.toca_click_izquierdo()
                micro0 = self.casts_desde_pausa
                self.punto_actual = p
                if not self.centrar_en_pack(p):
                    return i
                if not self.combatir_punto():
                    return i  # pausado en plena pelea: al reanudar repite este punto
                t_pelea = time.time() - t1
                dejados = self.mobs_a_la_vista(25)
                escribir_csv("peleas.csv", ["fecha", "vuelta", "punto", "img", "mobs_al_llegar", "casts", "extra",
                                             "extra_por_giro", "giros_buscando", "izquierdos", "micro_pausa",
                                             "segundos", "dejados_a_la_vista"],
                             [f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}", self.n_vuelta, i, p.get("img", ""),
                              "" if self.mobs_al_llegar is None else self.mobs_al_llegar,
                              *(self.vuelta[k] - antes[k] for k in ("casts", "extra", "por_giro", "giros")),
                              int(izq), int(self.casts_desde_pausa < micro0), f"{t_pelea:.2f}", dejados])
                t_c = time.time()
                if not self.cazar_packs(p):
                    return i
                t_pelea += time.time() - t_c
                self.anotar("peleando", t_pelea)
                self.anotar("peleas")
                self.anotar("dejados", dejados)
                sp["visitas"] += 1
                sp["extra"] += self.vuelta["extra"] - extra0
                sp["dejados"] += dejados
        if sp is not None:
            sp["segundos"] += t_nav + t_pelea
        self.vuelta["por_punto"][i] = self.vuelta["por_punto"].get(i, 0.0) + t_nav + t_pelea
        return self.siguiente(ruta, i, (i + 1) % len(ruta))

    def siguiente(self, ruta, i, j):
        """Devuelve j; si con eso se cierra la vuelta, imprime y guarda su resumen."""
        if j <= i:
            self.cerrar_vuelta()
            self.vuelta = None
        return j

    # --- bucle principal ---
    def correr(self):
        ruta = cargar_ruta(self.cfg, self.mm) if self.mm else []
        if ruta and self.cfg.get("grados_por_px") is None:
            sys.exit("Falta calibrar el giro de la cámara (interfaz: Calibrar → 3).")
        print(f"Ruta: {len(ruta)} puntos." if ruta else "Sin ruta: modo quieto.")
        if ruta:
            self.preparar_carreras(ruta)
        threading.Thread(target=self.vigilar_teclas, daemon=True).start()
        print(f"Listo. {self.cfg['tecla_iniciar'].upper()} = iniciar/pausar, "
              f"{self.cfg['tecla_salir'].upper()} = detener (mientras trabaja, mantenlas pulsadas "
              f"{self.cfg.get('seg_tecla_sostenida', 0.3)} s).")
        i = 0
        while not self.salir:
            if not self.activo:
                time.sleep(0.1)
                continue
            if not ruta:
                self.ciclo_rotacion()
                continue
            i = self.paso_ruta(ruta, i)
            if i is None:
                break
        self.soltar_todo()
        if self.traza is not None:
            self.traza.close()


# ---------- estadísticas en disco ----------

CARPETA_STATS = AQUI / "estadisticas"


def cargar_stats_puntos():
    try:
        return json.loads((CARPETA_STATS / "puntos.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def historial_busquedas(stats):
    """Si puntos.json aún no tiene lo de mirar alrededor, lo saca de peleas.csv (versión
    anterior): cuántas veces miró y cuántos mobs encontró en cada punto."""
    if any("busquedas" in v for v in stats.values()):
        return
    try:
        import csv
        with (CARPETA_STATS / "peleas.csv").open(encoding="utf-8") as fh:
            filas = list(csv.DictReader(fh))
    except Exception:
        return
    for f in filas:
        if not f.get("img") or "giros_buscando" not in f:
            continue
        sp = stats.setdefault(f["img"], {"visitas": 0, "vacios": 0, "extra": 0, "segundos": 0.0, "dejados": 0})
        if int(f["giros_buscando"] or 0) > 0:
            sp["busquedas"] = sp.get("busquedas", 0) + 1
        sp["hallazgos_sin_lado"] = sp.get("hallazgos_sin_lado", 0) + int(f["extra_por_giro"] or 0)
    if filas:
        print(f"Historial de mirar alrededor recuperado de peleas.csv ({len(filas)} peleas).")


def historial_distancias(stats):
    """Distancia típica de arranque de cada tramo (dist_ini_med), sacada de tramos.csv la primera vez."""
    if any("dist_ini_med" in v for v in stats.values()):
        return
    try:
        import csv
        with (CARPETA_STATS / "tramos.csv").open(encoding="utf-8") as fh:
            filas = [f for f in csv.DictReader(fh) if f.get("resultado") == "llego"
                     and f.get("atascos") == "0" and f.get("dist_inicial") and f.get("img")]
    except Exception:
        return
    por_img = {}
    for f in filas[-400:]:  # solo lo reciente: la ruta y los umbrales cambian
        try:
            por_img.setdefault(f["img"], []).append(float(f["dist_inicial"]))
        except ValueError:
            pass
    for img, ds in por_img.items():
        ds.sort()
        sp = stats.setdefault(img, {"visitas": 0, "vacios": 0, "extra": 0, "segundos": 0.0, "dejados": 0})
        sp["dist_ini_med"] = round(ds[len(ds) // 2], 1)


def guardar_stats_puntos(stats):
    try:
        CARPETA_STATS.mkdir(exist_ok=True)
        (CARPETA_STATS / "puntos.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    except Exception as e:
        print(f"   (no pude guardar estadísticas de puntos: {e})")


def fmt(x, dec=1):
    return "" if x is None else f"{x:.{dec}f}"


def escribir_csv(nombre, campos, fila):
    """Añade una fila a estadisticas/<nombre>. Si el archivo tiene otras columnas (versión
    anterior del bot), lo aparta con la fecha y empieza uno nuevo."""
    try:
        CARPETA_STATS.mkdir(exist_ok=True)
        f = CARPETA_STATS / nombre
        cab = ",".join(campos)
        if f.exists():
            with f.open(encoding="utf-8") as fh:
                if fh.readline().rstrip("\n") != cab:
                    fh.close()
                    f.rename(CARPETA_STATS / f"{f.stem}_{datetime.datetime.now():%Y%m%d_%H%M%S}{f.suffix}")
        nuevo = not f.exists()
        with f.open("a", encoding="utf-8") as fh:
            if nuevo:
                fh.write(cab + "\n")
            fh.write(",".join(map(str, fila)) + "\n")
    except Exception as e:
        print(f"   (no pude guardar {nombre}: {e})")


def guardar_vuelta_csv(v, total, parcial):
    escribir_csv("vueltas.csv",
                 ["inicio", "vuelta", "completa", "segundos", "caminando", "peleando", "desatascando",
                  "peleas", "vacios", "casts", "extra", "por_giro", "giros", "dejados", "atascos", "saltos",
                  "alcanzados"],
                 [f"{v['inicio']:%Y-%m-%d %H:%M:%S}", v["n"], "no" if parcial else "si", f"{total:.1f}",
                  f"{v['caminando'] - v['desatascando']:.1f}", f"{v['peleando']:.1f}", f"{v['desatascando']:.1f}",
                  v["peleas"], v["vacios"], v["casts"], v["extra"], v["por_giro"], v["giros"], v["dejados"],
                  v["atascos"], v["saltos"], v["alcanzados"]])


# ---------- herramientas ----------

def calibrar():
    print("Barra de HP: mouse en el borde IZQUIERDO de la barra llena -> F7, luego en el DERECHO -> F7.")
    print("Minimapa: mouse en la esquina SUPERIOR IZQUIERDA del minimapa -> F7, "
          "luego en la INFERIOR DERECHA -> F7.")
    print("F9 para salir.\n")
    sct = NUEVO_MSS()

    def leer():
        x, y = posicion_cursor()
        px = np.asarray(sct.grab({"left": x, "top": y, "width": 1, "height": 1}))[0, 0]
        print(f"x={x}  y={y}  color RGB=[{int(px[2])}, {int(px[1])}, {int(px[0])}]")

    keyboard.add_hotkey("f7", leer)
    keyboard.wait("f9")
    print("\nbarra_hp: x = x izquierda, y = y, ancho = x derecha - x izquierda; color_hp = RGB.")
    print("minimapa: x, y = esquina superior izquierda; ancho y alto = diferencia con la inferior derecha.")


def probar_minimapa(cfg):
    bot = Bot(cfg)
    if not bot.mm:
        sys.exit("Primero marca el minimapa (interfaz: Calibrar → 1, dos lecturas con F7).")
    img = bot.capturar(cfg["minimapa"])
    cv2.imwrite(str(AQUI / "minimapa_captura.png"), img)
    print("Guardé minimapa_captura.png: ábrela y comprueba que se ve SOLO el minimapa.")
    print("Ahora camina un poco en el juego. Muestro dónde quedó tu punto de partida. F9 para salir.\n")
    base = bot.mm.features(bot.capturar_minimapa())
    salir = []
    keyboard.add_hotkey("f9", lambda: salir.append(1))
    while not salir:
        r = bot.mm.localizar(base, bot.capturar_minimapa())
        if r is None:
            print("  no reconozco el punto de partida (¿te alejaste mucho o el minimapa está tapado?)")
        else:
            v, rot, n = r
            print(f"  punto de partida a {math.hypot(*v):5.1f} px, ángulo {V.angulo(v):6.1f}°, "
                  f"mapa girado {rot:6.1f}°, coincidencias {n}")
        time.sleep(0.5)


def calibrar_giro(cfg, ruta_cfg):
    bot = Bot(cfg)
    bot.activo = True
    if not bot.mm:
        sys.exit("Primero marca el minimapa (interfaz: Calibrar → 1, dos lecturas con F7).")
    nav = cfg["navegacion"]
    print("En el juego: terreno abierto y plano, cámara libre (sin cursor), nada delante en ~10 m.")
    print("Pulsa F8 para empezar (el personaje girará y caminará un poco).")
    while not tecla_pulsada("f8"):
        if CANCELAR.is_set():
            sys.exit("Calibración del giro cancelada: no se cambió nada.")
        time.sleep(0.03)
    time.sleep(0.8)
    PX = 300

    a = bot.capturar_minimapa()
    for _ in range(PX // 50):
        bot.mover_mouse(50)
        time.sleep(0.01)
    time.sleep(0.8)
    r = bot.mm.localizar(bot.mm.features(a), bot.capturar_minimapa())
    if r is None:
        sys.exit("No pude comparar el minimapa. Revisa la zona del minimapa (interfaz: Calibrar → 2, vista en vivo).")

    if abs(r[1]) > 3:
        cfg["minimapa_gira"] = True
        cfg["grados_por_px"] = -r[1] / PX  # el mapa gira al revés que la cámara
        print(f"El minimapa GIRA con la cámara. {abs(r[1]):.1f}° en {PX} px.")
    else:
        cfg["minimapa_gira"] = False
        print("El minimapa NO gira (norte arriba). Mido el rumbo caminando...")

        def medir_rumbo():
            bot.bajar(nav["tecla_avanzar"])
            time.sleep(0.4)
            g0 = bot.capturar_minimapa()
            time.sleep(1.0)
            g1 = bot.capturar_minimapa()
            bot.subir(nav["tecla_avanzar"])
            time.sleep(0.5)
            rr = bot.mm.localizar(bot.mm.features(g0), g1)
            if rr is None or math.hypot(*rr[0]) < 3:
                sys.exit("No noté movimiento en el minimapa. ¿El personaje caminó?")
            return V.rumbo_por_movimiento(rr[0])

        h1 = medir_rumbo()
        for _ in range(PX // 50):
            bot.mover_mouse(50)
            time.sleep(0.01)
        time.sleep(0.5)
        h2 = medir_rumbo()
        cfg["grados_por_px"] = V.envolver(h2 - h1) / PX
        print(f"{V.envolver(h2 - h1):.1f}° en {PX} px.")

    if abs(cfg["grados_por_px"]) < 1e-3:
        sys.exit("El giro medido es casi cero: ¿la cámara se movió con el mouse?")
    guardar_config(ruta_cfg, cfg)
    print(f"Guardado en config: minimapa_gira={cfg['minimapa_gira']}, "
          f"grados_por_px={cfg['grados_por_px']:.4f}")


def grabar(cfg):
    bot = Bot(cfg)
    if not bot.mm:
        sys.exit("Primero marca el minimapa (interfaz: Calibrar → 1, dos lecturas con F7).")
    carpeta = carpeta_ruta(cfg)
    carpeta.mkdir(parents=True, exist_ok=True)
    puntos, imagenes = [], []
    pedidos = []
    terminar = []
    atajos = [keyboard.add_hotkey("f6", lambda: pedidos.append(False)),
              keyboard.add_hotkey("f5", lambda: pedidos.append(True)),
              keyboard.add_hotkey("f9", lambda: terminar.append(1))]

    def quitar_atajos():
        for a in atajos:
            try:
                keyboard.remove_hotkey(a)
            except Exception:
                pass
    auto = cfg["navegacion"]["auto_punto_px"]
    print("Ve al INICIO de tu ruta y pulsa F6. Luego camina el circuito normal.")
    print("  Se guarda un punto automáticamente cada pocos metros.")
    print("  F5 = punto de PELEA aquí (donde quieres que haga la rotación).")
    print("  Termina cerca del inicio para cerrar el bucle y pulsa F9.\n")

    ultimo = {"feats": None, "bueno": None, "fallos": 0, "avisado": False}

    def agregar(gris, pelear):
        puntos.append({"img": f"p{len(puntos):03d}.png", "pelear": pelear})
        imagenes.append(gris)
        ultimo.update(feats=bot.mm.features(gris), bueno=None, fallos=0, avisado=False)
        print(f"  punto {len(puntos) - 1}{'  [PELEA]' if pelear else ''}")

    while not terminar:
        if CANCELAR.is_set():
            quitar_atajos()
            sys.exit("Grabación cancelada: no se guardó nada (la ruta anterior sigue igual).")
        gris = bot.capturar_minimapa()
        while pedidos:
            agregar(gris, pedidos.pop(0))
        if imagenes:
            r = bot.mm.localizar(ultimo["feats"], gris)
            if r is None and ultimo["bueno"] is not None:
                # se movió rápido o algo tapó un momento el minimapa: se guarda como punto la última
                # captura que sí se reconocía (enlaza con la anterior) y se vuelve a probar con ella
                agregar(ultimo["bueno"], False)
                r = bot.mm.localizar(ultimo["feats"], gris)
            if r is None:
                ultimo["fallos"] += 1
                if ultimo["fallos"] >= 8 and not ultimo["avisado"]:  # ~2 s sin reconocerlo
                    ultimo["avisado"] = True
                    print("  ¡OJO! ya no reconozco el último punto: vuelve un poco atrás hasta que diga "
                          "'lo veo otra vez' y sigue desde ahí.")
                    try:
                        CARPETA_STATS.mkdir(exist_ok=True)
                        sello = datetime.datetime.now().strftime("%H%M%S")
                        cv2.imwrite(str(CARPETA_STATS / f"grabar_ojo_{sello}_punto.png"), imagenes[-1])
                        cv2.imwrite(str(CARPETA_STATS / f"grabar_ojo_{sello}_ahora.png"), gris)
                    except Exception:
                        pass
            else:
                if ultimo["avisado"]:
                    print("  lo veo otra vez, sigue.")
                ultimo.update(fallos=0, avisado=False)
                if math.hypot(*r[0]) > auto:
                    agregar(gris, False)
                else:
                    ultimo["bueno"] = gris
        time.sleep(0.2)

    quitar_atajos()
    if len(puntos) < 2:
        sys.exit("Ruta muy corta, no guardé nada.")
    r = bot.mm.localizar(bot.mm.features(imagenes[-1]), imagenes[0])
    if r is None:
        print("AVISO: el último punto no ve al primero; el bucle podría no cerrarse. "
              "Graba otra vez terminando más cerca del inicio.")
    for p, img in zip(puntos, imagenes):
        cv2.imwrite(str(carpeta / p["img"]), img)
    (carpeta / "ruta.json").write_text(json.dumps(puntos, indent=2), encoding="utf-8")
    print(f"Ruta guardada en {carpeta} ({len(puntos)} puntos, "
          f"{sum(p['pelear'] for p in puntos)} de pelea).")


def validar(cfg):
    teclas = {cfg["tecla_pocion"], cfg["navegacion"]["tecla_avanzar"], "s", "a", "d", "space"}
    teclas |= {t["tecla"] for t in cfg.get("temporizados", [])}
    cc = cfg["navegacion"].get("correr")
    if cc:
        teclas.add(cc["tecla"])
    for paso in cfg["rotacion"]:
        teclas |= set(paso["teclas"])
    malas = [t for t in teclas if t not in MOUSE and t not in pdi.KEYBOARD_MAPPING]
    if malas:
        sys.exit(f"Teclas no reconocidas en config: {malas}")
    cb = cfg.get("combate")
    if not cb:
        sys.exit("Falta la sección \"combate\" en config.json (la usan los puntos de pelea).")
    pesos = cb["casts_por_punto"]
    if not 1 <= len(pesos) <= 3 or abs(sum(pesos) - 1.0) > 0.01:
        sys.exit(f"combate.casts_por_punto: 1 a 3 pesos que sumen 1.0 (ahora {pesos})")
    ci = cb.get("click_izquierdo")
    if ci:
        for k in ("cada_n_puntos", "clics"):
            a, z = ci[k]
            if not 1 <= a <= z:
                sys.exit(f"combate.click_izquierdo.{k} debe ser [min, max] con 1 <= min <= max")
    for k in ("tecla_iniciar", "tecla_salir"):
        if cfg[k] not in VK_F:
            sys.exit(f"{k} debe ser una tecla F (f1..f12)")
    if cfg["barra_hp"]["ancho"] <= 0:
        sys.exit("Falta marcar la barra de vida (interfaz: Calibrar → 1, dos lecturas con F7).")


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--calibrar", action="store_true")
    g.add_argument("--probar-minimapa", action="store_true")
    g.add_argument("--calibrar-giro", action="store_true")
    g.add_argument("--grabar", action="store_true")
    ap.add_argument("--config", default=str(AQUI / "config.json"))
    args = ap.parse_args()

    if not es_admin():
        print("AVISO: no estás como administrador; el juego probablemente ignorará las teclas.\n")
    if args.calibrar:
        return calibrar()
    cfg = cargar_config(args.config)
    if args.probar_minimapa:
        return probar_minimapa(cfg)
    if args.calibrar_giro:
        return calibrar_giro(cfg, args.config)
    if args.grabar:
        return grabar(cfg)
    validar(cfg)
    Bot(cfg).correr()


if __name__ == "__main__":
    main()
