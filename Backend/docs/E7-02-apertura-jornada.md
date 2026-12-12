# E7-02 · Apertura de jornada

Antes de abrir, con la misma hora de Ecuador para las tres comprobaciones:

| Qué se valida | Con qué fecha | Si falla |
| --- | --- | --- |
| El día contable no está `EN_CIERRE` ni `CERRADO` | Contable (`fn_IdFechaContable`: corte, fines de semana y feriados) | 409 `DIA_CERRADO` |
| El mes contable está abierto | Contable | 409 `PERIODO_CERRADO` |
| La agencia atiende en ese momento | Real | 409 `FUERA_DE_HORARIO` |

El bloqueo del día es el mismo del cierre diario (E4-06) y dura hasta confirmar la apertura. Las
dos fechas pueden diferir: un viernes a las 19:30 el día contable es el lunes, pero rige el horario
del viernes.

El horario **solo se exige al abrir**. El cuadre, la devolución final y el cierre se permiten a
cualquier hora. Las operaciones de una jornada abierta siguen sujetas al corte contable
(`JORNADA_FUERA_DE_CORTE`, E7-01 y E7-09).

## Horario

Se guarda en los parámetros de E0-09 y se administra con E1-10 (`POST
/api/v1/parametros/{clave}/valores`), con aprobación de otra persona. Cada valor tiene vigencia y
puede ser institucional o de una agencia. Un cambio aprobado rige sin desplegar.

| Parámetro | Valor |
| --- | --- |
| `FUNCION_CAJA_HORARIO` | `true` exige el horario. Nace en `false` |
| `CAJ_HORARIO_LUNES` … `CAJ_HORARIO_DOMINGO` | `CERRADO` o `HH:MM-HH:MM`, con varios intervalos separados por coma |
| `CAJ_HORARIO_FERIADO` | Igual |
| `CAJ_HORARIO_EXCEPCIONES` | Lista de `AAAA-MM-DD <horario>`, una por fecha |

La hora inicial está incluida y la final no. Un valor mal escrito se rechaza al guardarlo (422).

Para una fecha se aplica el primero que exista:

1. La excepción de la agencia.
2. La excepción institucional.
3. `CAJ_HORARIO_FERIADO`, si el calendario institucional marca feriado o hay un feriado local en la
   ciudad de la agencia.
4. El horario del día de la semana.

En 3 y 4, el valor de la agencia prevalece sobre el institucional. Los feriados son los de E1-11;
Caja no tiene un calendario propio.

Con la función activa y sin horario para el día, la apertura responde 409 `HORARIO_NO_CONFIGURADO`.
Si el calendario no cubre la fecha, 409 `CALENDARIO_SIN_FECHA`.

## Límites

- E1-10 no admite dos valores con el mismo inicio: un cambio que ya empezó hoy se corrige desde
  mañana. Para un cierre imprevisto conviene dejar `CAJ_HORARIO_EXCEPCIONES` sin valores de hoy.
- E1-11 todavía no registra feriados locales por API; mientras tanto se usan las excepciones.
- La hora es la de Ecuador continental para todas las agencias.

## Aplicación

Migración `202612081700_e702_horario_caja` (CooperativaDB), con
`scripts/sql/verificacion/e702_horario_caja.sql` antes y después. No cambia la apertura: la función
queda apagada y los horarios, sin valor. El código también funciona sin la migración.

Queda pendiente que la institución defina los horarios y active la función, primero en una agencia.
Con la función encendida se necesitan las ocho claves de día y feriado.

Scripts en `scripts/sql/e7/`: `verificar_e702_horarios.sql` (solo lectura) y `configurar_e702_horarios.sql`, con los
valores en blanco y en modo ensayo. Su `@Accion` carga los horarios (`CARGAR`) o comprueba, sin escribir, que
cada agencia tenga los ocho horarios vigentes y aprobados (`COMPROBAR`). `CARGAR` es solo para la carga inicial
aprobada por acta: no pasa por la cola E0-08, deja el evento `PAR_VALOR_REGISTRADO` con el acta, quien registra y
quien aprueba, y se niega si la clave tuvo algún valor en cualquier alcance o estado (cancelados incluidos). Los
cambios posteriores, incluido un horario propio de agencia, van por E1-10 (`PAR-EDITAR` o `PAR-CANCELAR`).

D10: `FUNCION_CAJA_HORARIO` es sensible. El script ya no la enciende ni la apaga (`ACTIVAR` y `APAGAR` se
rechazan); se cambia por la API de parámetros con aprobación `PAR-EDITAR` de otra persona.
