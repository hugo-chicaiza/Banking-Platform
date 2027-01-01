"""PAR-I09.2 · Absorción: registro, equivalencias, anexos y simulación."""

import hashlib
import json
from typing import Any

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.clientes import repository as clientes_repository
from app.modules.clientes import service as clientes
from app.modules.clientes.relaciones import edad_en, edad_mayoria
from app.modules.clientes.schemas import DatosAltaCliente, RiesgoCreate
from app.modules.parametros import general
from app.modules.parametros.service import hoy
from app.modules.sistema.absorciones.schemas import (
    Absorcion,
    AbsorcionEntrada,
    Anexo,
    AnexoCargado,
    Equivalencia,
    Simulacion,
)
from app.modules.sistema.absorciones.simulacion import simular
from app.modules.sistema.lotes import formatos

_ABSORCIONES = text(
    "SELECT a.IdAbsorcion, a.CodigoOrigen, a.NombreOrigen, a.FechaCorte, a.Estado, "
    "(SELECT STRING_AGG(c.Anexo, ',') FROM Sistema.AbsorcionCarga AS c "
    "WHERE c.IdAbsorcion = a.IdAbsorcion) AS Anexos "
    "FROM Sistema.Absorcion AS a WHERE (:id IS NULL OR a.IdAbsorcion = :id) "
    "ORDER BY a.IdAbsorcion DESC"
)


def _absorcion(fila: Any) -> Absorcion:
    return Absorcion(
        id_absorcion=fila.IdAbsorcion,
        codigo_origen=fila.CodigoOrigen,
        nombre_origen=fila.NombreOrigen,
        fecha_corte=fila.FechaCorte,
        estado=fila.Estado,
        anexos=sorted(fila.Anexos.split(",")) if fila.Anexos else [],
    )


def listar(conn: Connection) -> list[Absorcion]:
    return [_absorcion(f) for f in conn.execute(_ABSORCIONES, {"id": None}).all()]


def obtener(conn: Connection, id_absorcion: int) -> Absorcion:
    fila = conn.execute(_ABSORCIONES, {"id": id_absorcion}).first()
    if fila is None:
        raise problema(404, "ABSORCION_NO_ENCONTRADA", "La absorción no existe.")
    return _absorcion(fila)


def _abierta(conn: Connection, id_absorcion: int) -> Absorcion:
    actual = obtener(conn, id_absorcion)
    if actual.estado not in ("BORRADOR", "SIMULADA"):
        raise problema(409, "ABSORCION_CERRADA", "La absorción ya no admite cambios.")
    return actual


def crear(conn: Connection, entrada: AbsorcionEntrada, actor: int) -> Absorcion:
    nuevo = conn.execute(
        text(
            "INSERT Sistema.Absorcion (CodigoOrigen, NombreOrigen, FechaCorte, CreadoPor) "
            "OUTPUT inserted.IdAbsorcion VALUES (:codigo, :nombre, :corte, :actor)"
        ),
        {
            "codigo": entrada.codigo_origen,
            "nombre": entrada.nombre_origen,
            "corte": entrada.fecha_corte,
            "actor": actor,
        },
    ).scalar_one()
    conn.commit()
    return obtener(conn, nuevo)


def guardar_equivalencias(
    conn: Connection, id_absorcion: int, equivalencias: list[Equivalencia]
) -> list[Equivalencia]:
    """Agrega o corrige; las que no se envían se conservan."""
    _abierta(conn, id_absorcion)
    for e in equivalencias:
        datos = {
            "id": id_absorcion,
            "catalogo": e.catalogo,
            "origen": e.codigo_origen,
            "destino": e.codigo_destino,
        }
        cambiadas = conn.execute(
            text(
                "UPDATE Sistema.AbsorcionEquivalencia SET CodigoDestino = :destino "
                "WHERE IdAbsorcion = :id AND Catalogo = :catalogo "
                "AND CodigoOrigen = :origen"
            ),
            datos,
        ).rowcount
        if not cambiadas:
            conn.execute(
                text(
                    "INSERT Sistema.AbsorcionEquivalencia "
                    "(IdAbsorcion, Catalogo, CodigoOrigen, CodigoDestino) "
                    "VALUES (:id, :catalogo, :origen, :destino)"
                ),
                datos,
            )
    conn.commit()
    return listar_equivalencias(conn, id_absorcion)


def listar_equivalencias(conn: Connection, id_absorcion: int) -> list[Equivalencia]:
    obtener(conn, id_absorcion)
    filas = conn.execute(
        text(
            "SELECT Catalogo, CodigoOrigen, CodigoDestino "
            "FROM Sistema.AbsorcionEquivalencia WHERE IdAbsorcion = :id "
            "ORDER BY Catalogo, CodigoOrigen"
        ),
        {"id": id_absorcion},
    ).all()
    return [
        Equivalencia(
            catalogo=f.Catalogo,
            codigo_origen=f.CodigoOrigen,
            codigo_destino=f.CodigoDestino,
        )
        for f in filas
    ]


def cargar_anexo(
    conn: Connection,
    id_absorcion: int,
    anexo: Anexo,
    formato: str,
    nombre: str,
    contenido: bytes,
    actor: int,
) -> AnexoCargado:
    """Cargar otra vez el mismo anexo lo reemplaza."""
    _abierta(conn, id_absorcion)
    try:
        filas = formatos.leer(formato, contenido)
    except formatos.ArchivoIlegible as exc:
        raise problema(422, "ARCHIVO_INVALIDO", str(exc)) from exc
    datos = {
        "id": id_absorcion,
        "anexo": anexo,
        "nombre": nombre,
        "huella": hashlib.sha256(contenido).digest(),
        "datos": json.dumps(filas, ensure_ascii=False, default=str),
        "actor": actor,
    }
    cambiadas = conn.execute(
        text(
            "UPDATE Sistema.AbsorcionCarga SET NombreArchivo = :nombre, "
            "Huella = :huella, Datos = :datos, CargadoPor = :actor, "
            "CargadoEnUtc = SYSUTCDATETIME() WHERE IdAbsorcion = :id AND Anexo = :anexo"
        ),
        datos,
    ).rowcount
    if not cambiadas:
        conn.execute(
            text(
                "INSERT Sistema.AbsorcionCarga "
                "(IdAbsorcion, Anexo, NombreArchivo, Huella, Datos, CargadoPor) "
                "VALUES (:id, :anexo, :nombre, :huella, :datos, :actor)"
            ),
            datos,
        )
    conn.commit()
    return AnexoCargado(anexo=anexo, filas=len(filas))


def _subproductos(conn: Connection) -> dict[str, str | None]:
    """Código de subproducto de cuenta -> cuenta contable de sus depósitos (CAPITAL);
    la del subproducto manda sobre la del producto."""
    filas = conn.execute(
        text(
            "SELECT s.CodigoSubProducto AS codigo, x.CodigoCuenta AS cuenta "
            "FROM ProductosFinancieros.SubProducto AS s "
            "JOIN ProductosFinancieros.Producto AS p ON p.IdProducto = s.IdProducto "
            "OUTER APPLY (SELECT TOP (1) c.CodigoCuenta "
            "FROM Contabilidad.CuentaProducto AS v "
            "JOIN Contabilidad.ClaseCuentaProducto AS k "
            "ON k.IdClase = v.IdClase AND k.CodigoRol = 'CAPITAL' "
            "JOIN Contabilidad.CuentasContables AS c "
            "ON c.IdCuentaContable = v.IdCuentaContable "
            "WHERE v.Estado = 'A' AND v.VigenciaDesde <= :hoy "
            "AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= :hoy) "
            "AND (v.IdSubProducto = s.IdSubProducto "
            "OR (v.IdSubProducto IS NULL AND v.IdProducto = s.IdProducto)) "
            "ORDER BY CASE WHEN v.IdSubProducto IS NULL THEN 1 ELSE 0 END) AS x "
            "WHERE p.TipoProducto = 'Cuenta'"
        ),
        {"hoy": hoy()},
    ).all()
    return {f.codigo: f.cuenta for f in filas}


def _cuentas_contables(conn: Connection) -> dict[str, str]:
    filas = conn.execute(
        text(
            "SELECT CodigoCuenta, Naturaleza FROM Contabilidad.CuentasContables AS c "
            "WHERE Estado = 1 AND EsImputable = 1 AND NOT EXISTS (SELECT 1 "
            "FROM Contabilidad.CuentasContables AS h "
            "WHERE h.IdCuentaSuperior = c.IdCuentaContable)"
        )
    ).all()
    return {f.CodigoCuenta: f.Naturaleza for f in filas}


def calcular(conn: Connection, id_absorcion: int, *, soltar: bool = True) -> Simulacion:
    """`soltar=False` dentro de una transacción ajena (el corte)."""
    actual = obtener(conn, id_absorcion)
    anexos = {
        f.Anexo: json.loads(f.Datos)
        for f in conn.execute(
            text(
                "SELECT Anexo, Datos FROM Sistema.AbsorcionCarga WHERE IdAbsorcion = :id"
            ),
            {"id": id_absorcion},
        ).all()
    }
    equivalencias = {
        (e.catalogo, e.codigo_origen): e.codigo_destino
        for e in listar_equivalencias(conn, id_absorcion)
    }
    usados = {
        (f.Tipo, f.NumeroAnterior)
        for f in conn.execute(
            text(
                "SELECT Tipo, NumeroAnterior FROM Sistema.AbsorcionNumero "
                "WHERE CodigoOrigen = :origen AND IdAbsorcion <> :id"
            ),
            {"origen": actual.codigo_origen, "id": id_absorcion},
        ).all()
    }
    fecha = hoy()

    def revisar_alta(payload: DatosAltaCliente) -> None:
        nacimiento = payload.fecha_nacimiento
        if payload.tipo_cliente == "Juridico" or (
            nacimiento is not None
            and edad_en(nacimiento, fecha) < edad_mayoria(conn, fecha)
        ):
            raise problema(
                422,
                "ALTA_MANUAL",
                "Las empresas y los menores se registran antes en Clientes: "
                "necesitan representante o tutor.",
            )
        clientes.revisar_alta(conn, payload, fecha)
        if general.valor(conn, "CLI_EXIGE_ARCHIVOS", fecha) is True:
            raise problema(
                422,
                "ALTA_MANUAL",
                "La entidad exige archivos para activar un cliente: regístrelo antes "
                "en Clientes.",
            )

    def revisar_riesgo(declarado: RiesgoCreate) -> None:
        clientes.exigir_evaluacion_inmediata(conn, declarado, fecha)

    def existe(identificacion: str) -> bool:
        encontrado = clientes_repository.obtener_cliente_por_identificacion(
            conn, identificacion
        )
        if encontrado is None:
            return False
        if encontrado["estado"] != "Activo":
            raise problema(
                422,
                "SOCIO_NO_ACTIVO",
                "La persona ya existe en la entidad y no está Activa: regularícela antes.",
            )
        return True

    try:
        return simular(
            anexos,
            equivalencias,
            subproductos=_subproductos(conn),
            cuentas_contables=_cuentas_contables(conn),
            existe_cliente=existe,
            revisar_alta=revisar_alta,
            revisar_riesgo=revisar_riesgo,
            numeros_usados=usados,
        )
    finally:
        if soltar:  # solo lee: suelta los bloqueos de la revisión de identidad
            conn.rollback()
