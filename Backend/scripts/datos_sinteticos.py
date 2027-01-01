"""Datos sintéticos de dos cooperativas para las pruebas de aislamiento (AIS-I08.1).

Desde Backend, contra bases de desarrollo o prueba desechables:
    python -m scripts.datos_sinteticos \
        --confirmar-servidor-cooperativa <servidor> --confirmar-base-cooperativa <base> \
        --confirmar-servidor-seguridad <servidor> --confirmar-base-seguridad <base>

Requisitos previos, comprobados antes de escribir (menos la fase 3):
- Las dos bases se llaman `*_desechable`, llevan la propiedad extendida
  `multientidad_desechable`=1 y son el servidor y la base escritos en la orden.
- Migraciones multientidad, incluida 202612281000 (sin `CK_Entidad_UnaFila`), y la
  fase 3 (claves únicas por entidad y DEFAULT de `IdEntidad` por contexto).
- Políticas de aislamiento completas y activas en todos los esquemas de las dos bases, y
  un login sin exención que pueda ver sus definiciones: los servicios que se reutilizan
  no filtran por entidad.
- Ese login tiene lo mismo que usa la aplicación.
- Usuario `sys` en SeguridadDB.
- La entidad 2, si ya existe, es la sintética de este comando (nombre y RUC).

Registra la entidad 2 si falta, la siembra desde la 1 (`plataforma.semillas`) y deja en
cada una 20 socios con pasaporte ficticio, una cuenta y tres movimientos con su asiento,
y al primer socio un crédito desembolsado. El de la entidad 2 lleva fecha de un día ya
terminado, que queda como el siguiente por cerrar, para que la cartera lo pueda cortar.
Identificaciones y números de cuenta coinciden entre ambas: una consulta sin filtro
devuelve la fila de la otra. Es repetible. Al final concilia saldos y asientos con los
movimientos; la custodia de caja no se concilia: no hay jornada ni movimiento de caja.
`scripts.probar_fuga` usa las mismas entidades 1 y 2: ejecutar antes este comando (la
entidad 2 que crea `probar_fuga` no es la sintética y aquí se rechaza).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from secrets import token_hex

from fastapi import HTTPException
from sqlalchemy import (
    Connection,
    case,
    column,
    func,
    insert,
    select,
    table,
    text,
    update,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.expression import TableClause

from app.core.database import entidad as entidades
from app.core.database.db import DbName, get_engine
from app.core.database.entidad import Entidad, en_entidad
from app.modules.clientes import repository as clientes_repo
from app.modules.clientes import service as clientes_service
from app.modules.clientes.schemas import ClienteCreate, DireccionCreate, RiesgoCreate
from app.modules.contabilidad import apertura
from app.modules.contabilidad import cierre_diario_repository as cierres
from app.modules.contabilidad import repository as contabilidad_repo
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.service import ahora_ecuador, resolver_id_fecha_contable
from app.modules.creditos import configuracion as creditos_configuracion
from app.modules.creditos import desembolso
from app.modules.creditos import repository as creditos_repo
from app.modules.creditos import service as creditos_service
from app.modules.creditos.schemas import Simulacion, SimulacionRequest
from app.modules.cuentas import service as cuentas_service
from app.modules.cuentas.schemas import CuentaPendienteCreate
from app.modules.parametros import general
from app.modules.parametros.service import hoy
from app.modules.plataforma.semillas import sembrar
from app.modules.productos import numeracion
from app.modules.productos import service as productos_service
from app.modules.productos.numeracion_formato import formar_numero
from app.modules.transacciones import (
    catalogo_operacion,
    contabilidad_ventanilla,
    nucleo,
)
from app.modules.transacciones import repository as transacciones_repo
from app.modules.transacciones.dependencias import DatosAsiento
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)
from scripts.datos_entidad import BASES, ErrorDatos, MotorSql, describir
from scripts.generar_aislamiento import TABLAS_SQL
from scripts.verificar_aislamiento import _PREDICADOS_SQL, revisar

ENTIDAD_A = 1
ENTIDAD_B = 2
SOCIOS = 20
# Provincia 99 no existe: no puede ser el RUC de nadie
RUC_B = "9990000002001"
NOMBRE_B = "Cooperativa Sintetica Beta"
# Solo para la columna de autoría del parámetro contable; no es un usuario real
ACTOR_PARAMETRO = "user_datos_sinteticos"
IP = "127.0.0.1"
CERTIFICADOS = "CERTIFICADO_APORTACION"
# Los que la apertura sabe devolver además de los certificados (cuentas.schemas)
TIPOS_CUENTA = ("Ahorro", "Corriente")


def _tabla(esquema: str, nombre: str, *columnas: str):
    return table(nombre, *(column(c) for c in columnas), schema=esquema)


_REGISTRO = _tabla("Organizacion", "Entidad", "IdEntidad", "Nombre", "RUC", "Estado")
_USUARIOS = _tabla("Organizacion", "Usuarios", "IdEntidad", "UsuarioID", "KeyUsuario")
_PERFIL = _tabla("Organizacion", "Entidad", "IdEntidad", "RUC", "RazonSocial")
_RESTRICCIONES = _tabla("sys", "check_constraints", "name", "parent_object_id")
_AGENCIA = _tabla(
    "Organizacion",
    "Agencia",
    "IdEntidad",
    "IdAgencia",
    "IdCiudad",
    "TipoAgencia",
    "Estado",
)
_PRODUCTO = _tabla(
    "ProductosFinancieros",
    "Producto",
    "IdProducto",
    "IdTipoProducto",
    "TipoProducto",
    "TipoCuenta",
    "Estado",
    "EstadoProducto",
)
_TIPO_PRODUCTO = _tabla(
    "ProductosFinancieros", "TipoProducto", "IdTipoProducto", "Codigo"
)
_SUBPRODUCTO = _tabla(
    "ProductosFinancieros",
    "SubProducto",
    "IdEntidad",
    "IdSubProducto",
    "IdProducto",
    "CodigoSubProducto",
    "Estado",
    "EstadoSubProducto",
)
_SECUENCIA = _tabla(
    "ProductosFinancieros", "SecuenciaCuenta", "IdReglaNumeracion", "UltimoNumero"
)
_CUENTA = _tabla(
    "Cuentas",
    "Cuenta",
    "IdEntidad",
    "IdCuenta",
    "IdCliente",
    "IdSubProducto",
    "NumeroCuenta",
    "Saldo",
)
_MOVIMIENTO = _tabla(
    "Cuentas",
    "MovimientoTransaccion",
    "IdCuenta",
    "IdTransaccion",
    "TipoMovimiento",
    "Monto",
)
_TRANSACCION = _tabla(
    "Transacciones",
    "Transaccion",
    "IdEntidad",
    "IdTransaccion",
    "ClaveIdempotencia",
)
_ASIENTO = _tabla("Contabilidad", "AsientoContable", "IdAsientoContable", "Estado")
_LINEA = _tabla(
    "Contabilidad",
    "MovimientosContables",
    "IdAsientoContable",
    "IdTransaccion",
    "TipoMovimiento",
    "Monto",
)
_PERIODO = _tabla(
    "Contabilidad", "PeriodoContable", "IdEntidad", "Anio", "Mes", "Estado"
)


@dataclass(frozen=True)
class Movimiento:
    clave: str
    tipo: str
    naturaleza: str
    monto: Decimal


@dataclass(frozen=True)
class Resumen:
    id_entidad: int
    codigo_subproducto: str
    numeros: dict[int, str]
    movimientos_nuevos: int


def identificacion(indice: int) -> str:
    """Pasaporte ficticio: con letras no puede ser una cédula ni un RUC."""
    return f"SINT{indice:06d}"


def datos_socio(
    id_entidad: int, indice: int, id_ciudad: int, pais: str
) -> ClienteCreate:
    return ClienteCreate(
        identificacion=identificacion(indice),
        tipo_documento="P",
        codigo_pais_emision="ECU",
        fecha_vencimiento=date(2099, 12, 31),
        tipo_cliente="Natural",
        nombres=f"Socio Sintetico {indice:02d}",
        apellidos=f"Prueba Entidad {id_entidad}",
        fecha_nacimiento=date(1990, 1, indice),
        genero="M" if indice % 2 else "F",
        estado_civil="Soltero",
        codigo_pais_nacionalidad="ECU",
        telefono_celular=f"00000{indice:05d}",
        email=f"socio{indice:02d}.e{id_entidad}@ejemplo.invalid",
        consentimiento_datos=True,
        direccion=DireccionCreate(
            codigo_pais=pais,
            id_ciudad=id_ciudad,
            calle_direccion=f"Calle Ficticia {indice:02d}",
            referencia_ubicacion="Direccion sintetica de prueba",
        ),
    )


def plan_movimientos(
    id_entidad: int, indice: int, minimo: Decimal
) -> tuple[Movimiento, ...]:
    """Depósito de apertura, segundo depósito y un retiro menor que ambos."""
    primero = max(Decimal("100.00"), minimo) + indice
    pasos = (
        ("Deposito", "C", primero),
        ("Deposito", "C", Decimal("50.00")),
        ("Retiro", "D", Decimal("25.00")),
    )
    return tuple(
        Movimiento(
            f"sint:e{id_entidad}:s{indice:02d}:{n}",
            tipo,
            naturaleza,
            monto.quantize(Decimal("0.01")),
        )
        for n, (tipo, naturaleza, monto) in enumerate(pasos, start=1)
    )


def verificar_destino(
    confirmar: Mapping[str, tuple[str, str]], motor: MotorSql | None = None
) -> None:
    """Las dos bases se comprueban antes de escribir en cualquiera."""
    motor = motor or MotorSql()
    bases: tuple[DbName, ...] = BASES  # pyright: ignore[reportAssignmentType]
    with en_entidad(Entidad(ENTIDAD_A)):
        for base in bases:
            with get_engine(base).connect() as conn:
                servidor, nombre, desechable = motor.base(conn)
            pedido_servidor, pedido_base = confirmar[base]
            if (pedido_servidor.casefold(), pedido_base) != (
                servidor.casefold(),
                nombre,
            ):
                raise ErrorDatos(
                    f"El servidor o la base de {base} confirmados no son los conectados."
                )
            if not desechable:
                raise ErrorDatos(
                    f"Negado: {nombre} no está marcada como base desechable."
                )


def verificar_politicas(entidad_b: int = ENTIDAD_B) -> None:
    """Cada tabla propia de las dos bases con FILTER y BLOCK, todas las políticas
    activas y, de hecho, sin ver filas ajenas desde la segunda entidad (login exento)."""
    sondas = {"cooperativa": _AGENCIA, "seguridad": _USUARIOS}
    for base, sonda in sondas.items():
        motor = get_engine(base)  # pyright: ignore[reportArgumentType]
        total = select(func.count()).select_from(sonda)
        with en_entidad(Entidad(ENTIDAD_A)), motor.connect() as conn:
            tablas = conn.execute(TABLAS_SQL).mappings().all()
            predicados = conn.execute(_PREDICADOS_SQL).mappings().all()
            propias = conn.execute(total).scalar_one()
        fallos = revisar(tablas, predicados) if tablas else ["no se ve ninguna tabla"]
        fallos += sorted(
            {f"{p['politica']}: apagada" for p in predicados if not p["activa"]}
        )
        if fallos:
            raise ErrorDatos(
                f"Aislamiento incompleto en {base} (ver scripts.verificar_aislamiento): "
                f"{'; '.join(fallos[:5])}"
            )
        with en_entidad(Entidad(entidad_b)), motor.connect() as conn:
            visibles = conn.execute(
                total.where(sonda.c.IdEntidad != entidad_b)
            ).scalar_one()
        if not propias or visibles:
            raise ErrorDatos(
                f"Las políticas no filtran en {base}: use un usuario sin exención."
            )


def verificar_migracion() -> None:
    with en_entidad(Entidad(ENTIDAD_A)), get_engine("cooperativa").connect() as conn:
        unica = conn.execute(
            select(_RESTRICCIONES.c.name).where(
                _RESTRICCIONES.c.name == "CK_Entidad_UnaFila",
                _RESTRICCIONES.c.parent_object_id
                == func.object_id("Organizacion.Entidad"),
            )
        ).first()
    if unica is not None:
        raise ErrorDatos("Falta la migración 202612281000 en CooperativaDB.")


def verificar_entidad_b(entidad_b: int = ENTIDAD_B) -> None:
    """Comprueba en las dos bases que el destino está libre o es el sintético."""
    consultas: tuple[tuple[DbName, TableClause, tuple[str, str]], ...] = (
        ("seguridad", _REGISTRO, ("Nombre", "RUC")),
        ("cooperativa", _PERFIL, ("RazonSocial", "RUC")),
    )
    with en_entidad(Entidad(entidad_b)):
        for base, tabla, (nombre, ruc) in consultas:
            with get_engine(base).connect() as conn:
                fila = conn.execute(
                    select(tabla.c[nombre], tabla.c[ruc]).where(
                        tabla.c.IdEntidad == entidad_b
                    )
                ).first()
            if fila is not None and tuple(fila) != (NOMBRE_B, RUC_B):
                raise ErrorDatos(
                    f"Negado: la entidad {entidad_b} de {base} no es la sintética."
                )


def verificar_requisitos(entidad_b: int = ENTIDAD_B) -> int:
    """Todo antes de la primera escritura. Devuelve el usuario `sys`."""
    verificar_politicas(entidad_b)
    verificar_migracion()
    verificar_entidad_b(entidad_b)
    return actor_sistema()


def registrar_entidad_b(entidad_b: int = ENTIDAD_B) -> None:
    """Solo en el registro: el perfil de CooperativaDB lo crea la siembra."""
    propia = _REGISTRO.c.IdEntidad == entidad_b
    with get_engine("seguridad").begin() as conn:
        estado = conn.execute(select(_REGISTRO.c.Estado).where(propia)).first()
        if estado is None:
            conn.execute(
                insert(_REGISTRO).values(
                    IdEntidad=entidad_b, Nombre=NOMBRE_B, RUC=RUC_B, Estado="A"
                )
            )
        elif estado[0] != "A":
            conn.execute(update(_REGISTRO).where(propia).values(Estado="A"))
    entidades.reiniciar_registro()


def actor_sistema() -> int:
    """UsuarioID del usuario `sys` de las tareas automáticas."""
    with en_entidad(Entidad(ENTIDAD_A)), get_engine("seguridad").connect() as conn:
        id_usuario = conn.execute(
            select(_USUARIOS.c.UsuarioID).where(_USUARIOS.c.KeyUsuario == "sys")
        ).scalar()
    if id_usuario is None:
        raise ErrorDatos("Falta el usuario `sys` en SeguridadDB.")
    return int(id_usuario)


def _agencia(conn: Connection, id_entidad: int) -> tuple[str, int, str]:
    fila = conn.execute(
        select(_AGENCIA.c.IdAgencia, _AGENCIA.c.IdCiudad).where(
            _AGENCIA.c.IdEntidad == id_entidad,
            _AGENCIA.c.TipoAgencia == "Matriz",
            _AGENCIA.c.Estado == "A",
        )
    ).first()
    if fila is None:
        raise ErrorDatos(f"La entidad {id_entidad} no tiene matriz activa.")
    agencia = str(fila[0]).strip()
    return agencia, int(fila[1]), catalogo_operacion.pais_agencia(conn, agencia)


def asegurar_socio(
    conn: Connection,
    id_entidad: int,
    indice: int,
    agencia: tuple[str, int, str],
    actor: int,
) -> int:
    id_agencia, id_ciudad, pais = agencia
    previo = clientes_repo.obtener_cliente_por_identificacion(
        conn, identificacion(indice)
    )
    if previo is None:
        creado = clientes_service.registrar_cliente(
            conn,
            datos_socio(id_entidad, indice, id_ciudad, pais),
            creado_por=actor,
            direccion_ip=IP,
            id_agencia=id_agencia,
        )
        id_cliente, estado = creado.id_cliente, creado.estado
    else:
        id_cliente, estado = int(previo["id_cliente"]), str(previo["estado"])
    if estado == "Pendiente":
        clientes_service.registrar_evaluacion_riesgo(
            conn,
            id_cliente,
            RiesgoCreate(esPEP=False, observaciones="Evaluacion sintetica de prueba"),
            evaluador=actor,
            direccion_ip=IP,
        )
    conn.commit()
    return id_cliente


def impedimentos(
    conn: Connection, id_cliente: int, id_sub: int, tipo_cuenta: str | None
) -> list[str]:
    """Códigos de por qué no se puede abrir la cuenta y depositar en ella."""
    motivos = [] if tipo_cuenta in TIPOS_CUENTA else ["TIPO_CUENTA_NO_ADMITIDO"]
    if numeracion.vigente(conn, id_sub) is None:
        motivos.append("SIN_REGLA_NUMERACION")
    if not productos_service.condiciones_vigentes(conn, id_sub, hoy(), "FICHA"):
        motivos.append("SIN_CONDICIONES_VIGENTES")
    motivos += productos_service.cliente_elegible(conn, id_cliente, id_sub, hoy())[1]
    try:
        cuenta_contable(conn, id_sub, "CAPITAL", hoy())
    except HTTPException as exc:
        motivos.append(str(exc.detail["code"]))  # pyright: ignore[reportArgumentType]
    return motivos


def elegir_subproducto(
    conn: Connection, id_entidad: int, id_cliente: int, codigo: str | None
) -> tuple[int, str]:
    """(id, código) de un subproducto de cuenta que admite al socio. En la segunda
    entidad se exige el mismo código que en la primera."""
    consulta = (
        select(
            _SUBPRODUCTO.c.IdSubProducto,
            _SUBPRODUCTO.c.CodigoSubProducto,
            _PRODUCTO.c.TipoCuenta,
        )
        .select_from(
            _SUBPRODUCTO.join(
                _PRODUCTO, _PRODUCTO.c.IdProducto == _SUBPRODUCTO.c.IdProducto
            ).outerjoin(
                _TIPO_PRODUCTO,
                _TIPO_PRODUCTO.c.IdTipoProducto == _PRODUCTO.c.IdTipoProducto,
            )
        )
        .where(
            _SUBPRODUCTO.c.IdEntidad == id_entidad,
            _SUBPRODUCTO.c.Estado == "A",
            _SUBPRODUCTO.c.EstadoSubProducto == "Activo",
            _PRODUCTO.c.Estado == "A",
            _PRODUCTO.c.EstadoProducto == "Activo",
            _PRODUCTO.c.TipoProducto == "Cuenta",
            func.coalesce(_TIPO_PRODUCTO.c.Codigo, "") != CERTIFICADOS,
        )
        .order_by(_SUBPRODUCTO.c.CodigoSubProducto)
    )
    if codigo is not None:
        consulta = consulta.where(_SUBPRODUCTO.c.CodigoSubProducto == codigo)
    candidatos = [(int(i), str(c), t) for i, c, t in conn.execute(consulta)]
    # Repetición: el socio ya tiene su cuenta y el producto puede no admitir otra
    for id_sub, cod, _ in candidatos:
        if _cuenta_de(conn, id_entidad, id_cliente, id_sub) is not None:
            return id_sub, cod
    descartados = []
    for id_sub, cod, tipo_cuenta in candidatos:
        motivos = impedimentos(conn, id_cliente, id_sub, tipo_cuenta)
        if not motivos:
            return id_sub, cod
        descartados.append(f"subproducto {id_sub}: {', '.join(motivos)}")
    raise ErrorDatos(
        f"La entidad {id_entidad} no tiene un subproducto de cuenta utilizable "
        f"({'; '.join(descartados[:8]) or 'ninguno activo'})."
    )


def _cuenta_de(
    conn: Connection, id_entidad: int, id_cliente: int, id_sub: int
) -> tuple[int, str] | None:
    fila = conn.execute(
        select(_CUENTA.c.IdCuenta, _CUENTA.c.NumeroCuenta)
        .where(
            _CUENTA.c.IdEntidad == id_entidad,
            _CUENTA.c.IdCliente == id_cliente,
            _CUENTA.c.IdSubProducto == id_sub,
        )
        .order_by(_CUENTA.c.IdCuenta)
    ).first()
    return None if fila is None else (int(fila[0]), str(fila[1]).strip())


def secuencia_de(regla: numeracion.ReglaEntrada, numero: str, agencia: str) -> int:
    """El consecutivo con el que `regla` formó `numero`."""
    inicio = len(regla.prefijo) + (3 if regla.incluye_agencia else 0)
    texto = numero[inicio : inicio + regla.longitud_secuencia]
    if not texto.isdigit() or formar_numero(regla, int(texto), agencia) != numero:
        raise ErrorDatos(
            "La numeración de las dos entidades no permite repetir los números de cuenta."
        )
    return int(texto)


def preparar_numero(conn: Connection, id_sub: int, numero: str, agencia: str) -> None:
    """Adelanta el contador para que la próxima apertura emita `numero`."""
    fila = numeracion.vigente(conn, id_sub)
    if fila is None:
        raise ErrorDatos("El subproducto no tiene regla de numeración vigente.")
    anterior = secuencia_de(numeracion.configuracion(fila), numero, agencia) - 1
    serie = fila["IdReglaSecuencia"] or fila["IdReglaNumeracion"]
    propia = _SECUENCIA.c.IdReglaNumeracion == serie
    conn.execute(
        update(_SECUENCIA)
        .where(propia, _SECUENCIA.c.UltimoNumero <= anterior)
        .values(UltimoNumero=anterior)
    )
    # No sirve `rowcount`: el NOCOUNT que dejan otros lotes en la conexión da -1
    ultimo = conn.execute(select(_SECUENCIA.c.UltimoNumero).where(propia)).scalar()
    if ultimo != anterior:
        raise ErrorDatos(
            "El contador de cuentas ya pasó el número a repetir; recrear la base."
        )


def asegurar_cuenta(
    conn: Connection,
    id_entidad: int,
    id_cliente: int,
    id_sub: int,
    agencia: str,
    actor: int,
    numero: str | None,
) -> tuple[int, str]:
    cuenta = _cuenta_de(conn, id_entidad, id_cliente, id_sub)
    if cuenta is None:
        if numero is not None:
            preparar_numero(conn, id_sub, numero, agencia)
        creada = cuentas_service.abrir_cuenta_pendiente(
            conn,
            # El contrato solo admite los nombres del JSON
            CuentaPendienteCreate.model_validate(
                {"idCliente": id_cliente, "idSubProducto": id_sub}
            ),
            agencia=agencia,
            actor=actor,
        )
        cuenta = creada.id_cuenta, creada.numero_cuenta.strip()
    conn.commit()
    if numero is not None and cuenta[1] != numero:
        raise ErrorDatos(
            "Los números de cuenta de las dos entidades no coinciden; recrear la base."
        )
    return cuenta


def asegurar_contabilidad(conn: Connection, id_entidad: int) -> None:
    """Lo que la siembra no trae y sin lo cual no se contabiliza: inicio de la
    contabilidad y período del día."""
    with conn.begin():
        if apertura.consultar(conn)["requerida"]:
            general.programar(
                conn, apertura.PARAMETRO, "true", hoy(), actor=ACTOR_PARAMETRO
            )
        id_fecha = resolver_id_fecha_contable(conn, ahora_ecuador())
        calendario = contabilidad_repo.obtener_por_id(conn, id_fecha)
        if calendario is None:
            raise ErrorDatos("Falta la fecha contable de hoy.")
        fecha = calendario["fecha"]
        estado = conn.execute(
            select(_PERIODO.c.Estado).where(
                _PERIODO.c.IdEntidad == id_entidad,
                _PERIODO.c.Anio == fecha.year,
                _PERIODO.c.Mes == fecha.month,
            )
        ).scalar()
        if estado is None:
            conn.execute(
                insert(_PERIODO).values(
                    IdEntidad=id_entidad,
                    Anio=fecha.year,
                    Mes=fecha.month,
                    Estado="ABIERTO",
                )
            )


def _insertar_transaccion(
    conn: Connection,
    movimiento: Movimiento,
    catalogo: contabilidad_ventanilla.ConfiguracionCanal,
    id_cuenta: int,
    lugar: tuple[str, str],
    actor: int,
    ahora: datetime,
    id_fecha: int,
) -> int:
    """La fila de la operación, numerada y con su clave. `lugar` es agencia y país."""
    if not bloquear_numeracion(conn):
        raise ErrorDatos("No se pudo reservar el consecutivo.")
    numero = numerar_transaccion(conn, ahora, catalogo.prefijo, catalogo.procesamiento)
    sistema = catalogo_operacion.id_canal(conn, "SIS")
    id_tx = transacciones_repo.insertar_transaccion(
        conn,
        {
            "numero_comprobante": numero.numero_comprobante,
            "secuencial": numero.secuencial,
            "registro_unico": token_hex(6).upper(),
            "numero_autorizacion": numero.numero_autorizacion,
            "mti": "0200",
            "codigo_procesamiento": numero.codigo_procesamiento,
            "stan": numero.stan,
            "rrn": numero.rrn,
            "tipo_operacion": "Normal",
            "tipo_transaccion": movimiento.tipo,
            "id_cuenta": id_cuenta,
            "id_cuenta_destino": None,
            "id_canal": sistema,
            "id_agencia": lugar[0],
            "id_jornada": None,
            "id_relacionada": None,
            "monto": movimiento.monto,
            "codigo_pais": lugar[1],
            "fecha_hora": ahora,
            "codigo_respuesta": "00",
            "ip": None,
            "estado": "Completada",
            "creado_por": actor,
            "id_fecha_contable": id_fecha,
        },
    )
    transacciones_repo.vincular_clave(conn, id_tx, movimiento.clave)
    if movimiento.naturaleza == "C":
        cuentas_service.activar_si_corresponde(conn, id_cuenta, movimiento.monto, actor)
    return id_tx


def registrar_movimiento(
    conn: Connection,
    movimiento: Movimiento,
    id_cuenta: int,
    agencia: tuple[str, int, str],
    actor: int,
) -> bool:
    """Transacción, saldo y asiento juntos. False si la clave ya existía.

    El núcleo de operaciones exige jornada de caja y el canal SIS no admite depósitos:
    se usa su fase de registro, con el catálogo y las plantillas de ventanilla.
    """
    id_agencia, _, pais = agencia
    with conn.begin():
        sistema = catalogo_operacion.id_canal(conn, "SIS")
        if transacciones_repo.buscar_por_clave(conn, sistema, movimiento.clave):
            return False
        catalogo = contabilidad_ventanilla.configuracion_canal(
            conn,
            movimiento.tipo,
            catalogo_operacion.id_canal(conn, contabilidad_ventanilla.CODIGO_CANAL),
            contabilidad_ventanilla.CODIGO_CANAL,
            sin_jornada=False,
        )
        ahora = ahora_ecuador()
        id_fecha = resolver_id_fecha_contable(conn, ahora)

        def contabilizar(datos: DatosAsiento) -> int:
            operacion = (
                contabilidad_ventanilla.contabilizar_deposito
                if movimiento.tipo == "Deposito"
                else contabilidad_ventanilla.contabilizar_retiro
            )
            fila = conn.execute(
                select(_CUENTA.c.IdSubProducto).where(_CUENTA.c.IdCuenta == id_cuenta)
            ).scalar_one()
            return operacion(
                conn,
                id_transaccion=datos.id_transaccion,
                id_subproducto=fila,
                id_agencia=id_agencia,
                id_fecha_contable=id_fecha,
                id_cajero=actor,
                fecha_hora=ahora,
                monto=datos.monto,
            )

        nucleo.registrar_operacion(
            conn,
            movimiento.tipo,
            sistema,
            id_cuenta,
            movimiento.monto,
            nucleo.ContextoRegistro(
                deps=None,
                agencia=id_agencia,
                naturaleza=movimiento.naturaleza,
                cobros=None,
                comision=Decimal(0),
                contabilizar=contabilizar,
                registrar=lambda: (
                    _insertar_transaccion(
                        conn,
                        movimiento,
                        catalogo,
                        id_cuenta,
                        (id_agencia, pais),
                        actor,
                        ahora,
                        id_fecha,
                    ),
                    id_fecha,
                ),
                registrar_efectivo=lambda *_: None,
                finalizar=lambda _: None,
            ),
        )
    return True


_NUEVA_SITUACION = text("""
    SET NOCOUNT ON;
    INSERT Credito.SituacionFinanciera(
        IdCliente,RelacionLaboral,AntiguedadLaboralMeses,IngresoMensual,GastoMensual,
        RegistradoPor,VigenteHasta
    ) VALUES(:cliente,'DEPENDIENTE',24,2000,500,:actor,:hasta);
    SELECT CONVERT(bigint,SCOPE_IDENTITY());
""")
# Nace aprobada: la evaluación, los niveles y las firmas no son lo que se ensaya
_NUEVA_SOLICITUD = text("""
    SET NOCOUNT ON;
    INSERT Credito.CreditoSolicitud(
        NumeroSolicitud,IdCliente,IdTipoCredito,IdProducto,IdSubProducto,IdAgencia,IdCanal,
        IdSituacion,Monto,PlazoMeses,SistemaAmortizacion,TasaNominalAnual,CuotaReferencial,
        TotalIntereses,TotalSeguros,TotalImpuestos,CapacidadPago,Estado,ConsienteConsultaBuro,
        DeclaraLicitudFondos,FechaSolicitud,FechaResolucion,TipoRevision,CreadoPor,
        IdFechaContable,IdCuentaDestino,InicioVigenciaAprobacion
    ) VALUES(
        :numero,:cliente,:tipo,:producto,:subproducto,:agencia,:canal,
        :situacion,:monto,:plazo,:sistema,:tasa,:cuota,
        :intereses,:seguros,:impuestos,1500,'APROBADA',0,
        1,:fecha,:instante,'Automatica',:actor,
        :id_fecha,:cuenta,:fecha
    );
    SELECT CONVERT(bigint,SCOPE_IDENTITY());
""")


def _plan_de_credito(
    conn: Connection, id_entidad: int, fecha: date, agencia: str
) -> tuple[int, int, int, Decimal, Simulacion, str]:
    """(subproducto, producto, tipo, monto, plan, sistema) del primer subproducto con el
    que la copia permite simular y repartir la cartera."""
    candidatos = conn.execute(
        text("""
            SELECT s.IdSubProducto,p.IdProducto,p.IdTipoCredito
            FROM ProductosFinancieros.SubProducto s
            JOIN ProductosFinancieros.Producto p ON p.IdProducto=s.IdProducto
            WHERE s.IdEntidad=:e AND s.Estado='A' AND s.EstadoSubProducto='Activo'
              AND p.Estado='A' AND p.EstadoProducto='Activo'
              AND p.TipoProducto='Credito' AND p.IdTipoCredito IS NOT NULL
            ORDER BY s.CodigoSubProducto
        """),
        {"e": id_entidad},
    ).all()
    motivos: set[str] = set()
    for subproducto, producto, tipo in candidatos:
        tasas = creditos_repo.tasas_vigentes(conn, tipo, fecha, producto, subproducto)
        for tasa in tasas:
            monto = max(Decimal(tasa["monto_minimo"] or 0), Decimal("1000.00"))
            if tasa["monto_maximo"] is not None:
                monto = min(monto, Decimal(tasa["monto_maximo"]))
            plazo = min(
                max(tasa.get("plazo_minimo_meses") or 1, 12),
                tasa["plazo_maximo_meses"],
            )
            for sistema in ("FRANCES", "ALEMAN"):
                try:
                    plan = creditos_service.simular(
                        conn,
                        SimulacionRequest.model_validate(
                            {
                                "idTipoCredito": tipo,
                                "idSubProducto": subproducto,
                                "monto": monto,
                                "plazoMeses": plazo,
                                "sistemaAmortizacion": sistema,
                            }
                        ),
                        hoy=fecha,
                        agencia=agencia,
                    )
                    desembolso.capital_por_bandas(conn, subproducto, fecha, plan)
                except HTTPException as exc:
                    motivos.add(str(exc.detail["code"]))  # pyright: ignore[reportArgumentType]
                    continue
                return subproducto, producto, tipo, monto, plan, sistema
    raise ErrorDatos(
        f"La entidad {id_entidad} no puede desembolsar un crédito "
        f"({', '.join(sorted(motivos)) or 'sin subproducto o tasa de crédito'})."
    )


def _dia_ya_terminado(conn: Connection, vigente: date, actor: int) -> tuple[int, date]:
    """Un día contable anterior al vigente, dejando cerrado el que lo precede: así es
    el siguiente que toca cerrar. No el último del mes, que además cierra el mes."""

    def anterior(fecha: date) -> tuple[int, date]:
        fila = cierres.ultimo_dia_contable_antes(conn, fecha)
        if fila is None:
            raise ErrorDatos("El calendario no tiene días contables anteriores.")
        return fila["id_fecha_contable"], fila["fecha"]

    siguiente = vigente
    id_fecha, fecha = anterior(siguiente)
    while siguiente.month != fecha.month:
        siguiente = fecha
        id_fecha, fecha = anterior(siguiente)
    if cierres.ultimo_cerrado(conn) is None:
        conn.execute(
            text("""
                INSERT Contabilidad.CierreDiario(
                    IdFechaContable,Estado,IniciadoPor,FechaCierre,CerradoPor
                ) VALUES(:id,'CERRADO',:actor,SYSUTCDATETIME(),:actor)
            """),
            {"id": anterior(fecha)[0], "actor": actor},
        )
    return id_fecha, fecha


def asegurar_credito(conn: Connection, id_entidad: int, actor: int) -> None:
    """Un crédito desembolsado en la cuenta del primer socio, con su transacción, plan,
    cuotas y asiento reales. Todo o nada; repetible."""
    with conn.begin():
        socio = clientes_repo.obtener_cliente_por_identificacion(
            conn, identificacion(1)
        )
        if socio is None:
            raise ErrorDatos(f"La entidad {id_entidad} no tiene socios sintéticos.")
        cliente = int(socio["id_cliente"])
        if conn.execute(
            text(
                "SELECT 1 FROM Credito.Credito "
                "WHERE IdEntidad=:e AND IdCliente=:cliente"
            ),
            {"e": id_entidad, "cliente": cliente},
        ).first():
            return
        cuenta = conn.execute(
            select(_CUENTA.c.IdCuenta)
            .where(_CUENTA.c.IdEntidad == id_entidad, _CUENTA.c.IdCliente == cliente)
            .order_by(_CUENTA.c.IdCuenta)
        ).scalar_one()
        agencia, _, pais = _agencia(conn, id_entidad)
        ahora = ahora_ecuador()
        id_fecha = resolver_id_fecha_contable(conn, ahora)
        calendario = contabilidad_repo.obtener_por_id(conn, id_fecha)
        if calendario is None:
            raise ErrorDatos("Falta la fecha contable de hoy.")
        fecha = calendario["fecha"]
        # En A los cierres son los de la copia: su crédito va en el día en curso
        if id_entidad != ENTIDAD_A:
            id_fecha, fecha = _dia_ya_terminado(conn, fecha, actor)
        # La semilla de bandas nace por confirmar; solo en esta base desechable
        if not creditos_configuracion.vigente(
            conn, "bandas", 0, fecha, solo_confirmadas=True
        ):
            conn.execute(
                text(
                    "UPDATE Credito.Configuracion SET PorConfirmar=0 "
                    "WHERE IdEntidad=:e AND Clase='bandas'"
                ),
                {"e": id_entidad},
            )
        subproducto, producto, tipo, monto, plan, sistema = _plan_de_credito(
            conn, id_entidad, fecha, agencia
        )
        situacion = conn.execute(
            _NUEVA_SITUACION,
            {"cliente": cliente, "actor": actor, "hasta": fecha + timedelta(days=365)},
        ).scalar_one()
        solicitud = int(
            conn.execute(
                _NUEVA_SOLICITUD,
                {
                    "numero": f"SINT-{cliente}",
                    "cliente": cliente,
                    "tipo": tipo,
                    "producto": producto,
                    "subproducto": subproducto,
                    "agencia": agencia,
                    "canal": catalogo_operacion.id_canal(conn, "VENT"),
                    "situacion": situacion,
                    "monto": monto,
                    "plazo": len(plan.plan),
                    "sistema": sistema,
                    "tasa": plan.tasa_nominal_anual,
                    "cuota": plan.cuota_referencial,
                    "intereses": plan.total_intereses,
                    "seguros": plan.total_seguros,
                    "impuestos": plan.total_impuestos,
                    "fecha": fecha,
                    "instante": ahora,
                    "actor": actor,
                    "id_fecha": id_fecha,
                    "cuenta": cuenta,
                },
            ).scalar_one()
        )
        movimiento = Movimiento(
            f"sintcred:e{id_entidad}:{cliente}", "Desembolso_Credito", "C", monto
        )
        canal = catalogo_operacion.id_canal(conn, "SIS")
        catalogo = contabilidad_ventanilla.configuracion_canal(
            conn, movimiento.tipo, canal, "SIS", sin_jornada=True
        )
        destino = conn.execute(
            select(_CUENTA.c.IdSubProducto).where(_CUENTA.c.IdCuenta == cuenta)
        ).scalar_one()
        id_tx = nucleo.registrar_operacion(
            conn,
            movimiento.tipo,
            canal,
            cuenta,
            monto,
            nucleo.ContextoRegistro(
                deps=None,
                agencia=agencia,
                naturaleza=movimiento.naturaleza,
                cobros=None,
                comision=Decimal(0),
                contabilizar=lambda datos: desembolso.contabilizar_desembolso(
                    conn,
                    id_transaccion=datos.id_transaccion,
                    actor=actor,
                    agencia=agencia,
                    id_fecha_contable=id_fecha,
                    instante=ahora,
                    subproducto_credito=subproducto,
                    subproducto_destino=destino,
                    cuenta_solca=None,
                    impuesto=Decimal(0),
                    plan=plan,
                ),
                registrar=lambda: (
                    _insertar_transaccion(
                        conn,
                        movimiento,
                        catalogo,
                        cuenta,
                        (agencia, pais),
                        actor,
                        ahora,
                        id_fecha,
                    ),
                    id_fecha,
                ),
                registrar_efectivo=lambda *_: None,
                finalizar=lambda id_transaccion: id_transaccion,
            ),
        )
        comprobante = conn.execute(
            text(
                "SELECT NumeroComprobante FROM Transacciones.Transaccion "
                "WHERE IdTransaccion=:id"
            ),
            {"id": id_tx},
        ).scalar_one()
        desembolso.confirmar_desembolso(
            conn,
            id_solicitud=solicitud,
            id_transaccion=id_tx,
            actor=actor,
            comprobante=comprobante,
            instante=ahora,
            fecha_contable=fecha,
            neto=monto,
            impuesto=Decimal(0),
            plan=plan,
        )


def verificar_saldos(conn: Connection, cuentas: Sequence[int]) -> None:
    """El saldo de cada cuenta es la suma de sus créditos menos sus débitos."""
    neto = func.coalesce(
        func.sum(
            case(
                (_MOVIMIENTO.c.TipoMovimiento == "C", _MOVIMIENTO.c.Monto),
                else_=-_MOVIMIENTO.c.Monto,
            )
        ),
        0,
    )
    filas = conn.execute(
        select(_CUENTA.c.IdCuenta, _CUENTA.c.Saldo, neto)
        .select_from(
            _CUENTA.outerjoin(_MOVIMIENTO, _MOVIMIENTO.c.IdCuenta == _CUENTA.c.IdCuenta)
        )
        .where(_CUENTA.c.IdCuenta.in_(cuentas))
        .group_by(_CUENTA.c.IdCuenta, _CUENTA.c.Saldo)
    ).all()
    conn.commit()
    if len(filas) != len(cuentas):
        raise ErrorDatos("Faltan cuentas al conciliar los saldos.")
    descuadradas = sorted(i for i, saldo, suma in filas if saldo != suma)
    if descuadradas:
        raise ErrorDatos(f"Saldos descuadrados en las cuentas {descuadradas}.")


def verificar_asientos(conn: Connection, id_entidad: int) -> None:
    """Cada movimiento generado tiene asiento contabilizado, con débitos y créditos
    iguales a su monto."""
    propias = (
        _TRANSACCION.c.IdEntidad == id_entidad,
        _TRANSACCION.c.ClaveIdempotencia.like(f"sint:e{id_entidad}:%"),
    )
    filas = conn.execute(
        select(_MOVIMIENTO.c.IdTransaccion, func.sum(_MOVIMIENTO.c.Monto))
        .select_from(
            _MOVIMIENTO.join(
                _TRANSACCION,
                _TRANSACCION.c.IdTransaccion == _MOVIMIENTO.c.IdTransaccion,
            )
        )
        .where(*propias)
        .group_by(_MOVIMIENTO.c.IdTransaccion)
    ).all()
    montos = {t: suma for t, suma in filas}
    lineas = conn.execute(
        select(
            _LINEA.c.IdTransaccion, _LINEA.c.TipoMovimiento, func.sum(_LINEA.c.Monto)
        )
        .select_from(
            _LINEA.join(
                _ASIENTO,
                _ASIENTO.c.IdAsientoContable == _LINEA.c.IdAsientoContable,
            ).join(
                _TRANSACCION,
                _TRANSACCION.c.IdTransaccion == _LINEA.c.IdTransaccion,
            )
        )
        .where(_ASIENTO.c.Estado == "CONTABILIZADO", *propias)
        .group_by(_LINEA.c.IdTransaccion, _LINEA.c.TipoMovimiento)
    ).all()
    conn.commit()
    if len(montos) != SOCIOS * 3:
        raise ErrorDatos("Faltan movimientos al conciliar los asientos.")
    asientos = {(t, lado): suma for t, lado, suma in lineas}
    descuadradas = sorted(
        t
        for t, monto in montos.items()
        if not asientos.get((t, "DEBITO")) == asientos.get((t, "CREDITO")) == monto
    )
    if descuadradas:
        raise ErrorDatos(f"Asientos descuadrados en las transacciones {descuadradas}.")


def poblar(id_entidad: int, actor: int, referencia: Resumen | None = None) -> Resumen:
    """Completa los socios de una entidad; con `referencia` repite sus números."""
    with en_entidad(Entidad(id_entidad)), get_engine("cooperativa").connect() as conn:
        agencia = _agencia(conn, id_entidad)
        conn.commit()
        asegurar_contabilidad(conn, id_entidad)
        socios = {
            i: asegurar_socio(conn, id_entidad, i, agencia, actor)
            for i in range(1, SOCIOS + 1)
        }
        id_sub, codigo = elegir_subproducto(
            conn,
            id_entidad,
            socios[1],
            referencia.codigo_subproducto if referencia else None,
        )
        condiciones = productos_service.condiciones_vigentes(
            conn, id_sub, hoy(), "FICHA"
        )
        if condiciones is None:
            raise ErrorDatos("El subproducto carece de condiciones vigentes.")
        minimo = Decimal(str(condiciones["monto_apertura_minimo"]))
        conn.commit()

        numeros: dict[int, str] = {}
        cuentas: list[int] = []
        nuevos = 0
        # El contador solo avanza: se abre en el orden de los números a repetir
        orden = (
            sorted(socios, key=referencia.numeros.__getitem__)
            if referencia
            else list(socios)
        )
        for i in orden:
            id_cuenta, numeros[i] = asegurar_cuenta(
                conn,
                id_entidad,
                socios[i],
                id_sub,
                agencia[0],
                actor,
                referencia.numeros[i] if referencia else None,
            )
            cuentas.append(id_cuenta)
            for movimiento in plan_movimientos(id_entidad, i, minimo):
                nuevos += registrar_movimiento(
                    conn, movimiento, id_cuenta, agencia, actor
                )
        asegurar_credito(conn, id_entidad, actor)
        verificar_saldos(conn, cuentas)
        verificar_asientos(conn, id_entidad)
    return Resumen(id_entidad, codigo, numeros, nuevos)


def generar(
    confirmar: Mapping[str, tuple[str, str]], entidad_b: int = ENTIDAD_B
) -> tuple[Resumen, Resumen]:
    verificar_destino(confirmar)
    actor = verificar_requisitos(entidad_b)
    registrar_entidad_b(entidad_b)
    sembrar(entidad_b, plantilla=ENTIDAD_A)
    entidades.reiniciar_registro()
    primera = poblar(ENTIDAD_A, actor)
    return primera, poblar(entidad_b, actor, primera)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for base in BASES:
        parser.add_argument(f"--confirmar-servidor-{base}", required=True)
        parser.add_argument(f"--confirmar-base-{base}", required=True)
    args = vars(parser.parse_args(argv))
    try:
        resumenes = generar(
            {
                base: (
                    args[f"confirmar_servidor_{base}"],
                    args[f"confirmar_base_{base}"],
                )
                for base in BASES
            }
        )
    except SQLAlchemyError as exc:
        # Sin sentencia ni parámetros
        print(f"error: {describir(exc)}", file=sys.stderr)
        return 1
    except HTTPException as exc:
        print(f"error: {exc.detail}", file=sys.stderr)
        return 1
    except (ErrorDatos, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for r in resumenes:
        print(
            f"entidad {r.id_entidad}: {len(r.numeros)} socios y cuentas, "
            f"{r.movimientos_nuevos} movimientos nuevos; saldos y asientos cuadrados "
            "(custodia de caja sin conciliar)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
