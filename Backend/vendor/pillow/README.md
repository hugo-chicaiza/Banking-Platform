# Pillow para CPython 3.14 x86-64

Binarios originales de Pillow para Linux y Windows, publicados el 23 de diciembre de 2026 en el índice nocturno que usa el mantenedor. Conservan nombre, metadatos, licencia y contenido del proveedor.

- [Compilación oficial de Pillow](https://github.com/python-pillow/Pillow/actions/runs/51221326547), fuente `89acc911ac69e96b4e1ae730427c8c8f55adc59d`. Los dos archivos coinciden con los artefactos de ese workflow y con los hashes del índice.
- [Corrección oficial](https://github.com/python-pillow/Pillow/commit/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08), incluida en la fuente de la compilación.
- [Índice del proveedor](https://pypi.anaconda.org/scientific-python-nightly-wheels/simple/pillow/). La ruta nocturna puede cambiar sus archivos sin cambiar el nombre. El lock referencia una copia fija y comprueba SHA-256.

| Plataforma | SHA-256 |
|---|---|
| Linux x86-64 glibc ≥ 2.27 | `54abef1a9de9702c5cc99e483e2d46335e9f7677010962254e6fbf1d631de5ff` |
| Windows AMD64 | `69d86f7617219f6ab4ae550e25006db51bb9617328ab4b9245f9ed8b6546d4f8` |

Los locks mantienen la descarga por hash y la instalación solo de wheels. Durante este pin temporal se admiten las plataformas de los binarios de la tabla. La auditoría estricta usa OSV porque PyPI aún no tiene metadatos para la versión nocturna.

Al publicarse una versión estable corregida, retire las restricciones temporales de `requirements.in` antes de regenerar ambos locks con el candidato estable y retire estos archivos.
