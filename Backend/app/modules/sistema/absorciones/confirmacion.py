"""PAR-I09.2 · Absorber en dos fases.

1. Preparar, por lotes: socios y cuentas sin dinero y sin operar. Cada fila se confirma
   sola, así que si se corta continúa donde quedó.
2. Corte, en una transacción y con la aprobación de otra persona (E0-08): saldos,
   activación y asiento de apertura. El dinero entra completo o no entra.
"""

import hashlib
import json
from datetime import date
from decimal import Decimal
from secrets import token_hex
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.security import audit
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.clientes import repository as clientes_repository
from app.modules.clientes import service as clientes
from app.modules.clientes.schemas import ClienteCreate
from app.modules.contabilidad import asientos_manuales
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.apertura import exigir_apertura
from app.modules.cuentas import repository as cuentas
from app.modules.cuentas.service import siguiente_numero_cuenta
from app.modules.sistema.absorciones import service
from app.modules.sistema.absorciones.schemas import Preparacion, Simulacion
from app.modules.sistema.absorciones.simulacion import (
    cliente_de,
    estado_de,
    riesgo_de,
)
from app.modules.transacciones import catalogo_operacion, nucleo
from app.modules.transacciones import repository as transacciones
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)

CODIGO = "PAR-ABSORCION"
TIPO_OBJETIVO = "Absorcion"
ROLES = frozenset({"ADMIN", "CONTADOR"})
PERMISO_APROBACION = asientos_manuales.PERMISO_APROBACION
TABLA = "Sistema.Absorcion"
TIPO_TRANSACCION = "Saldo_Apertura"
TIPO_ASIENTO = "APERTURA_ABSORCION"


def _texto(fila: dict[str, Any], campo: str) -> str:
    return str(fila.get(campo) or "").strip()


def _anexos(conn: Connection, id_absorcion: int) -> tuple[dict[str, Any], str]:
    """Las filas de cada anexo y la huella de lo que se va a aprobar."""
    filas = conn.execute(
        text(
            "SELECT Anexo, Datos, Huella FROM Sistema.AbsorcionCarga "
            "WHERE IdAbsorcion = :id ORDER BY Anexo"
        ),
        {"id": id_absorcion},
    ).all()
    huella = hashlib.sha256(b"".join(bytes(f.Huella) for f in filas))
    for e in service.listar_equivalencias(conn, id_absorcion):
        huella.update(e.model_dump_json().encode())
    return {f.Anexo: json.loads(f.Datos) for f in filas}, huella.hexdigest()


def _preparados(conn: Connection, id_absorcion: int) -> dict[tuple[str, str], Any]:
    filas = conn.execute(
        text(
            "SELECT Tipo, NumeroAnterior, IdCliente, IdCuenta "
            "FROM Sistema.AbsorcionNumero WHERE IdAbsorcion = :id"
        ),
        {"id": id_absorcion},
    ).all()
    return {(f.Tipo, f.NumeroAnterior): f for f in filas}


def _anotar_numero(
    conn: Connection,
    id_absorcion: int,
    origen: str,
    tipo: str,
    numero: str,
    cliente: int,
    cuenta: int | None = None,
) -> None:
    conn.execute(
        text(
            "INSERT Sistema.AbsorcionNumero "
            "(IdAbsorcion, CodigoOrigen, Tipo, NumeroAnterior, IdCliente, IdCuenta) "
            "VALUES (:id, :origen, :tipo, :numero, :cliente, :cuenta)"
        ),
        {
            "id": id_absorcion,
            "origen": origen,
            "tipo": tipo,
            "numero": numero,
            "cliente": cliente,
            "cuenta": cuenta,
        },
    )


def _exigir_cuadre(simulacion: Simulacion) -> None:
    if not simulacion.puede_confirmar:
        raise problema(
            409,
            "ABSORCION_NO_CUADRA",
            "La simulación tiene observaciones: corríjalas antes de continuar.",
        )


def _subproductos_por_codigo(conn: Connection) -> dict[str, int]:
    filas = conn.execute(
        text(
            "SELECT CodigoSubProducto, IdSubProducto "
            "FROM ProductosFinancieros.SubProducto"
        )
    ).all()
    return {f.CodigoSubProducto: f.IdSubProducto for f in filas}


def _destinos(conn: Connection, id_absorcion: int, catalogo: str) -> dict[str, str]:
    return {
        e.codigo_origen: e.codigo_destino
        for e in service.listar_equivalencias(conn, id_absorcion)
        if e.catalogo == catalogo
    }


def preparar(
    conn: Connection,
    id_absorcion: int,
    limite: int,
    agencia: str,
    actor: int,
    ip: str,
) -> Preparacion:
    """Crea hasta `limite` clientes o cuentas; se repite hasta que no quede ninguno."""
    absorcion = service._abierta(conn, id_absorcion)
    _exigir_cuadre(service.calcular(conn, id_absorcion))
    anexos, _ = _anexos(conn, id_absorcion)
    conn.execute(
        text(
            "UPDATE Sistema.Absorcion SET Estado = 'SIMULADA' WHERE IdAbsorcion = :id"
        ),
        {"id": id_absorcion},
    )
    conn.commit()
    origen = absorcion.codigo_origen
    hechos = _preparados(conn, id_absorcion)
    titulares = {n: f.IdCliente for (t, n), f in hechos.items() if t == "CLIENTE"}
    faltan_clientes = [
        f
        for f in anexos.get("CLIENTES", [])
        if _texto(f, "numeroAnterior") not in titulares
    ]
    faltan_cuentas = [
        f
        for f in anexos.get("CUENTAS", [])
        if ("CUENTA", _texto(f, "numeroAnterior")) not in hechos
    ]
    conn.rollback()
    creados = 0
    for fila in faltan_clientes[:limite]:
        numero = _texto(fila, "numeroAnterior")
        identificacion = _texto(fila, "identificacion").upper()
        evaluado = False
        try:
            existente = clientes_repository.obtener_cliente_por_identificacion(
                conn, identificacion
            )
            if existente is not None:
                id_cliente = int(existente["id_cliente"])
            else:
                alta = cliente_de(fila)
                if not isinstance(alta, ClienteCreate):  # la simulación ya lo impide
                    raise problema(
                        422, "ALTA_MANUAL", "Registre antes la empresa en Clientes."
                    )
                id_cliente = clientes.registrar_cliente(
                    conn, alta, actor, ip, agencia, confirmar_transaccion=False
                ).id_cliente
                # Sin evaluación el socio queda Pendiente y no admite cuentas
                if not clientes.aplicar_evaluacion(
                    conn, id_cliente, riesgo_de(fila), evaluador=actor, direccion_ip=ip
                ):
                    raise problema(
                        409,
                        "SOCIO_NO_ACTIVADO",
                        f"El cliente {numero} no quedó Activo: regístrelo en Clientes.",
                    )
                evaluado = True
            _anotar_numero(conn, id_absorcion, origen, "CLIENTE", numero, id_cliente)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        if evaluado:
            audit.registrar(
                audit.EventoAuditoria(
                    accion="CLI_RIESGO_EVALUADO",
                    tabla="Clientes.Cliente",
                    id_registro=str(id_cliente),
                    resultado="Exitoso",
                    usuario=actor,
                    ip=ip,
                    descripcion=f"Evaluado y habilitado en la absorción {id_absorcion}",
                )
            )
        titulares[numero] = id_cliente
        creados += 1

    abiertas = 0
    pendientes_clientes = len(faltan_clientes) - creados
    if not pendientes_clientes:
        destinos = _destinos(conn, id_absorcion, "SUBPRODUCTO")
        subproductos = _subproductos_por_codigo(conn)
        conn.rollback()
        for fila in faltan_cuentas[: limite - creados]:
            id_sub = subproductos[destinos[_texto(fila, "codigoSubProducto")]]
            id_cliente = titulares[_texto(fila, "clienteAnterior")]
            try:
                id_cuenta = cuentas.registrar_apertura(
                    conn,
                    siguiente_numero_cuenta(conn, id_sub, agencia),
                    id_cliente,
                    id_sub,
                    agencia,
                    Decimal(0),
                    actor,
                )
                _anotar_numero(
                    conn,
                    id_absorcion,
                    origen,
                    "CUENTA",
                    _texto(fila, "numeroAnterior"),
                    id_cliente,
                    id_cuenta,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            abiertas += 1
    return Preparacion(
        clientes=creados,
        cuentas=abiertas,
        pendientes=pendientes_clientes + len(faltan_cuentas) - abiertas,
    )


def _sin_preparar(anexos: dict[str, Any], hechos: dict[tuple[str, str], Any]) -> int:
    return sum(
        (tipo, _texto(f, "numeroAnterior")) not in hechos
        for anexo, tipo in (("CLIENTES", "CLIENTE"), ("CUENTAS", "CUENTA"))
        for f in anexos.get(anexo, [])
    )


def listo_para_el_corte(
    conn: Connection, id_absorcion: int
) -> tuple[Simulacion, dict[str, Any], str]:
    """Lo que exige pedir el corte, y otra vez al aprobarlo."""
    if service.obtener(conn, id_absorcion).estado != "SIMULADA":
        raise problema(
            409, "ABSORCION_SIN_PREPARAR", "Primero prepare los clientes y las cuentas."
        )
    simulacion = service.calcular(conn, id_absorcion, soltar=False)
    _exigir_cuadre(simulacion)
    anexos, huella = _anexos(conn, id_absorcion)
    faltan = _sin_preparar(anexos, _preparados(conn, id_absorcion))
    if faltan:
        raise problema(
            409,
            "ABSORCION_SIN_PREPARAR",
            f"Faltan {faltan} clientes o cuentas por preparar.",
        )
    return simulacion, anexos, huella


def _movimiento(
    conn: Connection,
    datos: dict[str, Any],
    id_cuenta: int,
    saldo: Decimal,
) -> None:
    reloj = datos["fecha_hora"]
    numero = numerar_transaccion(conn, reloj, "APE", "210000")
    id_transaccion = transacciones.insertar_transaccion(
        conn,
        {
            **datos,
            "numero_comprobante": numero.numero_comprobante,
            "secuencial": numero.secuencial,
            "registro_unico": token_hex(6).upper(),
            "numero_autorizacion": numero.numero_autorizacion,
            "codigo_procesamiento": numero.codigo_procesamiento,
            "stan": numero.stan,
            "rrn": numero.rrn,
            "id_cuenta": id_cuenta,
            "monto": saldo,
        },
    )
    # Sin aviso al socio: no es dinero recibido, es su saldo de siempre
    transacciones.aplicar_movimiento_cuenta(
        conn,
        id_transaccion,
        id_cuenta,
        "C",
        None,
        saldo,
        datos["id_fecha_contable"],
        avisar=False,
    )


def _asiento(
    conn: Connection,
    id_absorcion: int,
    anexos: dict[str, Any],
    huella: str,
    agencia: str,
    actor: int,
    reloj: Any,
    id_fecha: int,
) -> None:
    """El balance completo de la absorbida, ya homologado, en un asiento."""
    destinos = _destinos(conn, id_absorcion, "CUENTA_CONTABLE")
    saldos: dict[str, Decimal] = {}
    for fila in anexos.get("BALANCE", []):
        codigo = destinos[_texto(fila, "codigoCuenta")]
        saldos[codigo] = saldos.get(codigo, Decimal(0)) + Decimal(_texto(fila, "saldo"))
    catalogo = {
        f.CodigoCuenta: f
        for f in conn.execute(
            text(
                "SELECT CodigoCuenta, IdCuentaContable, Naturaleza "
                "FROM Contabilidad.CuentasContables"
            )
        ).all()
    }
    tipo = conn.execute(
        text(
            "SELECT IdTipoAsiento FROM Contabilidad.TiposAsiento WHERE Codigo = :codigo"
        ),
        {"codigo": TIPO_ASIENTO},
    ).scalar_one()
    calendario = contabilidad.obtener_por_id(conn, id_fecha)
    if calendario is None or not contabilidad.periodo_abierto(
        conn, calendario["fecha"]
    ):
        raise problema(
            409, "PERIODO_CONTABLE_NO_ABIERTO", "El período contable no está abierto."
        )
    absorcion = service.obtener(conn, id_absorcion)
    id_asiento = contabilidad.insertar_asiento_automatico(
        conn,
        {
            "fecha": calendario["fecha"],
            "fecha_hora": reloj,
            "agencia": agencia,
            "tipo": tipo,
            "origen": "AJUSTE",
            "nombre": f"Apertura por absorción de {absorcion.nombre_origen}",
            "usuario": actor,
            "concepto": None,
            "id_fecha": id_fecha,
            "plantilla": None,
            "evento": f"ABSORCION:{id_absorcion}",
            "huella": huella,
            "transaccion": None,
            "original": None,
        },
    )
    contabilidad.insertar_lineas_asiento(
        conn,
        [
            {
                "cuenta": catalogo[codigo].IdCuentaContable,
                "transaccion": None,
                "agencia": agencia,
                "lado": "DEBITO"
                if catalogo[codigo].Naturaleza == "DEUDORA"
                else "CREDITO",
                "monto": saldo,
                "fecha_hora": reloj,
                "asiento": id_asiento,
            }
            for codigo, saldo in sorted(saldos.items())
            if saldo
        ],
    )
    contabilidad.contabilizar_asiento(conn, id_asiento)


def corte(conn: Connection, objetivo: Objetivo, aprobador: int) -> None:
    """Dentro de la transacción de E0-08: si algo falla no queda nada."""
    id_absorcion, agencia = _id(objetivo), _agencia(objetivo)
    _, anexos, huella = listo_para_el_corte(conn, id_absorcion)
    hechos = _preparados(conn, id_absorcion)
    destinos = _destinos(conn, id_absorcion, "SUBPRODUCTO")
    subproductos = _subproductos_por_codigo(conn)
    reloj = nucleo.reloj(conn)
    id_fecha = nucleo.fijar_fecha_contable(conn, reloj)
    exigir_apertura(conn)
    canal = catalogo_operacion.id_canal(conn, "SIS")
    if not bloquear_numeracion(conn):
        raise problema(
            503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
        )
    datos = {
        "mti": "0200",
        "tipo_operacion": "Normal",
        "tipo_transaccion": TIPO_TRANSACCION,
        "id_cuenta_destino": None,
        "id_canal": canal,
        "id_agencia": agencia,
        "id_relacionada": None,
        "id_jornada": None,
        "codigo_respuesta": "00",
        "estado": "Completada",
        "creado_por": aprobador,
        "id_fecha_contable": id_fecha,
        "fecha_hora": reloj,
        "codigo_pais": "ECU",
        "ip": None,
    }
    try:
        en_anexo: set[int] = set()
        for fila in anexos.get("CUENTAS", []):
            numero = _texto(fila, "numeroAnterior")
            id_cuenta = hechos[("CUENTA", numero)].IdCuenta
            en_anexo.add(id_cuenta)
            cuenta = conn.execute(
                text(
                    "SELECT Estado, IdSubProducto, IdCliente FROM Cuentas.Cuenta "
                    "WITH (UPDLOCK, HOLDLOCK) WHERE IdCuenta = :id"
                ),
                {"id": id_cuenta},
            ).one()
            esperado = subproductos[destinos[_texto(fila, "codigoSubProducto")]]
            titular = hechos[("CLIENTE", _texto(fila, "clienteAnterior"))].IdCliente
            if (cuenta.Estado, cuenta.IdSubProducto, cuenta.IdCliente) != (
                "PendienteDeposito",
                esperado,
                titular,
            ):
                raise problema(
                    409,
                    "CUENTA_PREPARADA_CAMBIO",
                    f"La cuenta {numero} ya no coincide con el anexo.",
                )
            saldo = Decimal(_texto(fila, "saldo"))
            # El orden importa: pendiente de depósito no admite saldo, y bloqueada o
            # inactiva se marca después de abonar
            _activar(conn, id_cuenta, aprobador)
            if saldo:
                _movimiento(conn, datos, id_cuenta, saldo)
            estado, motivo = estado_de(fila)
            if estado != "Activa":
                _restringir(conn, id_cuenta, str(estado), motivo, aprobador)
            _cuadrar(conn, id_absorcion, numero, id_cuenta, saldo)
        # Preparadas que la absorbida cerró antes del corte: no llegan a existir
        for (tipo, _), hecho in hechos.items():
            if tipo == "CUENTA" and hecho.IdCuenta not in en_anexo:
                _anular(conn, hecho.IdCuenta, aprobador)
        _asiento(
            conn,
            id_absorcion,
            anexos,
            huella,
            agencia,
            aprobador,
            reloj,
            id_fecha,
        )
    except DBAPIError as exc:
        raise asientos_manuales.error_bd(exc) from None
    conn.execute(
        text(
            "UPDATE Sistema.Absorcion SET Estado = 'CONFIRMADA', "
            "ConfirmadoPor = :actor, ConfirmadoEnUtc = SYSUTCDATETIME() "
            "WHERE IdAbsorcion = :id"
        ),
        {"id": id_absorcion, "actor": aprobador},
    )


def _activar(conn: Connection, id_cuenta: int, actor: int) -> None:
    conn.execute(
        text(
            "UPDATE Cuentas.Cuenta SET Estado = 'Activa', "
            "FechaActivacion = SYSUTCDATETIME() WHERE IdCuenta = :id"
        ),
        {"id": id_cuenta},
    )
    _evento(conn, id_cuenta, "Activacion", "Activa", "Saldo de apertura", actor)


def _restringir(
    conn: Connection, id_cuenta: int, estado: str, motivo: str, actor: int
) -> None:
    conn.execute(
        text("UPDATE Cuentas.Cuenta SET Estado = :estado WHERE IdCuenta = :id"),
        {"estado": estado, "id": id_cuenta},
    )
    tipo = "Bloqueo" if estado == "Bloqueada" else "Inactivacion"
    _evento(conn, id_cuenta, tipo, estado, motivo, actor)


def _anular(conn: Connection, id_cuenta: int, actor: int) -> None:
    anulada = conn.execute(
        text(
            "UPDATE Cuentas.Cuenta SET Estado = 'Anulada' "
            "WHERE IdCuenta = :id AND Estado = 'PendienteDeposito'"
        ),
        {"id": id_cuenta},
    ).rowcount
    if anulada:
        _evento(conn, id_cuenta, "Anulacion", "Anulada", "No llegó al corte", actor)


def _evento(
    conn: Connection, id_cuenta: int, tipo: str, estado: str, detalle: str, actor: int
) -> None:
    conn.execute(
        text(
            "INSERT Cuentas.CuentaEvento (IdCuenta, TipoEvento, EstadoAnterior, "
            "EstadoActual, Detalle, RealizadoPor, IdAgencia) "
            "SELECT IdCuenta, :tipo, :anterior, :estado, :detalle, :actor, IdAgencia "
            "FROM Cuentas.Cuenta WHERE IdCuenta = :id"
        ),
        {
            "id": id_cuenta,
            "tipo": tipo,
            "anterior": "Activa"
            if estado in ("Bloqueada", "Inactiva")
            else "PendienteDeposito",
            "estado": estado,
            "detalle": detalle,
            "actor": actor,
        },
    )


def _cuadrar(
    conn: Connection, id_absorcion: int, numero: str, id_cuenta: int, saldo: Decimal
) -> None:
    """Deja escrito origen contra destino; una diferencia deshace el corte."""
    destino = conn.execute(
        text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta = :id"),
        {"id": id_cuenta},
    ).scalar_one()
    if destino != saldo:
        raise problema(
            409, "ABSORCION_NO_CUADRA", f"La cuenta {numero} no quedó con su saldo."
        )
    conn.execute(
        text(
            "INSERT Sistema.AbsorcionCuadre "
            "(IdAbsorcion, NumeroCuentaAnterior, SaldoOrigen, SaldoDestino) "
            "VALUES (:id, :numero, :origen, :destino)"
        ),
        {"id": id_absorcion, "numero": numero, "origen": saldo, "destino": destino},
    )


def _id(objetivo: Objetivo) -> int:
    if (
        objetivo.tipo == TIPO_OBJETIVO
        and objetivo.id.isascii()
        and objetivo.id.isdecimal()
        and 0 < int(objetivo.id) <= 2147483647
    ):
        return int(objetivo.id)
    raise problema(422, "OBJETIVO_INVALIDO", "La absorción no es válida.")


def _agencia(objetivo: Objetivo) -> str:
    if objetivo.agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    return objetivo.agencia


def validar_aprobador(objetivo: Objetivo, id_aprobador: int) -> None:
    """Quien registró la absorción no aprueba su corte, aunque lo envíe otro."""
    with get_engine("cooperativa").connect() as conn:
        creador = conn.execute(
            text("SELECT CreadoPor FROM Sistema.Absorcion WHERE IdAbsorcion = :id"),
            {"id": _id(objetivo)},
        ).scalar()
    if creador == id_aprobador:
        raise problema(
            403,
            "APROBADOR_ES_SOLICITANTE",
            "Quien registró la absorción no puede aprobarla.",
        )


class AprobacionAbsorcion:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        simulacion, _, huella = listo_para_el_corte(conn, _id(objetivo))
        return Plan(
            {"idAbsorcion": _id(objetivo)},
            {"estado": "SIMULADA"},
            {
                "estado": "CONFIRMADA",
                "clientes": simulacion.clientes,
                "cuentas": simulacion.cuentas,
                "totalCuentas": str(simulacion.total_cuentas),
                "totalDebito": str(simulacion.total_deudor),
            },
            huella,
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _anexos(conn, _id(objetivo))[1]

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("El corte de la absorción requiere un aprobador acreditado.")


OPERACION = Operacion(
    CODIGO,
    TIPO_OBJETIVO,
    "cooperativa",
    ROLES,
    PERMISO_APROBACION,
    AprobacionAbsorcion(),
    tabla_auditada=TABLA,
    solicitud_directa=False,
    aplicar_con_aprobador=corte,
    validar_aprobador=validar_aprobador,
)
