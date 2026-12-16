"""
Interfaz gráfica del grind bot.

    pip install customtkinter
    python gui.py            (consola COMO ADMINISTRADOR, igual que bot.py)

Pestañas: Mapa (ruta + posición en vivo), Habilidades (rotación y teclas, se graban pulsándolas),
Calibrar, Ajustes (todo config.json) y Estadísticas. Los mensajes del bot salen en el panel de
la derecha y además se guardan en estadisticas/consola_AAAAMMDD.log.
"""
import collections
import csv
import datetime
import json
import math
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
from pathlib import Path

import customtkinter as ctk
import cv2
import numpy as np

import bot as B
import hpnum
import objetos
import remoto
import vision as V

AQUI = Path(__file__).resolve().parent
RUTA_CONFIG = AQUI / "config.json"
EJEMPLO_CONFIG = AQUI / "config.ejemplo.json"


def asegurar_config_inicial():
    """Primera vez: si no hay config.json, se crea a partir de config.ejemplo.json."""
    if not RUTA_CONFIG.exists() and EJEMPLO_CONFIG.exists():
        RUTA_CONFIG.write_text(EJEMPLO_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
STATS = AQUI / "estadisticas"

# ---------- colores ----------
FONDO = "#0f1117"
PANEL = "#171a23"
PANEL2 = "#1e2230"
BORDE = "#2a2f40"
TEXTO = "#d7dae0"
TENUE = "#7d8597"
ACENTO = "#7c5cff"
VERDE = "#3ddc97"
ROJO = "#ff5c7a"
NARANJA = "#ffb547"
CIAN = "#4cc9f0"
MORADO = "#b388ff"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")


# ---------- salida de consola -> interfaz ----------

class Salida:
    """Reemplaza sys.stdout: cada línea va a la interfaz, a la consola original y a un .log."""

    def __init__(self, cola, original):
        self.cola, self.original, self.buf = cola, original, ""
        self.log = None
        try:
            STATS.mkdir(exist_ok=True)
            self.log = open(STATS / f"consola_{datetime.date.today():%Y%m%d}.log", "a", encoding="utf-8")
        except Exception:
            pass

    def write(self, s):
        try:
            if self.original:
                self.original.write(s)
        except Exception:
            pass
        self.buf += s
        while "\n" in self.buf:
            linea, self.buf = self.buf.split("\n", 1)
            self.cola.put(linea)
            if self.log:
                try:
                    self.log.write(f"{datetime.datetime.now():%H:%M:%S} {linea}\n")
                    self.log.flush()
                except Exception:
                    pass

    def flush(self):
        pass


# ---------- teclas ----------

VK = {**{0x30 + i: str(i) for i in range(10)}, **{0x41 + i: chr(97 + i) for i in range(26)},
      **{0x70 + i: f"f{i + 1}" for i in range(12)},
      **{0x60 + i: f"num{i}" for i in range(10)},
      0x10: "shift", 0xA0: "shift", 0xA1: "shift", 0x11: "ctrl", 0xA2: "ctrl", 0xA3: "ctrl",
      0x12: "alt", 0xA4: "alt", 0xA5: "alt", 0x20: "space", 0x09: "tab", 0x0D: "enter",
      0x1B: "esc", 0x08: "backspace", 0x14: "capslock", 0x25: "left", 0x26: "up", 0x27: "right",
      0x28: "down", 0x2D: "insert", 0x2E: "delete", 0x24: "home", 0x23: "end", 0x21: "pageup",
      0x22: "pagedown", 0xBD: "-", 0xBB: "=", 0xBC: ",", 0xBE: ".", 0xBF: "/", 0xBA: ";",
      0xDE: "'", 0xDB: "[", 0xDD: "]", 0xDC: "\\", 0xC0: "`"}
KEYSYM = {"Shift_L": "shift", "Shift_R": "shift", "Control_L": "ctrl", "Control_R": "ctrl",
          "Alt_L": "alt", "Alt_R": "alt", "space": "space", "Tab": "tab", "Return": "enter",
          "Escape": "esc", "BackSpace": "backspace", "Caps_Lock": "capslock", "Left": "left",
          "Right": "right", "Up": "up", "Down": "down", "minus": "-", "equal": "=", "comma": ",",
          "period": ".", "slash": "/", "semicolon": ";", "apostrophe": "'", "bracketleft": "[",
          "bracketright": "]", "backslash": "\\", "grave": "`"}
NOMBRE_TECLA = {"rmb": "Clic der.", "lmb": "Clic izq.", "mmb": "Clic medio", "shift": "Shift",
                "ctrl": "Ctrl", "alt": "Alt", "space": "Espacio", "enter": "Enter", "tab": "Tab",
                "esc": "Esc"}


def tecla_de_evento(ev):
    if sys.platform == "win32" and ev.keycode in VK:
        return VK[ev.keycode]
    if ev.keysym in KEYSYM:
        return KEYSYM[ev.keysym]
    if len(ev.keysym) == 1:
        return ev.keysym.lower()
    if ev.keysym.startswith("F") and ev.keysym[1:].isdigit():
        return ev.keysym.lower()
    return None


def texto_teclas(teclas):
    return " + ".join(NOMBRE_TECLA.get(t, t.upper()) for t in teclas) if teclas else "—"


class GrabarTeclas(ctk.CTkToplevel):
    """Ventana modal: mantén la tecla o combinación (también clics del mouse) y suelta."""

    def __init__(self, padre, al_terminar, solo_una=False):
        super().__init__(padre)
        self.title("Grabar tecla")
        try:
            raiz = padre.winfo_toplevel()
            x = raiz.winfo_rootx() + raiz.winfo_width() // 2 - 210
            y = raiz.winfo_rooty() + raiz.winfo_height() // 2 - 110
            self.geometry(f"420x220+{max(0, x)}+{max(0, y)}")
        except Exception:
            self.geometry("420x220")
        self.configure(fg_color=PANEL)
        self.resizable(False, False)
        self.al_terminar, self.solo_una = al_terminar, solo_una
        self.orden, self.pulsadas = [], set()
        ctk.CTkLabel(self, text="Pulsa la tecla o combinación de la habilidad",
                     font=ctk.CTkFont(size=16, weight="bold")).pack(pady=(22, 4))
        ctk.CTkLabel(self, text=("Mantén todo pulsado (también vale clic del mouse aquí dentro) y suelta.\n"
                                 "Esc para cancelar." if not solo_una else "Una sola tecla. Esc para cancelar."),
                     text_color=TENUE).pack()
        self.vista = ctk.CTkLabel(self, text="…", font=ctk.CTkFont(size=22, weight="bold"), text_color=ACENTO)
        self.vista.pack(pady=18)
        self.bind("<KeyPress>", self.baja)
        self.bind("<KeyRelease>", self.sube)
        for n, nombre in ((1, "lmb"), (2, "mmb"), (3, "rmb")):
            self.bind(f"<ButtonPress-{n}>", lambda e, t=nombre: self.baja_t(t))
            self.bind(f"<ButtonRelease-{n}>", lambda e, t=nombre: self.sube_t(t))
        self.after(50, self._foco)

    def _foco(self):
        try:
            self.grab_set()
            self.focus_force()
        except Exception:
            pass

    def baja(self, ev):
        if ev.keysym == "Escape" and not self.orden:
            self.destroy()
            return
        t = tecla_de_evento(ev)
        if t:
            self.baja_t(t)
        return "break"

    def sube(self, ev):
        t = tecla_de_evento(ev)
        if t:
            self.sube_t(t)
        return "break"

    def baja_t(self, t):
        if t not in self.pulsadas:
            self.pulsadas.add(t)
            if t not in self.orden:
                self.orden.append(t)
        self.vista.configure(text=texto_teclas(self.orden))
        if self.solo_una:
            self.after(150, self.terminar)

    def sube_t(self, t):
        self.pulsadas.discard(t)
        if not self.pulsadas and self.orden:
            self.after(120, self.terminar)

    def terminar(self):
        if not self.winfo_exists() or not self.orden:
            return
        res = self.orden[:1] if self.solo_una else list(self.orden)
        self.orden = []
        self.destroy()
        self.al_terminar(res)


# ---------- widgets pequeños ----------

def buscar_numero_vida(sct, x0, ym, w, alto=22):
    """Busca el texto "actual / máximo" sobre la barra de vida (con la vida llena) y devuelve su
    recuadro (x, y, ancho, alto), o None. Así basta con marcar la barra por sus extremos, aunque
    sea en una sola línea: se prueba una ventana a varias alturas alrededor de la barra y se queda
    con el centro del tramo más largo en el que se lee "llena"."""
    desde = max(0, ym - 30)
    franja = np.asarray(sct.grab({"left": x0, "top": desde, "width": w, "height": 55 + alto}))[:, :, :3].copy()
    ok = []
    for t in range(0, 55):
        r = hpnum.leer(franja[t:t + alto])
        ok.append(bool(r and r["llena"]))
    mejor, ini = (0, 0), None
    for k, v in enumerate(ok + [False]):
        if v and ini is None:
            ini = k
        elif not v and ini is not None:
            mejor = max(mejor, (k - ini, ini))
            ini = None
    largo, ini = mejor
    if largo < 4:
        return None
    return (x0, desde + ini + largo // 2, w, alto)


def boton_borrar(padre, texto, comando):
    return ctk.CTkButton(padre, text=texto, width=150, fg_color="transparent", border_width=1,
                         border_color=ROJO, text_color=ROJO, hover_color="#3a1d27", command=comando)


def tarjeta(padre, titulo=None, sub=None):
    f = ctk.CTkFrame(padre, fg_color=PANEL2, corner_radius=12, border_width=1, border_color=BORDE)
    if titulo:
        ctk.CTkLabel(f, text=titulo, font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=14, pady=(12, 0))
    if sub:
        ctk.CTkLabel(f, text=sub, text_color=TENUE, justify="left", anchor="w", wraplength=520).pack(anchor="w", fill="x", padx=14, pady=(2, 6))
    return f


def numero(txt):
    txt = str(txt).strip().replace(",", ".")
    return float(txt) if "." in txt or "e" in txt.lower() else int(txt)


# ---------- mapa de la ruta ----------

def calcular_mapa(cfg):
    """Posición de cada punto de la ruta en un plano (px de minimapa, norte arriba), encadenando
    lo que se ve de un punto desde el siguiente y repartiendo el error al cerrar el bucle."""
    mmc = cfg["minimapa"]
    if not (B.carpeta_ruta(cfg) / "ruta.json").exists() or mmc.get("ancho", 0) <= 0:
        return [], []
    mm = V.Minimapa(mmc["ancho"], mmc["alto"], cfg["minimapa_circular"], cfg.get("minimapa_ignorar", []))
    ruta = B.cargar_ruta(cfg, mm)
    if not ruta:
        return [], []
    pos = [np.zeros(2)]
    for k in range(1, len(ruta)):
        r = mm.localizar(ruta[k - 1]["feats"], ruta[k]["gris"])
        if r is None:
            paso = pos[-1] - pos[-2] if len(pos) > 1 else np.array([cfg["navegacion"]["auto_punto_px"], 0.0])
            pos.append(pos[-1] + paso)
        else:
            pos.append(pos[-1] - np.asarray(r[0], float))
    r = mm.localizar(ruta[-1]["feats"], ruta[0]["gris"])
    if r is not None and len(ruta) > 2:
        cierre = pos[-1] - np.asarray(r[0], float) - pos[0]
        if np.linalg.norm(cierre) < 40:
            n = len(ruta)
            pos = [p - cierre * k / n for k, p in enumerate(pos)]
    info = [{"img": p["img"], "pelear": bool(p["pelear"]), "aprendido": bool(p.get("aprendido"))} for p in ruta]
    return [(float(p[0]), float(p[1])) for p in pos], info


class Mapa(ctk.CTkFrame):
    def __init__(self, padre, app):
        super().__init__(padre, fg_color=PANEL)
        self.app = app
        self.pos, self.info, self.stats = [], [], {}
        self.zoom, self.off = 4.0, np.array([0.0, 0.0])
        self.rastro = []
        self.sel = None
        barra = ctk.CTkFrame(self, fg_color="transparent")
        barra.pack(fill="x", padx=10, pady=(8, 4))
        ctk.CTkButton(barra, text="⤢ Ajustar", width=90, command=self.ajustar).pack(side="left")
        ctk.CTkButton(barra, text="↻ Recalcular ruta", width=140, fg_color=PANEL2,
                      command=self.recalcular).pack(side="left", padx=6)
        self.seguir = ctk.CTkSwitch(barra, text="Seguir al personaje")
        self.seguir.pack(side="left", padx=10)
        self.estado = ctk.CTkLabel(barra, text="", text_color=TENUE)
        self.estado.pack(side="right")
        cuerpo = ctk.CTkFrame(self, fg_color="transparent")
        cuerpo.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.cv = tk.Canvas(cuerpo, bg="#0b0d13", highlightthickness=0)
        self.cv.pack(side="left", fill="both", expand=True)
        lado = ctk.CTkFrame(cuerpo, fg_color="transparent", width=240)
        lado.pack(side="right", fill="y", padx=(8, 0))
        self.det = ctk.CTkTextbox(lado, width=240, fg_color=PANEL2, text_color=TEXTO,
                                  font=ctk.CTkFont(family="Consolas", size=12))
        self.det.pack(fill="both", expand=True)
        ctk.CTkLabel(lado, text="Punto seleccionado (clic en el mapa):", text_color=TENUE).pack(anchor="w", pady=(8, 2))
        self.btn_tipo = ctk.CTkButton(lado, text="Cambiar pelea / paso", fg_color=PANEL2, command=self.cambiar_tipo)
        self.btn_tipo.pack(fill="x", pady=2)
        ctk.CTkButton(lado, text="Olvidar lo aprendido de este punto", fg_color=PANEL2,
                      command=self.olvidar_punto).pack(fill="x", pady=2)
        self.det.insert("end", "Pasa el mouse o haz clic\nen un punto para ver\nsus datos.")
        self.cv.bind("<Configure>", lambda e: self.dibujar())
        self.cv.bind("<MouseWheel>", self.rueda)
        self.cv.bind("<Button-4>", lambda e: self.rueda(e, 120))
        self.cv.bind("<Button-5>", lambda e: self.rueda(e, -120))
        self.cv.bind("<ButtonPress-1>", self.agarrar)
        self.cv.bind("<B1-Motion>", self.arrastrar)
        self.cv.bind("<ButtonRelease-1>", self.soltar_clic)
        self.cv.bind("<Motion>", self.mover)
        self._agarre = None
        self.recalcular()

    # --- datos ---
    def recalcular(self):
        self.estado.configure(text="calculando la ruta…")

        def trabajo():
            try:
                pos, info = calcular_mapa(self.app.cfg)
                err = None
            except Exception as e:
                pos, info, err = [], [], str(e)
            self.app.en_principal(lambda: self._listo(pos, info, err))
        threading.Thread(target=trabajo, daemon=True).start()

    def _listo(self, pos, info, err):
        self.pos, self.info = pos, info
        if err:
            self.estado.configure(text=f"no pude leer la ruta: {err}")
        elif not pos:
            self.estado.configure(text="no hay ruta grabada (pestaña Calibrar → Grabar ruta)")
        else:
            self.estado.configure(text=f"{len(pos)} puntos · {sum(i['pelear'] for i in info)} de pelea")
        self.ajustar()

    def cargar_stats(self):
        try:
            self.stats = json.loads((STATS / "puntos.json").read_text(encoding="utf-8"))
        except Exception:
            self.stats = {}

    # --- vista ---
    def a_pantalla(self, p):
        w, h = self.cv.winfo_width(), self.cv.winfo_height()
        return (w / 2 + (p[0] - self.off[0]) * self.zoom, h / 2 + (p[1] - self.off[1]) * self.zoom)

    def a_mapa(self, x, y):
        w, h = self.cv.winfo_width(), self.cv.winfo_height()
        return np.array([(x - w / 2) / self.zoom + self.off[0], (y - h / 2) / self.zoom + self.off[1]])

    def ajustar(self):
        if not self.pos:
            self.dibujar()
            return
        P = np.array(self.pos)
        lo, hi = P.min(0), P.max(0)
        self.off = (lo + hi) / 2
        w, h = max(self.cv.winfo_width(), 200), max(self.cv.winfo_height(), 200)
        self.zoom = 0.85 * min(w / max(hi[0] - lo[0], 1), h / max(hi[1] - lo[1], 1))
        self.dibujar()

    def rueda(self, ev, delta=None):
        d = delta if delta is not None else ev.delta
        f = 1.15 if d > 0 else 1 / 1.15
        antes = self.a_mapa(ev.x, ev.y)
        self.zoom = min(60, max(0.5, self.zoom * f))
        despues = self.a_mapa(ev.x, ev.y)
        self.off += antes - despues
        self.dibujar()

    def agarrar(self, ev):
        self._agarre = (ev.x, ev.y, self.off.copy(), False)

    def arrastrar(self, ev):
        if self._agarre:
            x0, y0, off0, _ = self._agarre
            if abs(ev.x - x0) + abs(ev.y - y0) > 3:
                self._agarre = (x0, y0, off0, True)
                self.off = off0 - np.array([ev.x - x0, ev.y - y0]) / self.zoom
                self.dibujar()

    def soltar_clic(self, ev):
        movido = self._agarre and self._agarre[3]
        self._agarre = None
        if not movido:
            k = self.punto_en(ev.x, ev.y)
            self.sel = k
            self.mostrar(k)
            self.dibujar()

    def mover(self, ev):
        if self.sel is None:
            k = self.punto_en(ev.x, ev.y)
            if k is not None:
                self.mostrar(k)

    def punto_en(self, x, y):
        mejor, km = 12, None
        for k, p in enumerate(self.pos):
            sx, sy = self.a_pantalla(p)
            d = math.hypot(sx - x, sy - y)
            if d < mejor:
                mejor, km = d, k
        return km

    def mostrar(self, k):
        self.det.delete("1.0", "end")
        if k is None:
            self.det.insert("end", "Pasa el mouse o haz clic\nen un punto para ver\nsus datos.")
            return
        inf = self.info[k]
        sp = self.stats.get(inf["img"], {})
        lin = [f"Punto {k}  ({inf['img']})", "PELEA" if inf["pelear"] else "paso", ""]
        vis = sp.get("visitas", 0)
        if vis:
            lin.append(f"visitas        {vis}")
            if sp.get("segundos"):
                lin.append(f"seg. por visita {sp['segundos'] / vis:.1f}")
            if "extra" in sp:
                lin.append(f"mobs extra/vis {sp['extra'] / vis:.2f}")
        for clave, txt in (("soltar_px", "suelta Shift a"), ("frenada_extra_px", "frenada extra"),
                           ("dist_ini_med", "dist. de llegada"), ("via", "paso libre"),
                           ("via_fallos", "fallos del paso"), ("atascos", "atascos")):
            if sp.get(clave) is not None:
                lin.append(f"{txt:<15}{sp[clave]}")
        self.det.insert("end", "\n".join(lin))

    def cambiar_tipo(self):
        """Convierte el punto seleccionado en punto de pelea o de paso (se guarda en ruta.json)."""
        k = self.sel
        if k is None:
            self.app.log("   (haz clic en un punto del mapa primero)")
            return
        archivo = B.carpeta_ruta(self.app.cfg) / "ruta.json"
        try:
            puntos = json.loads(archivo.read_text(encoding="utf-8"))
            puntos[k]["pelear"] = not puntos[k].get("pelear", False)
            archivo.write_text(json.dumps(puntos, indent=2), encoding="utf-8")
        except Exception as e:
            self.app.log(f">> No pude cambiar el punto: {e}")
            return
        self.info[k]["pelear"] = puntos[k]["pelear"]
        self.app.log(f"   Punto {k} ahora es de {'PELEA' if puntos[k]['pelear'] else 'paso'} "
                     "(se aplica la próxima vez que arranque el bot: F9 y luego F8).")
        self.mostrar(k)
        self.dibujar()

    def olvidar_punto(self):
        """Borra lo aprendido de un punto (paso libre, dónde suelta Shift, frenada...)."""
        k = self.sel
        if k is None:
            self.app.log("   (haz clic en un punto del mapa primero)")
            return
        img = self.info[k]["img"]
        b = self.app.bot
        hechos = False
        if b is not None and getattr(b, "puntos_stats", None) is not None and img in b.puntos_stats:
            b.puntos_stats.pop(img, None)  # el bot en marcha guarda sus datos: hay que borrarlos ahí
            hechos = True
        try:
            datos = json.loads((STATS / "puntos.json").read_text(encoding="utf-8"))
            if img in datos:
                datos.pop(img)
                (STATS / "puntos.json").write_text(json.dumps(datos, indent=1), encoding="utf-8")
                hechos = True
        except Exception:
            pass
        self.app.log(f"   Punto {k}: {'olvidé lo aprendido' if hechos else 'no tenía nada aprendido'}.")
        self.cargar_stats()
        self.mostrar(k)
        self.dibujar()

    def dibujar(self):
        cv = self.cv
        cv.delete("all")
        w, h = cv.winfo_width(), cv.winfo_height()
        # cuadrícula suave
        paso = 20 * self.zoom
        while paso < 40:
            paso *= 2
        x0 = (w / 2 - self.off[0] * self.zoom) % paso
        y0 = (h / 2 - self.off[1] * self.zoom) % paso
        for x in np.arange(x0, w, paso):
            cv.create_line(x, 0, x, h, fill="#141824")
        for y in np.arange(y0, h, paso):
            cv.create_line(0, y, w, y, fill="#141824")
        if not self.pos:
            cv.create_text(w / 2, h / 2, text="sin ruta", fill=TENUE, font=("Segoe UI", 14))
            return
        pts = [self.a_pantalla(p) for p in self.pos]
        # ruta (cerrada)
        cad = [c for p in pts + [pts[0]] for c in p]
        cv.create_line(*cad, fill="#2d3550", width=max(3, self.zoom * 1.2), capstyle="round", joinstyle="round")
        cv.create_line(*cad, fill="#4a5a8c", width=max(1, self.zoom * 0.35), dash=(4, 4))
        # pasos libres aprendidos
        for k, inf in enumerate(self.info):
            via = self.stats.get(inf["img"], {}).get("via")
            if via:
                vx, vy = self.a_pantalla((self.pos[k][0] + via[0], self.pos[k][1] + via[1]))
                cv.create_line(*pts[k], vx, vy, fill="#3a7d6b", dash=(2, 3))
                cv.create_polygon(vx, vy - 5, vx + 5, vy, vx, vy + 5, vx - 5, vy, fill=VERDE, outline="")
        # rastro del personaje
        if len(self.rastro) > 1:
            cad = [c for p in self.rastro for c in self.a_pantalla(p)]
            cv.create_line(*cad, fill="#1f6f8b", width=2, smooth=True)
        objetivo = self.app.punto_objetivo()
        for k, (x, y) in enumerate(pts):
            inf = self.info[k]
            if inf["pelear"]:
                r = max(5, self.zoom * 1.6)
                color = ROJO
                if k == objetivo:
                    cv.create_oval(x - r - 6, y - r - 6, x + r + 6, y + r + 6, outline=NARANJA, width=2)
                cv.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="#ffd0d9", width=1)
                cv.create_text(x, y - r - 9, text=str(k), fill="#ffb3c1", font=("Segoe UI", 9, "bold"))
            else:
                r = max(2.5, self.zoom * 0.7)
                if k == objetivo:
                    cv.create_oval(x - r - 5, y - r - 5, x + r + 5, y + r + 5, outline=NARANJA, width=2)
                cv.create_oval(x - r, y - r, x + r, y + r, fill="#8892b0", outline="")
            if k == self.sel:
                cv.create_oval(x - 14, y - 14, x + 14, y + 14, outline=ACENTO, width=2)
        # inicio
        sx, sy = pts[0]
        cv.create_text(sx, sy + 16, text="INICIO", fill=VERDE, font=("Segoe UI", 8, "bold"))
        # personaje
        yo = self.app.posicion_personaje(self.pos)
        if yo is not None:
            px, py = self.a_pantalla(yo)
            rumbo = self.app.rumbo_personaje()
            if rumbo is not None:
                a = math.radians(rumbo)
                cv.create_arc(px - 34, py - 34, px + 34, py + 34, start=-rumbo - 35, extent=70,
                              fill="#16324a", outline="")
                tip = (px + 16 * math.cos(a), py + 16 * math.sin(a))
                izq = (px + 9 * math.cos(a + 2.5), py + 9 * math.sin(a + 2.5))
                der = (px + 9 * math.cos(a - 2.5), py + 9 * math.sin(a - 2.5))
                cv.create_polygon(*tip, *izq, *der, fill=CIAN, outline="white")
            else:
                cv.create_oval(px - 7, py - 7, px + 7, py + 7, fill=CIAN, outline="white", width=2)
        # leyenda
        ly = h - 18
        for color, txt in ((ROJO, "pelea"), ("#8892b0", "paso"), (VERDE, "paso libre"), (CIAN, "personaje"),
                           (NARANJA, "objetivo")):
            cv.create_oval(14, ly - 5, 24, ly + 5, fill=color, outline="")
            cv.create_text(30, ly, text=txt, fill=TENUE, anchor="w", font=("Segoe UI", 9))
            ly -= 18

    def tic(self):
        yo = self.app.posicion_personaje(self.pos)
        if yo is not None:
            if not self.rastro or math.hypot(yo[0] - self.rastro[-1][0], yo[1] - self.rastro[-1][1]) > 0.8:
                self.rastro.append(yo)
                self.rastro = self.rastro[-400:]
            if self.seguir.get():
                self.off = np.array(yo, float)
        self.dibujar()


# ---------- habilidades ----------

class Habilidades(ctk.CTkScrollableFrame):
    def __init__(self, padre, app):
        super().__init__(padre, fg_color=PANEL)
        self.app = app
        self.construir()

    def construir(self):
        for w in self.winfo_children():
            w.destroy()
        cfg = self.app.cfg
        # rotación
        t = tarjeta(self, "Rotación en cada punto de pelea",
                    "Las habilidades se usan en este orden cada vez que llega a un punto de pelea "
                    "(y en cada golpe extra). 'Mantener' = cuánto tiempo deja pulsada la tecla; "
                    "'Espera' = pausa después, antes de la siguiente.")
        t.pack(fill="x", padx=10, pady=8)
        self.filas = []
        for i, paso in enumerate(cfg["rotacion"]):
            self.fila_paso(t, i, paso)
        b = ctk.CTkFrame(t, fg_color="transparent")
        b.pack(fill="x", padx=14, pady=(4, 12))
        ctk.CTkButton(b, text="+ Agregar habilidad", command=self.agregar_paso).pack(side="left")

        # temporizados
        t2 = tarjeta(self, "Buffs y comida (cada X minutos)",
                     "Teclas que el bot pulsa solas cada tantos minutos (comida, elixires, buffs).")
        t2.pack(fill="x", padx=10, pady=8)
        for i, tm in enumerate(cfg.get("temporizados", [])):
            self.fila_temporizado(t2, i, tm)
        ctk.CTkButton(t2, text="+ Agregar buff", command=self.agregar_temporizado).pack(anchor="w", padx=14, pady=(4, 12))

        # teclas generales
        t3 = tarjeta(self, "Teclas generales")
        t3.pack(fill="x", padx=10, pady=8)
        nav = cfg["navegacion"]
        self.fila_tecla(t3, "Caminar", nav.get("tecla_avanzar", "w"), lambda v: nav.__setitem__("tecla_avanzar", v))
        if nav.get("correr"):
            self.fila_tecla(t3, "Correr / zancada (con caminar)", nav["correr"]["tecla"],
                            lambda v: nav["correr"].__setitem__("tecla", v))
        self.fila_tecla(t3, "Poción de vida", cfg.get("tecla_pocion", "1"), lambda v: cfg.__setitem__("tecla_pocion", v))
        self.fila_tecla(t3, "Iniciar / pausar (F1-F12)", cfg["tecla_iniciar"],
                        lambda v: cfg.__setitem__("tecla_iniciar", v), solo_f=True)
        self.fila_tecla(t3, "Detener (F1-F12)", cfg["tecla_salir"],
                        lambda v: cfg.__setitem__("tecla_salir", v), solo_f=True)
        f = ctk.CTkFrame(t3, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(2, 12))
        ctk.CTkLabel(f, text="Tomar poción con vida por debajo de", width=260, anchor="w").pack(side="left")
        e = ctk.CTkEntry(f, width=70)
        e.insert(0, str(int(round(cfg.get("hp_pocion", 0.55) * 100))))
        e.pack(side="left")
        ctk.CTkLabel(f, text="%").pack(side="left", padx=4)
        e.bind("<FocusOut>", lambda ev: self._pct(e, "hp_pocion"))

        # clics izquierdos
        ci = cfg["combate"].get("click_izquierdo")
        t4 = tarjeta(self, "Clics izquierdos", "Cada tantos puntos de pelea da unos clics izquierdos antes de la rotación.")
        t4.pack(fill="x", padx=10, pady=8)
        sw = ctk.CTkSwitch(t4, text="Activado")
        sw.pack(anchor="w", padx=14, pady=4)
        if ci:
            sw.select()
        self._ci_guardado = ci or {"cada_n_puntos": [3, 3], "clics": [2, 2], "mantener": 0.1, "espera": 0.6}

        def cambiar_ci():
            if sw.get():
                cfg["combate"]["click_izquierdo"] = self._ci_guardado
            else:
                cfg["combate"].pop("click_izquierdo", None)
        sw.configure(command=cambiar_ci)
        for clave, txt in (("cada_n_puntos", "Cada cuántos puntos [mín, máx]"), ("clics", "Cuántos clics [mín, máx]"),
                           ("mantener", "Mantener (s)"), ("espera", "Espera entre clics (s)")):
            self.fila_valor(t4, txt, self._ci_guardado, clave)
        ctk.CTkLabel(t4, text="").pack(pady=2)

        # micro-pausa
        mp = cfg["combate"]["micro_pausa"]
        t5 = tarjeta(self, "Micro-pausa", "Cada tantos golpes se detiene un momento (mientras mira alrededor).")
        t5.pack(fill="x", padx=10, pady=8)
        self.fila_valor(t5, "Cada cuántos golpes [mín, máx]", mp, "cada_n_casts")
        self.fila_valor(t5, "Duración en segundos [mín, máx]", mp, "segundos")
        self.fila_valor(t5, "Giro al mirar alrededor (°, 0 = no mira)", mp, "mirar_alrededor_giro")
        ctk.CTkLabel(t5, text="").pack(pady=2)

        g = ctk.CTkFrame(self, fg_color="transparent")
        g.pack(fill="x", padx=10, pady=(4, 16))
        ctk.CTkButton(g, text="💾 Guardar en config.json", fg_color=VERDE, text_color="#08130e",
                      hover_color="#2fb07a", command=self.app.guardar_config).pack(side="left")
        ctk.CTkLabel(g, text="Los cambios se aplican al momento (también con el bot andando).",
                     text_color=TENUE).pack(side="left", padx=10)

    def _pct(self, e, clave):
        try:
            self.app.cfg[clave] = max(0.05, min(0.95, numero(e.get()) / 100))
        except Exception:
            pass

    def fila_valor(self, padre, txt, d, clave):
        f = ctk.CTkFrame(padre, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=2)
        ctk.CTkLabel(f, text=txt, width=260, anchor="w").pack(side="left")
        e = ctk.CTkEntry(f, width=120)
        v = d.get(clave)
        e.insert(0, ", ".join(str(x) for x in v) if isinstance(v, list) else str(v))
        e.pack(side="left")

        def guardar(ev=None):
            try:
                if isinstance(d.get(clave), list):
                    d[clave] = [numero(x) for x in e.get().split(",") if x.strip()]
                else:
                    d[clave] = numero(e.get())
                e.configure(border_color=BORDE)
            except Exception:
                e.configure(border_color=ROJO)
        e.bind("<FocusOut>", guardar)
        e.bind("<Return>", guardar)

    def fila_tecla(self, padre, txt, valor, poner, solo_f=False):
        f = ctk.CTkFrame(padre, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=3)
        ctk.CTkLabel(f, text=txt, width=260, anchor="w").pack(side="left")
        lab = ctk.CTkLabel(f, text=texto_teclas([valor]), width=110, fg_color=PANEL, corner_radius=6,
                           font=ctk.CTkFont(weight="bold"))
        lab.pack(side="left")

        def listo(res):
            t = res[0]
            if solo_f and t not in B.VK_F:
                self.app.log(f"   ({txt}: tiene que ser una tecla F1-F12)")
                return
            poner(t)
            lab.configure(text=texto_teclas([t]))
        ctk.CTkButton(f, text="🎹 Cambiar", width=100, fg_color=PANEL,
                      command=lambda: GrabarTeclas(self, listo, solo_una=True)).pack(side="left", padx=8)

    def fila_paso(self, padre, i, paso):
        f = ctk.CTkFrame(padre, fg_color=PANEL, corner_radius=10)
        f.pack(fill="x", padx=14, pady=4)
        l1 = ctk.CTkFrame(f, fg_color="transparent")
        l1.pack(fill="x", padx=8, pady=(8, 2))
        ctk.CTkLabel(l1, text=f"{i + 1}", width=26, font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=ACENTO).pack(side="left", padx=(0, 4))
        nom = ctk.CTkEntry(l1, width=180)
        nom.insert(0, paso.get("nombre", ""))
        nom.pack(side="left", padx=4)
        nom.bind("<FocusOut>", lambda e: paso.__setitem__("nombre", nom.get()))
        lab = ctk.CTkLabel(l1, text=texto_teclas(paso["teclas"]), width=140, fg_color=PANEL2, corner_radius=6,
                           font=ctk.CTkFont(weight="bold"))
        lab.pack(side="left", padx=6)

        def listo(res):
            paso["teclas"] = res
            lab.configure(text=texto_teclas(res))
        ctk.CTkButton(l1, text="🎹 Grabar teclas", width=120, command=lambda: GrabarTeclas(self, listo)).pack(side="left", padx=4)
        l2 = ctk.CTkFrame(f, fg_color="transparent")
        l2.pack(fill="x", padx=8, pady=(2, 8))
        ctk.CTkLabel(l2, text="", width=30).pack(side="left")
        for clave, txt in (("mantener", "mantener (s)"), ("espera", "espera (s)")):
            ctk.CTkLabel(l2, text=txt, text_color=TENUE).pack(side="left", padx=(4, 4))
            e = ctk.CTkEntry(l2, width=60)
            e.insert(0, str(paso.get(clave, 0.1)))
            e.pack(side="left", padx=(0, 8))

            def guardar(ev=None, e=e, clave=clave):
                try:
                    paso[clave] = numero(e.get())
                    e.configure(border_color=BORDE)
                except Exception:
                    e.configure(border_color=ROJO)
            e.bind("<FocusOut>", guardar)
            e.bind("<Return>", guardar)
        rot = self.app.cfg["rotacion"]
        ctk.CTkButton(l2, text="✕", width=32, fg_color="#3a1f28", hover_color=ROJO,
                      command=lambda: self.quitar(rot, i)).pack(side="right", padx=2)
        ctk.CTkButton(l2, text="↓", width=32, fg_color=PANEL2, command=lambda: self.mover_paso(i, 1)).pack(side="right", padx=2)
        ctk.CTkButton(l2, text="↑", width=32, fg_color=PANEL2, command=lambda: self.mover_paso(i, -1)).pack(side="right", padx=2)
        ctk.CTkButton(l2, text="▶ Probar", width=80, fg_color=PANEL2,
                      command=lambda: self.app.probar_paso(paso)).pack(side="right", padx=6)

    def fila_temporizado(self, padre, i, tm):
        f = ctk.CTkFrame(padre, fg_color=PANEL, corner_radius=10)
        f.pack(fill="x", padx=14, pady=4)
        nom = ctk.CTkEntry(f, width=170)
        nom.insert(0, tm.get("nombre", ""))
        nom.pack(side="left", padx=8, pady=8)
        nom.bind("<FocusOut>", lambda e: tm.__setitem__("nombre", nom.get()))
        lab = ctk.CTkLabel(f, text=texto_teclas([tm["tecla"]]), width=90, fg_color=PANEL2, corner_radius=6,
                           font=ctk.CTkFont(weight="bold"))
        lab.pack(side="left", padx=4)

        def listo(res):
            tm["tecla"] = res[0]
            lab.configure(text=texto_teclas(res))
        ctk.CTkButton(f, text="🎹 Grabar", width=80, command=lambda: GrabarTeclas(self, listo, solo_una=True)).pack(side="left", padx=4)
        ctk.CTkLabel(f, text="cada (min)", text_color=TENUE).pack(side="left", padx=(8, 2))
        e = ctk.CTkEntry(f, width=60)
        e.insert(0, str(tm.get("cada_min", 30)))
        e.pack(side="left")

        def guardar(ev=None):
            try:
                tm["cada_min"] = numero(e.get())
            except Exception:
                pass
        e.bind("<FocusOut>", guardar)
        lista = self.app.cfg["temporizados"]
        ctk.CTkButton(f, text="✕", width=30, fg_color="#3a1f28", hover_color=ROJO,
                      command=lambda: self.quitar(lista, i)).pack(side="right", padx=8)

    def agregar_paso(self):
        self.app.cfg["rotacion"].append({"nombre": "Nueva habilidad", "teclas": ["rmb"], "mantener": 0.1, "espera": 0.3})
        self.construir()

    def agregar_temporizado(self):
        self.app.cfg.setdefault("temporizados", []).append({"nombre": "Comida", "tecla": "5", "cada_min": 30})
        self.app.ajustar_temporizados()
        self.construir()

    def quitar(self, lista, i):
        if lista is self.app.cfg["rotacion"] and len(lista) <= 1:
            self.app.log("   (la rotación necesita al menos una habilidad)")
            return
        lista.pop(i)
        self.app.ajustar_temporizados()
        self.construir()

    def mover_paso(self, i, d):
        rot = self.app.cfg["rotacion"]
        j = i + d
        if 0 <= j < len(rot):
            rot[i], rot[j] = rot[j], rot[i]
            self.construir()


# ---------- calibrar ----------

OBJETIVOS = {"barra": "Barra de vida", "minimapa": "Minimapa", "objetos": "Contador de objetos"}


class Calibrar(ctk.CTkScrollableFrame):
    def __init__(self, padre, app):
        super().__init__(padre, fg_color=PANEL)
        self.app = app
        self.lecturas = []
        self.vivo = None
        self.after(500, self.vigilar_f7)
        self._img_mm = self._img_hp = None

        t = tarjeta(self, "Primeros pasos", "Lo que falta para que el bot pueda trabajar. Hazlo en orden; "
                                            "el último es opcional.")
        t.pack(fill="x", padx=10, pady=8)
        self.lab_pasos = ctk.CTkLabel(t, text="", justify="left", anchor="w",
                                      font=ctk.CTkFont(family="Consolas", size=13))
        self.lab_pasos.pack(anchor="w", padx=14, pady=(0, 12))
        self.after(800, self.tic_pasos)

        t = tarjeta(self, "1 · Posiciones en pantalla (F7 y F6)",
                    "Elige qué vas a marcar. En el juego: F7 en la esquina superior izquierda, F7 en la inferior "
                    "derecha y F6 para guardar (suena un pitido en cada paso; si te equivocas, vuelve a pulsar F7 "
                    "y empieza de nuevo). Al guardar pasa sola a lo siguiente. La barra de vida: F7 en su punta "
                    "izquierda y F7 en la derecha, con la vida LLENA; el número de vida (3716 / 3716) lo busca solo.")
        t.pack(fill="x", padx=10, pady=8)
        self.objetivo = ctk.StringVar(value="")
        self.seg_obj = ctk.CTkSegmentedButton(t, values=list(OBJETIVOS.values()),
                                              command=lambda v: self.elegir(
                                                  next(k for k, n in OBJETIVOS.items() if n == v)))
        self.seg_obj.pack(fill="x", padx=14, pady=4)
        self.txt_lect = ctk.CTkLabel(t, text="", justify="left", anchor="w",
                                     font=ctk.CTkFont(family="Consolas", size=13))
        self.txt_lect.pack(fill="x", padx=14, pady=4)
        f = ctk.CTkFrame(t, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(2, 12))
        ctk.CTkButton(f, text="✔ Guardar (F6)", width=140, command=self.confirmar).pack(side="left")
        ctk.CTkButton(f, text="Empezar de nuevo", width=140, fg_color=PANEL,
                      command=self.borrar_lecturas).pack(side="left", padx=10)
        self.bt_borrar = boton_borrar(f, "", self.borrar_objetivo)
        self.bt_borrar.pack(side="right")
        self.elegir(self.siguiente_objetivo())

        t = tarjeta(self, "2 · Probar lo que ve", "Vista en vivo del minimapa (con los mobs detectados y el cono) "
                                                 "y del número de vida.")
        t.pack(fill="x", padx=10, pady=8)
        self.sw_vivo = ctk.CTkSwitch(t, text="Vista en vivo", command=self.toggle_vivo)
        self.sw_vivo.pack(anchor="w", padx=14, pady=4)
        f = ctk.CTkFrame(t, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(2, 12))
        self.lab_mm = ctk.CTkLabel(f, text="", width=269, height=234, fg_color="#0b0d13", corner_radius=8)
        self.lab_mm.pack(side="left")
        d = ctk.CTkFrame(f, fg_color="transparent")
        d.pack(side="left", fill="both", padx=14)
        self.lab_hp = ctk.CTkLabel(d, text="", width=270, height=40, fg_color="#0b0d13", corner_radius=8)
        self.lab_hp.pack(anchor="w")
        self.txt_vivo = ctk.CTkLabel(d, text="", justify="left", font=ctk.CTkFont(family="Consolas", size=13))
        self.txt_vivo.pack(anchor="w", pady=8)

        for titulo, sub, texto, fn in (
                ("3 · Calibrar el giro de la cámara",
                 "Terreno abierto y plano, cámara libre. Pulsa el botón, ve al juego y pulsa F8: el personaje "
                 "gira y camina un poco. Se guarda solo en config.json. Pulsar el botón otra vez la cancela.", "Calibrar giro", B.calibrar_giro),
                ("4 · Grabar la ruta",
                 "Ve al inicio de tu ruta. F6 = primer punto (después se guardan solos cada pocos metros), "
                 "F5 = punto de PELEA, F9 = terminar y guardar (cerca del inicio). Reemplaza la ruta actual "
                 "(la anterior queda en ruta_original.json la primera vez). Si te equivocas grabando, pulsa "
                 "'Grabar ruta' otra vez para cancelarla sin guardar y empezar de nuevo.", "Grabar ruta", B.grabar)):
            t = tarjeta(self, titulo, sub)
            t.pack(fill="x", padx=10, pady=8)
            f = ctk.CTkFrame(t, fg_color="transparent")
            f.pack(fill="x", padx=14, pady=(4, 12))
            ctk.CTkButton(f, text=texto, command=lambda fn=fn: self.app.tarea(fn)).pack(side="left")
            if fn is B.calibrar_giro:
                boton_borrar(f, "🗑 Borrar giro", self.borrar_giro).pack(side="right")
            else:
                boton_borrar(f, "🗑 Borrar ruta", self.borrar_ruta).pack(side="right")

        t = tarjeta(self, "5 · Contador de objetos (opcional)",
                    "El número que sale en el objeto que sueltan los mobs (p. ej. en la barra rápida). Pulsa "
                    "'Marcar con F7 y F6' y en el juego: F7 arriba a la izquierda del número (puede incluir el "
                    "icono), F7 abajo a la derecha y F6. La interfaz muestra cuántos llevas, cuántos ganaste "
                    "y cuántos por hora. Necesita el OCR: pip install rapidocr_onnxruntime.")
        t.pack(fill="x", padx=10, pady=8)
        oc = self.app.cfg.setdefault("objetos", {"activar": False, "x": 0, "y": 0, "ancho": 0, "alto": 0,
                                                 "cada_seg": 5, "max_salto": 500})
        f = ctk.CTkFrame(t, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=4)
        self.sw_obj = ctk.CTkSwitch(f, text="Contar objetos",
                                    command=lambda: oc.__setitem__("activar", bool(self.sw_obj.get())))
        if oc.get("activar"):
            self.sw_obj.select()
        self.sw_obj.pack(side="left")
        ctk.CTkButton(f, text="Marcar con F7 y F6 (paso 1)",
                      command=lambda: (self.elegir("objetos"), self._parent_canvas.yview_moveto(0))
                      ).pack(side="left", padx=10)
        ctk.CTkButton(f, text="Probar lectura", fg_color=PANEL, command=self.probar_objetos).pack(side="left")
        boton_borrar(f, "🗑 Borrar contador", lambda: self.borrar_objetivo("objetos")).pack(side="right")
        f = ctk.CTkFrame(t, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(4, 12))
        self.lab_obj = ctk.CTkLabel(f, text="", width=120, height=90, fg_color="#0b0d13", corner_radius=8)
        self.lab_obj.pack(side="left")
        self.txt_obj = ctk.CTkLabel(f, text="(sin probar)", justify="left", font=ctk.CTkFont(family="Consolas", size=13))
        self.txt_obj.pack(side="left", padx=12)

    def tic_pasos(self):
        if not self.winfo_exists():
            return
        c = self.app.cfg
        ruta_ok = (B.carpeta_ruta(c) / "ruta.json").exists()
        pasos = [
            ("Barra de vida marcada (paso 1)" if (c.get("vida_numero") or {}).get("ancho", 0) > 0
             or c.get("barra_hp", {}).get("ancho", 0) <= 0 else
             "Barra de vida marcada (sin su número: vuelve a marcarla por las esquinas)",
             c.get("barra_hp", {}).get("ancho", 0) > 0, False),
            ("Minimapa marcado (paso 1)", c.get("minimapa", {}).get("ancho", 0) > 0, False),
            ("Giro de la cámara calibrado (paso 3)", c.get("grados_por_px") is not None, False),
            ("Ruta grabada (paso 4)", ruta_ok, False),
            ("Habilidades configuradas (pestaña Habilidades)", bool(c.get("rotacion")), False),
            ("Contador de objetos (paso 5, opcional)", (c.get("objetos") or {}).get("ancho", 0) > 0, True),
        ]
        lineas = [f"{'✓' if ok else ('·' if opc else '✗')}  {txt}" for txt, ok, opc in pasos]
        listo = all(ok for _, ok, opc in pasos if not opc)
        lineas.append("")
        lineas.append("Todo listo: F8 en el juego para empezar." if listo else
                      "Completa lo marcado con ✗ y guarda con 💾 (Habilidades o Ajustes).")
        self.lab_pasos.configure(text="\n".join(lineas), text_color=VERDE if listo else TEXTO)
        self.after(2000, self.tic_pasos)

    # --- F7 / F6 ---
    # Se miran las teclas con GetAsyncKeyState (como F8/F9 del bot): los "hotkeys" del módulo
    # keyboard a veces no llegan con el juego al frente.
    def vigilar_f7(self):
        if not self.winfo_exists():
            return
        for tecla, fn in (("f7", self.leer_f7), ("f6", self.confirmar)):
            try:
                pulsada = sys.platform == "win32" and B.tecla_pulsada(tecla)
            except Exception:
                pulsada = False
            if pulsada and not getattr(self, "_antes_" + tecla, False) and not self.ocupado():
                fn()
            setattr(self, "_antes_" + tecla, pulsada)
        self.after(40, self.vigilar_f7)

    def ocupado(self):
        """Mientras se graba la ruta o se calibra el giro, F6/F7 son de esa tarea."""
        h = getattr(self.app, "tarea_hilo", None)
        return h is not None and h.is_alive()

    @staticmethod
    def pitido(tipo):
        """Aviso sonoro (el usuario está mirando el juego, no la interfaz)."""
        if sys.platform != "win32":
            return
        notas = {"esquina": [(1200, 90)], "listo": [(1000, 90), (1500, 140)], "error": [(300, 350)]}[tipo]

        def sonar():
            try:
                import winsound
                for f, d in notas:
                    winsound.Beep(f, d)
            except Exception:
                pass
        threading.Thread(target=sonar, daemon=True).start()

    def siguiente_objetivo(self):
        c = self.app.cfg
        if c.get("barra_hp", {}).get("ancho", 0) <= 0:
            return "barra"
        if (c.get("minimapa") or {}).get("ancho", 0) <= 0:
            return "minimapa"
        return "barra"

    def elegir(self, clave):
        self.objetivo.set(clave)
        self.seg_obj.set(OBJETIVOS[clave])
        if hasattr(self, "bt_borrar"):
            self.bt_borrar.configure(text=f"🗑 Borrar {OBJETIVOS[clave].lower()}")
        self.lecturas = []
        self.pintar_lecturas()

    def leer_f7(self):
        try:
            x, y = B.posicion_cursor()
            px = np.asarray(self.app.sct().grab({"left": x, "top": y, "width": 1, "height": 1}))[0, 0]
            rgb = [int(px[2]), int(px[1]), int(px[0])]
        except Exception as e:
            self.app.log(f"   (no pude leer: {e})")
            self.pitido("error")
            return
        if len(self.lecturas) >= 2:  # una tercera F7 empieza el recuadro de nuevo
            self.lecturas = []
        self.lecturas.append((x, y, rgb))
        n = len(self.lecturas)
        self.app.log(f"   F7 {OBJETIVOS[self.objetivo.get()]} esquina {n}/2: x={x} y={y}"
                     + ("  → F6 para guardar" if n == 2 else ""))
        self.pitido("esquina")
        self.pintar_lecturas()

    def pintar_lecturas(self):
        nombre = OBJETIVOS[self.objetivo.get()]
        lin = [f"Marcando: {nombre}"]
        esquinas = ("esquina superior izquierda", "esquina inferior derecha")
        for k in range(2):
            if k < len(self.lecturas):
                x, y, _ = self.lecturas[k]
                lin.append(f"  ✓ {esquinas[k]}: x={x} y={y}")
            else:
                lin.append(f"  · {esquinas[k]}: pulsa F7" if k == len(self.lecturas) else f"  · {esquinas[k]}")
        lin.append("  → pulsa F6 para guardar" if len(self.lecturas) == 2 else "")
        self.txt_lect.configure(text="\n".join(lin), text_color=VERDE if len(self.lecturas) == 2 else TEXTO)

    def borrar_lecturas(self):
        self.lecturas = []
        self.pintar_lecturas()

    def confirmar(self):
        """F6 (o el botón): guarda el recuadro de las 2 esquinas en lo que se está marcando."""
        if len(self.lecturas) < 2:
            self.app.log(f"   (faltan esquinas: pulsa F7 en las 2 esquinas de {OBJETIVOS[self.objetivo.get()]})")
            self.pitido("error")
            return
        (x1, y1, _), (x2, y2, _) = self.lecturas
        caja = (min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
        clave = self.objetivo.get()
        ok = {"barra": self.usar_barra, "minimapa": self.usar_minimapa, "objetos": self.usar_objetos}[clave](caja)
        if not ok:
            self.pitido("error")
            self.lecturas = []
            self.pintar_lecturas()
            return
        self.app._guardar()
        self.pitido("listo")
        # barra → minimapa; minimapa → lo que falte; el contador se queda donde está
        self.elegir("minimapa" if clave == "barra" else
                    self.siguiente_objetivo() if clave == "minimapa" else clave)

    # --- borrar calibraciones ---
    def preguntar(self, texto):
        if self.ocupado():
            self.app.cancelar_tarea()
            return False
        b = self.app.bot
        if b is not None and b.activo and not b.salir:
            self.app.log(">> Detén el bot antes de borrar una calibración.")
            return False
        return messagebox.askyesno("Borrar", texto, parent=self.winfo_toplevel())

    def borrar_objetivo(self, clave=None):
        clave = clave or self.objetivo.get()
        nombre = OBJETIVOS[clave]
        if not self.preguntar(f"¿Borrar la calibración de {nombre.lower()}? Después la vuelves a marcar con F7, F7 y F6."):
            return
        c = self.app.cfg
        if clave == "barra":
            c["barra_hp"] = {"x": 0, "y": 0, "ancho": 0}
            c.setdefault("vida_numero", {"giro": 120, "golpes": 1}).update(
                {"x": 0, "y": 0, "ancho": 0, "alto": 0, "activar": False})
        elif clave == "minimapa":
            c.setdefault("minimapa", {}).update({"x": 0, "y": 0, "ancho": 0, "alto": 0})
        else:
            c.setdefault("objetos", {"cada_seg": 5, "max_salto": 500}).update(
                {"x": 0, "y": 0, "ancho": 0, "alto": 0, "activar": False})
            self.sw_obj.deselect()
        self.app._guardar()
        self.app.log(f"   🗑 Borrada la calibración de {nombre.lower()}.")
        self.elegir(clave)

    def borrar_giro(self):
        if not self.preguntar("¿Borrar la calibración del giro de la cámara? Hay que volver a hacerla antes de usar el bot."):
            return
        self.app.cfg["grados_por_px"] = None
        self.app._guardar()
        self.app.log("   🗑 Borrada la calibración del giro.")

    def borrar_ruta(self):
        if not self.preguntar("¿Borrar la ruta grabada? No se pierde: queda guardada aparte como "
                              "ruta_borrada_(fecha).json, junto con lo aprendido de sus puntos."):
            return
        sello = f"{datetime.datetime.now():%Y%m%d_%H%M%S}"
        movidos = []
        for archivo, nuevo in ((B.carpeta_ruta(self.app.cfg) / "ruta.json", f"ruta_borrada_{sello}.json"),
                               (STATS / "puntos.json", f"puntos_ruta_borrada_{sello}.json")):
            if archivo.exists():
                try:
                    archivo.replace(archivo.with_name(nuevo))
                    movidos.append(nuevo)
                except Exception as e:
                    self.app.log(f">> No pude apartar {archivo.name}: {e}")
        self.app.log("   🗑 Ruta borrada (guardada aparte como " + ", ".join(movidos) + "). Grábala de nuevo."
                     if movidos else "   (no había ruta grabada)")
        self.app.mapa.recalcular()

    def usar_barra(self, caja):
        """Barra de vida marcada por sus esquinas: de esa misma zona salen la barra (fila del medio,
        para el % de vida), su color y el recuadro del número "actual / máximo"."""
        x0, y0, w, h = caja
        if w < 20:
            self.app.log(">> La barra de vida es muy angosta: marca su esquina superior izquierda y la inferior derecha.")
            return False
        c = self.app.cfg
        ym = y0 + h // 2
        c["barra_hp"] = {"x": x0, "y": ym, "ancho": w}
        try:
            px = np.asarray(self.app.sct().grab({"left": x0 + max(4, w // 20), "top": ym, "width": 1, "height": 1}))[0, 0]
            c["color_hp"] = [int(px[2]), int(px[1]), int(px[0])]
        except Exception:
            pass
        vn = c.setdefault("vida_numero", {"giro": 120, "golpes": 1})
        try:
            caja_num, error = buscar_numero_vida(self.app.sct(), x0, ym, w), ""
        except Exception as e:
            caja_num, error = None, f" ({e})"
        if caja_num:
            nx, ny, nw, nh = caja_num
            vn.update({"x": nx, "y": ny, "ancho": nw, "alto": nh, "activar": True})
            extra = f", número de vida en x={nx} y={ny} {nw}x{nh} ✓"
        else:
            vn.update({"ancho": 0, "alto": 0, "activar": False})
            extra = (" — NO encontré el número de vida (3716 / 3716) sobre la barra" + error + ": márcala con la "
                     "vida LLENA y con el número visible")
        self.app.log(f"   ✓ Barra de vida: x={x0} y={ym} ancho={w} color={c.get('color_hp')}{extra}.")
        return True

    def usar_minimapa(self, caja):
        x, y, w, h = caja
        if w < 80 or h < 80:
            self.app.log(f">> El minimapa salió muy chico ({w}x{h}): marca su esquina superior izquierda y la "
                         "inferior derecha.")
            return False
        self.app.cfg["minimapa"].update({"x": x, "y": y, "ancho": w, "alto": h})
        self.app.log(f"   ✓ Minimapa: x={x} y={y} {w}x{h}")
        return True

    def usar_objetos(self, caja):
        x, y, w, h = caja
        if w < 5 or h < 5:
            self.app.log(">> La zona del contador es muy chica: marca la esquina superior izquierda y la inferior derecha.")
            return False
        oc = self.app.cfg.setdefault("objetos", {"cada_seg": 5, "max_salto": 500})
        oc.update({"x": x, "y": y, "ancho": w, "alto": h, "activar": True})
        self.sw_obj.select()
        self.app.log(f"   ✓ Contador de objetos: x={x} y={y} {w}x{h}")
        self.probar_objetos()
        return True

    def probar_objetos(self):
        oc = self.app.cfg.get("objetos") or {}
        if oc.get("ancho", 0) < 5 or oc.get("alto", 0) < 5:
            self.txt_obj.configure(text="Primero marca la zona con F7.")
            return
        self.txt_obj.configure(text="leyendo…")

        def trabajo():
            try:
                bgr = self.app.capturar_region(oc)
                n, conf = objetos.leer_numero(bgr)
                txt = (objetos._error or "no leo ningún número") if n is None else f"leo: {n}\nconfianza: {conf:.0%}"
            except Exception as e:
                bgr, txt = None, f"error: {e}"
            self.app.en_principal(lambda: self._mostrar_obj(bgr, txt))
        threading.Thread(target=trabajo, daemon=True).start()

    def _mostrar_obj(self, bgr, txt):
        if bgr is not None and bgr.size:
            h, w = bgr.shape[:2]
            esc = min(110 / max(w, 1), 85 / max(h, 1), 4)
            self._img_obj = self.app.a_imagen(bgr, (max(1, int(w * esc)), max(1, int(h * esc))))
            self.lab_obj.configure(image=self._img_obj, text="")
        self.txt_obj.configure(text=txt)

    # --- vista en vivo ---
    def toggle_vivo(self):
        if self.sw_vivo.get():
            self.tic_vivo()

    def tic_vivo(self):
        if not self.sw_vivo.get() or not self.winfo_exists():
            return
        cfg = self.app.cfg
        lineas = []
        try:
            sct = self.app.sct()
            m = cfg["minimapa"]
            bgr = np.asarray(sct.grab({"left": m["x"], "top": m["y"], "width": m["ancho"], "height": m["alto"]}))[:, :, :3].copy()
            mobs = V.detectar_mobs(bgr, cfg.get("minimapa_ignorar", []))
            try:
                rumbo, _ = V.rumbo_cono(bgr, cfg.get("minimapa_ignorar", []))
            except Exception:
                rumbo = None
            c = (bgr.shape[1] // 2, bgr.shape[0] // 2)
            for v, n in mobs:
                cv2.circle(bgr, (int(c[0] + v[0]), int(c[1] + v[1])), 5 + n, (80, 255, 120), 1)
            for zx, zy, zw, zh in cfg.get("minimapa_ignorar", []):
                cv2.rectangle(bgr, (zx, zy), (zx + zw, zy + zh), (90, 90, 90), 1)
            lineas.append(f"mobs en el minimapa: {sum(n for _, n in mobs)}")
            lineas.append(f"rumbo de la cámara:  {'?' if rumbo is None else f'{rumbo:.0f}°'}")
            self._img_mm = self.app.a_imagen(bgr, (269, 234))
            self.lab_mm.configure(image=self._img_mm, text="")
        except Exception as e:
            lineas.append(f"minimapa: {e}")
        try:
            vn = cfg.get("vida_numero")
            if not vn or vn.get("ancho", 0) <= 0 or vn.get("alto", 0) <= 0:
                lineas.append("vida: sin número marcado (marca la barra de vida en el paso 1)")
            else:
                hp = np.asarray(sct.grab({"left": vn["x"], "top": vn["y"], "width": vn["ancho"],
                                          "height": vn["alto"]}))[:, :, :3].copy()
                r = hpnum.leer(hp)
                lineas.append("vida: " + ("no leo el número" if r is None else ("LLENA" if r["llena"] else "FALTA VIDA")))
                self._img_hp = self.app.a_imagen(hp, (vn["ancho"] * 2, vn["alto"] * 2))
                self.lab_hp.configure(image=self._img_hp, text="")
        except Exception as e:
            lineas.append(f"vida: {e}")
        self.txt_vivo.configure(text="\n".join(lineas))
        self.after(400, self.tic_vivo)


# ---------- ajustes (todo config.json) ----------

AYUDA = {
    "navegacion.llegada_pelea_px": "A cuántos px del punto de pelea cuenta como llegado.",
    "navegacion.apuntar_parada_px": "A qué distancia del centro intenta parar en los puntos de pelea.",
    "navegacion.anticipo_seg": "Cuánto antes suelta W (caminando) para frenar justo en el punto.",
    "navegacion.anticipo_rapido_seg": "Igual, pero cuando todavía va con el tirón de la zancada.",
    "navegacion.correr.soltar_antes_pelea_px": "A cuántos px suelta Shift antes de un punto de pelea (punto de partida; cada punto lo aprende).",
    "navegacion.correr.aprender_soltar": "Cada punto aprende dónde soltar Shift para llegar sin pasarse.",
    "navegacion.desvios_virtuales": "Usar los pasos libres aprendidos donde se atascaba.",
    "navegacion.max_seg_via": "Si un paso libre tarda más que esto, cuenta como fallo.",
    "navegacion.olvidar_vias": "Puntos cuyo paso libre se borra al arrancar.",
    "navegacion.variacion_pelea_px": "Desvío al azar alrededor del punto de pelea (0 = siempre el mismo sitio).",
    "ojos.activar": "Usar el minimapa para ver mobs y rematar.",
    "ojos.radio_px": "Solo pega a mobs a esta distancia o menos (no persigue).",
    "ojos.giro_busqueda": "Giro para mirar atrás en cada punto (180 = espalda, 0 = no mira).",
    "ojos.max_extra": "Golpes extra máximos por punto.",
    "ojos.acercarse": "Caminar hacia mobs lejanos (apagado = nunca persigue).",
    "vida_numero.activar": "Seguro de vida: si baja, mira alrededor y da 1 golpe.",
    "combate.casts_por_punto": "Probabilidad de 1, 2 o 3 rotaciones por punto (deben sumar 1).",
    "hp_pocion": "Toma poción por debajo de esta fracción de vida (0.55 = 55 %).",
    "max_minutos": "Se detiene solo tras estos minutos (0 = nunca).",
    "remoto.activar": "Panel para ver y controlar el bot desde el celular (botón 📱 Celular). Reinicia la interfaz al cambiarlo.",
    "remoto.clave": "Clave del enlace del celular. Si la cambias, vuelve a escanear el QR.",
    "remoto.ntfy_tema": "Avisos al celular cuando el bot se detiene: instala la app ntfy, suscríbete a un nombre raro (p. ej. bdo-esme-8231) y ponlo aquí.",
}
OCULTAS = {"rotacion", "temporizados"}


class Ajustes(ctk.CTkFrame):
    def __init__(self, padre, app):
        super().__init__(padre, fg_color=PANEL)
        self.app = app
        barra = ctk.CTkFrame(self, fg_color="transparent")
        barra.pack(fill="x", padx=10, pady=8)
        secciones = ["general"] + [k for k, v in app.cfg.items() if isinstance(v, dict) and k not in OCULTAS]
        ctk.CTkLabel(barra, text="Sección", text_color=TENUE).pack(side="left", padx=(4, 8))
        self.sel = ctk.CTkOptionMenu(barra, values=secciones, command=self.mostrar, width=220)
        self.sel.pack(side="left")
        ctk.CTkButton(barra, text="💾 Guardar", width=110, fg_color=VERDE, text_color="#08130e",
                      hover_color="#2fb07a", command=self.app.guardar_config).pack(side="right", padx=(8, 0))
        self.cuerpo = ctk.CTkScrollableFrame(self, fg_color=PANEL)
        self.cuerpo.pack(fill="both", expand=True, padx=6, pady=(0, 8))
        self.sel.set("navegacion" if "navegacion" in secciones else "general")
        self.mostrar(self.sel.get())

    def mostrar(self, sec):
        for w in self.cuerpo.winfo_children():
            w.destroy()
        cfg = self.app.cfg
        if sec == "general":
            d = {k: v for k, v in cfg.items() if not isinstance(v, dict) and k not in OCULTAS}
            self.campos(self.cuerpo, cfg, d.keys(), "")
        else:
            self.campos(self.cuerpo, cfg[sec], list(cfg[sec].keys()), sec + ".")

    def campos(self, padre, d, claves, prefijo, nivel=0):
        for k in claves:
            v = d[k]
            ruta = prefijo + k
            if isinstance(v, dict):
                t = ctk.CTkFrame(padre, fg_color=PANEL2, corner_radius=10)
                t.pack(fill="x", padx=8 + nivel * 12, pady=6)
                ctk.CTkLabel(t, text=k.replace("_", " "), font=ctk.CTkFont(size=14, weight="bold"),
                             text_color=ACENTO).pack(anchor="w", padx=12, pady=(8, 2))
                self.campos(t, v, list(v.keys()), ruta + ".", nivel + 1)
                ctk.CTkLabel(t, text="").pack(pady=1)
                continue
            f = ctk.CTkFrame(padre, fg_color="transparent")
            f.pack(fill="x", padx=12 + nivel * 12, pady=2)
            ctk.CTkLabel(f, text=k.replace("_", " "), width=240, anchor="w").pack(side="left")
            if isinstance(v, bool):
                w = ctk.CTkSwitch(f, text="", command=lambda d=d, k=k, s=None: None)
                if v:
                    w.select()
                w.configure(command=lambda w=w, d=d, k=k: d.__setitem__(k, bool(w.get())))
                w.pack(side="left")
            else:
                w = ctk.CTkEntry(f, width=260)
                w.insert(0, str(v) if isinstance(v, (str, int, float)) else json.dumps(v, ensure_ascii=False))
                w.pack(side="left")

                def guardar(ev=None, w=w, d=d, k=k):
                    viejo = d[k]
                    txt = w.get().strip()
                    try:
                        if viejo == "auto":
                            nuevo = "auto" if txt == "auto" else numero(txt)
                        elif isinstance(viejo, str):
                            nuevo = txt
                        elif isinstance(viejo, (int, float)) and not isinstance(viejo, bool):
                            nuevo = numero(txt) if txt != "auto" else "auto"
                        else:
                            nuevo = json.loads(txt)
                        d[k] = nuevo
                        w.configure(border_color=BORDE)
                    except Exception:
                        w.configure(border_color=ROJO)
                w.bind("<FocusOut>", guardar)
                w.bind("<Return>", guardar)
            if ruta in AYUDA:
                ctk.CTkLabel(padre, text="↳ " + AYUDA[ruta], text_color=TENUE, anchor="w", justify="left",
                             wraplength=480).pack(anchor="w", padx=(252 + nivel * 12, 8), pady=(0, 4))


# ---------- estadísticas ----------

class Estadisticas(ctk.CTkFrame):
    def __init__(self, padre, app):
        super().__init__(padre, fg_color=PANEL)
        self.app = app
        self.res = ctk.CTkFrame(self, fg_color="transparent")
        self.res.pack(fill="x", padx=10, pady=8)
        self.kpis = {}
        for clave, txt in (("ult", "Última vuelta"), ("prom", "Promedio (últimas 5)"), ("mejor", "Mejor de hoy"),
                           ("extra", "Mobs extra / vuelta"), ("vueltas", "Vueltas hoy")):
            k = ctk.CTkFrame(self.res, fg_color=PANEL2, corner_radius=12)
            k.pack(side="left", expand=True, fill="x", padx=4)
            ctk.CTkLabel(k, text=txt, text_color=TENUE).pack(anchor="w", padx=12, pady=(8, 0))
            v = ctk.CTkLabel(k, text="—", font=ctk.CTkFont(size=22, weight="bold"))
            v.pack(anchor="w", padx=12, pady=(0, 8))
            self.kpis[clave] = v
        self.cv = tk.Canvas(self, bg="#0b0d13", highlightthickness=0, height=200)
        self.cv.pack(fill="x", padx=10, pady=4)
        self.tabla = ctk.CTkTextbox(self, fg_color=PANEL2, font=ctk.CTkFont(family="Consolas", size=12))
        self.tabla.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        self.cv.bind("<Configure>", lambda e: self.refrescar())

    def refrescar(self):
        filas = []
        try:
            with open(STATS / "vueltas.csv", encoding="utf-8") as f:
                filas = [r for r in csv.DictReader(f) if r.get("inicio", "").startswith("20")]
        except Exception:
            pass
        hoy = f"{datetime.date.today():%Y-%m-%d}"
        comp = [r for r in filas if r.get("completa") == "si"]
        hoyc = [r for r in comp if r["inicio"].startswith(hoy)]

        def mmss(s):
            s = float(s)
            return f"{int(s // 60)}:{int(s % 60):02d}"
        if comp:
            self.kpis["ult"].configure(text=mmss(comp[-1]["segundos"]))
            ult5 = [float(r["segundos"]) for r in comp[-5:]]
            self.kpis["prom"].configure(text=mmss(sum(ult5) / len(ult5)))
            self.kpis["extra"].configure(text=f"{sum(int(r['extra']) for r in comp[-5:]) / len(comp[-5:]):.0f}")
        if hoyc:
            self.kpis["mejor"].configure(text=mmss(min(float(r["segundos"]) for r in hoyc)))
        self.kpis["vueltas"].configure(text=str(len(hoyc)))
        # gráfico de barras de las últimas 30 vueltas
        cv = self.cv
        cv.delete("all")
        w, h = cv.winfo_width(), cv.winfo_height()
        ult = comp[-30:]
        if ult:
            mx = max(float(r["segundos"]) for r in ult) * 1.1
            bw = (w - 60) / len(ult)
            for k, r in enumerate(ult):
                s = float(r["segundos"])
                x0 = 40 + k * bw
                y0 = h - 24 - (h - 44) * s / mx
                cv.create_rectangle(x0 + 2, y0, x0 + bw - 2, h - 24, fill=ACENTO if k < len(ult) - 1 else VERDE, outline="")
                if bw > 26:
                    cv.create_text(x0 + bw / 2, y0 - 8, text=mmss(s), fill=TENUE, font=("Segoe UI", 8))
            cv.create_text(10, 12, text="tiempo por vuelta (últimas 30)", fill=TENUE, anchor="w", font=("Segoe UI", 9))
        self.tabla.delete("1.0", "end")
        self.tabla.insert("end", f"{'hora':<17}{'vuelta':>7}{'tiempo':>8}{'camina':>8}{'pelea':>8}"
                                 f"{'extra':>7}{'atascos':>8}\n")
        for r in reversed(filas[-60:]):
            self.tabla.insert("end", f"{r['inicio'][5:16]:<17}{r['vuelta']:>7}"
                                     f"{mmss(r['segundos']) + ('' if r['completa'] == 'si' else '*'):>8}"
                                     f"{float(r['caminando']):>8.0f}{float(r['peleando']):>8.0f}"
                                     f"{r['extra']:>7}{r['atascos']:>8}\n")


# ---------- aplicación ----------

class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("BDO Grind Bot")
        self.geometry("1500x900")
        self.minsize(1150, 700)
        self.configure(fg_color=FONDO)
        self.cola = queue.Queue()
        self.cola_ui = queue.Queue()  # trabajos que otros hilos piden hacer en la interfaz (Tk no es multihilo)
        self.salida = Salida(self.cola, sys.__stdout__)
        sys.stdout = self.salida
        sys.stderr = self.salida
        asegurar_config_inicial()
        self.cfg = B.cargar_config(RUTA_CONFIG)
        self.bot = None
        self.hilo = None
        self.tarea_hilo = None
        self.cerrando = False
        self.rearmar_ok = True
        self.esperando_juego = False
        self.t_sesion = datetime.datetime.now()
        self.comandos = queue.Queue()
        self.ultimas = collections.deque(maxlen=80)
        self.resumen = {"vueltas": 0, "promedio": None, "ultima": None}
        self.contador = objetos.Contador(self.cfg, self.capturar_region)
        self.obj_ref_vuelta = None
        self._sct = None
        self.t_vuelta = None

        # barra superior
        top = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=0, height=64)
        top.pack(fill="x")
        ctk.CTkLabel(top, text="⚔  BDO Grind Bot", font=ctk.CTkFont(size=20, weight="bold")).pack(side="left", padx=18)
        self.pill = ctk.CTkLabel(top, text="● Detenido", text_color=TENUE, fg_color=PANEL2, corner_radius=12,
                                 width=150, height=30, font=ctk.CTkFont(weight="bold"))
        self.pill.pack(side="left", padx=6)
        self.btn_ini = ctk.CTkButton(top, text="▶ Iniciar", width=110, fg_color=VERDE, text_color="#08130e",
                                     hover_color="#2fb07a", command=self.iniciar)
        self.btn_ini.pack(side="left", padx=(18, 4), pady=14)
        ctk.CTkButton(top, text="⏸ Pausar", width=100, fg_color=PANEL2, command=self.pausar).pack(side="left", padx=4)
        ctk.CTkButton(top, text="■ Detener", width=100, fg_color="#3a1f28", hover_color=ROJO,
                      command=self.detener).pack(side="left", padx=4)
        ctk.CTkButton(top, text="📱 Celular", width=100, fg_color=PANEL2, command=self.ventana_celular).pack(side="right", padx=(4, 8))
        self.sw_top = ctk.CTkSwitch(top, text="Encima", command=lambda: self.attributes("-topmost", bool(self.sw_top.get())))
        self.sw_top.pack(side="right", padx=16)
        self.chips = {}
        self.chips_txt = {}
        for clave, txt in (("obj", "objetos"), ("prom", "promedio / vuelta"), ("vueltas", "vueltas")):
            c = ctk.CTkFrame(top, fg_color=PANEL2, corner_radius=10)
            c.pack(side="right", padx=4, pady=8)
            lt = ctk.CTkLabel(c, text=txt, text_color=TENUE, font=ctk.CTkFont(size=11))
            lt.pack(padx=12, pady=(3, 0))
            self.chips_txt[clave] = lt
            v = ctk.CTkLabel(c, text="—", font=ctk.CTkFont(size=17, weight="bold"))
            v.pack(padx=12, pady=(0, 3))
            self.chips[clave] = v
        self.lab_info = ctk.CTkLabel(top, text="", font=ctk.CTkFont(family="Consolas", size=14), text_color=TEXTO)
        self.lab_info.pack(side="right", padx=16)

        cuerpo = ctk.CTkFrame(self, fg_color="transparent")
        cuerpo.pack(fill="both", expand=True, padx=10, pady=10)
        cuerpo.grid_columnconfigure(0, weight=3, uniform="col")
        cuerpo.grid_columnconfigure(1, weight=2, uniform="col")
        cuerpo.grid_rowconfigure(0, weight=1)
        self.tabs = ctk.CTkTabview(cuerpo, fg_color=PANEL, segmented_button_selected_color=ACENTO)
        self.tabs.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        for nombre in ("Mapa", "Habilidades", "Calibrar", "Ajustes", "Estadísticas"):
            self.tabs.add(nombre)
        self.mapa = Mapa(self.tabs.tab("Mapa"), self)
        self.mapa.pack(fill="both", expand=True)
        self.hab = Habilidades(self.tabs.tab("Habilidades"), self)
        self.hab.pack(fill="both", expand=True)
        self.cal = Calibrar(self.tabs.tab("Calibrar"), self)
        self.cal.pack(fill="both", expand=True)
        self.aju = Ajustes(self.tabs.tab("Ajustes"), self)
        self.aju.pack(fill="both", expand=True)
        self.est = Estadisticas(self.tabs.tab("Estadísticas"), self)
        self.est.pack(fill="both", expand=True)

        # registro
        der = ctk.CTkFrame(cuerpo, fg_color=PANEL, corner_radius=12)
        der.grid(row=0, column=1, sticky="nsew")
        cab = ctk.CTkFrame(der, fg_color="transparent")
        cab.pack(fill="x", padx=12, pady=(10, 4))
        ctk.CTkLabel(cab, text="Registro", font=ctk.CTkFont(size=15, weight="bold")).pack(side="left")
        ctk.CTkButton(cab, text="Limpiar", width=70, fg_color=PANEL2, command=lambda: self.txt.delete("1.0", "end")).pack(side="right")
        self.sw_auto = ctk.CTkSwitch(cab, text="Auto-scroll")
        self.sw_auto.select()
        self.sw_auto.pack(side="right", padx=8)
        self.filtro = ctk.CTkEntry(cab, placeholder_text="filtrar…", width=120)
        self.filtro.pack(side="right", padx=4)
        self.txt = tk.Text(der, bg="#0b0d13", fg=TEXTO, insertbackground=TEXTO, relief="flat", wrap="word",
                           font=("Consolas", 10), padx=10, pady=8, highlightthickness=0)
        self.txt.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        for tag, color in (("error", ROJO), ("ojos", CIAN), ("pausa", MORADO), ("vida", NARANJA),
                           ("vuelta", VERDE), ("atasco", "#ffd166"), ("tenue", TENUE), ("hora", "#4a5068")):
            self.txt.tag_configure(tag, foreground=color)
        self.txt.tag_configure("vuelta", font=("Consolas", 10, "bold"))

        self.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.after(100, self.tic)
        self.after(1000, self.tic_lento)
        if sys.platform == "win32" and not B.es_admin():
            self.log(">> AVISO: no estás como administrador; el juego probablemente ignorará las teclas.")
        self.log("Interfaz lista. ▶ Iniciar, o F8 en el juego para iniciar/pausar y F9 para detener.")
        self.after(300, self.preparar_bot)
        # panel para el celular
        nueva = not (self.cfg.get("remoto") or {}).get("clave")
        self.url_celular = remoto.iniciar_servidor(self)
        if nueva:
            self._guardar()
        if self.url_celular:
            self.log(f"   📱 Panel para el celular (mismo Wi-Fi): {self.url_celular}")

    # --- utilidades ---
    def sct(self):
        if self._sct is None:
            self._sct = B.NUEVO_MSS()
        return self._sct

    def capturar_region(self, r):
        """Captura una zona de la pantalla (cada hilo con su propio mss)."""
        with B.NUEVO_MSS() as sct:
            return np.asarray(sct.grab({"left": int(r["x"]), "top": int(r["y"]), "width": int(r["ancho"]),
                                        "height": int(r["alto"])}))[:, :, :3].copy()

    def texto_objetos(self):
        c = self.contador
        if not (self.cfg.get("objetos") or {}).get("activar"):
            return None, None
        if c.valor is None:
            return ("—" if not c.error else "OCR?"), "objetos"
        ph = c.por_hora()
        sub = f"objetos +{c.ganado}" + (f" · {ph:.0f}/h" if ph is not None else "")
        return str(c.valor), sub

    def a_imagen(self, bgr, tam):
        from PIL import Image
        img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        return ctk.CTkImage(light_image=img, dark_image=img, size=tam)

    def en_principal(self, fn):
        """Desde cualquier hilo: ejecuta fn en el hilo de la interfaz (en el próximo tic)."""
        self.cola_ui.put(fn)

    def log(self, linea):
        self.salida.write(linea + "\n")  # también a la consola y al .log de estadisticas

    def guardar_config(self):
        self.focus_set()  # dispara FocusOut de los campos que estaban en edición
        self.after(50, self._guardar)

    def _guardar(self):
        try:
            B.guardar_config(RUTA_CONFIG, self.cfg)
            self.log("   ✓ config.json guardado")
            self.rearmar_ok = True
        except Exception as e:
            self.log(f">> No pude guardar config.json: {e}")

    def ajustar_temporizados(self):
        if self.bot is not None:
            n = len(self.cfg.get("temporizados", []))
            self.bot.ultimo_temporizado = {i: self.bot.ultimo_temporizado.get(i, 0.0) for i in range(n)}

    # --- bot ---
    def preparar_bot(self):
        """Deja el bot cargado y en pausa: así F8 (iniciar/pausar) y F9 (detener) funcionan
        desde el juego sin tocar la interfaz, igual que con bot.py."""
        if self.cerrando or (self.tarea_hilo is not None and self.tarea_hilo.is_alive()):
            return False
        if self.hilo is not None and self.hilo.is_alive():
            return True
        try:
            B.validar(self.cfg)
        except (SystemExit, Exception) as e:
            self.log(f">> {e}")
            self.rearmar_ok = False  # no insistir cada segundo: se reintenta al guardar o con ▶
            return False
        self.rearmar_ok = True
        self.bot = None
        listo = threading.Event()
        self.hilo = threading.Thread(target=self._correr, args=(listo,), daemon=True)
        self.hilo.start()
        listo.wait(5)
        return self.bot is not None

    def _correr(self, listo):
        try:
            # el bot se crea en su propio hilo (la captura de pantalla no se comparte entre hilos)
            self.bot = B.Bot(self.cfg)
            self.ajustar_temporizados()
        except Exception as e:
            print(f">> No pude crear el bot: {e}")
            listo.set()
            return
        listo.set()
        try:
            self.bot.correr()
        except SystemExit as e:
            print(f">> {e}")
        except Exception as e:
            import traceback
            print(f">> Error: {e}")
            traceback.print_exc()

    def iniciar(self):
        if self.bot is not None and self.bot.activo and not self.bot.salir:
            return
        if not self.preparar_bot():
            return
        self.esperando_juego = True
        self.log(f"   Cambia a la ventana del juego: arranco en cuanto esté activa "
                 f"(o pulsa {self.cfg['tecla_iniciar'].upper()} allí).")

    def pausar(self):
        self.esperando_juego = False
        if self.bot is not None and self.bot.activo:
            self.bot.alternar()

    def detener(self):
        self.esperando_juego = False
        if self.bot is not None and not self.bot.salir:
            self.bot.detener("botón Detener")

    def tarea(self, fn):
        """Calibraciones (usan F5-F9 en el juego): en un hilo, con el bot detenido."""
        if self.tarea_hilo is not None and self.tarea_hilo.is_alive():
            self.cancelar_tarea()
            return
        if self.bot is not None and self.bot.activo and not self.bot.salir:
            self.log(">> Detén el bot antes de calibrar.")
            return
        # el bot en espera escucha F8/F9, que la calibración también usa: se apaga mientras tanto
        if self.hilo is not None and self.hilo.is_alive() and self.bot is not None:
            self.bot.salir = True
            self.hilo.join(2)

        archivo_ruta = B.carpeta_ruta(self.cfg) / "ruta.json"
        antes = archivo_ruta.stat().st_mtime if archivo_ruta.exists() else None
        B.CANCELAR.clear()
        self.tarea_nombre = "la grabación de la ruta" if fn is B.grabar else "la calibración del giro"

        def correr():
            try:
                if fn is B.calibrar_giro:
                    fn(self.cfg, RUTA_CONFIG)
                else:
                    fn(self.cfg)
            except SystemExit as e:
                print(f">> {e}")
            except Exception as e:
                print(f">> Error: {e}")
            finally:
                ahora = archivo_ruta.stat().st_mtime if archivo_ruta.exists() else None
                if fn is B.grabar and ahora is not None and ahora != antes:
                    # ruta nueva: lo aprendido por punto (pasos libres, frenadas...) era de la otra ruta
                    viejo = STATS / "puntos.json"
                    if viejo.exists():
                        try:
                            viejo.replace(STATS / f"puntos_ruta_anterior_{datetime.datetime.now():%Y%m%d_%H%M}.json")
                            print("   Ruta nueva: guardé aparte lo aprendido de la ruta anterior y empiezo de cero.")
                        except Exception as e:
                            print(f">> No pude apartar lo aprendido de la ruta anterior: {e}")
                self.en_principal(self.mapa.recalcular)
        self.tarea_hilo = threading.Thread(target=correr, daemon=True)
        self.tarea_hilo.start()

    def cancelar_tarea(self):
        """Grabación de ruta o calibración del giro en marcha: ofrece cancelarla sin guardar."""
        if B.CANCELAR.is_set():
            self.log("   (cancelando…)")
            return
        nombre = getattr(self, "tarea_nombre", "la calibración")
        if messagebox.askyesno("Cancelar", f"Hay {nombre} en marcha. ¿Cancelarla sin guardar nada?\n"
                               "Después puedes empezarla de nuevo.", parent=self):
            B.CANCELAR.set()
            self.log(f"   ⏹ Cancelando {nombre}…")

    def probar_paso(self, paso):
        if sys.platform != "win32":
            self.log("   (probar solo funciona en Windows)")
            return
        self.log(f"   Probando «{paso.get('nombre', '')}» en 3 s: cambia al juego…")

        def correr():
            time.sleep(3)
            for t in paso["teclas"]:
                (B.pdi.mouseDown(button=B.MOUSE[t]) if t in B.MOUSE else B.pdi.keyDown(t))
                time.sleep(0.03)
            time.sleep(paso.get("mantener", 0.1))
            for t in reversed(paso["teclas"]):
                (B.pdi.mouseUp(button=B.MOUSE[t]) if t in B.MOUSE else B.pdi.keyUp(t))
            print(f"   «{paso.get('nombre', '')}» probado")
        threading.Thread(target=correr, daemon=True).start()

    def punto_objetivo(self):
        b = self.bot
        if b is None or b.pos_gui is None or time.time() - b.pos_gui[2] > 3:
            return None
        return b.pos_gui[0]

    def posicion_personaje(self, pos):
        b = self.bot
        if b is None or not pos or b.pos_gui is None or time.time() - b.pos_gui[2] > 3:
            return None
        k, v, _ = b.pos_gui
        if k >= len(pos):
            return None
        return (pos[k][0] - v[0], pos[k][1] - v[1])

    def rumbo_personaje(self):
        b = self.bot
        return None if b is None else b.rumbo_est

    # --- bucles de la interfaz ---
    def tic(self):
        # registro
        filtro = self.filtro.get().strip().lower()
        n = 0
        while n < 300:
            try:
                linea = self.cola.get_nowait()
            except queue.Empty:
                break
            n += 1
            self.ultimas.append(f"{datetime.datetime.now():%H:%M:%S} {linea}")
            if linea.startswith("== Vuelta") and self.contador.valor is not None:
                if self.obj_ref_vuelta is not None and "incompleta" not in linea:
                    self.cola.put(f"   objetos esta vuelta: +{max(0, self.contador.valor - self.obj_ref_vuelta)}"
                                  f" (llevas {self.contador.valor})")
                self.obj_ref_vuelta = self.contador.valor
            if linea.startswith(">> Detenido") and "botón" not in linea and "interfaz" not in linea:
                remoto.avisar(self.cfg, "El bot se detuvo", linea[3:])
            if filtro and filtro not in linea.lower():
                continue
            self.escribir(linea)
        while True:
            try:
                fn = self.cola_ui.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception as e:
                self.escribir(f">> Error en la interfaz: {e}")
        while True:
            try:
                c = self.comandos.get_nowait()
            except queue.Empty:
                break
            self.log(f"   📱 orden desde el celular: {c}")
            {"iniciar": self.iniciar, "pausar": self.pausar, "detener": self.detener}[c]()
        # arranque desde el botón: espera a que el juego esté al frente
        b = self.bot
        if self.esperando_juego and b is not None and not b.salir:
            try:
                if b.ventana_ok():
                    self.esperando_juego = False
                    if not b.activo:
                        b.alternar()
            except Exception:
                self.esperando_juego = False
        self.after(100, self.tic)

    def escribir(self, linea):
        l = linea.lower()
        tag = None
        if linea.startswith(">>") or "error" in l or "traceback" in l:
            tag = "error"
        elif linea.startswith("== Vuelta"):
            tag = "vuelta"
        elif "vida bajó" in l:
            tag = "vida"
        elif "micro-pausa" in l:
            tag = "pausa"
        elif "ojos" in l:
            tag = "ojos"
        elif "atasc" in l or "paso libre" in l:
            tag = "atasco"
        elif linea.startswith("   punto"):
            tag = "tenue"
        self.txt.insert("end", f"{datetime.datetime.now():%H:%M:%S} ", "hora")
        self.txt.insert("end", linea + "\n", tag)
        if int(self.txt.index("end-1c").split(".")[0]) > 4000:
            self.txt.delete("1.0", "1000.0")
        if self.sw_auto.get():
            self.txt.see("end")

    def tic_lento(self):
        b = self.bot
        vivo = self.hilo is not None and self.hilo.is_alive()
        if b is not None and vivo and b.activo:
            self.pill.configure(text="● Trabajando", text_color=VERDE)
        elif self.esperando_juego:
            self.pill.configure(text="● Esperando juego", text_color=NARANJA)
        elif b is not None and vivo and not b.salir:
            if b.vuelta is None:
                self.pill.configure(text=f"● Listo ({self.cfg['tecla_iniciar'].upper()})", text_color=CIAN)
            else:
                self.pill.configure(text="● En pausa", text_color=NARANJA)
        elif self.tarea_hilo is not None and self.tarea_hilo.is_alive():
            self.pill.configure(text="● Calibrando", text_color=MORADO)
        else:
            self.pill.configure(text="● Detenido", text_color=TENUE)
        info = []
        if b is not None and b.vuelta is not None:
            seg = (datetime.datetime.now() - b.vuelta["inicio"]).total_seconds()
            info.append(f"vuelta {b.n_vuelta} · {int(seg // 60)}:{int(seg % 60):02d}")
        self.lab_info.configure(text="   ".join(info))
        # tras F9 (o al terminar una calibración) vuelve a dejar el bot cargado para el próximo F8
        if not vivo and not self.cerrando and self.rearmar_ok and (self.tarea_hilo is None or not self.tarea_hilo.is_alive()):
            self._rearmar = getattr(self, "_rearmar", 0) + 1
            if self._rearmar >= 2:
                self._rearmar = 0
                if self.preparar_bot():
                    self.log(f"   Listo: {self.cfg['tecla_iniciar'].upper()} en el juego para iniciar.")
        if getattr(self, "_n_lento", 0) % 8 == 0:
            self.contar_vueltas()
        v, sub = self.texto_objetos()
        self.chips["obj"].configure(text=v or "—")
        self.chips_txt["obj"].configure(text=sub or "objetos (apagado)")
        self.mapa.tic()
        self._n_lento = getattr(self, "_n_lento", 0) + 1
        if self._n_lento % 10 == 1:
            self.mapa.cargar_stats()
            self.est.refrescar()
        self.after(250 if vivo else 1000, self.tic_lento)

    def contar_vueltas(self):
        """Vueltas completas desde que se abrió la interfaz y su promedio (de vueltas.csv)."""
        desde = f"{self.t_sesion:%Y-%m-%d %H:%M:%S}"
        seg = []
        try:
            with open(STATS / "vueltas.csv", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if r.get("completa") == "si" and r.get("inicio", "") >= desde:
                        seg.append(float(r["segundos"]))
        except Exception:
            pass
        self.resumen = {"vueltas": len(seg), "promedio": None if not seg else sum(seg) / len(seg),
                        "ultima": seg[-1] if seg else None}
        self.chips["vueltas"].configure(text=str(len(seg)))
        if seg:
            m = sum(seg) / len(seg)
            self.chips["prom"].configure(text=f"{int(m // 60)}:{int(m % 60):02d}")
        else:
            self.chips["prom"].configure(text="—")

    # --- panel del celular (se llama desde el hilo del servidor: solo lee datos, nada de Tk) ---
    def estado_remoto(self):
        b = self.bot
        vivo = self.hilo is not None and self.hilo.is_alive()

        def mmss(x):
            return None if x is None else f"{int(x // 60)}:{int(x % 60):02d}"
        if b is not None and vivo and b.activo:
            estado, clase = "Trabajando", "trabajando"
        elif self.esperando_juego:
            estado, clase = "Esperando el juego", "pausa"
        elif b is not None and vivo and not b.salir:
            estado, clase = ("En pausa", "pausa") if b.vuelta is not None else ("Listo (F8)", "listo")
        else:
            estado, clase = "Detenido", "detenido"
        vuelta = None
        if b is not None and b.vuelta is not None:
            seg = (datetime.datetime.now() - b.vuelta["inicio"]).total_seconds()
            vuelta = f"{b.n_vuelta} · {mmss(seg)}"
        pos = self.mapa.pos
        return {"estado": estado, "clase": clase, "vuelta": vuelta, "vueltas": self.resumen["vueltas"],
                "promedio": mmss(self.resumen["promedio"]), "ultima": mmss(self.resumen["ultima"]),
                "punto": self.punto_objetivo(), "yo": self.posicion_personaje(pos),
                "rumbo": self.rumbo_personaje(), "log": list(self.ultimas)[-60:],
                "objetos": self.texto_objetos()}

    def ruta_remota(self):
        return {"pos": self.mapa.pos, "pelear": [i["pelear"] for i in self.mapa.info]}

    def ventana_celular(self):
        v = ctk.CTkToplevel(self)
        v.title("Panel para el celular")
        v.configure(fg_color=PANEL)
        v.geometry("480x640")
        url = self.url_celular
        if not url:
            ctk.CTkLabel(v, text="El panel del celular está apagado o no pudo abrirse.\n"
                                 "Mira el registro o actívalo en Ajustes → remoto.", justify="left").pack(padx=20, pady=20)
            return
        ctk.CTkLabel(v, text="Escanéalo con la cámara del celular", font=ctk.CTkFont(size=16, weight="bold")).pack(pady=(18, 6))
        ctk.CTkLabel(v, text="El celular tiene que estar en el mismo Wi-Fi que la PC.\n"
                             "Ábrelo con Brave o Chrome (con Firefox no abría).", text_color=TENUE,
                     justify="center").pack()
        try:
            import qrcode
            qr = qrcode.QRCode(border=2, box_size=8)
            qr.add_data(url)
            img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
            self._qr = ctk.CTkImage(light_image=img, dark_image=img, size=(320, 320))
            ctk.CTkLabel(v, image=self._qr, text="").pack(pady=12)
        except Exception:
            ctk.CTkLabel(v, text="(instala 'qrcode' para ver el código QR: pip install qrcode)", text_color=TENUE).pack(pady=12)
        e = ctk.CTkEntry(v, width=440, justify="center")
        e.insert(0, url)
        e.pack(pady=4)

        def copiar():
            self.clipboard_clear()
            self.clipboard_append(url)
            self.log("   📱 enlace copiado")
        ctk.CTkButton(v, text="Copiar enlace", width=140, fg_color=PANEL2, command=copiar).pack(pady=6)
        ctk.CTkLabel(v, text="No compartas este enlace: con él se puede ver y pausar el bot.",
                     text_color=TENUE).pack(pady=4)

    def cerrar(self):
        self.cerrando = True
        self.contador.salir = True
        if self.bot is not None and not self.bot.salir:
            self.bot.detener("se cerró la interfaz")
        sys.stdout = sys.__stdout__
        sys.stderr = sys.__stderr__
        self.after(200, self.destroy)


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
