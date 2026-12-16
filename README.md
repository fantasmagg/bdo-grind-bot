# BDO Grind Bot

Bot de grindeo para **Black Desert Online** que se guía solo con lo que se ve en pantalla: recorre una ruta grabada leyendo el **minimapa**, pelea en los puntos que marques y mira a su alrededor para rematar lo que quede cerca. Todo se calibra y se controla desde una **interfaz gráfica**, sin tocar código. También tiene un **panel para el celular**, con el mapa en vivo, las vueltas y los botones de iniciar, pausar y detener.

> ⚠️ **Aviso importante.** Usar bots va contra los Términos de Servicio de Black Desert y puede costarte la cuenta. Este proyecto se publica **solo con fines educativos**, como ejemplo de visión por computadora (OpenCV) aplicada a un juego. Úsalo bajo tu propio riesgo; los autores no se hacen responsables de baneos ni de ningún otro problema.

![Mapa de la ruta en vivo](docs/img/mapa.png)

## Qué hace

- **Sigue una ruta grabada usando el minimapa.** Reconoce dónde está comparando el minimapa con capturas de cada punto (OpenCV ORB) y camina o corre hasta el siguiente punto.
- **Llega preciso a los puntos de pelea.** Cada punto aprende solo dónde soltar la carrera para frenar justo encima sin pasarse.
- **Pelea y remata.** En cada punto de pelea usa tu rotación de habilidades, mira el minimapa al frente y a la espalda, y pega solo a lo que está pegado a él. Nunca persigue.
- **Se destraba solo.** Si se atasca contra una piedra o una cerca, prueba a los lados y aprende un "paso libre" para la próxima vez.
- **Lleva un seguro de vida.** Lee el número de tu vida; si baja, mira alrededor y da un golpe.
- **Toma micro-pausas** como una persona (recoger loot) y aprovecha para mirar alrededor.
- **Cuenta los objetos que sueltan los mobs** (opcional, con OCR): cuántos llevas, cuántos por vuelta y cuántos por hora.
- **Guarda estadísticas** de cada vuelta, cada llegada y cada atasco.

## 🧪 En pruebas

Lo que estoy probando ahora en esta versión. Cuando algo quede confirmado en el juego, pasa a "Mi bot".

### 🎥 Video: calibrando el bot

[![Calibrando el bot](https://img.youtube.com/vi/wlt-3lbi7G0/hqdefault.jpg)](https://youtu.be/wlt-3lbi7G0)

| Qué | Estado | Notas |
| --- | --- | --- |
| Calibración desde el juego (F7, F7 y F6 para guardar, con pitidos) | 🟡 probando | |
| Número de vida encontrado solo al marcar la barra por sus puntas | 🟡 probando | |
| Botón 🗑 Borrar en cada calibración | 🟡 probando | |
| Cancelar una grabación de ruta o del giro a medias | 🟡 probando | |
| Grabación de ruta que no se corta al ir rápido | 🟡 probando | |

Estados: 🟡 probando · ✅ funciona · ❌ falla

## ✅ Mi bot (ajustado y calibrado)

Cómo me funciona a mí, ya ajustado. Sirve de referencia, pero tus números van a cambiar según tu clase, tu ruta y tu equipo.

### 🎥 Video: el bot corriendo

[![El bot corriendo](https://img.youtube.com/vi/2doe8yLctH8/hqdefault.jpg)](https://youtu.be/2doe8yLctH8)

| | |
| --- | --- |
| Zona | Guarida de los bandidos de Gahaz |
| Clase | Luchador |
| Ruta | 38 puntos, 24 de pelea |
| Movimiento | Corre con Shift siempre; aprende en cada punto dónde soltar la carrera |
| Habilidad de los puntos | Daños colaterales (clic derecho), 1 por punto |
| Al llegar | Mira al frente y a la espalda (180°) y solo pega a lo que está pegado a él; nunca persigue |
| Micro-pausas | Cada 8–20 golpes, de 1.5 a 2 s, mirando alrededor |
| Seguro de vida | Si baja la vida, mira alrededor y da 1 golpe |
| Tiempo por vuelta | ≈ 2:05 (mediana de 213 vueltas el 15/12/2026; la más rápida, 1:45) |
| Peleas por vuelta | ≈ 24 |

## Requisitos

- Windows 10 u 11.
- [Python 3.11 o 3.12](https://www.python.org/downloads/). Al instalarlo, marca **"Add python.exe to PATH"**.
- Black Desert en modo **ventana** o **pantalla completa en ventana**, recomendado con el **minimapa fijo con el norte arriba** (que no gire con la cámara).

## Instalación

1. Descarga el proyecto (botón **Code → Download ZIP**) y descomprímelo.
2. Doble clic en **`Abrir interfaz.bat`**.
   - Pide permisos de administrador. Hacen falta porque el juego corre como administrador y, si no, ignora las teclas del bot.
   - La primera vez instala solo lo que hace falta (`requirements.txt`).
   - Crea tu `config.json` a partir de `config.ejemplo.json`.

## Primeros pasos (todo desde la interfaz)

En la pestaña **Calibrar** hay una lista de "Primeros pasos" que te marca lo que falta.

![Calibración](docs/img/calibrar.png)

1. **Barra de vida y minimapa.** Arriba de la tarjeta elige qué vas a marcar (empieza sola por la barra de vida). Con el juego al frente: **F7** en la esquina superior izquierda, **F7** en la inferior derecha y **F6** para guardar. Suena un pitido en cada paso y, al guardar, pasa sola al minimapa; no hace falta volver a la interfaz. Si te equivocas, pulsa **F7** otra vez y empieza ese recuadro de nuevo. La barra de vida basta con marcarla por sus puntas (izquierda y derecha) con la vida llena: el número de vida (`3716 / 3716`) que usa el seguro de vida lo busca solo encima de la barra.
2. **Probar lo que ve.** Activa la vista en vivo. Debe verse solo el minimapa, con los mobs marcados.
3. **Calibrar el giro de la cámara.** Busca terreno abierto, pulsa el botón y luego **F8** en el juego.
4. **Grabar la ruta.** Ve al inicio, pulsa el botón y en el juego:
   - **F6**: primer punto (después se guardan solos cada pocos metros).
   - **F5**: punto de **pelea**.
   - **F9**: terminar y guardar. Termina cerca del inicio para cerrar la vuelta.
5. **Habilidades.** En la pestaña **Habilidades** pulsa **🎹 Grabar teclas** y aprieta la tecla o combinación (por ejemplo, `Shift + clic derecho`). Con **▶ Probar** la ves en el juego a los 3 segundos.
6. Pulsa **💾 Guardar**.

Opcionales:
- **Contador de objetos** (paso 5): igual, con F7, F7 y F6.

## Uso

- **F8** en el juego: iniciar o pausar. **F9**: detener. También están los botones de arriba en la interfaz.
- **Mapa:** la ruta vista desde arriba, el personaje en vivo y el punto al que va. Al hacer clic en un punto ves sus datos, puedes convertirlo en punto de pelea o de paso, o borrar lo que aprendió.
- **Ajustes:** todas las opciones de `config.json` por secciones, con explicación en las importantes. Los cambios se aplican al momento.
- **Estadísticas:** tiempos por vuelta, promedio, mejor vuelta y un gráfico.
- **Registro (derecha):** todo lo que hace el bot, con colores. También se guarda en `estadisticas/consola_AAAAMMDD.log`.

| Habilidades | Estadísticas |
|---|---|
| ![Habilidades](docs/img/habilidades.png) | ![Estadísticas](docs/img/estadisticas.png) |

## Panel en el celular

Botón **📱 Celular**: escanea el QR con el celular, que tiene que estar en el **mismo Wi-Fi** que la PC. Desde ahí ves el estado, la vuelta, el promedio, el mapa con el personaje y el registro, y puedes iniciar, pausar o detener. El enlace lleva una clave para que nadie más de la red pueda usarlo.

<img src="docs/img/celular.png" width="300" alt="Panel del celular">

**Si el celular no abre la página:**

- Ábrela con **Chrome o Brave**. Algunas configuraciones de Firefox para Android no la abren.
- Marca tu red como **privada** y abre el puerto en el firewall de Windows. En PowerShell como administrador:
  ```powershell
  Set-NetConnectionProfile -NetworkCategory Private
  New-NetFirewallRule -DisplayName "BDO Grind Bot 8765" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow -Profile Private
  ```

**Avisos al celular (opcional):** instala la app gratis [ntfy](https://ntfy.sh), suscríbete a un tema con nombre difícil de adivinar y ponlo en **Ajustes → remoto → ntfy_tema**. Te llega un aviso si el bot se detiene solo.

## Cómo funciona (por dentro)

| Archivo | Qué hace |
|---|---|
| `gui.py` | Interfaz (customtkinter): mapa, habilidades, calibración, ajustes, estadísticas, registro. |
| `bot.py` | El bot: navegación, peleas, aprendizaje por punto y estadísticas. También funciona por consola (`python bot.py --help`). |
| `vision.py` | Visión del minimapa: localización con ORB y transformación afín, puntos rojos de mobs, rumbo de la cámara por el cono. |
| `hpnum.py` | Lee si la vida está llena comparando la forma de los dígitos de "actual / máximo". |
| `objetos.py` | Contador de objetos con OCR (RapidOCR, sin internet). |
| `remoto.py` | Servidor web pequeño para el panel del celular y los avisos de ntfy. |
| `config.ejemplo.json` | Configuración inicial; la interfaz crea `config.json` a partir de este. |

Lo que se genera al usar el bot (`config.json`, `ruta/`, `estadisticas/`, capturas) **no se sube a git**: está en `.gitignore`.

## Licencia

[MIT](LICENSE).
