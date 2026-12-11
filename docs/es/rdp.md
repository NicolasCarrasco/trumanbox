# RDP: la pantalla de una box en una ventana de escritorio remoto

Cada box tiene su propio puerto RDP. Al conectarte llegas a la misma pantalla que maneja el agente: nada se
reinicia y ves sus ventanas tal como están.

## Qué necesitas

| | |
|---|---|
| **Dirección** | `localhost:3390` para la primera box, `localhost:3391` para la segunda, y así |
| **Usuario** | El nombre de la box, por ejemplo `work` |
| **Contraseña** | La propia de la box: 8 caracteres al azar |

Los tres datos están en el panel: el botón **Conectar** de la box, en **Escritorio remoto (RDP)**. Desde una
terminal, `docker exec trumanbox trumanbox status` lista el puerto de cada box.

El RDP está probado con FreeRDP en Linux. Los pasos de Windows y macOS de abajo son los habituales de esos
clientes; las guías probadas para ellos llegan próximamente, y si los pruebas antes, cuéntanos cómo te fue.

## Windows (próximamente)

1. Presiona <kbd>Win</kbd>+<kbd>R</kbd> y ejecuta:

   ```
   mstsc /v:localhost:3390
   ```

2. Escribe el nombre de la box como usuario y la contraseña de la box.
3. Acepta el aviso del certificado (ver más abajo).

## macOS (próximamente)

1. Instala **Windows App** (el cliente gratuito de escritorio remoto de Microsoft) desde la App Store.
2. Elige **+** → **Add PC**.
3. Nombre del PC: `localhost:3390`. Agrega una credencial con el nombre de la box y su contraseña, o escríbelos
   cuando te los pida.
4. Conéctate y acepta el certificado.

## Linux (probado con FreeRDP)

FreeRDP:

```bash
xfreerdp /v:localhost:3390 /u:work /p:'<contraseña de la box>' /cert:tofu
```

En las distribuciones más nuevas el comando es `xfreerdp3`. Remmina también debería funcionar (protocolo RDP,
servidor `localhost:3390`); no lo hemos probado.

## Sobre el aviso del certificado

TrumanBox genera su propio certificado de RDP la primera vez que arranca, en tu máquina. Es autofirmado, y su
nombre es `trumanbox`, no `localhost`, así que todos los clientes preguntan si confiar en él. En localhost o en
una red privada es lo esperado; acéptalo una vez.

FreeRDP es el que más ruido hace: imprime `CERTIFICATE NAME MISMATCH!` y dice que el certificado se emitió para
`trumanbox`. Es este mismo aviso, no una falla. `/cert:tofu` ("trust on first use", confiar en el primer uso) le
indica a FreeRDP que acepte el certificado la primera vez y que reclame solo si alguna vez cambia:

```bash
xfreerdp /v:localhost:3390 /u:work /p:'<contraseña de la box>' /cert:tofu
```

## Sobre la contraseña

El RDP de una box es un puente hacia su pantalla VNC, y el protocolo VNC solo usa 8 caracteres. Por eso la
contraseña se genera sola, al azar y de ese largo exacto. También por eso los puertos RDP se publican solo en
`127.0.0.1` y no deben quedar en redes públicas. Desde otra máquina, usa [Acceso remoto](remote-access.md).

Una contraseña equivocada no se ve como un error de RDP. El cliente conecta, y sobre una pantalla azul aparece
una ventana pequeña, **Connection Log**, que dice `VNC password failed`. Ciérrala y conéctate de nuevo con la
contraseña de la box que muestra el panel (el usuario es el nombre de la box).

Las cuentas de RDP por usuario, con contraseñas de verdad, están en la hoja de ruta.

## Compartir la pantalla con los agentes

- Al conectarte la pantalla pasa a ser tuya, en pocos segundos, mientras te quedes. Las llamadas `screen_*` de
  los agentes se rechazan entretanto (`focus_held`); la pantalla vuelve a ellos cuando te desconectas.
- Los agentes que trabajan con las herramientas `browser_*` siguen trabajando en sus ventanas mientras estás
  conectado.
- Ves todo lo que hay en la pantalla de la box, incluidas las ventanas de todas las sesiones de agentes de esa box.
- Si un agente te pidió entrar con `box_view`, su ventana ya está al frente.
- Conectarte a una box dormida la despierta: ves la pantalla vacía por un momento y luego el navegador.

## No conecta

Ver [Solución de problemas](troubleshooting.md#el-rdp-no-conecta).
