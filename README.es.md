# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**Modelado de personajes en Blender con Codex.** Puedes partir de una descripción escrita, una hoja de referencia con vistas de frente, de perfil y de espaldas o una malla que quieras editar. Loopwright conserva intacto el material original y guarda las imágenes renderizadas, las mediciones y el historial de revisiones de cada ejecución.

| Punto de partida | Comando | Qué puedes hacer |
| --- | --- | --- |
| Una idea para un personaje | `create` | Define la altura, la complexión, el pelo y los colores de un personaje editable. |
| Imágenes de referencia | `reference` | Ajusta las proporciones a las vistas alineadas y comprueba la silueta desde cada ángulo. |
| Un modelo existente | `edit` | Inspecciona la malla, ajusta las partes seleccionadas o cambia la topología sin superar el límite de caras. |

## Primeros pasos en Codex

Abre la carpeta raíz del proyecto en Codex. Invoca la [habilidad del proyecto](.agents/skills/loopwright/SKILL.md) con `$loopwright` y describe qué quieres cambiar y qué quieres conservar.

> `$loopwright` Usa las vistas adjuntas de frente, de perfil y de espaldas. Intenta llegar a 100 000 cuadriláteros sin reducir la malla. Compara el rostro, el pelo y la ropa con los originales y muestra las principales diferencias que persisten.

Codex puede repartir el trabajo entre [cinco roles](.agents/skills/loopwright/references/team.md) dedicados a la planificación, las referencias, el modelado, el arte técnico y la revisión independiente. Blender se ejecuta en tu equipo. La interfaz de línea de comandos (CLI) independiente no inicia un equipo de agentes ni llama a ningún modelo en la nube.

## Configurar Blender y Python

Necesitas Python 3.10 o posterior y Blender. El proyecto se ha probado con Blender 4.2.15 LTS. Desde la raíz del proyecto, instala las dependencias y comprueba el entorno.

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

Si tu sistema usa `python3`, utiliza ese comando en todos los ejemplos. Asegúrate de que `blender` esté en `PATH` o copia [.env.example](.agents/skills/loopwright/.env.example) como `.env` en la misma carpeta. Las rutas de este archivo son relativas al directorio que lo contiene. Mantén el archivo en privado. Los atajos para ejecutar la CLI son `.\loopwright.cmd` en Windows y `sh ./loopwright` en macOS y Linux.

## Probar los tres flujos de trabajo

El primer ejemplo crea un viajero. Para el segundo, proporciona tres imágenes alineadas. El tercero usa la esfera incluida y permite expresamente reducir la malla a 2000 triángulos. Añade `--plan` a un comando de modelado para revisar la configuración antes de iniciar Blender.

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

El modelo inicial incluido es un viajero estilizado con piezas independientes, materiales básicos y coordenadas UV. Los rasgos anatómicos distintivos, los retratos realistas, la ropa detallada y el rigging requieren trabajo adicional de modelado y revisión.

### Controles de la malla

- `--topology keep` conserva la topología original. Elige `triangles` o `quads` para solicitar una conversión.
- `--faces` establece una cantidad objetivo, `--face-limit` limita el número de polígonos y `--max-triangles` limita el número de triángulos tras la triangulación.
- La reducción está desactivada de forma predeterminada. Para permitirla, usa `--reduce` junto con un límite de caras. Indicar solo el número de caras no autoriza la reducción.
- `--prompt` acepta instrucciones breves sobre la malla en inglés o chino. Las opciones explícitas funcionan en cualquier idioma.

### Imágenes de referencia y retratos

Si las fotos se tomaron en ángulo, sigue primero la [guía de preparación de vistas ortográficas](.agents/skills/loopwright/references/ortho.md). Comprueba la versión y la pose del personaje, reconstruye las vistas que faltan y marca las zonas inferidas. Alinea la lámina preparada con `ortho` y pasa el directorio revisado a `reference --ortho`.

Conserva las fotos originales como referencia para las mediciones. Usa vistas distintas para el ajuste y la comprobación. Utiliza `calibrate` y `refine` para ajustar un mismo modelo de cabeza a todas las vistas, `retain` para comparar versiones y `occlusion` para comprobar cómo afecta la ropa a las mediciones. La detección automática de puntos de referencia faciales requiere [dependencias opcionales](requirements-face.txt) y un detector local. Consulta la [guía de ajuste fino](.agents/skills/loopwright/references/refinement.md).

Para un diseño o una hoja de vistas, usa `--face-pins examples/face-pins.json` con `create` o `reference`. Sustituye las [medidas de ejemplo](examples/face-pins.json) por las tuyas. Si las fotos muestran expresiones distintas, indica el nombre de una cámara de tipo `fit` en `primary_view` en el archivo de configuración facial. Se evalúan por separado las cejas, los ojos, la nariz y los labios. Las fotos `check` se reservan para la verificación.

## Revisar el resultado

Abre `result.json` en el directorio de la ejecución. Comprueba la salida en `output`, las vistas renderizadas en `views` y los datos que respaldan el resultado en `evidence`. El estado `draft` indica que aún queda algún objetivo por cumplir. `verified` significa que se han superado las comprobaciones automáticas. El estado `accepted` requiere que se haya registrado una revisión. Una ejecución con el estado `failed` no ha generado ningún candidato válido.

| Qué comprobar | Comando |
| --- | --- |
| Vistas de frente, de perfil y de espaldas a la misma escala | `inspect-ortho MODEL.blend --portable --output runs/views` |
| Vistas de la cabeza y el cuerpo tras ajustar el rostro | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| Intersecciones dentro de cada componente conexo de la malla, triángulos degenerados y cuadriláteros plegados | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| Comparar píxeles de la foto original y el render con la cámara calibrada | `photo --run runs/face --panels --output runs/pixels` |
| Vincular una expresión entre mallas con topología coincidente | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[Guía de fotos y expresiones](.agents/skills/loopwright/references/photo.md) · `--panels` incluye recortes de las fotos originales. Mantenlos en privado. Con una cámara calibrada, `photo --fit-material Head` guarda una copia con el material ajustado. La coincidencia RGB mide el color en esa vista. Revisa la geometría y los demás ángulos por separado.

Indica los nombres reales de las mallas después de `--include`. Comprueba visualmente los solapamientos entre piezas independientes. Los errores de proyección miden la alineación en el plano de la imagen y no bastan para demostrar un parecido exacto en 3D.

El archivo maestro editable está en formato BLEND. Entre los formatos de exportación opcionales se incluyen OBJ, GLB y FBX. La exportación a GLB triangula la malla. Comprueba los materiales, los pesos y el comportamiento de la importación en la aplicación de destino.

[Modelado de personajes](.agents/skills/loopwright/references/character.md) · [CLI y revisión](.agents/skills/loopwright/references/automation.md) · [Ejemplos](examples/README.md)

Ejecuta `python -B -X utf8 tests/run_all.py` para iniciar el conjunto de pruebas sin conexión.

## Licencia

[MIT](LICENSE)
