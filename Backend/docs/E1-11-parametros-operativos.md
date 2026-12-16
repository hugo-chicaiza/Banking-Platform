# E1-11 · Límites operativos institucionales

Los feriados de E1-11 son los de develop (#619, #620) y se documentan y prueban allí (`feriados.py`, `test_feriados.py`); esta rama no los modifica. Aquí solo se describen los límites.

Las rutas de límites y sus ejemplos están en el [OpenAPI versionado](../contract/parametros.json) y en [examples/e1-11](../contract/examples/e1-11). Los ejemplos son ficticios. El alta y la edición de límites devuelven 202 con la solicitud E0-08. Se usa PAR-EDITAR con el objetivo LimiteOperacion y el permiso de aprobación parametros:aprobar. La aplicación comprueba nuevamente versión y vigencia bajo bloqueo y registra `PAR_LIMITE_REGISTRADO`. Los cambios a reglas históricas se hacen mediante otra vigencia. Toda mutación exige ADMIN y Matriz operativa activa.

## Configuración y dependencias

- E1-11 es propietario de `E111_GRUPOS_WORKOS`: un objeto JSON de roles canónicos verificados de WorkOS a GrupoID institucional positivo. La API acepta grupos presentes en ese mapeo. `limites.grupos_autorizados` traduce los roles autenticados a grupos; Caja (E7) la consume y no redefine el ajuste. Los valores corresponden a la institución y requieren confirmación previa al uso de reglas específicas por grupo.
- `GET /api/v1/parametros/limites-operacion/grupos` (ADMIN, SUPERVISOR, ASESOR) devuelve los grupos que acepta `grupoId`, cada uno con sus roles de WorkOS, leídos del mismo `E111_GRUPOS_WORKOS` con que se valida la propuesta (`GRUPO_NO_CONFIGURADO`). Sin grupos vinculados devuelve `[]`: los límites solo pueden ser por agencia o globales. No incluye usuarios ni datos personales.
- Los controles institucionales se aplican a depósitos y retiros de ventanilla mediante `usp_AutorizarOperacion` (E7, `202612021400`) y `cuentas.repository.limite_institucional`, con la misma vigencia y precedencia (agencia > grupo > global). Caja conserva el bloqueo de la cuenta durante la lectura de acumulados y el registro. La cuantía que exige segunda persona se resuelve con la aprobación monetaria de Caja; la aprobación de una regla de límites es una acción diferente.

## Migraciones

Los feriados nacionales ya están en develop (#619, #620) y no requieren migración de CooperativaDB; su evento `PAR_FERIADO_EDITADO` lo registra `202612021100_parametros_feriado_evento`. Por eso la migración mixta `202611301630` se retiró y esta rama solo aporta los límites institucionales:

- CooperativaDB `202612030900_e111_limites_operacion`: `Parametros.LimiteOperacion` con sus restricciones, único activo por alcance y fecha de inicio (`UX_LimiteOperacion_Alcance`) e índice filtrado que cubre la consulta del autorizador de E7 (`IX_LimiteOperacion_Vigente`). En una base que ya tenga la tabla solo agrega lo que falte. El DOWN se niega si hay límites registrados.
- SeguridadDB `202612030900_e111_limite_evento`: `PAR_LIMITE_REGISTRADO`. El DOWN conserva el tipo si ya se usó.

Reglas de las cuatro (UP y DOWN):

- **Atómicas:** tabla, restricciones e índices van en una sola transacción. Antes de confirmar se comprueba que estén las cuatro piezas; si algo falla (incluida una fila existente que no cumple una restricción), no queda nada.
- **Base destino:** exigen `SESSION_CONTEXT('migration_database') = DB_NAME()` y que la base sea `CooperativaDB` o `SeguridadDB`, según el caso (57718). Un laboratorio local se acepta solo con autorización explícita (`EXEC sys.sp_set_session_context N'migration_lab_database', <base>`), con `_Lab` en el nombre y fuera de Azure SQL (`EngineEdition` distinto de 5 y 8).
- **Sin transacción previa** (57719): se rechaza sin revertir ni confirmar la transacción de quien llama. **Consecuencia:** el ejecutor E0-01 siempre tiene una transacción abierta (pyodbc sin autocommit, comprobado), así que estas migraciones se aplican con sqlcmd o SSMS en autocommit, y no con `python -m app.core.migraciones aplicar`.
- Archivos en UTF-8 sin BOM con fin de línea LF; los mensajes con tildes usan literales `N''`.
- Las UP ya están aplicadas en Azure y no se modifican. Las dos DOWN aplican las mismas garantías (57719, destino 57713/57717, base o laboratorio 57718) con estructuras distintas: la de CooperativaDB valida en secuencia con variables con nombre y la de SeguridadDB recorre una tabla ordenada de precondiciones con un único `THROW`. Conservan la reversión: se niegan si hay límites registrados y mantienen el tipo de evento si ya se usó.
- La precedencia y el desempate de `cuentas.repository.limite_institucional` coinciden con el autorizador E7 aun con varios grupos (prueba SQL en ambas ramas).

La implementación anterior de feriados de esta rama (con `Feriado.Anulado`) se retiró al actualizar sobre develop; los feriados vigentes y sus pruebas son los de develop. `E111_GRUPOS_WORKOS` pertenece a E1-11; Caja (E7) lo consume mediante `limites.grupos_autorizados` y no lo redefine.
