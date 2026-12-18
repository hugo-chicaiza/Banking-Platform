"""E10-03: cuadre diario del cajero y su arqueo (ATM-15, ATM-16, ATM-17).

El cuadre lo abre un supervisor (queda como responsable) y lo cierra OTRO con el conteo
físico: `CK_CuadreATM_DobleCustodia` exige un autorizador distinto del responsable en todo
estado que no sea PENDIENTE_ARQUEO o ANULADO. La fórmula real es
`SaldoFinalTeorico = SaldoInicial + TotalDepositos - TotalRetiros`, donde:
- TotalDepositos = abastecimientos del día (GavetaMovimiento ABASTECIMIENTO × valor);
- TotalRetiros   = retiros completados y NO reversados del terminal + descargas del día
  (todo efectivo que sale de las gavetas). Un reverso no repone piezas, así que contar los
  retiros reversados produciría un sobrante falso.
La diferencia genera un asiento ATM_FALTANTE / ATM_SOBRANTE al cerrar el arqueo.
"""

import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, Money, ValidarDecimal
from app.core.security.auth import Usuario
from app.core.security.operador import exigir_agencia_autorizada
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.atm import terminales_repository as terminales
from app.modules.atm.auditoria import auditar_atm
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.transacciones import nucleo

logger = logging.getLogger(__name__)

EVENTO = "ATM_CUADRE"
TABLA = "ATM.CuadreATM"
CODIGO_REINGRESO = "ATM-CUADRE-REINGRESO"
TIPO_OBJETIVO_CUADRE = "CuadreATM"
PERMISO_APROBAR_ALERTA = "atm-aprobar-alerta"
ROLES_APROBAR_ALERTA = frozenset({"ADMIN", "SUPERVISOR"})
ROLES_EJECUTAR_REINGRESO = frozenset({"ADMIN", "SUPERVISOR"})
ROLES_VER_ALARMA = frozenset({"ADMIN", "SUPERVISOR"})
EstadoCuadre = Literal[
    "PENDIENTE_ARQUEO",
    "CUADRADO",
    "CON_DIFERENCIA",
    "EN_REVISION",
    "CERRADO",
    "ANULADO",
    "ALERTA_INTEGRIDAD",
]
_CENT = Decimal("0.01")
_TOPE = Decimal("9999999999999.99")
Dinero = Annotated[
    Decimal, Field(ge=0, le=_TOPE, max_digits=18, decimal_places=2), ValidarDecimal
]


class _Entrada(CamelModel):
    model_config = ConfigDict(extra="forbid", validate_by_name=False)


class CuadreATMCreate(_Entrada):
    fecha_contable: date
    saldo_inicial: Dinero


class CuadreATMArqueo(_Entrada):
    saldo_final_fisico: Dinero
    conteo_maquina: Dinero | None = None
    observaciones: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None
    ) = None


class CuadreATMCierre(_Entrada):
    resolucion: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)
    ]


class CuadreATMReingresoCreate(_Entrada):
    motivo: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
        ]
        | None
    ) = None


class CuadreATM(CamelModel):
    id_cuadre_atm: int = Field(alias="idCuadreATM")
    id_atm: int = Field(alias="idATM")
    fecha_contable: date | None = None
    saldo_inicial: Money
    total_depositos: Money
    total_retiros: Money
    saldo_final_teorico: Money
    saldo_final_fisico: Money | None = None
    diferencia: Money | None = None
    conteo_maquina: Money | None = None
    estado_cuadre: EstadoCuadre
    alarma_integridad: bool = False
    saldo_gavetas_arqueo: Money | None = None
    saldo_fisico_declarado: Money | None = None
    observaciones: str | None = None
    id_usuario_responsable: int
    id_autorizado_por: int | None = None
    fecha_hora_cuadre: datetime
    resolucion_cierre: str | None = None
    id_cerrado_por: int | None = None
    fecha_hora_cierre: datetime | None = None


class AlertaIntegridadCuadre(CamelModel):
    id_cuadre_atm: int = Field(alias="idCuadreATM")
    id_atm: int = Field(alias="idATM")
    estado_cuadre: EstadoCuadre
    alarma_integridad: bool
    saldo_gavetas_arqueo: Money
    saldo_fisico_declarado: Money
    diferencia_integridad: Money
    saldo_final_teorico: Money


class PageCuadreATM(CamelModel):
    items: list[CuadreATM]
    page: int
    page_size: int
    total: int


_SELECT = (
    "SELECT c.IdCuadreATM, c.IdATM, f.Fecha AS FechaContable, c.SaldoInicial, "
    "c.TotalDepositos, c.TotalRetiros, c.SaldoFinalTeorico, c.SaldoFinalFisico, "
    "c.Diferencia, c.ConteoMaquina, c.EstadoCuadre, c.AlarmaIntegridad, "
    "c.SaldoGavetasArqueo, c.SaldoFisicoDeclarado, c.Observaciones, "
    "c.IdUsuarioResponsable, c.IdAutorizadoPor, c.FechaHoraCuadre, "
    "c.ResolucionCierre, c.IdCerradoPor, c.FechaHoraCierre, "
    "RTRIM(a.IdAgencia) AS IdAgencia, c.IdFechaContable "
    "FROM ATM.CuadreATM c JOIN ATM.ATM a ON a.IdATM = c.IdATM "
    "LEFT JOIN Contabilidad.FechaContable f ON f.IdFechaContable = c.IdFechaContable "
)


def _modelo(f: Any) -> CuadreATM:
    def dec(v: Any) -> Decimal | None:
        return None if v is None else Decimal(str(v))

    return CuadreATM.model_validate(
        {
            "id_cuadre_atm": f["IdCuadreATM"],
            "id_atm": f["IdATM"],
            "fecha_contable": f["FechaContable"],
            "saldo_inicial": Decimal(str(f["SaldoInicial"])),
            "total_depositos": Decimal(str(f["TotalDepositos"])),
            "total_retiros": Decimal(str(f["TotalRetiros"])),
            "saldo_final_teorico": Decimal(str(f["SaldoFinalTeorico"])),
            "saldo_final_fisico": dec(f["SaldoFinalFisico"]),
            "diferencia": dec(f["Diferencia"]),
            "conteo_maquina": dec(f["ConteoMaquina"]),
            "estado_cuadre": f["EstadoCuadre"],
            "alarma_integridad": bool(f.get("AlarmaIntegridad", False)),
            "saldo_gavetas_arqueo": dec(f.get("SaldoGavetasArqueo")),
            "saldo_fisico_declarado": dec(f.get("SaldoFisicoDeclarado")),
            "observaciones": f["Observaciones"],
            "id_usuario_responsable": f["IdUsuarioResponsable"],
            "id_autorizado_por": f["IdAutorizadoPor"],
            "fecha_hora_cuadre": f["FechaHoraCuadre"],
            "resolucion_cierre": f["ResolucionCierre"],
            "id_cerrado_por": f["IdCerradoPor"],
            "fecha_hora_cierre": f["FechaHoraCierre"],
        }
    )


def puede_ver_alarma(usuario: Usuario) -> bool:
    return bool(ROLES_VER_ALARMA & set(usuario.roles))


def enmascarar_cuadre(cuadre: CuadreATM, *, con_montos_alarma: bool) -> CuadreATM:
    """Oculta los montos de la alarma de integridad fuera de ADMIN/SUPERVISOR."""
    if con_montos_alarma:
        return cuadre
    return cuadre.model_copy(
        update={"saldo_gavetas_arqueo": None, "saldo_fisico_declarado": None}
    )


def aplicar_visibilidad[T: CuadreATM | PageCuadreATM](datos: T, usuario: Usuario) -> T:
    """Aplica la visibilidad por rol a un cuadre o página de cuadres."""
    permitido = puede_ver_alarma(usuario)
    if isinstance(datos, PageCuadreATM):
        return datos.model_copy(
            update={
                "items": [
                    enmascarar_cuadre(c, con_montos_alarma=permitido)
                    for c in datos.items
                ]
            }
        )
    return enmascarar_cuadre(datos, con_montos_alarma=permitido)


def _global(usuario: Usuario) -> bool:
    return "ADMIN" in usuario.roles and not ({"CAJERO", "ASESOR"} & set(usuario.roles))


def _alcance(usuario: Usuario, agencia: str | None) -> None:
    if agencia is None:
        if not _global(usuario):
            raise problema(403, "SIN_ACCESO_AGENCIA", "No tiene acceso a esa agencia.")
    else:
        exigir_agencia_autorizada(usuario, agencia)


def _leer(conn: Connection, id_cuadre: int, bloquear: bool = False) -> Any | None:
    pista = " WITH (UPDLOCK, HOLDLOCK)" if bloquear else ""
    # La pista de bloqueo es una constante del código.
    consulta = _SELECT.replace("ATM.CuadreATM c", f"ATM.CuadreATM c{pista}")
    return (
        conn.execute(text(consulta + "WHERE c.IdCuadreATM = :id"), {"id": id_cuadre})
        .mappings()
        .one_or_none()
    )


def _saldo_real_gavetas(conn: Connection, id_atm: int) -> Decimal:
    """Total real de efectivo en las gavetas activas del terminal (CantidadActual * Valor)."""
    total = conn.execute(
        text(
            "SELECT COALESCE(SUM(CAST(g.CantidadActual AS decimal(18, 2)) * d.Valor), 0) "
            "FROM ATM.Gaveta g WITH (UPDLOCK, HOLDLOCK) "
            "JOIN Catalogo.Denominacion d ON d.IdDenominacion = g.IdDenominacion "
            "WHERE g.IdATM = :atm AND g.Estado = 'A' "
            "GROUP BY g.IdATM"
        ),
        {"atm": id_atm},
    ).scalar_one_or_none()
    return Decimal("0.00") if total is None else Decimal(str(total)).quantize(_CENT)


def calcular_totales(
    conn: Connection, id_atm: int, id_fecha: int
) -> tuple[Decimal, Decimal]:
    """(TotalDepositos, TotalRetiros) del terminal en la fecha contable."""
    abastecido = conn.execute(
        text(
            "SELECT COALESCE(SUM(m.Cantidad * d.Valor), 0) "
            "FROM ATM.GavetaMovimiento m JOIN ATM.Gaveta g ON g.IdGaveta = m.IdGaveta "
            "JOIN Catalogo.Denominacion d ON d.IdDenominacion = g.IdDenominacion "
            "WHERE g.IdATM = :atm AND m.IdFechaContable = :fc "
            "AND m.TipoMovimiento = 'ABASTECIMIENTO'"
        ),
        {"atm": id_atm, "fc": id_fecha},
    ).scalar_one()
    descargado = conn.execute(
        text(
            "SELECT COALESCE(SUM(m.Cantidad * d.Valor), 0) "
            "FROM ATM.GavetaMovimiento m JOIN ATM.Gaveta g ON g.IdGaveta = m.IdGaveta "
            "JOIN Catalogo.Denominacion d ON d.IdDenominacion = g.IdDenominacion "
            "WHERE g.IdATM = :atm AND m.IdFechaContable = :fc "
            "AND m.TipoMovimiento = 'DESCARGA'"
        ),
        {"atm": id_atm, "fc": id_fecha},
    ).scalar_one()
    retirado = conn.execute(
        text(
            "SELECT COALESCE(SUM(Monto), 0) FROM Transacciones.Transaccion "
            "WHERE IdATM = :atm AND IdFechaContable = :fc AND TipoTransaccion = 'Retiro' "
            "AND TipoOperacion = 'Normal' AND Estado = 'Completada'"
        ),
        {"atm": id_atm, "fc": id_fecha},
    ).scalar_one()
    return Decimal(str(abastecido)), Decimal(str(retirado)) + Decimal(str(descargado))


def crear(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    id_atm: int,
    datos: CuadreATMCreate,
    ip: str,
) -> CuadreATM:
    with auditar_atm(  # noqa: SIM117
        EVENTO, TABLA, usuario, ip, f"apertura cuadre atm={id_atm}"
    ) as aud:
        with conn.begin():
            terminal = terminales.obtener(conn, id_atm, bloquear=True)
            if terminal is None:
                raise problema(404, "ATM_NO_ENCONTRADO", "El terminal no existe.")
            _alcance(usuario, terminal["id_agencia"])
            if datos.fecha_contable > nucleo.reloj(conn).date():
                raise problema(
                    422, "FECHA_FUTURA", "No se cuadra una fecha contable futura."
                )
            id_fecha = conn.execute(
                text(
                    "SELECT IdFechaContable FROM Contabilidad.FechaContable WHERE Fecha = :f"
                ),
                {"f": datos.fecha_contable},
            ).scalar_one_or_none()
            if id_fecha is None:
                raise problema(
                    422, "FECHA_CONTABLE_NO_ENCONTRADA", "La fecha contable no existe."
                )
            existente = conn.execute(
                text(
                    "SELECT 1 FROM ATM.CuadreATM WITH (UPDLOCK, HOLDLOCK) "
                    "WHERE IdATM = :atm AND IdFechaContable = :fc"
                ),
                {"atm": id_atm, "fc": id_fecha},
            ).first()
            if existente:
                raise problema(
                    409, "CUADRE_YA_EXISTE", "Ya hay un cuadre de ese terminal y fecha."
                )
            anterior = conn.execute(
                text(
                    "SELECT TOP (1) c.SaldoFinalFisico, c.EstadoCuadre FROM ATM.CuadreATM c "
                    "JOIN Contabilidad.FechaContable f ON f.IdFechaContable = c.IdFechaContable "
                    "WHERE c.IdATM = :atm AND f.Fecha < :f ORDER BY f.Fecha DESC"
                ),
                {"atm": id_atm, "f": datos.fecha_contable},
            ).first()
            if anterior is not None:
                if anterior[1] in ("PENDIENTE_ARQUEO", "ALERTA_INTEGRIDAD"):
                    raise problema(
                        409,
                        "CUADRE_ANTERIOR_PENDIENTE",
                        "Cierre el arqueo del cuadre anterior primero.",
                    )
                if (
                    anterior[0] is not None
                    and Decimal(str(anterior[0])) != datos.saldo_inicial
                ):
                    raise problema(
                        422,
                        "SALDO_INICIAL_NO_COINCIDE",
                        "El saldo inicial no coincide con el conteo del cuadre anterior.",
                    )
            depositos, retiros = calcular_totales(conn, id_atm, id_fecha)
            teorico = (datos.saldo_inicial + depositos - retiros).quantize(_CENT)
            try:
                nuevo = conn.execute(
                    text(
                        "INSERT INTO ATM.CuadreATM (IdATM, FechaHoraCuadre, IdUsuarioResponsable, "
                        "SaldoInicial, TotalDepositos, TotalRetiros, SaldoFinalTeorico, "
                        "EstadoCuadre, IdFechaContable) OUTPUT INSERTED.IdCuadreATM "
                        "VALUES (:atm, :ahora, :actor, :ini, :dep, :ret, :teo, "
                        "'PENDIENTE_ARQUEO', :fc)"
                    ),
                    {
                        "atm": id_atm,
                        "ahora": nucleo.reloj(conn),
                        "actor": actor,
                        "ini": datos.saldo_inicial,
                        "dep": depositos,
                        "ret": retiros,
                        "teo": teorico,
                        "fc": id_fecha,
                    },
                ).scalar_one()
            except IntegrityError:
                raise problema(
                    409, "CUADRE_YA_EXISTE", "Ya hay un cuadre de ese terminal y fecha."
                ) from None
            aud.id_registro = str(nuevo)
            aud.confirmar(conn, cambios={"idATM": id_atm, "saldoTeorico": str(teorico)})
            return aplicar_visibilidad(_modelo(_leer(conn, int(nuevo))), usuario)


def arquear(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    id_cuadre: int,
    datos: CuadreATMArqueo,
    ip: str,
) -> CuadreATM:
    alarma_detectada = False
    with auditar_atm(EVENTO, TABLA, usuario, ip, f"arqueo cuadre={id_cuadre}") as aud:  # noqa: SIM117
        with conn.begin():
            fila = _leer(conn, id_cuadre, bloquear=True)
            if fila is None:
                raise problema(404, "CUADRE_NO_ENCONTRADO", "El cuadre no existe.")
            _alcance(usuario, fila["IdAgencia"])
            if fila["EstadoCuadre"] == "ALERTA_INTEGRIDAD":
                raise problema(
                    409,
                    "CUADRE_EN_ALERTA_INTEGRIDAD",
                    "El cuadre tiene una alerta de integridad activa y requiere aprobación de reingreso.",
                )
            if fila["EstadoCuadre"] != "PENDIENTE_ARQUEO":
                raise problema(
                    409, "CUADRE_NO_PENDIENTE", "El cuadre ya tiene arqueo registrado."
                )
            if fila["IdUsuarioResponsable"] == actor:
                raise problema(
                    409,
                    "DOBLE_CUSTODIA_REQUERIDA",
                    "El arqueo debe hacerlo una persona distinta de quien abrió el cuadre.",
                )
            saldo_gavetas = _saldo_real_gavetas(conn, int(fila["IdATM"]))
            fisico_declarado = datos.saldo_final_fisico.quantize(_CENT)
            if fisico_declarado != saldo_gavetas:
                actualizadas = conn.execute(
                    text(
                        "UPDATE ATM.CuadreATM SET EstadoCuadre = 'ALERTA_INTEGRIDAD', "
                        "AlarmaIntegridad = 1, SaldoGavetasArqueo = :real, "
                        "SaldoFisicoDeclarado = :declarado, SaldoFinalFisico = NULL, "
                        "Diferencia = NULL, ConteoMaquina = NULL, IdAutorizadoPor = NULL "
                        "WHERE IdCuadreATM = :id AND EstadoCuadre = 'PENDIENTE_ARQUEO'"
                    ),
                    {
                        "real": saldo_gavetas,
                        "declarado": fisico_declarado,
                        "id": id_cuadre,
                    },
                ).rowcount
                if actualizadas != 1:
                    raise problema(
                        409,
                        "CUADRE_NO_PENDIENTE",
                        "El cuadre ya tiene arqueo registrado.",
                    )
                aud.id_registro = str(id_cuadre)
                aud.detalle = "estado=ALERTA_INTEGRIDAD alarma_integridad=1"
                aud.confirmar(
                    conn,
                    cambios={"estado": "ALERTA_INTEGRIDAD", "alarmaIntegridad": True},
                )
                alarma_detectada = True
            else:
                teorico = Decimal(str(fila["SaldoFinalTeorico"]))
                diferencia = (datos.saldo_final_fisico - teorico).quantize(_CENT)
                if diferencia and not datos.observaciones:
                    raise problema(
                        422,
                        "OBSERVACION_REQUERIDA",
                        "Un cuadre con sobrante o faltante exige observaciones.",
                    )
                estado = "CUADRADO" if diferencia == 0 else "CON_DIFERENCIA"
                actualizadas = conn.execute(
                    text(
                        "UPDATE ATM.CuadreATM SET SaldoFinalFisico = :fis, Diferencia = :dif, "
                        "ConteoMaquina = :maq, Observaciones = :obs, EstadoCuadre = :est, "
                        "IdAutorizadoPor = :actor "
                        "WHERE IdCuadreATM = :id AND EstadoCuadre = 'PENDIENTE_ARQUEO'"
                    ),
                    {
                        "fis": datos.saldo_final_fisico,
                        "dif": diferencia,
                        "maq": datos.conteo_maquina,
                        "obs": datos.observaciones,
                        "est": estado,
                        "actor": actor,
                        "id": id_cuadre,
                    },
                ).rowcount
                if actualizadas != 1:
                    raise problema(
                        409,
                        "CUADRE_NO_PENDIENTE",
                        "El cuadre ya tiene arqueo registrado.",
                    )
                cambios: dict[str, Any] = {
                    "estado": estado,
                    "diferencia": str(diferencia),
                }
                if diferencia:
                    plantilla = "ATM_FALTANTE" if diferencia < 0 else "ATM_SOBRANTE"
                    try:
                        cambios["idAsientoContable"] = generar_asiento(
                            conn,
                            OperacionContable(
                                codigo_plantilla=plantilla,
                                clave_evento=f"ATM_CUADRE:{id_cuadre}",
                                id_agencia=fila["IdAgencia"],
                                id_fecha_contable=fila["IdFechaContable"],
                                id_usuario=actor,
                                fecha_hora=nucleo.reloj(conn),
                                importes={"DIFERENCIA": abs(diferencia)},
                            ),
                        )
                    except ErrorContable as error:
                        raise problema(
                            409,
                            "CONTABILIZACION_RECHAZADA",
                            "No se pudo contabilizar la diferencia del cuadre.",
                        ) from error
                if "idAsientoContable" in cambios:
                    conn.execute(
                        text(
                            "UPDATE ATM.CuadreATM SET IdAsientoContable = :asiento "
                            "WHERE IdCuadreATM = :id"
                        ),
                        {"asiento": cambios["idAsientoContable"], "id": id_cuadre},
                    )
                aud.id_registro = str(id_cuadre)
                aud.detalle = f"estado={estado} diferencia={diferencia}"
                aud.confirmar(conn, cambios=cambios)
                return aplicar_visibilidad(_modelo(_leer(conn, id_cuadre)), usuario)
    if alarma_detectada:
        raise problema(
            409,
            "ALERTA_INTEGRIDAD_ATM",
            "Se detectó una inconsistencia en el conteo. Contacte a su supervisor o administrador.",
        )
    return aplicar_visibilidad(_modelo(_leer(conn, id_cuadre)), usuario)


def _transicion(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    id_cuadre: int,
    desde: str,
    hasta: str,
    asignaciones: str,
    params: dict[str, Any],
    ip: str,
    cambios: dict[str, Any],
) -> CuadreATM:
    """Cambia el estado solo si sigue en `desde` (concurrencia optimista). Sin contabilidad."""
    with auditar_atm(  # noqa: SIM117
        EVENTO, TABLA, usuario, ip, f"{hasta.lower()} cuadre={id_cuadre}"
    ) as aud:
        with conn.begin():
            fila = _leer(conn, id_cuadre, bloquear=True)
            if fila is None:
                raise problema(404, "CUADRE_NO_ENCONTRADO", "El cuadre no existe.")
            _alcance(usuario, fila["IdAgencia"])
            if fila["EstadoCuadre"] != desde:
                raise problema(
                    409,
                    "TRANSICION_INVALIDA",
                    f"El cuadre debe estar en {desde} para pasar a {hasta}.",
                )
            if hasta == "CERRADO":
                # Dentro de begin(): leer el reloj antes autoiniciaría la transacción
                # y begin() fallaría con InvalidRequestError (500).
                params = {**params, "ahora": nucleo.reloj(conn)}
            if hasta == "CERRADO" and fila["IdAutorizadoPor"] == actor:
                raise problema(
                    409,
                    "DOBLE_CUSTODIA_REQUERIDA",
                    "El cierre debe hacerlo una persona distinta de quien hizo el arqueo.",
                )
            actualizadas = conn.execute(
                text(
                    "UPDATE ATM.CuadreATM SET EstadoCuadre = :hasta"  # nosec B608
                    + asignaciones
                    + " WHERE IdCuadreATM = :id AND EstadoCuadre = :desde"
                ),
                {**params, "hasta": hasta, "desde": desde, "id": id_cuadre},
            ).rowcount
            if actualizadas != 1:
                raise problema(
                    409, "TRANSICION_INVALIDA", "El cuadre cambió de estado; recargue."
                )
            aud.id_registro = str(id_cuadre)
            aud.detalle = f"estado {desde}->{hasta}"
            aud.confirmar(conn, cambios={"estado": hasta, "anterior": desde, **cambios})
            return aplicar_visibilidad(_modelo(_leer(conn, id_cuadre)), usuario)


def iniciar_revision(
    conn: Connection, usuario: Usuario, actor: int, id_cuadre: int, ip: str
) -> CuadreATM:
    return _transicion(
        conn, usuario, actor, id_cuadre, "CON_DIFERENCIA", "EN_REVISION", "", {}, ip, {}
    )


def cerrar(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    id_cuadre: int,
    datos: CuadreATMCierre,
    ip: str,
) -> CuadreATM:
    return _transicion(
        conn,
        usuario,
        actor,
        id_cuadre,
        "EN_REVISION",
        "CERRADO",
        ", ResolucionCierre = :res, IdCerradoPor = :actor, FechaHoraCierre = :ahora",
        {"res": datos.resolucion, "actor": actor},
        ip,
        {"resolucion": datos.resolucion},
    )


_ORDEN = {
    "idCuadreATM": "c.IdCuadreATM",
    "fechaContable": "f.Fecha",
    "estadoCuadre": "c.EstadoCuadre",
}


def listar(
    conn: Connection,
    usuario: Usuario,
    id_atm: int | None,
    desde: date | None,
    hasta: date | None,
    estado: str | None,
    page: int,
    page_size: int,
    sort: str,
) -> PageCuadreATM:
    campo, _, sentido = sort.partition(",")
    columna = _ORDEN.get(campo, "c.IdCuadreATM")
    direccion = "DESC" if sentido.lower() == "desc" else "ASC"
    orden = (
        f"c.IdCuadreATM {direccion}"
        if columna == "c.IdCuadreATM"
        else f"{columna} {direccion}, c.IdCuadreATM"
    )
    agencias = None if _global(usuario) else list(usuario.agencias_permitidas())
    if agencias is not None and not agencias:
        return PageCuadreATM(items=[], page=page, page_size=page_size, total=0)
    filtros = (
        "WHERE (:atm IS NULL OR c.IdATM = :atm) AND (:desde IS NULL OR f.Fecha >= :desde) "
        "AND (:hasta IS NULL OR f.Fecha <= :hasta) AND (:estado IS NULL OR c.EstadoCuadre = :estado)"
    )
    params: dict[str, Any] = {
        "atm": id_atm,
        "desde": desde,
        "hasta": hasta,
        "estado": estado,
    }
    if agencias is not None:
        marcas = ", ".join(f":ag{i}" for i in range(len(agencias)))
        filtros += f" AND RTRIM(a.IdAgencia) IN ({marcas})"  # nosec B608
        params.update({f"ag{i}": v for i, v in enumerate(agencias)})
    total = conn.execute(
        text(
            "SELECT COUNT(*) FROM ATM.CuadreATM c JOIN ATM.ATM a ON a.IdATM = c.IdATM "  # nosec B608
            "LEFT JOIN Contabilidad.FechaContable f ON f.IdFechaContable = c.IdFechaContable "
            + filtros
        ),
        params,
    ).scalar_one()
    filas = conn.execute(
        text(
            _SELECT
            + filtros
            + f" ORDER BY {orden} "  # nosec B608
            + "OFFSET :desde_fila ROWS FETCH NEXT :limite ROWS ONLY"
        ),
        {**params, "desde_fila": (page - 1) * page_size, "limite": page_size},
    ).mappings()
    return aplicar_visibilidad(
        PageCuadreATM(
            items=[_modelo(f) for f in filas],
            page=page,
            page_size=page_size,
            total=int(total),
        ),
        usuario,
    )


def detalle_alerta(
    conn: Connection, usuario: Usuario, id_cuadre: int
) -> AlertaIntegridadCuadre:
    """Devuelve los montos reales de una alarma de integridad activa solo a ADMIN/SUPERVISOR."""
    if not puede_ver_alarma(usuario):
        raise problema(
            403,
            "SIN_PERMISO",
            "No tiene permiso para consultar el detalle de la alerta de integridad.",
        )
    with conn.begin():
        fila = _leer(conn, id_cuadre)
        if fila is None:
            raise problema(404, "CUADRE_NO_ENCONTRADO", "El cuadre no existe.")
        _alcance(usuario, fila["IdAgencia"])
        if fila["EstadoCuadre"] != "ALERTA_INTEGRIDAD" or not bool(
            fila.get("AlarmaIntegridad")
        ):
            raise problema(
                409,
                "SIN_ALERTA_INTEGRIDAD",
                "El cuadre no tiene una alerta de integridad activa.",
            )
        saldo_gavetas = Decimal(str(fila["SaldoGavetasArqueo"])).quantize(_CENT)
        saldo_declarado = Decimal(str(fila["SaldoFisicoDeclarado"])).quantize(_CENT)
        return AlertaIntegridadCuadre.model_validate(
            {
                "id_cuadre_atm": fila["IdCuadreATM"],
                "id_atm": fila["IdATM"],
                "estado_cuadre": fila["EstadoCuadre"],
                "alarma_integridad": True,
                "saldo_gavetas_arqueo": saldo_gavetas,
                "saldo_fisico_declarado": saldo_declarado,
                "diferencia_integridad": (saldo_declarado - saldo_gavetas).quantize(
                    _CENT
                ),
                "saldo_final_teorico": Decimal(str(fila["SaldoFinalTeorico"])).quantize(
                    _CENT
                ),
            }
        )


def preparar_solicitud_reingreso(
    conn: Connection, usuario: Usuario, id_cuadre: int
) -> str | None:
    """Valida alcance y estado ALERTA_INTEGRIDAD antes de solicitar el reingreso en E0-08."""
    with conn.begin():
        fila = _leer(conn, id_cuadre)
        if fila is None:
            raise problema(404, "CUADRE_NO_ENCONTRADO", "El cuadre no existe.")
        _alcance(usuario, fila["IdAgencia"])
        if fila["EstadoCuadre"] != "ALERTA_INTEGRIDAD" or not bool(
            fila.get("AlarmaIntegridad")
        ):
            raise problema(
                409,
                "CUADRE_SIN_ALERTA_INTEGRIDAD",
                "El cuadre no tiene una alerta de integridad activa.",
            )
        return fila["IdAgencia"]


def _id_objetivo_cuadre(objetivo: Objetivo) -> int:
    if objetivo.id.isascii() and objetivo.id.isdecimal():
        valor = int(objetivo.id)
        if 0 < valor <= 2147483647:
            return valor
    raise problema(422, "OBJETIVO_INVALIDO", "El cuadre no es válido.")


def _validar_para_reingreso(
    conn: Connection, objetivo: Objetivo, *, bloquear: bool
) -> Any:
    id_cuadre = _id_objetivo_cuadre(objetivo)
    fila = _leer(conn, id_cuadre, bloquear=bloquear)
    if fila is None or fila["IdAgencia"] != objetivo.agencia:
        raise problema(404, "CUADRE_NO_ENCONTRADO", "El cuadre no existe.")
    if fila["EstadoCuadre"] != "ALERTA_INTEGRIDAD" or not bool(
        fila.get("AlarmaIntegridad")
    ):
        raise problema(
            409,
            "CUADRE_SIN_ALERTA_INTEGRIDAD",
            "El cuadre no tiene una alerta de integridad activa.",
        )
    return fila


class ReingresoCuadre:
    """Manejador E0-08 para reabrir un cuadre de ATM en ALERTA_INTEGRIDAD."""

    def preparar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        hoy: date,
    ) -> Plan:
        try:
            datos = CuadreATMReingresoCreate.model_validate(contenido)
        except ValidationError:
            raise problema(
                422,
                "CONTENIDO_INVALIDO",
                "La solicitud de reingreso no cumple el contrato.",
            ) from None
        version = self.version(conn, objetivo)
        cambio: dict[str, Any] = {"idCuadreATM": _id_objetivo_cuadre(objetivo)}
        if datos.motivo is not None:
            cambio["motivo"] = datos.motivo
        return Plan(
            cambio,
            {"estadoCuadre": "ALERTA_INTEGRIDAD", "alarmaIntegridad": True},
            {"estadoCuadre": "PENDIENTE_ARQUEO", "alarmaIntegridad": False},
            version,
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        fila = _validar_para_reingreso(conn, objetivo, bloquear=True)
        return f"{fila['EstadoCuadre']}:{int(bool(fila.get('AlarmaIntegridad')))}"

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("El reingreso de cuadre requiere acreditar al aprobador.")


def aplicar_reingreso(conn: Connection, objetivo: Objetivo, aprobador: int) -> None:
    """Devuelve el cuadre con alarma de integridad a PENDIENTE_ARQUEO."""
    fila = _validar_para_reingreso(conn, objetivo, bloquear=True)
    id_cuadre = int(fila["IdCuadreATM"])
    actualizadas = conn.execute(
        text(
            "UPDATE ATM.CuadreATM "
            "SET EstadoCuadre = 'PENDIENTE_ARQUEO', AlarmaIntegridad = 0, "
            "SaldoGavetasArqueo = NULL, SaldoFisicoDeclarado = NULL "
            "WHERE IdCuadreATM = :id "
            "AND EstadoCuadre = 'ALERTA_INTEGRIDAD' AND AlarmaIntegridad = 1"
        ),
        {"id": id_cuadre},
    ).rowcount
    if actualizadas != 1:
        raise problema(
            409,
            "CUADRE_SIN_ALERTA_INTEGRIDAD",
            "El cuadre cambió de estado y ya no tiene alerta de integridad activa.",
        )
    logger.info(
        "Reingreso de cuadre ATM=%s aprobado por usuario=%s", id_cuadre, aprobador
    )


OPERACION_REINGRESO = Operacion(
    CODIGO_REINGRESO,
    TIPO_OBJETIVO_CUADRE,
    "cooperativa",
    ROLES_EJECUTAR_REINGRESO,
    PERMISO_APROBAR_ALERTA,
    ReingresoCuadre(),
    tabla_auditada=TABLA,
    evento_ejecucion="ATM_CUADRE_REINGRESO",
    solicitud_directa=False,
    aplicar_con_aprobador=aplicar_reingreso,
    roles_aprobacion=ROLES_APROBAR_ALERTA,
)
