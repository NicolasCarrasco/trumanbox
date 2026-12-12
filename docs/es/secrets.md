# Secretos de la box

Algunos formularios piden un dato que prefieres no pegar en un chat: un RUT, una contraseña, un número de
cliente. Los secretos de la box permiten que un agente los complete **por nombre**. Guardas el valor una vez,
por box; el agente le pide a TrumanBox que escriba `rut` en un campo, y el valor nunca aparece en nada de lo
que el agente lee.

```bash
# guardarlo (el valor sale de un archivo o de la entrada estándar, nunca de la línea de comandos)
docker exec -i trumanbox trumanbox secret set work rut --site https://app.example.com < rut.txt
# o escribirlo sin que se vea
docker exec -it trumanbox trumanbox secret set work clave-tienda --site https://tienda.example.com
```

Después el agente, en ese sitio:

```
box_fill_secret {box: "work", name: "rut", target: "e12"}
→ Filled rut into input "RUT" (e12). You never see the value: in snapshots it shows as [secret:rut].
```

## Con qué puedes contar

- **Solo tú escribes secretos.** Con `trumanbox secret set` dentro del contenedor, o con la API del panel
  mientras tienes la sesión del panel abierta. No hay herramienta MCP que guarde, cambie o lea un valor, y las
  rutas HTTP rechazan el token del agente, incluso para listar nombres.
- **El agente ve nombres, no valores.** `box_info` y `box_secrets` listan el nombre y los sitios de cada
  secreto. `box_fill_secret` responde qué campo completó y si el campo quedó con el valor, nunca el valor.
- **Todo resultado se limpia.** Antes de que algo vuelva al agente, TrumanBox reemplaza cada valor guardado de
  cada box por `[secret:<nombre>]`: en snapshots, texto de la página, resultados de `browser_evaluate`,
  mensajes de consola, peticiones de red, títulos y URLs de pestañas, mensajes de error, `box_info` y
  `boxes_list`. También atrapa variantes simples: codificado para URL, escapado en JSON o HTML, base64, y las
  letras y dígitos del valor con o sin puntos, guiones o espacios entre medio (un RUT guardado como
  `12345678-5` también se oculta cuando la página muestra `12.345.678-5`). Los valores de una box a la que un
  token de box no llega aparecen como `[secret]`, sin nombre.
- **Los campos de contraseña quedan ocultos.** Los snapshots de Playwright muestran lo que tiene un campo de
  contraseña. TrumanBox lee los campos de contraseña de la página donde actuó la llamada y reemplaza sus
  valores por `[password]`, así que una contraseña que escribiste en el visor no vuelve al agente.
- **Un secreto solo se completa en sus sitios.** Con `--site https://app.example.com`, `box_fill_secret`
  rechaza (`site_not_allowed`) cualquier campo cuya página (o frame) tenga otro origen, y no escribe nada.
  `https://*.example.com` acepta el dominio y sus subdominios. Un secreto sin sitios se completa en cualquier
  página https y en `http://localhost`; pon un sitio a todo lo que importe, para que una página que manipule al
  agente no logre que tu valor se escriba en su propio formulario.
- **Se escribe como una persona.** El valor se escribe tecla por tecla (cada tecla dispara los manejadores de
  la página, así que las máscaras y validadores funcionan). A ritmo natural tarda lo que tardaría una persona,
  como mucho unos segundos. Lo que el campo tenía antes se reemplaza. No se envía nada: el agente hace clic en
  el botón.
- **Cifrado en disco, fuera del alcance de la box.** Los secretos viven en `/data/vault/<box>.json` (modo
  0600, en una carpeta 0700 del usuario del daemon, no del usuario Linux de la box, así que el Chromium de la
  box no puede leerlos). Cada valor va cifrado y autenticado con una llave en `/data/vault/key`; define
  `TRUMANBOX_VAULT_KEY_FILE` para dejar la llave fuera del volumen de datos. Los nombres y sitios no van
  cifrados.

## Lo que no hace

Tenlo claro antes de guardar nada:

- **Las capturas son píxeles.** `screen_capture` y `browser_take_screenshot` muestran lo que muestra la
  pantalla. Un campo de contraseña muestra puntos; un campo de texto común muestra el valor que se completó.
  TrumanBox no difumina imágenes. Si el agente no debe ver un valor ni en pantalla, guárdalo solo para campos
  de contraseña, o pídele al agente que no capture esa página.
- **Evita accidentes, no a un agente decidido.** La limpieza oculta el valor y sus variantes simples. Un agente
  que se proponga sacarlo, por ejemplo usando `browser_evaluate` para invertirlo o deletrearlo carácter por
  carácter, puede obtenerlo de la página: una vez escrito, el valor está en la página. Dentro de una box el
  agente actúa como tú, así que dale a cada box solo los secretos que su trabajo necesita, y limita a sus
  sitios los que importan.
- **Los archivos en disco no se limpian.** Lo que guardan las herramientas del navegador (archivos de
  snapshot, PDFs, descargas, archivos escritos con el argumento `filename`) queda tal cual en las carpetas de
  salida y descargas de la box. Un agente que pueda leer esas carpetas por otro medio (una terminal en la
  misma máquina) puede leer lo que contienen.
- **No se pueden guardar valores de menos de 4 caracteres**: no se distinguen del texto común.
- **Los campos de contraseña dentro de frames de otro origen, y los que se cambiaron a "mostrar contraseña",**
  no se reconocen como contraseñas. Los secretos guardados igual se limpian donde aparezcan.
- **El sitio que recibe el valor lo ve.** Esa es la idea: TrumanBox se lo oculta al modelo, no al sitio que
  estás completando.

## Administrar secretos

| Dónde | Cómo |
|---|---|
| CLI | `trumanbox secret set <box> <nombre> [--site ORIGEN ...] [--stdin]`, `trumanbox secret list [box] [--json]`, `trumanbox secret rm <box> <nombre>`. `set` lee el valor de la entrada estándar (se quita el salto de línea final) o, en una terminal, lo pide dos veces sin mostrarlo. Guardar de nuevo un nombre reemplaza el valor y los sitios |
| API (solo con la sesión del panel) | `GET /api/boxes/<box>/vault`, `PUT /api/boxes/<box>/vault/<nombre>` `{"value": "...", "sites": ["https://..."]}`, `DELETE /api/boxes/<box>/vault/<nombre>`. Ninguna ruta responde con un valor |

Los nombres son letras minúsculas, dígitos, puntos, guiones y guiones bajos, hasta 40 caracteres. Una box
guarda hasta 50 secretos. Borrar una box borra sus secretos; reiniciarla los conserva, igual que sus notas.

Para llevar los secretos a otra máquina, copia `/data/vault/` con su `key` (o el archivo que indique
`TRUMANBOX_VAULT_KEY_FILE`). Sin la llave los valores no se pueden abrir: hay que guardarlos de nuevo.

## Bitwarden

**Hoy, a mano.** Una box es un Chromium real, así que puedes instalarle la extensión de Bitwarden desde el
visor, como en tu computador: abre el visor de la box, entra a la Chrome Web Store, agrega Bitwarden e inicia
sesión en tu bóveda ahí. Después completas tú las contraseñas en el visor cuando un agente te pasa el control
(`box_view`). Ten claro lo que implica: la extensión, y mientras está desbloqueada tu bóveda, viven en el
perfil de esa box, que el agente maneja. Bloquéala (o pon un tiempo de bloqueo corto) al terminar, y no lo
hagas en una box que lee correos o páginas de desconocidos. El agente no usa la extensión; lo que completa
por nombre son los secretos de la box.

**Más adelante, como almacén.** El almacén detrás de los secretos es una interfaz
(`trumanbox.vault.Backend`: `list`, `reveal`, `put`, `remove`), que se elige con `TRUMANBOX_VAULT_BACKEND`
(hoy solo `local`). Un almacén de Bitwarden asociaría los secretos de una box a los elementos de una carpeta o
colección de Bitwarden y los leería con la CLI `bw` (`bw get item`), con la llave de sesión en manos del
daemon, nunca de la box. Preguntas abiertas antes de construirlo: desbloquear tras un reinicio sin dejar la
contraseña maestra en disco, y una caché para que la limpieza no llame a `bw` en cada resultado. No está
construido.
