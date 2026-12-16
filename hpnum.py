"""Lectura del número de vida ("3716 / 3716") de la barra de HP.

No reconoce los dígitos: compara la forma del número actual (izquierda de la barra "/") con
la del máximo (derecha). Si son iguales la vida está llena; si no, falta vida. Entre dos
lecturas, si la forma del número actual cambió, la vida cambió.
"""
import cv2
import numpy as np


def mascara_texto(bgr, umbral=80):
    """Píxeles del texto claro sobre la barra roja (min de los 3 canales alto), sin motas sueltas."""
    m = (bgr.astype(np.int16).min(axis=2) > umbral).astype(np.uint8)
    n, etq, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    limpio = np.zeros_like(m)
    for k in range(1, n):
        if stats[k, cv2.CC_STAT_AREA] >= 4:  # motas del brillo de la barra y la "/" son de 1-3 px
            limpio[etq == k] = 1
    return limpio


def franja_texto(m, alto=12):
    """Si la zona es más alta que el texto (se marcó toda la barra), deja solo la franja de
    'alto' filas con más píxeles de texto: así no molestan bordes ni brillos de arriba/abajo."""
    if m.shape[0] <= alto:
        return m
    filas = m.sum(axis=1).astype(int)
    sumas = [filas[i:i + alto].sum() for i in range(m.shape[0] - alto + 1)]
    i = int(np.argmax(sumas))
    f = np.zeros_like(m)
    f[i:i + alto] = m[i:i + alto]
    return f


def bloques(m, hueco=3):
    """Columnas con texto agrupadas: dentro de un número los dígitos están a <=3 px."""
    cols = np.flatnonzero(m.any(axis=0))
    if cols.size == 0:
        return []
    res, ini, prev = [], cols[0], cols[0]
    for c in cols[1:]:
        if c - prev > hueco + 1:
            res.append((int(ini), int(prev)))
            ini = c
        prev = c
    res.append((int(ini), int(prev)))
    return res


def recortar(m):
    ys, xs = np.nonzero(m)
    if ys.size == 0:
        return None
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def partes(bgr):
    """(actual, maximo) como máscaras recortadas, o None si no se encuentra 'número / número'."""
    m = franja_texto(mascara_texto(bgr))
    # números = bloques anchos; la "/" es fina (a veces ni sale) y queda fuera
    # (si la zona incluye bordes o adornos de la barra, salen bloques angostos extra: se usan
    # los dos más anchos, que son el número actual y el máximo)
    nums = [(a, z) for a, z in bloques(m) if z - a + 1 >= 8]
    nums = sorted(sorted(nums, key=lambda b: b[1] - b[0], reverse=True)[:2])
    if len(nums) == 2:
        izq = recortar(m[:, nums[0][0]:nums[0][1] + 1])
        der = recortar(m[:, nums[1][0]:nums[1][1] + 1])
        if izq is not None and der is not None:
            return izq, der
    return None


def glifos(m):
    """Separa un número en dígitos (columnas vacías entre ellos)."""
    cols = m.any(axis=0)
    out, x, w = [], 0, m.shape[1]
    while x < w:
        if cols[x]:
            ini = x
            while x < w and cols[x]:
                x += 1
            g = recortar(m[:, ini:x])
            if g is not None and np.count_nonzero(g) > 4:  # restos de brillo: no son dígitos
                out.append(g)
        else:
            x += 1
    return out


def diferencia(a, b):
    """0 = mismo dígito, 1 = nada que ver (fracción de píxeles distintos, con ±1 px de margen)."""
    h, w = max(a.shape[0], b.shape[0]) + 4, max(a.shape[1], b.shape[1]) + 4
    pa = np.zeros((h, w), np.uint8)
    pa[2:2 + a.shape[0], 2:2 + a.shape[1]] = a
    mejor = 1.0
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            pb = np.zeros_like(pa)
            pb[2 + dy:2 + dy + b.shape[0], 2 + dx:2 + dx + b.shape[1]] = b
            mejor = min(mejor, np.count_nonzero(pa != pb) / max(1, np.count_nonzero(pa | pb)))
    return mejor


def mismo_numero(a, b, umbral=0.3):
    """Compara dos números dígito a dígito (mismos dígitos: <=0.18; distintos: >=0.40)."""
    if a is None or b is None:
        return False
    ga, gb = glifos(a), glifos(b)
    return len(ga) == len(gb) and all(diferencia(x, y) <= umbral for x, y in zip(ga, gb))


def leer(bgr):
    """{'actual': máscara, 'maximo': máscara, 'llena': bool} o None si no se pudo leer."""
    p = partes(bgr)
    if p is None:
        return None
    return {"actual": p[0], "maximo": p[1], "llena": mismo_numero(p[0], p[1])}
