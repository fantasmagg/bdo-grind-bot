"""Visión por computadora del minimapa: localizar un punto de la ruta y medir el rumbo.
Sin dependencias de Windows, para poder probarlo aparte.

Convención de ángulos (coordenadas de imagen, y hacia abajo):
0° = derecha, 90° = abajo, -90° = arriba. Positivo = sentido horario.
"""
import math

import cv2
import numpy as np

MIN_INLIERS = 10


def angulo(v):
    return math.degrees(math.atan2(v[1], v[0]))


def envolver(a):
    return (a + 180.0) % 360.0 - 180.0


class Minimapa:
    def __init__(self, ancho, alto, circular=True, ignorar=()):
        self.orb = cv2.ORB_create(nfeatures=1500, fastThreshold=7, edgeThreshold=15, patchSize=15)
        self.bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
        c = (ancho // 2, alto // 2)
        r = min(ancho, alto) // 2
        mask = np.full((alto, ancho), 255, np.uint8)
        if circular:
            mask[:] = 0
            cv2.circle(mask, c, int(r * 0.92), 255, -1)
        cv2.circle(mask, c, max(4, int(r * 0.12)), 0, -1)  # tapa la flecha del jugador
        for x, y, w, h in ignorar:  # textos y botones fijos encima del minimapa
            mask[y:y + h, x:x + w] = 0
        self.mask = mask
        self.centro = np.array(c, float)

    @staticmethod
    def gris(bgr):
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    def features(self, gris):
        return self.orb.detectAndCompute(gris, self.mask)

    def localizar(self, feats_punto, gris_actual):
        """Dónde está el punto de la ruta visto desde el minimapa actual.

        Devuelve (vector del jugador al punto en px, rotación del mapa en grados, inliers)
        o None si no se reconoce (punto demasiado lejos o minimapa tapado).
        """
        kp1, d1 = feats_punto
        kp2, d2 = self.features(gris_actual)
        if d1 is None or d2 is None or len(kp1) < 8 or len(kp2) < 8:
            return None
        m = self.bf.match(d1, d2)
        if len(m) < MIN_INLIERS:
            return None
        src = np.float32([kp1[x.queryIdx].pt for x in m])
        dst = np.float32([kp2[x.trainIdx].pt for x in m])
        M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC,
                                             ransacReprojThreshold=3.0, maxIters=3000)
        if M is None or int(inl.sum()) < MIN_INLIERS:
            return None
        escala = math.hypot(M[0, 0], M[1, 0])
        if not 0.85 < escala < 1.18:  # el zoom del minimapa no cambia: si sí, es un mal match
            return None
        p = M @ np.array([self.centro[0], self.centro[1], 1.0])
        v = p - self.centro
        rot = math.degrees(math.atan2(M[1, 0], M[0, 0]))
        return v, rot, int(inl.sum())


def rumbo_por_movimiento(v_a_anterior):
    """Rumbo real de marcha (minimapa que NO gira).

    v_a_anterior = vector, en el minimapa actual, hacia donde estaba el jugador antes
    (lo que devuelve localizar() con las features de la captura anterior).
    El jugador avanzó en sentido contrario a ese vector.
    """
    return angulo((-v_a_anterior[0], -v_a_anterior[1]))


def detectar_mobs(bgr, ignorar=(), h_max=9, s_min=140, v_min=60, area_min=4, area_punto=22):
    """Monstruos en el minimapa: el juego los marca como puntos rojos (solo dentro del cono
    de la cámara). Devuelve [(vector desde el jugador en px, mobs estimados en el punto)].
    El rojo de los puntos (tono 0-9, saturación >= 140) se separa bien de la tierra
    anaranjada; un grupo de mobs juntos sale como una mancha más grande."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    m = (((h <= h_max) | (h >= 172)) & (s >= s_min) & (v >= v_min)).astype(np.uint8)
    for x, y, w, hh in ignorar:
        m[y:y + hh, x:x + w] = 0
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, _, st, ce = cv2.connectedComponentsWithStats(m)
    alto, ancho = m.shape
    centro = np.array([ancho // 2, alto // 2], float)
    return [(ce[k] - centro, max(1, round(st[k, 4] / area_punto)))
            for k in range(1, n) if st[k, 4] >= area_min]


_MUESTRAS_CONO = {}


def rumbo_cono(bgr, ignorar=(), r0=18, r1=62, ancho_cono=120):
    """Hacia dónde mira la cámara, leído del cono oscuro que el juego dibuja en el minimapa
    (120° delante de la cámara). Devuelve (ángulo en grados con la convención de angulo(),
    contraste). Contraste bajo = no se distingue bien el cono (no fiarse)."""
    v = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[..., 2].astype(np.float32)
    alto, ancho = v.shape
    clave = (alto, ancho, tuple(map(tuple, ignorar)), r0, r1)
    if clave not in _MUESTRAS_CONO:
        valido = np.ones((alto, ancho), bool)
        for x, y, w, h in ignorar:
            valido[y:y + h, x:x + w] = False
        cx, cy = ancho // 2, alto // 2
        a = np.radians(np.arange(360))[:, None]
        r = np.arange(r0, r1, 2)[None, :]
        xs = np.rint(cx + r * np.cos(a)).astype(int)
        ys = np.rint(cy + r * np.sin(a)).astype(int)
        dentro = (xs >= 0) & (xs < ancho) & (ys >= 0) & (ys < alto)
        xs, ys = np.clip(xs, 0, ancho - 1), np.clip(ys, 0, alto - 1)
        _MUESTRAS_CONO[clave] = (xs, ys, dentro & valido[ys, xs])
    xs, ys, ok = _MUESTRAS_CONO[clave]
    vals = np.where(ok, v[ys, xs], np.nan)
    with np.errstate(all="ignore"):
        perfil = np.nanmedian(vals, axis=1)
    buenos = ~np.isnan(perfil)
    if buenos.sum() < 90:
        return None, 0.0
    idx = np.arange(360)
    perfil = np.interp(idx, idx[buenos], perfil[buenos], period=360)
    caja = np.ones(ancho_cono) / ancho_cono
    media_ventana = np.convolve(np.concatenate([perfil, perfil]), caja, "valid")[:360]
    contraste = perfil.mean() - media_ventana  # el cono es la ventana más oscura
    a0 = int(np.argmax(contraste))
    return envolver(a0 + ancho_cono / 2), float(contraste[a0])
