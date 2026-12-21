# Secretos de la box

Algunos formularios piden un dato que prefieres no pegar en un chat: un RUT, una contraseña, un número de
cliente. Los secretos de la box permiten que un agente los complete **por nombre**. Guardas el valor una vez,
por box, con los sitios donde se puede usar; el agente le pide a TrumanBox que escriba `rut` en un campo, y el
valor nunca aparece en nada de lo que el agente lee.

```bash
# guardarlo (el valor sale de un archivo o de la entrada estándar, nunca de la línea de comandos)
docker exec -i trumanbox trumanbox secret set work rut --site https://app.example.com < rut.txt
# o escribirlo sin que se vea
docker exec -it trumanbox trumanbox secret set work clave-tienda --site https://tienda.example.com
# o dejarlo en tu propio gestor y que TrumanBox lo traiga cuando haga falta (Bitwarden probado, ver abajo)
docker exec trumanbox trumanbox secret link work clave-tienda --site https://tienda.example.com \
  --from "op read op://Agentes/Tienda/password"
```

Después el agente, en ese sitio:

```
box_fill_secret {box: "work", name: "rut", target: "e12"}
→ Filled rut into input "RUT" (e12). You never see the value: in snapshots it shows as [secret:rut].
```

La forma más simple de guardar uno es el panel: cada tarjeta de box tiene un botón **Secretos** (el ícono de la
llave) con la lista, un formulario para agregar o reemplazar un valor, y borrar. El valor va en un campo de
contraseña, se envía una vez y no se vuelve a mostrar, ni ahí ni en ningún lado.

## Cuando el agente necesita un secreto que no has guardado

El agente nunca te pide que pegues una contraseña en el chat. Para entrar una vez te pasa la pantalla de la box
(`box_view`) y la escribes ahí. Cuando quieres que el secreto quede guardado en la box, o el agente lo va a
necesitar de nuevo sin ti, llama a `box_request_secret` y te da un enlace:

```
box_request_secret {box: "work", name: "clave-tienda", site: "https://tienda.example.com",
                    note: "Cuenta de administrador de la tienda"}
→ Give the person this link: http://trumanbox.localhost:6900/?secrets=work&name=clave-tienda&site=https%3A%2F%2Ftienda.example.com
```

El enlace abre el panel (inicias sesión si lo pide) con el formulario lleno: box, nombre y sitio. Escribes el
valor y presionas **Guardar secreto**; después el agente lo encuentra con `box_secrets` y lo completa con
`box_fill_secret`. El enlace no lleva ningún valor y no sirve sin la contraseña del panel. Las solicitudes
abiertas también aparecen en la tarjeta de la box (**Un agente pide un secreto**) y arriba en su pantalla de
Secretos, donde puedes descartarlas; guardar ese secreto responde la solicitud. `box_request_secret` también
sirve para reemplazar un valor guardado que resultó estar malo. Las solicitudes duran 24 horas, 20 como máximo. La tarjeta de la box muestra cuándo y para qué sitio se hizo cada una, con **Descartar** junto a **Guardarlo**.

Si igual pegas un valor en el chat, ya llegó al proveedor del modelo: cámbialo en el sitio.

## Con qué puedes contar

- **Solo tú escribes secretos.** Con `trumanbox secret set` o `trumanbox secret link` dentro del contenedor, o
  con la API del panel mientras tienes la sesión del panel abierta (solo secretos guardados: un enlace ejecuta
  un comando, así que se crea desde la consola del contenedor). No hay herramienta MCP que guarde, cambie o lea
  un valor, y las rutas HTTP rechazan el token del agente, incluso para listar nombres.
- **El agente ve nombres, no valores.** `box_info` y `box_secrets` listan el nombre, el tipo (`stored` o
  `linked`) y los sitios de cada secreto. `box_fill_secret` responde qué campo completó y si el campo quedó con
  el valor, nunca el valor.
- **Todo resultado se limpia.** Antes de que algo vuelva al agente, TrumanBox reemplaza cada valor que conoce
  de cada box por `[secret:<nombre>]`: en snapshots, texto de la página, resultados de `browser_evaluate`,
  mensajes de consola, peticiones de red, títulos y URLs de pestañas, mensajes de error, `box_info` y
  `boxes_list`. También atrapa variantes simples: codificado para URL, escapado en JSON o HTML, base64, y las
  letras y dígitos del valor con o sin puntos, guiones o espacios entre medio (un RUT guardado como
  `12345678-5` también se oculta cuando la página muestra `12.345.678-5`). Los valores de una box a la que un
  token de box no llega aparecen como `[secret]`, sin nombre.
- **Los campos de contraseña quedan ocultos.** Los snapshots de Playwright muestran lo que tiene un campo de
  contraseña. TrumanBox lee los campos de contraseña de la página donde actuó la llamada y reemplaza sus
  valores por `[password]`, así que una contraseña que escribiste en el visor no vuelve al agente.
- **Los archivos también se limpian.** Las herramientas del navegador ya no guardan en disco un snapshot de la
  página después de cada acción. Los archivos que sí escriben (un snapshot o un resultado guardado con
  `filename`, cuerpos de respuestas de red, el registro de consola) se escriben primero en una carpeta que solo
  TrumanBox puede leer, se limpian igual que los resultados y recién ahí pasan a la carpeta de salida de la box;
  el registro de consola nunca sale de esa carpeta privada y se borra al terminar la sesión.
- **Un secreto solo se completa en sus sitios.** Todo secreto nombra sus sitios
  (`--site https://app.example.com`; `https://*.example.com` acepta el dominio y sus subdominios), o dice
  `--any-site` en voz alta, que permite cualquier página https y `http://localhost`. `box_fill_secret` rechaza
  (`site_not_allowed`) un campo cuya página esté en otro lado, y no escribe nada. Si el campo está dentro de un
  frame, todas las páginas desde la pestaña hasta el campo deben estar entre los sitios (una página de login
  enmarcada por otro sitio se rechaza). Dónde está el foco se revisa antes de cada tecla, fuera del alcance de
  la página: una página no puede hacerse pasar por un sitio permitido ni mover el foco a otro lado. Prefiere `--site`:
  con `--any-site`, una página que manipule al agente podría lograr que tu valor se escriba en su propio
  formulario. Los listados muestran `any_site` cuando está puesto.
- **Se escribe como una persona.** El valor se escribe tecla por tecla (cada tecla dispara los manejadores de
  la página, así que las máscaras y validadores funcionan). A ritmo natural tarda lo que tardaría una persona,
  como mucho unos segundos. Lo que el campo tenía antes se reemplaza. No se envía nada: el agente hace clic en
  el botón.
- **Cifrado en disco, fuera del alcance de la box.** Los secretos guardados viven en `/data/vault/<box>.json`
  (modo 0600, en una carpeta 0700 del usuario del daemon, no del usuario Linux de la box, así que el Chromium
  de la box no puede leerlos). Cada valor va cifrado y autenticado con una llave en `/data/vault/key`; define
  `TRUMANBOX_VAULT_KEY_FILE` para dejar la llave fuera del volumen de datos. Los nombres, sitios y comandos de
  los enlaces no van cifrados (los enlaces van autenticados: un comando editado a mano en el archivo no se
  ejecuta).

## Lo que no hace

Tenlo claro antes de guardar nada:

- **Las capturas son píxeles.** `screen_capture` y `browser_take_screenshot` muestran lo que muestra la
  pantalla. Un campo de contraseña muestra puntos; un campo de texto común muestra el valor que se completó.
  TrumanBox no difumina imágenes. Si el agente no debe ver un valor ni en pantalla, guárdalo solo para campos
  de contraseña, o pídele al agente que no saque capturas de esa página. Los PDF y las descargas tampoco se
  limpian.
- **Frena accidentes, no a un agente decidido.** La limpieza oculta el valor y sus variantes simples. Un agente
  que se proponga sacarlo, por ejemplo con `browser_evaluate` para darlo vuelta o deletrearlo carácter por
  carácter, puede obtenerlo de la página: el valor está en la página una vez escrito. Dentro de una box el
  agente actúa como tú, así que dale a cada box solo los secretos que su trabajo necesita, y limita a sus
  sitios los que importan.
- **Un secreto enlazado se oculta desde que su comando corrió.** TrumanBox corre el comando de los secretos
  enlazados de una box cuando un agente empieza a usarla (y de nuevo cada 10 minutos), así que los resultados
  salen limpios también antes del primer llenado. Si el comando falla en ese momento, una página que ya muestra
  el valor no se limpia hasta que un llenado funcione.
- **No se guardan valores de menos de 4 caracteres**: no se pueden distinguir del texto común.
- **Los campos de contraseña dentro de frames de otro origen, y los que pasaron a "mostrar contraseña",** no se
  reconocen como campos de contraseña. Los secretos guardados se limpian igual dondequiera que aparezcan.
- **El navegador de la box guarda lo que guarda cualquier navegador.** Si un sitio pone el valor en una URL, la
  caché y el historial de Chromium en el perfil de la box guardan esa URL, como en tu propio computador.
  TrumanBox no toca el perfil.
- **El sitio que recibe el valor lo ve.** Esa es la idea: TrumanBox se lo oculta al modelo, no al sitio que
  estás completando.

## Administrar secretos

| Dónde | Cómo |
|---|---|
| CLI | `trumanbox secret set <box> <nombre> (--site ORIGEN ... \| --any-site) [--stdin]`, `trumanbox secret link <box> <nombre> (--site ... \| --any-site) --from "COMANDO" [...]` (abajo), `trumanbox secret list [box] [--json]`, `trumanbox secret rm <box> <nombre>`. `set` lee el valor de la entrada estándar (se quita el salto de línea final) o, en una terminal, lo pide dos veces sin mostrarlo. Guardar un nombre de nuevo lo reemplaza |
| Panel | **Secretos** en cada tarjeta de box: lista (nombres, tipo, sitios), agregar, reemplazar un valor, borrar, las solicitudes abiertas de los agentes. Los enlazados se listan; se crean por CLI |
| CLI | `trumanbox secret passphrase set\|remove`, `trumanbox secret unlock [--auto-lock N]`, `trumanbox secret lock`, `trumanbox secret status [--json]` (abajo) |
| API (solo sesión del panel) | `GET /api/boxes/<box>/vault` (secretos, `requests` abiertas, estado `vault`), `PUT /api/boxes/<box>/vault/<nombre>` `{"value": "...", "sites": ["https://..."]}` (o `"any_site": true`; 423 si está bloqueado), `DELETE /api/boxes/<box>/vault/<nombre>`, `DELETE /api/boxes/<box>/secret-requests/<nombre>`, `GET\|PATCH /api/vault`, `POST /api/vault/unlock` `{"passphrase", "auto_lock_minutes"?}`, `POST /api/vault/lock`. Ninguna ruta responde con un valor, y ninguna crea enlaces |

Los nombres van en minúsculas, dígitos, puntos, guiones y guiones bajos, hasta 40 caracteres. Una box guarda
hasta 50 secretos. Borrar una box borra sus secretos; reiniciarla los mantiene, igual que sus notas.

Para llevar los secretos a otra máquina, copia `/data/vault/` con su `key` (o el archivo que indique
`TRUMANBOX_VAULT_KEY_FILE`, o `_key.json` y la frase de paso). Sin la llave, los valores guardados no se pueden
abrir: guárdalos de nuevo.

## Una frase de paso para los secretos (opcional)

Por defecto, la llave de los secretos es un archivo aleatorio en el volumen de datos (`/data/vault/key`), así que
se abren solos después de un reinicio: cualquiera con una copia del volumen también puede abrirlos. Para cerrar
eso, dales a los secretos una frase de paso propia. **No** es la contraseña del panel y nunca se deriva de ella.

```bash
docker exec -it trumanbox trumanbox secret passphrase set     # la pide dos veces, sin mostrarla; de nuevo para cambiarla
docker exec -it trumanbox trumanbox secret unlock --auto-lock 60
docker exec trumanbox trumanbox secret lock
docker exec trumanbox trumanbox secret status
docker exec -it trumanbox trumanbox secret passphrase remove  # volver al archivo de llave
```

- La llave de datos aleatoria sigue siendo la misma: se guarda solo envuelta (cifrada con una llave derivada de la
  frase con scrypt, o PBKDF2-SHA256 con 600.000 rondas donde no hay scrypt) en `/data/vault/_key.json`, y el
  archivo `key` se borra. Cambiar la frase la vuelve a envolver; ningún secreto se cifra de nuevo. Con solo el
  volumen, los valores guardados no se pueden abrir.
- **Bloqueados después de cada inicio.** La llave de datos vive solo en la memoria del servicio de TrumanBox, desde
  que desbloqueas (panel o `trumanbox secret unlock`) hasta que bloqueas, salta el bloqueo automático o el
  servicio se reinicia. Mientras están bloqueados, el panel muestra **Los secretos de las boxes están
  bloqueados** con un botón **Desbloquear**, no se puede guardar nada, y `box_fill_secret` responde
  `vault_locked` con un enlace al formulario de desbloqueo del panel para que el agente te lo dé (`/?unlock=1`).
  Al agente se le indica que nunca pida la frase en el chat.
- **Bloqueo automático** (`--auto-lock N`, o el formulario de desbloqueo del panel): vuelve a bloquear tras N
  minutos sin completar ni cambiar ningún secreto. 0 significa solo cuando bloqueas o al reiniciar.
- **Los secretos enlazados siguen funcionando bloqueados**: sus valores nunca están en el almacén. Su control
  contra cambios usa una llave aleatoria aparte, guardada en claro en `_key.json`, y su archivo de entorno (con
  las credenciales de tu gestor, por defecto `/data/vault/env`) no queda cubierto por la frase: déjalo en un
  archivo montado fuera del volumen si eso importa. Bloquear (a mano o por bloqueo automático) también olvida las llaves de sesión
  que tiene en memoria para ellos (`trumanbox secret env`): un enlace a Bitwarden se detiene hasta que lo
  desbloquees de nuevo.
- **El enmascarado mientras están bloqueados** oculta los valores que el servicio conoció mientras estuvieron
  abiertos desde su último inicio. Después de un reinicio, hasta que desbloquees, una página que muestre por su
  cuenta un valor guardado no se enmascara.
- Con frase de paso, `trumanbox secret set` le entrega el valor al servicio (que tiene la llave), así que el
  almacén debe estar desbloqueado. `rm`, `list` y `link` funcionan bloqueados. Si olvidas la frase, los valores
  guardados se pierden: borra `/data/vault/_key.json` y los archivos de las boxes, y guárdalos de nuevo.

## Acciones delicadas: ves cuándo se usa un secreto

Cada vez que un agente completa un secreto de la box, TrumanBox registra una **acción delicada** para esa box, y
otra cuando el agente envía el formulario justo después (un clic, Enter o un envío al escribir dentro de 2
minutos, en la misma sesión): la hora, el nombre del secreto, el origen de la página y qué sesión de agente lo
hizo. Nunca un valor.

- El **visor** de la box muestra cada una nueva como un aviso sobre la pantalla por unos segundos: *Acción
  delicada: Claude Code llenó claveunica-clave en https://accounts.claveunica.gob.cl*.
- El **panel** muestra la última en la tarjeta de la box durante 30 minutos, e **Historial** lista las recientes
  (`GET /api/boxes/<box>/events`, solo con sesión del panel).
- No se bloquea nada: lo permitiste al guardar el secreto para ese sitio.
- Se guardan las últimas 200 por box en `/data/events/<box>.json`; borrar la box las borra.
- No se detectan los valores que completa el gestor de contraseñas del propio navegador.

## Secretos enlazados: trae tu propio gestor (experimental; Bitwarden y pass probados)

Un secreto enlazado no guarda ningún valor, solo un comando que lo imprime desde el gestor que ya usas. Cuando
un agente lo completa, el servicio de TrumanBox ejecuta el comando (con su propio usuario, nunca con el de la
box, y sin que el agente mande nada más que el nombre del secreto), escribe lo que imprimió y guarda el valor
solo en memoria: 10 minutos desde que se completó o desde la última vez que apareció en un resultado, para que
los snapshots posteriores se sigan limpiando (`TRUMANBOX_VAULT_LINK_TTL_S`). Nunca se escribe en disco.

```bash
docker exec trumanbox trumanbox secret link <box> <nombre> --site https://app.example.com \
  --from "pass show web/app" [--env-file /data/vault/env] [--json-field value] [--shell] [--no-check]
```

- **El comando** se separa como lo haría una consola (`shlex`) y se ejecuta **sin consola**, con la entrada
  estándar cerrada, por un máximo de 15 s (`TRUMANBOX_VAULT_LINK_TIMEOUT_S`). Su salida estándar, sin un salto
  de línea final, es el valor; `--json-field value` toma un campo de una salida JSON (sirve una ruta con
  puntos como `data.value`). `--shell` lo ejecuta en cambio con `/bin/sh -c`, para tuberías y variables. En la
  salida de error solo se buscan palabras que significan "bloqueado"; nunca se guarda ni se muestra.
- **Si falla** (código de salida distinto de 0, tiempo agotado, no instalado, salida vacía), el agente recibe
  `vault_unavailable` con el motivo (por ejemplo `exit status 1`), nunca la salida del comando.
- **Las credenciales del comando** (un token de cuenta de servicio, una llave de sesión) van en un archivo de
  entorno: líneas `CLAVE=valor`, del usuario del servicio y legible solo por él (`chmod 600`), o el enlace se
  rechaza. Por defecto `/data/vault/env` (o `TRUMANBOX_VAULT_ENV_FILE`); por enlace con `--env-file`. El
  comando recibe ese archivo y un entorno mínimo (`PATH`, `HOME`, `LANG`...), no el del daemon. Créalo desde
  tu máquina sin que los valores pasen por el historial de tu consola:

  ```bash
  docker exec -i trumanbox sh -c 'umask 077; cat > /data/vault/env' < mi-gestor.env
  ```
- **Llaves de sesión en memoria.** Una CLI de gestor que hay que desbloquear (`BW_SESSION` de Bitwarden,
  `OP_SESSION_<cuenta>` de 1Password) puede recibir su llave desde la memoria de TrumanBox en vez del archivo de
  entorno: `trumanbox secret env set NOMBRE` (escrita sin eco, por la entrada estándar, o `--run "COMANDO"`, que
  puede pedirte una clave en la terminal y cuya salida se guarda). El nombre debe contener SESSION, TOKEN,
  PASSWORD o SECRET. Se pierde al reiniciar, con `trumanbox secret lock` o el bloqueo automático;
  `trumanbox secret env list|clear`.
- **Un gestor bloqueado se distingue.** Si el comando falla y su salida de error dice que el gestor está
  bloqueado o sin sesión, el agente recibe `vault_unavailable` con `locked: true` y se le dice que te pida
  desbloquearlo.
- `link` ejecuta el comando una vez para comprobar que funciona (no muestra nada del valor), en el servicio de
  TrumanBox si está corriendo; `--no-check` se lo salta. `trumanbox secret list` muestra el comando, el archivo de entorno y el campo de cada enlace, nunca lo
  que tiene el archivo de entorno.
- **La CLI del gestor tiene que estar en el contenedor.** La imagen por defecto no las trae. Arma una imagen
  pequeña encima de ella e instala con esa (`install.sh --image mi-trumanbox`, o `image:` en tu archivo de
  compose):

  ```dockerfile
  FROM ghcr.io/nicolascarrasco/trumanbox:latest
  RUN apt-get update && apt-get install -y --no-install-recommends pass gnupg \
      && rm -rf /var/lib/apt/lists/*
  # 1Password:  COPY op /usr/local/bin/op          (el binario op para linux/amd64 o arm64)
  # Bitwarden:  RUN npm install -g @bitwarden/cli   (bw; Node viene en la imagen)
  #             COPY bws /usr/local/bin/bws         (CLI de Secrets Manager)
  # KeePassXC:  RUN apt-get update && apt-get install -y --no-install-recommends keepassxc-minimal
  # Vault:      COPY vault /usr/local/bin/vault
  ```

  El comando corre con el usuario del daemon (root en el contenedor): sus propios archivos
  (`~/.password-store`, `~/.gnupg`, un `.kdbx`) van en `/data/vault/` u otro lugar que el usuario de la box no
  pueda leer.

### Bitwarden (probado)

La CLI de Bitwarden (`bw`) necesita tu clave maestra para desbloquearse, y esa clave nunca debe pasar por el chat
de un agente. Así que la desbloqueas tú, desde una terminal, y TrumanBox guarda solo la llave de sesión que
resulta, **en memoria**: nunca en disco, y se pierde cuando TrumanBox se reinicia o corres `trumanbox secret lock`.
Probado con Bitwarden CLI 2026.11.2 contra un Vaultwarden propio; Bitwarden en la nube usa la misma CLI y los
mismos pasos, sin `bw config server`.

1. **Pon `bw` en la imagen** (así sobrevive a las actualizaciones) e instala con ella:

   ```dockerfile
   FROM ghcr.io/nicolascarrasco/trumanbox:latest
   RUN npm install -g @bitwarden/cli
   ```

   `docker build -t mi-trumanbox .` y luego `install.sh --image mi-trumanbox` (o `image:` en tu compose). El
   paquete de npm corre en amd64 y arm64 (Node viene en la imagen); el binario suelto de `bw` para Linux es solo
   amd64. Para probar sin imagen, `docker exec trumanbox npm install -g @bitwarden/cli` sirve hasta que el
   contenedor se recrea (una actualización).

2. **Guarda los datos de `bw` en el volumen**, donde el navegador de la box no los puede leer, e inicia sesión
   una vez:

   ```bash
   docker exec trumanbox sh -c 'umask 077; mkdir -p /data/vault/bitwarden; echo BITWARDENCLI_APPDATA_DIR=/data/vault/bitwarden >> /data/vault/env'
   # solo servidor propio o UE: docker exec -e BITWARDENCLI_APPDATA_DIR=/data/vault/bitwarden trumanbox bw config server https://vault.example.com
   docker exec -it -e BITWARDENCLI_APPDATA_DIR=/data/vault/bitwarden trumanbox bw login
   ```

   `bw login` te pide correo, clave maestra y código de dos pasos en tu terminal. La sesión queda en
   `/data/vault/bitwarden` (cifrada por Bitwarden; sobrevive a reinicios y actualizaciones).

3. **Desbloquea** (de nuevo después de cada reinicio de TrumanBox):

   ```bash
   docker exec -it trumanbox trumanbox secret env set BW_SESSION --run "bw unlock --raw"
   ```

   `bw` te pide la clave maestra en tu terminal; la llave de sesión que imprime va directo a la memoria de
   TrumanBox. `trumanbox secret env list` muestra que está (el nombre, nunca el valor); `trumanbox secret lock` o
   `trumanbox secret env clear` la olvida. `bw lock` (con el mismo `-e BITWARDENCLI_APPDATA_DIR=...`) también la
   deja inútil.

4. **Enlaza un secreto a un ítem**, por su id (en la bóveda web es el `itemId` de la dirección al abrir el ítem;
   o `bw list items --search tienda` ya desbloqueado):

   ```bash
   docker exec trumanbox trumanbox secret link work clave-tienda --site https://tienda.example.com \
     --bitwarden 2f1c5a0e-...   # agrega --bitwarden-field username o totp para esos campos
   ```

   `--bitwarden ITEM` equivale a `timeout 8 bw sync; bw get password ITEM`: `bw` nunca sincroniza solo, así que
   sin eso una clave que cambiaste en Bitwarden se escribiría vieja. Una sincronización que falla o no responde
   en 8 s usa la copia que `bw` ya tiene. La comprobación de `link` pasa por TrumanBox (que tiene la llave de
   sesión), así que desbloquea primero.

**Cuando Bitwarden está bloqueado** (tras un reinicio, `secret lock`, `bw lock`), `box_fill_secret` no escribe
nada y responde `vault_unavailable` con `locked: true` y un mensaje que le dice al agente que te pida
desbloquearlo y que nunca te pida la clave maestra en el chat. TrumanBox corre `bw` con `BW_NOINTERACTION=true`,
así que un `bw` bloqueado lo dice en vez de quedarse esperando una clave.

**Lo que se midió** (Vaultwarden desechable, cuenta e ítems falsos): completar toma cerca de 1,5 s (`sync` ≈ 0,8 s,
`get` ≈ 0,7 s); la página recibió la clave correcta (comprobado en la página comparando un hash, solo OK/FAIL);
todos los resultados MCP, el snapshot guardado y el registro de consola mostraron `[secret:<nombre>]` o
`[password]`, nunca el valor; una clave cambiada desde otro cliente se completó nueva en el siguiente intento;
con el servidor sin responder, se completó igual desde la copia de `bw` en unos 9 s; tras un reinicio se rechazó
como bloqueado.

**Inicio de sesión desatendido (llave de API).** `bw login --apikey` con `BW_CLIENTID` y `BW_CLIENTSECRET` (en la
bóveda web, Configuración, Seguridad, Llaves) inicia sesión sin el paso de dos factores, pero **no** desbloquea:
`bw unlock` sigue pidiendo la clave maestra. Desbloquear sin ti significaría guardar la clave maestra junto a los
datos de la bóveda (`bw unlock --passwordenv`), y quien copie el volumen tendría toda tu bóveda. No recomendado.
La llave de API sirve para el paso 2 si tu método de dos pasos es incómodo en una terminal. Si necesitas que
TrumanBox complete secretos tras reinicios sin ti, usa **Bitwarden Secrets Manager** (`bws`, un token de cuenta
de máquina limitado a los secretos que elijas, abajo) o secretos guardados sin frase de paso.

Usa una cuenta de Bitwarden o una colección de organización con solo lo que los agentes necesitan: mientras está
desbloqueada, quien pueda correr `docker exec` en el contenedor (root ahí puede leer la memoria de TrumanBox)
puede leer esa bóveda completa, como con cualquier llave de sesión.

### Recetas

| Gestor | Enlace | Credenciales (archivo de entorno) |
|---|---|---|
| 1Password | `--from "op read op://Bóveda/Ítem/password"` | `OP_SERVICE_ACCOUNT_TOKEN=ops_...` (una cuenta de servicio limitada a las bóvedas que el agente necesita) |
| Bitwarden Password Manager (probado) | `--bitwarden <id del ítem>` (arriba) | `BITWARDENCLI_APPDATA_DIR=/data/vault/bitwarden`; la llave de sesión con `trumanbox secret env set BW_SESSION --run "bw unlock --raw"`, solo en memoria |
| Bitwarden Secrets Manager | `--from "bws secret get <id del secreto>" --json-field value` (imprime JSON) | `BWS_ACCESS_TOKEN=...` (una cuenta de máquina) |
| KeePassXC | `--shell --from 'printf %s "$KPXC_PASSWORD" \| keepassxc-cli show -q -s -a Password /data/vault/agentes.kdbx "Tienda"'` (pide la clave de la base por la entrada estándar; solo con archivo llave: `keepassxc-cli show --no-password -k /data/vault/agentes.keyx -s -a Password ...` sin `--shell`) | `KPXC_PASSWORD=...` |
| pass / gopass | `--from "pass show web/tienda"` (o `gopass show -o web/tienda`) | `PASSWORD_STORE_DIR=/data/vault/password-store`, `GNUPGHOME=/data/vault/gnupg` (una llave sin frase de paso, o un agente corriendo) |
| HashiCorp Vault | `--from "vault kv get -field=password secret/tienda"` | `VAULT_ADDR=https://...`, `VAULT_TOKEN=...` |

Usa una cuenta del gestor que tenga solo lo que los agentes necesitan (una cuenta de servicio, una colección
aparte), no tu bóveda completa: quien ejecute `docker exec` en el contenedor puede correr el mismo comando.

## Contraseñas guardadas en el navegador de la box

La box corre un Chromium común (o Google Chrome), así que su propio gestor de contraseñas funciona como en tu
computador: inicias sesión una vez desde el visor y haces clic en **Guardar** cuando el navegador lo ofrece.
También puedes importar un CSV (Gestor de contraseñas, Configuración, Importar contraseñas: el archivo tiene
que estar dentro de la box, así que descárgalo ahí, y marca "Borrar el archivo" al terminar), o iniciar sesión
en el Chrome de la box con una cuenta de Google que sincroniza contraseñas.

**Qué puede hacer el agente con ellas.** Inicia sesión sin que nadie le dé la contraseña. Probado con el
Chromium de Debian y con Google Chrome:

- Cuando un inicio de sesión guardado calza con la página, el navegador completa usuario y contraseña al
  cargarla. El agente hace clic en el botón de entrar (`browser_click`) y listo.
- Cuando no (varias cuentas para el sitio, un campo que la página dibuja tarde), la lista de sugerencias es
  parte del navegador, no de la página: `browser_press_key` no la abre. El agente hace clic en el campo y la
  abre con el teclado real: `screen_click` en el campo, `screen_key {keys: "Down"}` y luego
  `screen_key {keys: "Return"}`.
- El navegador completa una contraseña guardada solo en el sitio donde se guardó, como un secreto de la box
  con `--site`.

**Qué ve el agente.** Las instantáneas muestran un campo de contraseña lleno como `[password]`; las capturas,
puntos. Un script igual puede leer el valor del campo (`browser_evaluate`: Playwright ejecuta los scripts como
gesto del usuario, así que el navegador entrega el valor): TrumanBox reemplaza el valor tal cual por
`[password]`, pero un agente que se proponga transformarlo antes (invertirlo, deletrearlo) lo obtiene. Es el
mismo límite de los secretos de la box: frena accidentes, no a un agente decidido.

**Qué les cierra TrumanBox a los agentes.** En Linux el navegador muestra todas las contraseñas guardadas en
claro, sin pedir la clave del sistema, a quien abra `chrome://password-manager`, y un script ejecutado en esa
página o en `chrome://settings` puede leerlas todas con las API privadas del navegador. Por eso, solo para los
agentes (la persona en el visor abre todo esto como siempre):

- `browser_navigate`, las pestañas nuevas y las ventanas emergentes hacia las páginas propias del navegador se
  rechazan (`page_not_allowed`), salvo la página de nueva pestaña, el historial, las descargas y la versión.
  Eso cubre `chrome://password-manager`, `chrome://settings` (autocompletar, medios de pago, direcciones), las
  páginas de extensiones y `passwords.google.com`. Una pestaña del agente que llegue ahí por otro camino
  (volver atrás en el historial, una redirección, teclas escritas en la pantalla) se cierra al tiro, y mientras
  tanto no se lee ni se hace clic en nada de ella.
- Mientras alguna pestaña de la box muestre credenciales guardadas (una persona usando el gestor, por
  ejemplo), las herramientas `screen_*` esperan (`credentials_page_open`), así que una captura nunca las
  muestra. Una llamada `screen_*` que abra una (la barra de direcciones, el menú del navegador) hace que esa
  pestaña se cierre y que el portapapeles se vacíe ("Copiar contraseña" está a una tecla).
- `browser_file_upload` rechaza archivos del perfil de la box (`path_not_allowed`): `Login Data` y `Cookies`
  guardan las contraseñas y las sesiones.
- `browser_run_code_unsafe` no se ofrece: su código corre en el proceso de Playwright, fuera de la página, y
  puede leer cualquier archivo que lea el servicio de TrumanBox (otras boxes, la llave de la bóveda). Con
  el ajuste `allow_run_code` ([settings.md](settings.md)) o `TRUMANBOX_ALLOW_RUN_CODE=1` vuelve a ofrecerse, solo para agentes a los que les confiarías la instalación
  entera.

El ajuste `agent_allow_pages` (o `TRUMANBOX_AGENT_ALLOW_PAGES`, separadas por comas, por ejemplo `chrome-extension://<id>`) les abre más páginas
internas a los agentes. Las páginas de credenciales no se pueden abrir así. Una política del navegador
(`URLBlocklist`) habría sido más simple, pero también le bloquea esas páginas a la persona.

**Lo que no cubre.** Tenlo claro antes de guardar contraseñas importantes en una box:

- **En disco equivalen a texto plano.** El navegador de la box guarda las contraseñas (también las
  sincronizadas) en su perfil, cifradas con la llave fija "basic" de Chromium, porque un contenedor no tiene
  llavero del sistema. Quien pueda leer el perfil (una terminal en el contenedor, el volumen de datos, un
  respaldo de él) puede leerlas. Los secretos de la box, en cambio, se cifran con una llave que la box no lee.
- **Una cuenta de Google sincronizada trae todas sus contraseñas.** Iniciar sesión en el Chrome de la box con
  tu cuenta de Google y sincronización pone ahí todas las contraseñas de esa cuenta, y el agente puede entrar
  a cualquiera de esos sitios. Prefiere una box sin sincronización, guardando solo lo que su trabajo necesita,
  o apaga la sincronización de contraseñas en esa box (configuración de Chrome, Tú y Google, Sincronización).
- **Las burbujas del navegador no son páginas.** La burbuja "¿Guardar contraseña?" tiene un botón que muestra
  la contraseña recién escrita, y el ícono de la llave en la barra de direcciones lista los inicios de sesión
  guardados del sitio. TrumanBox no puede distinguirlos en la pantalla; un agente que use `screen_*` justo
  después de que escribiste una contraseña nueva podría hacerles clic.
- **El portapapeles es compartido.** Si copias una contraseña en el visor, el agente puede pegarla en una
  página. TrumanBox vacía el portapapeles solo cuando él mismo cerró una página de credenciales.
- `passwords.google.com` pide la clave de Google antes de mostrar algo; la box puede tener esa clave guardada,
  así que igual queda cerrada a los agentes. Otras páginas de la cuenta de Google (`myaccount.google.com`) no.

**¿Contraseñas del navegador o secretos de la box?**

| | Guardada en el navegador de la box | Secreto de la box |
|---|---|---|
| Cómo se agrega | Guardar en el visor, importar un CSV, o sincronizar | `trumanbox secret set` o el panel, o un enlace a tu propio gestor |
| Qué hace el agente | Abre la página de inicio de sesión; el navegador la completa | `box_fill_secret {name, target}` |
| Completa | Usuario y contraseña, en el sitio donde se guardó | Cualquier campo (contraseña, RUT, número de cliente), en los sitios que indiques |
| En reposo | Perfil, llave fija y pública | `/data/vault/`, llave fuera del alcance de la box; los enlazados nunca en disco |
| Resultados limpiados | Campos de contraseña (`[password]`) | El valor y sus variantes, en cualquier parte |

Usa las contraseñas del propio navegador para los inicios de sesión de todos los días de una box a la que ya
le confías esas cuentas: no piden configuración y además te sirven a ti en el visor. Usa secretos de la box
para los valores que importan más, para los que no son contraseñas, y cuando los quieras cifrados fuera del
alcance de la box o guardados en tu propio gestor.

## Bitwarden en el visor

Una box es un Chromium de verdad, así que también puedes instalarle la extensión de Bitwarden desde el visor,
como en tu propio computador: abre el visor de la box, ve a la Chrome Web Store, agrega Bitwarden e inicia
sesión en tu bóveda ahí. Después completas tú las contraseñas en el visor cuando un agente te pasa el control
(`box_view`). Ten claro lo que implica: la extensión, y mientras esté desbloqueada tu bóveda, viven en el
perfil de esa box, que el agente maneja. Bloquéala (o pon un tiempo de bloqueo corto) al terminar, y no lo
hagas en una box que lee correos o páginas no confiables. El agente no usa la extensión; lo que completa por
nombre son los secretos de la box.
