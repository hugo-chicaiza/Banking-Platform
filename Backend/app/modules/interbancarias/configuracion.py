"""Precondición de nuevas exposiciones. La recuperación no usa esta barrera."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.asientos import cuenta_imputable_ordinaria
from app.modules.parametros.general import definicion, verificar_funcion

SALIDA = "FUNCION_INTERBANCARIA_SALIDA"
RECEPCION = "FUNCION_INTERBANCARIA_RECEPCION"
_HITOS = {
    SALIDA: ("I01", "I02", "I03"),
    RECEPCION: ("I04", "I05", "I06A", "I06D"),
}


@dataclass(frozen=True)
class Configuracion:
    tipo: str
    canal: str
    id_canal: int
    plantilla: str


def incompleta() -> Exception:
    return problema(
        503,
        "CONFIGURACION_INTERBANCARIA_INCOMPLETA",
        "Falta configuración vigente interbancaria.",
    )


def verificar_alta(
    conn: Connection,
    organizacion: str,
    agencia: str,
    fecha: date,
    bandera: str,
    *,
    fecha_bandera: date | None = None,
) -> dict[str, Configuracion]:
    if not conn.in_transaction():
        raise RuntimeError(
            "La admisión debe validarse en la transacción de la operación."
        )
    hitos = _HITOS[bandera]
    parametro = definicion(conn, bandera, bloquear=True)
    verificar_funcion(conn, bandera, fecha_bandera or fecha, agencia)
    if not parametro["EsSensible"] or not parametro["AdmiteAgencia"]:
        raise incompleta()
    return cargar(conn, organizacion, agencia, fecha, hitos)


def cargar(
    conn: Connection,
    organizacion: str,
    agencia: str,
    fecha: date,
    hitos: tuple[str, ...],
) -> dict[str, Configuracion]:
    filas = (
        conn.execute(
            text("""
            WITH vigentes AS (
                SELECT Hito,CodigoTipo,CodigoCanal,CodigoPlantilla,
                    ROW_NUMBER() OVER(PARTITION BY Hito ORDER BY VigenciaDesde DESC) AS orden
                FROM Transacciones.InterbancariaConfiguracion WITH (HOLDLOCK)
                WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND VigenciaDesde<=:fecha AND Hito IN :hitos
            )
            SELECT v.Hito,v.CodigoTipo,v.CodigoCanal,v.CodigoPlantilla,c.IdCanal,a.IdTipoAsiento
            FROM vigentes v
            JOIN Canal.Canal c WITH (HOLDLOCK) ON c.CodigoCanal=v.CodigoCanal AND c.Estado='A'
            JOIN Transacciones.TipoTransaccion tipo WITH (HOLDLOCK)
              ON tipo.CodigoTipo=v.CodigoTipo AND tipo.Estado='A'
              AND ((v.Hito IN ('I05','I06D') AND tipo.AfectaSaldo=0)
                   OR (v.Hito NOT IN ('I05','I06D') AND tipo.Naturaleza IN ('C','D')))
            JOIN Transacciones.TipoTransaccionCanal t WITH (HOLDLOCK)
              ON t.IdCanal=c.IdCanal AND t.CodigoTipo=v.CodigoTipo AND t.Permitido=1
            JOIN Contabilidad.TiposAsiento a WITH (HOLDLOCK)
              ON a.Codigo=t.CodigoTipoAsiento AND a.Estado='A' AND a.EsManual=0
            WHERE v.orden=1
        """).bindparams(bindparam("hitos", expanding=True)),
            {"org": organizacion, "agencia": agencia, "fecha": fecha, "hitos": hitos},
        )
        .mappings()
        .all()
    )
    resultado = {}
    for fila in filas:
        plantilla = contabilidad.obtener_plantilla(conn, fila["CodigoPlantilla"], fecha)
        if plantilla is None or plantilla["IdTipoAsiento"] != fila["IdTipoAsiento"]:
            raise incompleta()
        lineas = contabilidad.obtener_lineas_plantilla(
            conn, plantilla["IdPlantillaAsiento"], para_imputacion=True
        )
        if {linea["TipoMovimiento"] for linea in lineas} != {
            "DEBITO",
            "CREDITO",
        } or any(
            linea["OrigenCuenta"] == "FIJA" and not cuenta_imputable_ordinaria(linea)
            for linea in lineas
        ):
            raise incompleta()
        resultado[fila["Hito"]] = Configuracion(
            fila["CodigoTipo"],
            fila["CodigoCanal"],
            fila["IdCanal"],
            fila["CodigoPlantilla"],
        )
    if set(resultado) != set(hitos):
        raise incompleta()
    return resultado
