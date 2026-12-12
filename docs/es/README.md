# Documentación de TrumanBox

Páginas cortas, pensadas para hacer cosas. Parte por arriba y detente cuando tu agente ya esté trabajando.

| Página | Cuándo la necesitas |
|---|---|
| [Inicio rápido](quickstart.md) | Instalar (con un prompt a tu agente, o a mano), iniciar sesión y darle la primera tarea a tu agente |
| [Instalar con tu agente](../install-with-your-agent.md) | La página que sigue tu agente cuando pegas el prompt de instalación. Escrita para el agente, en inglés; tú también puedes leerla |
| [Conecta tu agente](connect-your-agent.md) | La configuración para Claude Code y Codex CLI, el bloque genérico y lo que viene |
| [Instrucciones para tu agente](agent-instructions.md) | Por qué no necesitas ninguna, y un bloque opcional para `AGENTS.md` o `CLAUDE.md` |
| [Casos de uso](use-cases.md) | Lo que un agente puede hacer con una box, caso por caso, cada uno probado y medido |
| [Iniciar sesión en los sitios](logging-in.md) | Entrar a tus cuentas dentro de una box, y qué queda guardado |
| [Secretos de la box](secrets.md) | Datos que un agente completa por nombre sin verlos: un RUT, una contraseña. Enlazados a 1Password, Bitwarden, pass y otros |
| [RDP](rdp.md) | Abrir la pantalla de una box con un cliente de escritorio remoto |
| [Boxes](boxes.md) | Crear, detener, borrar y respaldar; autonomía y dormir; dónde viven los datos |
| [Ajustes y registro de actividad](settings.md) | `settings.json`: cada ajuste, por box, desde el panel, la CLI o el archivo; qué hicieron los agentes, llamada por llamada, sin contenido |
| [Actualizar](updating.md) | Actualizar (tu agente puede hacerlo), fijar una versión, volver atrás |
| [Correrlo en un servidor](cloud.md) | Un VPS paso a paso: tamaño, Docker, Tailscale, firewall, actualizaciones, respaldos cifrados |
| [Acceso remoto](remote-access.md) | Llegar a TrumanBox desde otra máquina sin exponerlo: qué camino para tu caso |
| [Solución de problemas](troubleshooting.md) | Algo está caído o no conecta |
| [Usar TrumanBox con seguridad](security.md) | Qué puede y qué no puede hacer un agente, qué cuentas van en cada box, inyección de instrucciones |
| [Preguntas frecuentes](faq.md) | Respuestas cortas |

Referencia, para quienes contribuyen o tienen curiosidad (en inglés):

| Página | Qué es |
|---|---|
| [Arquitectura](../ARCHITECTURE.md) | El contrato entre las partes: procesos, puertos, datos, rutas HTTP, herramientas MCP y modelo de seguridad |
| [Pasarela MCP](../MCP.md) | Sesiones, revisiones del protocolo y errores |
| [Plugin de Claude Code](../../plugin/README.md) | Comandos, opciones y el panel lateral |

In English: [docs/](../README.md).

Nota: el panel de TrumanBox está en español y en inglés. Estas páginas citan los botones con su nombre en
español (**Abrir visor**, **Conectar**).
