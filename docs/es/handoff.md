# Responderle a un agente desde el teléfono

A veces un agente necesita algo que solo tienes tú: un sí antes de enviar algo, el código que te acaba de
mandar el banco por SMS, o tus manos en una pantalla de inicio de sesión. En vez de un enlace largo al visor y
un "avísame cuando termines", el agente puede pedir justo eso, y tú respondes desde el teléfono en segundos.

## Cómo funciona

1. El agente llama a `box_view` con `ask`:
   - `approve` y una `question` ("¿Envío la factura al cliente?");
   - `code` y qué código es ("Código SMS del banco"), después de hacer clic en el campo donde va;
   - `takeover` y qué hacer ("Inicia sesión con tu cuenta; pide un captcha").
2. Te deja un enlace corto, `/h/<id>`, en su respuesta, donde sea que estés hablando con él. El enlace está
   detrás del login del panel.
3. La página muestra qué pide el agente, en qué box y sitio, y una imagen en vivo de la pantalla de la box.
   Después:
   - **approve**: dos botones grandes, **Aprobar** y **Rechazar**, y una nota opcional para el agente;
   - **code**: un campo que el teléfono llena desde el SMS cuando puede (`one-time-code`). TrumanBox lo escribe
     en el campo con foco de la box y, si dejas marcada la casilla, presiona Enter;
   - **takeover**: el enlace se salta la página y abre directo la pantalla de la box, con el pedido arriba. Haz
     el paso ahí y toca **Listo, que siga el agente**; te quedas en la pantalla.
4. El agente lee tu respuesta con `box_handoff_status {id, wait}`: la llamada te espera hasta dos minutos, así
   el agente sigue apenas respondes. `pending`, `approved`, `denied`, `done` o `expired` (nadie respondió en 30
   minutos), más tu nota. Si haces el paso y se te olvida tocar Listo, el agente nota que la página avanzó y
   mira por su cuenta. Mientras el pedido está abierto, la ventana del agente sigue abierta y la box no se
   duerme, por mucho que el agente lleve esperando.
5. Un paso que viene en partes (una verificación y después una contraseña) usa **un solo enlace**: el agente
   reabre el mismo pedido con la parte siguiente (`box_view {handoff_id}`) y la pantalla o página que tienes
   abierta la muestra, con una vibración corta.

## Lo que el agente nunca ve

Un código que escribes en la página va directo a la box. No se guarda en ningún lado, las respuestas de las
herramientas del agente no lo incluyen y, durante 10 minutos, cualquier resultado que lo mostraría dice
`[code]`. Las capturas de pantalla son píxeles y no se limpian, igual que con los
[secretos de la box](secrets.md).

Solo tú, con sesión en el panel, puedes responder un pedido. Un token de agente recibe `401` en esas rutas, así
que un agente no puede aprobar su propia pregunta.

## En la pantalla, con el dedo

El visor funciona con toques ([Desde el teléfono](remote-access.md#desde-el-teléfono)). Tres controles de la
barra de abajo ayudan con los pasos delicados:

| Control | Qué hace |
| --- | --- |
| **Seleccionar** (en vez de Desplazar) | Un dedo arrastra como con el botón del mouse apretado. Mantener el dedo medio segundo y después moverlo también arrastra: apretar, mantener, mover, soltar. El movimiento llega a la box en pasos cortos, así que los deslizadores y las listas de arrastrar y soltar siguen al dedo |
| **Fijar** | Dos dedos dejan de hacer zoom y de mover la vista, para que un segundo dedo cerca de un deslizador no se tome como pellizco |
| **2×** | Acerca al doble del tamaño ajustado alrededor del último lugar que tocaste; otro toque vuelve a ajustar |

TrumanBox no resuelve captchas ni verificaciones. Te los pone delante, cómodos.

## Con el panel abierto

Un pedido nuevo hace parpadear el título de la pestaña y vibrar el
teléfono. Los pedidos abiertos también aparecen en la tarjeta de la box.
