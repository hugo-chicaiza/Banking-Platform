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

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, StringConstraints
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, Money, ValidarDecimal
from app.core.security.auth import Usuario
from app.core.security.operador import exigir_agencia_autorizada
from app.modules.atm import terminales_repository as terminales
from app.modules.atm.auditoria import auditar_atm
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.transacciones import nucleo

EVENTO = "ATM_CUADRE"
TABLA = "ATM.CuadreATM"
EstadoCuadre = Literal[
    "PENDIENTE_ARQUEO",
    "CUADRADO",
    "CON_DIFERENCIA",
    "EN_REVISION",
    "CERRADO",
    "ANULADO",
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
    observaciones: str | None = None
    id_usuario_responsable: int
    id_autorizado_por: int | None = None
    fecha_hora_cuadre: datetime
    resolucion_cierre: str | None = None
    id_cerrado_por: int | None = None
    fecha_hora_cierre: datetime | None = None


class PageCuadreATM(CamelModel):
    items: list[CuadreATM]
    page: int
    page_size: int
    total: int


_SELECT = (
    "SELECT c.IdCuadreATM, c.IdATM, f.Fecha AS FechaContable, c.SaldoInicial, "
    "c.TotalDepositos, c.TotalRetiros, c.SaldoFinalTeorico, c.SaldoFinalFisico, "
    "c.Diferencia, c.ConteoMaquina, c.EstadoCuadre, c.Observaciones, "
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
            "observaciones": f["Observaciones"],
            "id_usuario_responsable": f["IdUsuarioResponsable"],
            "id_autorizado_por": f["IdAutorizadoPor"],
            "fecha_hora_cuadre": f["FechaHoraCuadre"],
            "resolucion_cierre": f["ResolucionCierre"],
            "id_cerrado_por": f["IdCerradoPor"],
            "fecha_hora_cierre": f["FechaHoraCierre"],
        }
    )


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
                if anterior[1] == "PENDIENTE_ARQUEO":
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
            return _modelo(_leer(conn, int(nuevo)))


def arquear(
    conn: Connection,
    usuario: Usuario,
    actor: int,
    id_cuadre: int,
    datos: CuadreATMArqueo,
    ip: str,
) -> CuadreATM:
    with auditar_atm(EVENTO, TABLA, usuario, ip, f"arqueo cuadre={id_cuadre}") as aud:  # noqa: SIM117
        with conn.begin():
            fila = _leer(conn, id_cuadre, bloquear=True)
            if fila is None:
                raise problema(404, "CUADRE_NO_ENCONTRADO", "El cuadre no existe.")
            _alcance(usuario, fila["IdAgencia"])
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
                    409, "CUADRE_NO_PENDIENTE", "El cuadre ya tiene arqueo registrado."
                )
            cambios: dict[str, Any] = {"estado": estado, "diferencia": str(diferencia)}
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
            return _modelo(_leer(conn, id_cuadre))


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
            return _modelo(_leer(conn, id_cuadre))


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
    return PageCuadreATM(
        items=[_modelo(f) for f in filas],
        page=page,
        page_size=page_size,
        total=int(total),
    )
