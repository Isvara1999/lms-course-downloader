# Caso de estudio: un error que las capturas revelaron

[English](case-study.md) | **Español**

## Contexto

Para el README quería capturas de la interfaz. Como no podía mostrar cursos reales, se construyó una demo con un
Canvas simulado y datos inventados, y se automatizó la toma de capturas.

## Qué se vio

En la captura de un archivo que había fallado, el diagnóstico decía *"Bloqueo anti-bots"*. El problema real era
otro: el servidor había devuelto una página de login en lugar del PDF.

## Causa

Al revisar la función `diagnostico()` de [`frontend/app.js`](../frontend/app.js) aparecieron dos defectos:

1. La cadena `if / else if` **asignaba** el texto (`d = ...`) en lugar de acumularlo. Eso borraba el aviso
   *"este archivo antes se descargaba bien"* justo en los errores 404, el caso para el que existe ese aviso.
2. La función decidía por **palabras sueltas del mensaje**. El texto del error de contenido inválido incluía la
   palabra "bloqueo" y activaba el diagnóstico equivocado.

## Arreglo

La causa ahora se decide primero por el **tipo de error** (`invalido`, `bloqueo`, `404`, `timeout`...), que es un dato
estructurado, y los textos se acumulan en lugar de sobrescribirse.

## Cómo se evita que vuelva

[`tests/test_frontend.py`](../tests/test_frontend.py) ejecuta esa función con Node, sin navegador, y comprueba los
casos que fallaron. Corre en cada `push` junto con el resto de las pruebas.

## Lo aprendido

- Una captura de pantalla revisada con atención también funciona como prueba.
- La lógica de interfaz que no depende del DOM se puede probar con Node sin montar un navegador.
- Clasificar por un tipo explícito es más robusto que buscar palabras en un texto escrito para personas.

Enlaces: [commit del arreglo](https://github.com/Isvara1999/lms-course-downloader/commit/aea2bb6).
