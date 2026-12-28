"""Datos sintéticos de dos cooperativas para las pruebas de aislamiento (AIS-I08.1).

Desde Backend, contra bases de desarrollo o prueba desechables:
    python -m scripts.datos_sinteticos \
        --confirmar-servidor-cooperativa <servidor> --confirmar-base-cooperativa <base> \
        --confirmar-servidor-seguridad <servidor> --confirmar-base-seguridad <base>

Las dos bases deben llamarse `*_desechable` y llevar la propiedad extendida
`multientidad_desechable`=1. Necesitan las migraciones multientidad, la fase 3 (claves
únicas por entidad y DEFAULT de `IdEntidad` por contexto) y las políticas de aislamiento
activas: los servicios que se reutilizan no filtran por entidad. Usa la configuración
de la aplicación y no escribe si el servidor o la base conectados no son los escritos en
la orden, o si desde la entidad 2 se ven filas de otra.

Registra la entidad 2 si falta, la siembra desde la 1 (`plataforma.semillas`) y deja en
cada una 20 socios con pasaporte ficticio, una cuenta y tres movimientos contabilizados.
Identificaciones y números de cuenta coinciden entre ambas: una consulta sin filtro
devuelve la fila de la otra. Es repetible. `scripts.probar_fuga` usa las mismas
entidades 1 y 2: si se ejecuta antes este comando, encuentra datos que probar.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from secrets import token_hex

from fastapi import HTTPException
from sqlalchemy import Connection, case, column, func, insert, select, table, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import entidad as entidades
from app.core.database.db import DbName, get_engine
from app.core.database.entidad import Entidad, en_entidad
from app.modules.clientes import repository as clientes_repo
from app.modules.clientes import service as clientes_service
from app.modules.clientes.schemas import ClienteCreate, DireccionCreate, RiesgoCreate
from app.modules.contabilidad import apertura
from app.modules.contabilidad import repository as contabilidad_repo
from app.modules.contabilidad.service import ahora_ecuador, resolver_id_fecha_contable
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


def _tabla(esquema: str, nombre: str, *columnas: str):
    return table(nombre, *(column(c) for c in columnas), schema=esquema)


_REGISTRO = _tabla("Organizacion", "Entidad", "IdEntidad", "Nombre", "RUC", "Estado")
_USUARIOS = _tabla("Organizacion", "Usuarios", "UsuarioID", "KeyUsuario")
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
    "Cuentas", "MovimientoTransaccion", "IdCuenta", "TipoMovimiento", "Monto"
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


def verificar_politicas() -> None:
    """Las políticas deben filtrar: apagadas, o con un login exento, la segunda entidad
    trabajaría con los socios de la primera."""
    total = select(func.count()).select_from(_AGENCIA)
    ajenas = total.where(_AGENCIA.c.IdEntidad != ENTIDAD_B)
    motor = get_engine("cooperativa")
    with en_entidad(Entidad(ENTIDAD_A)), motor.connect() as conn:
        propias = conn.execute(total).scalar_one()
    with en_entidad(Entidad(ENTIDAD_B)), motor.connect() as conn:
        visibles = conn.execute(ajenas).scalar_one()
    if not propias or visibles:
        raise ErrorDatos(
            "Las políticas de aislamiento no filtran en CooperativaDB: actívelas y "
            "use un usuario sin exención."
        )


def registrar_entidad_b() -> None:
    """Solo en el registro: el perfil de CooperativaDB lo crea la siembra."""
    propia = _REGISTRO.c.IdEntidad == ENTIDAD_B
    with get_engine("seguridad").begin() as conn:
        estado = conn.execute(select(_REGISTRO.c.Estado).where(propia)).first()
        if estado is None:
            conn.execute(
                insert(_REGISTRO).values(
                    IdEntidad=ENTIDAD_B, Nombre=NOMBRE_B, RUC=RUC_B, Estado="A"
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


def elegir_subproducto(
    conn: Connection, id_entidad: int, id_cliente: int, codigo: str | None
) -> tuple[int, str]:
    """(id, código) de un subproducto de cuenta que admite al socio. En la segunda
    entidad se exige el mismo código que en la primera."""
    consulta = (
        select(_SUBPRODUCTO.c.IdSubProducto, _SUBPRODUCTO.c.CodigoSubProducto)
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
    candidatos = [(int(i), str(c)) for i, c in conn.execute(consulta)]
    # Repetición: el socio ya tiene su cuenta y el producto puede no admitir otra
    for id_sub, cod in candidatos:
        if _cuenta_de(conn, id_entidad, id_cliente, id_sub) is not None:
            return id_sub, cod
    for id_sub, cod in candidatos:
        if (
            numeracion.vigente(conn, id_sub) is not None
            and productos_service.condiciones_vigentes(conn, id_sub, hoy(), "FICHA")
            and productos_service.cliente_elegible(conn, id_cliente, id_sub, hoy())[0]
        ):
            return id_sub, cod
    raise ErrorDatos(
        f"La entidad {id_entidad} no tiene un subproducto de cuenta utilizable."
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
            CuentaPendienteCreate(id_cliente=id_cliente, id_sub_producto=id_sub),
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

        def registrar() -> tuple[int, int]:
            if not bloquear_numeracion(conn):
                raise ErrorDatos("No se pudo reservar el consecutivo.")
            numero = numerar_transaccion(
                conn, ahora, catalogo.prefijo, catalogo.procesamiento
            )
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
                    "id_agencia": id_agencia,
                    "id_jornada": None,
                    "id_relacionada": None,
                    "monto": movimiento.monto,
                    "codigo_pais": pais,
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
                cuentas_service.activar_si_corresponde(
                    conn, id_cuenta, movimiento.monto, actor
                )
            return id_tx, id_fecha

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
                registrar=registrar,
                registrar_efectivo=lambda *_: None,
                finalizar=lambda _: None,
            ),
        )
    return True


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
        verificar_saldos(conn, cuentas)
    return Resumen(id_entidad, codigo, numeros, nuevos)


def generar(confirmar: Mapping[str, tuple[str, str]]) -> tuple[Resumen, Resumen]:
    verificar_destino(confirmar)
    verificar_politicas()
    registrar_entidad_b()
    sembrar(ENTIDAD_B, plantilla=ENTIDAD_A)
    entidades.reiniciar_registro()
    actor = actor_sistema()
    primera = poblar(ENTIDAD_A, actor)
    return primera, poblar(ENTIDAD_B, actor, primera)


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
            f"{r.movimientos_nuevos} movimientos nuevos, saldos cuadrados"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
