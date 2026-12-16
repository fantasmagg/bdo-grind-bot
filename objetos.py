"""
Contador de objetos (lo que sueltan los mobs): lee con OCR el número que se ve en pantalla
(p. ej. el contador de un objeto en la barra rápida) cada pocos segundos.

    pip install rapidocr_onnxruntime      (OCR offline, ~30 MB, no usa la tarjeta gráfica)
"""
import re
import threading
import time

import cv2
import numpy as np

_ocr = None
_error = None


def cargar_ocr():
    global _ocr, _error
    if _ocr is None and _error is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _ocr = RapidOCR()
        except Exception as e:  # falta instalarlo
            _error = f"falta el OCR (pip install rapidocr_onnxruntime): {e}"
    return _ocr


def leer_numero(bgr):
    """(número, confianza) o (None, 0). Escala la imagen para que el OCR lea mejor cifras chicas."""
    ocr = cargar_ocr()
    if ocr is None or bgr is None or bgr.size == 0:
        return None, 0.0
    h = bgr.shape[0]
    esc = max(1.0, min(4.0, 90.0 / max(h, 1)))
    img = cv2.resize(bgr, None, fx=esc, fy=esc, interpolation=cv2.INTER_CUBIC) if esc > 1 else bgr
    try:
        res, _ = ocr(img)
    except Exception:
        return None, 0.0
    mejor = (None, 0.0)
    for item in res or []:
        texto, conf = item[1], float(item[2])
        cifras = re.sub(r"[^0-9]", "", texto.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1"))
        if cifras and (len(cifras), conf) > (len(str(mejor[0] or "")), mejor[1]):
            mejor = (int(cifras), conf)
    return mejor


class Contador:
    """Hilo que lee el número cada 'cada_seg' y lleva la cuenta de la sesión."""

    def __init__(self, cfg, capturar):
        self.cfg, self.capturar = cfg, capturar
        self.valor = None
        self.inicio = None          # (hora, valor) de la primera lectura buena
        self.ganado = 0             # objetos ganados en la sesión (ignora cuando bajan: vender, usar)
        self.pendiente = None       # bajada o salto raro: se confirma con una segunda lectura
        self.t_ultima = None
        self.error = None
        self.historial = []         # (hora, valor) para el gráfico/CSV
        self.salir = False
        threading.Thread(target=self._bucle, daemon=True).start()

    def config(self):
        return self.cfg.get("objetos") or {}

    def _bucle(self):
        while not self.salir:
            c = self.config()
            if c.get("activar") and c.get("ancho", 0) > 4 and c.get("alto", 0) > 4:
                try:
                    self.leer_una(self.capturar(c))
                except Exception as e:
                    self.error = str(e)
            time.sleep(max(2.0, float(c.get("cada_seg", 5))))

    def leer_una(self, bgr):
        n, conf = leer_numero(bgr)
        self.error = _error
        if n is None or conf < 0.6:
            return None
        ahora = time.time()
        if self.valor is None:
            self.valor, self.inicio = n, (ahora, n)
        elif n != self.valor:
            salto = n - self.valor
            raro = salto < 0 or salto > self.config().get("max_salto", 500)
            if raro and self.pendiente != n:
                self.pendiente = n  # no me fío de una sola lectura rara: la confirmo en la siguiente
                return n
            if salto > 0:
                self.ganado += salto
            self.valor = n
        self.pendiente = None
        self.t_ultima = ahora
        self.historial.append((ahora, self.valor))
        self.historial = self.historial[-2000:]
        return n

    def por_hora(self):
        if self.inicio is None or not self.t_ultima:
            return None
        horas = (self.t_ultima - self.inicio[0]) / 3600
        return None if horas < 1 / 60 else self.ganado / horas
