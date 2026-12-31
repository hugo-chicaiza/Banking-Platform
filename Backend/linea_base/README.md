# Línea base de las dos bases

Estructura completa de CooperativaDB y SeguridadDB a 30/12/2026, con las migraciones
hasta `202612301700` incluidas. Sin datos, usuarios, inicios de sesión ni permisos.

| Archivo | Contenido |
|---|---|
| `cooperativa.sql`, `seguridad.sql` | Guiones generados con sqlpackage; no se editan |
| `inventario.md` | Cada tabla, su grupo (propia o común) y el motivo |

## Crear una base vacía

```bash
sqlcmd -S <servidor> -d master -b -I -f 65001 -v DatabaseName=<base_vacia> -i cooperativa.sql
```

Después: los permisos y usuarios del entorno (fase 4 de multientidad) y las semillas.
Las migraciones de fecha igual o anterior ya están en el guion: no se vuelven a aplicar.

## Regenerar

`gh workflow run restaurar-bd.yml --ref <rama> -f modo=linea-base -f base=CooperativaDB`.
Restaura el último respaldo, genera los guiones, los aplica a bases vacías, falla si
quedan diferencias y los deja como artefacto.
