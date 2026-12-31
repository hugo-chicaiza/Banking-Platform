# BPM-I01 · Despliegue sin detener las operaciones de crédito

Reglas y configuración: [BPM-I01-niveles.md](BPM-I01-niveles.md). Guiones en `scripts/sql/bpm_i01/`, para SSMS.

**El ambiente vigente es `backend-dev2`.** Todo este procedimiento se hace en las bases que usa ese App Service.

**Fusionar en `develop` lo despliega solo** (`develop_backend-dev2.yml`), así que las migraciones van antes. Mientras
`develop_backend-dev.yml` siga activo, la misma fusión despliega también en `backend-dev`: si alguien lo usa y tiene
bases distintas, necesita las mismas migraciones; si está retirado, conviene desactivar ese workflow.

## Qué cambia en cada momento

| Operación | Migraciones aplicadas, código anterior | Código nuevo, sin configurar | Con `aprobadores` vigente |
|---|---|---|---|
| Otorgamiento dentro de una banda | Igual | Igual: rige el nivel del rol | Solo aprueba quien figura |
| Otorgamiento sobre la última banda | Igual | **Espera al Consejo** | Consejo |
| Sujeto a cupo o vinculado | Igual | **Espera al Consejo**, desde que se registra el vínculo | Consejo |
| Refinanciamiento o reestructuración | Igual | **Espera al Consejo o a la Gerencia** | Consejo o Gerencia |

La espera dura lo que se tarde en aprobar `aprobadores`. Por eso todo se prepara antes y se configura en la misma
ventana. No se omite la exigencia mientras falta configurar: aprobaría sin el órgano que corresponde.

## Precondiciones para fusionar

- [ ] CI completo en verde y ponderación validada por la persona responsable de la HU.
- [ ] Servidor y base de `backend-dev2` identificados (resultado 12 de `verificar_catalogo.sql`).
- [ ] Catálogo contrastado sin diferencias, antes y después de las migraciones.
- [ ] Respaldo confirmado y migraciones aplicadas y registradas.
- [ ] Listas de aprobadores acordadas en cada cooperativa, con una segunda persona disponible para aprobarlas.
- [ ] `RevisionesDeHoy = 0` en todas las entidades.

## 1. Días antes

1. Ejecutar `verificar_catalogo.sql` y contrastar el resultado con la línea base. Ante una diferencia, detenerse.
2. Ejecutar `diagnosticar_operaciones.sql`. Usar el resultado 4 para armar la lista de aprobadores.
3. Acordar por escrito, en cada cooperativa: personas, nivel, ponderación, órgano, y tope y sustento de la Gerencia.
   - Al menos tantas personas del Consejo como firmas se pidan (`FirmasSobreMaximo` para lo que supera la última banda).
   - Quien se declare del Consejo o de la Gerencia debe constar vigente en el registro de órganos de gobierno
     (GOB-I01). El sistema todavía no lo contrasta: se comprueba a mano y se anota en el motivo del cambio.
   - Cada persona necesita usuario activo y el rol que permite aprobar créditos. Figurar en la lista no concede el rol.
4. Dejar listos los cuerpos de `aprobadores` y, si cambian, de `niveles` y `escalamientos`. Revisarlos entre dos
   personas: **una versión que rige desde hoy no se corrige hasta mañana** (`VIGENCIA_SOLAPADA`).

## 2. Migraciones (antes de fusionar)

1. Respaldo o punto de restauración confirmado.
2. En una ventana nueva de SSMS sobre CooperativaDB:
   `EXEC sys.sp_set_session_context N'migration_database', N'CooperativaDB';`
3. En esa misma ventana, completas y en orden: `202612311000_bpm_i01_niveles_configuracion.up.sql` y
   `202612311010_bpm_i01_voto_motivos.up.sql`. Cada una es una transacción y se puede repetir.
4. Repetir `verificar_catalogo.sql`: diez clases, tres columnas nuevas en ambas tablas de votos, dos tipos de vínculo,
   los mismos permisos y predicados activos.
5. Registrarlas en la bitácora según [E0-01](E0-01-migraciones.md).

El código anterior funciona igual con estas migraciones. Pueden quedar aplicadas días antes.

## 3. Ventana de despliegue

Elegir el inicio de un día contable, antes de recibir refinanciamientos.

1. `diagnosticar_operaciones.sql`: seguir solo con `RevisionesDeHoy = 0` en todas las entidades. Lo que esté abierto se
   aplica o se rechaza desde la aplicación. Una revisión ya aprobada sin órgano no podría aplicarse después; vence con
   el día contable y se vuelve a pedir. Las vencidas no estorban.
2. Avisar que no se registren refinanciamientos hasta terminar.
3. Fusionar y esperar el despliegue.
4. En cada cooperativa, proponer `aprobadores` con vigencia en la fecha contable de hoy; otra persona la aprueba. Luego
   `niveles` y `escalamientos`, si cambian.
5. `diagnosticar_operaciones.sql`: `EnConsejo` cubre `FirmasSobreMaximo`, ninguna banda «Inalcanzable» y nadie que
   deba aprobar «Falta en aprobadores».
6. Probar `GET /api/v1/creditos/niveles-aprobacion` con 5000, 8000, `criterio=SUJETO_CUPO` y
   `operacion=REFINANCIAMIENTO`.
7. Avisar que se reanudan los refinanciamientos.
8. Después, registrar los vínculos `SujetoCupo` y `Vinculado`.

Las solicitudes con votos conservan sus votos. Si la exigencia nueva es mayor, esperan las firmas que falten; no se
vuelven a crear.

## 4. Si algo falla

- **Antes de configurar:** volver a desplegar la versión anterior del código. Las migraciones se quedan: son compatibles.
- **Lista de aprobadores errónea:** proponer la corregida con vigencia de mañana. Hoy aprueban quienes sí figuran.
- **Después de votar con el código nuevo:** también se puede volver al código anterior, pero ese no exige órganos ni
  ponderación. Suspender mientras tanto las operaciones que los requieren.
- No ejecutar los `.down.sql` en una base con datos: se niegan si ya hay votos o configuración, y borrarían evidencia.
