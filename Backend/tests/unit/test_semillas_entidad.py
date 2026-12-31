"""Siembra por entidad, ejecutada contra SQLite en memoria (un esquema por ATTACH)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from sqlalchemy import Date, Integer, String, create_engine, event, insert
from sqlalchemy.dialects import mssql
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import StaticPool

from app.core.database import entidad as entidad_ctx
from app.modules.plataforma import semillas
from scripts import sembrar_entidad as script_sembrar

AYER = date(2000, 1, 1)
HOY = date(2020, 1, 1)
USUARIO = 9

# "#" identidad, "?" anulable; fechas e identificadores se tipan por el nombre
COOPERATIVA = {
    "Organizacion.Entidad": "IdEntidad RUC RazonSocial FechaConstitucion RepresentanteLegal IdentificacionRepresentante Estado ModificadoPor",
    "Organizacion.Agencia": "IdAgencia Codigo TipoAgencia Telefono? Direccion?",
    "Contabilidad.CuentasContables": "IdCuentaContable# CodigoCuenta IdCuentaSuperior? Saldo CreadoPor?",
    "Contabilidad.ConceptoContable": "IdConceptoContable# CodigoConcepto",
    "Contabilidad.Feriado": (
        "IdFeriado# FechaDesde IdCiudad? IdFeriadoNacional? RegistradoPor"
    ),
    "Contabilidad.FechaContable": "IdFechaContable# Fecha IdFeriado?",
    "Contabilidad.PeriodoContable": "IdPeriodoContable# Anio Mes Estado FechaCierre? CerradoPor?",
    "Contabilidad.PlantillaAsiento": "IdPlantillaAsiento# CodigoPlantilla Version IdConceptoContable CreadoPor? AprobadoPor?",
    "Contabilidad.PlantillaAsientoDetalle": "IdPlantillaAsientoDetalle# IdPlantillaAsiento Orden IdCuentaContable?",
    "Contabilidad.PlantillaBoveda": "IdAgencia TipoMovimiento Naturaleza IdCuentaDebito IdCuentaCredito",
    "Contabilidad.ClaseCuentaProducto": "IdClase# IdTipoProducto IdTipoCredito? SegmentoCredito? CodigoRol Situacion? Condicion? Tramo?",
    "Contabilidad.CuentaProducto": "IdCuentaProducto# IdClase IdProducto? IdSubProducto? IdCuentaContable VigenciaDesde Estado IdSolicitud? CreadoPor?",
    "Parametros.ParametroValor": "IdParametroValor# IdParametro IdAgencia? Valor VigenciaDesde VigenciaHasta? Estado IdSolicitud? CreadoPor? IdValorAnterior?",
    "Parametros.LimiteOperacion": "IdLimiteOperacion# CodigoTipoTransaccion IdCanal GrupoID? IdAgencia? VigenciaDesde Estado",
    "Parametros.SerieIndice": "IdSerie# Codigo Nombre CreadoPor?",
    "Parametros.SerieIndiceValor": "IdSerie Fecha Revision Valor CreadoPor?",
    "Parametros.CampoAdicional": "IdCampo# Ambito Clave Etiqueta",
    "Parametros.CampoRol": "IdCampo Rol PuedeEditar",
    "Parametros.CampoValor": "IdCampo ClaveRecurso Valor",
    "Parametros.Etiqueta": "Clave Idioma Texto",
    "Parametros.Ayuda": "Pantalla Idioma VersionApp Texto",
    "Parametros.DisenoComprobante": "Codigo Titulo",
    "ProductosFinancieros.GrupoProducto": "IdGrupoProducto# Codigo",
    "ProductosFinancieros.Red": "IdRed# CodigoRed",
    "Tarjeta.BIN": "IdBIN# CodigoBIN IdRed",
    "Credito.TipoCredito": "IdTipoCredito# CodigoTipoCredito",
    "Credito.TasaInteres": "IdTasaInteres# TipoTasa IdTipoCredito? PlazoMaximoMeses? MontoMinimo? MontoMaximo? TasaNominalAnual VigenciaDesde",
    "Credito.Seguro": "IdSeguro# CodigoSeguro IdGrupoProducto? IdCuentaContable?",
    "Credito.Impuesto": "IdImpuesto# CodigoImpuesto IdCuentaContable?",
    "Credito.TipoCreditoImpuesto": "IdTipoCredito IdImpuesto",
    "Credito.TipoCreditoSeguro": "IdTipoCredito IdSeguro",
    "Credito.CuentaPagoRubro": "IdCuentaPagoRubro# IdSubProducto CodigoRubro IdCuentaContable VigenciaDesde",
    "Credito.Configuracion": "IdConfiguracion# Clase Alcance VigenciaDesde Filas IdSolicitud? CreadoPor?",
    "ProductosFinancieros.Producto": "IdProducto# CodigoProducto IdRed? IdTipoCredito? IdGrupoProducto? ModificadoPor?",
    "ProductosFinancieros.SubProducto": "IdSubProducto# IdProducto CodigoSubProducto IdBIN?",
    "ProductosFinancieros.SubProductoCalendario": "IdSubProductoCalendario# IdSubProducto Desplazamiento VigenciaDesde Revision IdSolicitud? CreadoPor?",
    "ProductosFinancieros.SubProductoCondicion": "IdCondicion# IdSubProducto VigenciaDesde Estado",
    "ProductosFinancieros.ProductoCanalCupo": "IdProductoCanalCupo# IdSubProducto IdCanal VigenciaDesde EstadoCupo",
    "ProductosFinancieros.ProductoRestriccion": "IdRestriccion# IdSubProducto TipoRestriccion VigenciaDesde Estado RegistradoPor",
    "ProductosFinancieros.ProductoSeguro": "IdVinculo# IdSeguro IdProducto? IdSubProducto? AsignadoPor",
    "ProductosFinancieros.ProductoSistemaAmortizacion": "IdVinculo# CodigoSistema IdProducto? IdSubProducto?",
    "ProductosFinancieros.ProductoTasaInteres": "IdVinculo# IdTasaInteres IdProducto? IdSubProducto?",
    "ProductosFinancieros.ProductoComision": "IdVinculo# IdComision IdProducto? IdSubProducto?",
    "ProductosFinancieros.ReglaNumeracion": "IdReglaNumeracion# IdSubProducto Prefijo LongitudSecuencia VigenciaDesde Estado Usada IdReglaSecuencia?",
    "ProductosFinancieros.SecuenciaCuenta": "IdReglaNumeracion UltimoNumero",
    "Transacciones.CategoriaServicio": "Codigo IdCuentaContable?",
    "Transacciones.Comisiones": "IdComision# CodigoComision Categoria Valor VigenciaDesde VigenciaHasta? IdGrupoProducto?",
    "Transacciones.ComisionValor": "IdComisionValor# IdComision Valor VigenciaDesde VigenciaHasta?",
    "Transacciones.ComisionTipoTransaccion": "CodigoTipoTransaccion IdCanal IdComision VigenciaDesde Estado RegistradoPor",
    "Transacciones.ExoneracionComision": "IdExoneracion# IdComision IdProducto? IdSubProducto? TipoCliente? VigenciaDesde Estado",
    "Transacciones.InterbancariaConfiguracion": "IdOrganizacion IdAgencia Hito VigenciaDesde",
    "Transacciones.SecuenciaComprobante": "IdAgencia IdCanal UltimoNumero",
    "Notificaciones.ReglaNegocio": "Codigo Umbral IdUsuarioResponsable? IdCargoResponsable? Activa UltimaEvaluacionUtc? Version ModificadoPor? FechaModificacionUtc?",
}
SEGURIDAD = {
    "Organizacion.Entidad": "IdEntidad Nombre? RUC? IdOrganizacionWorkOS?",
    "Organizacion.Usuarios": "UsuarioID",
    "Seguridad.AccesoFuncionRol": "Funcion Rol ModificadoPor",
    "Seguridad.PestanaRol": "Pestana Roles ModificadoPor",
    "Auditoria.ReglaAlerta": "Codigo",
    "Sistema.TareaEntidad": "Codigo Estado",
}
_SIN_ENTIDAD = {"Organizacion.Entidad"}
_PERSONALIZACION = {"CampoValor", "Etiqueta", "Ayuda"}
_NUMERICAS = (
    "Id",
    "Saldo",
    "Valor",
    "Orden",
    "Revision",
    "Version",
    "Ultimo",
    "Alcance",
    "Usada",
    "Tasa",
    "Monto",
    "Plazo",
)
_USUARIOS = ("AsignadoPor", "ModificadoPor", "RegistradoPor")


def _metadatos(nombre: str, columnas: str) -> semillas._Metadatos:
    esquema, tabla = nombre.split(".")
    partes = columnas.split()
    if nombre not in _SIN_ENTIDAD and "IdEntidad" not in partes:
        partes = ["IdEntidad", *partes]
    identidad = None
    salida = []
    for parte in partes:
        col = parte.rstrip("#?")
        if parte.endswith("#"):
            identidad = col
        tipo: Any = String()
        if col in ("Idioma", "VersionApp", "Valor") and tabla in _PERSONALIZACION:
            pass
        elif col.startswith(("Fecha", "Vigencia")):
            tipo = Date()
        elif col.startswith(_NUMERICAS + _USUARIOS) and col != "IdAgencia":
            tipo = Integer()
        if col.startswith(("Identificacion", "IdOrganizacion")):
            tipo = String()
        salida.append((col, tipo, parte.endswith("?")))
    return semillas._Metadatos(esquema, tabla, tuple(salida), identidad)


class _Bd:
    def __init__(self, tablas: dict[str, str]) -> None:
        self.meta = {n: _metadatos(n, c) for n, c in tablas.items()}
        self.motor = create_engine("sqlite://", poolclass=StaticPool)
        self.accesos: list[tuple[str, int | None]] = []
        esquemas = {n.split(".")[0] for n in tablas}

        @event.listens_for(self.motor, "connect")
        def _adjuntar(conn: Any, _registro: Any) -> None:
            for esquema in esquemas:
                conn.execute(f"ATTACH ':memory:' AS {esquema}")

        with self.motor.begin() as conn:
            for m in self.meta.values():
                m.sql().create(conn)

        @event.listens_for(self.motor, "before_cursor_execute")
        def _registrar(*args: Any) -> None:
            actual = entidad_ctx.actual()
            self.accesos.append(
                (args[2].split()[0], actual.id if actual is not None else None)
            )

    def poner(self, nombre: str, *filas: dict[str, Any], entidad: int = 1) -> None:
        meta = self.meta[nombre]
        with self.motor.begin() as conn:
            for fila in filas:
                extra = {"IdEntidad": entidad} if "IdEntidad" in meta.nombres else {}
                conn.execute(insert(meta.sql()).values({**extra, **fila}))

    def sql(self, sentencia: str) -> None:
        with self.motor.begin() as conn:
            conn.exec_driver_sql(sentencia)

    def filas(self, nombre: str, entidad: int | None = 2) -> list[dict[str, Any]]:
        t = self.meta[nombre].sql()
        consulta = t.select()
        if entidad is not None:
            consulta = consulta.where(t.c.IdEntidad == entidad)
        with self.motor.connect() as conn:
            return [dict(f) for f in conn.execute(consulta).mappings()]

    def todo(self) -> dict[str, list[dict[str, Any]]]:
        return {n: self.filas(n, None) for n in self.meta}


def _plantilla(coop: _Bd, seg: _Bd) -> None:
    seg.poner(
        "Organizacion.Entidad",
        {"IdEntidad": 1, "Nombre": "Uno", "RUC": "1790000000001"},
        {
            "IdEntidad": 2,
            "Nombre": "Dos",
            "RUC": "1790000000002",
            "IdOrganizacionWorkOS": "org_dos",
        },
    )
    seg.poner("Organizacion.Usuarios", {"UsuarioID": USUARIO}, entidad=2)
    seg.poner(
        "Seguridad.AccesoFuncionRol",
        {"Funcion": "f", "Rol": "ADMIN", "ModificadoPor": 1},
    )
    seg.poner(
        "Seguridad.PestanaRol", {"Pestana": "/a", "Roles": "ADMIN", "ModificadoPor": 1}
    )
    seg.poner("Sistema.TareaEntidad", {"Codigo": "T", "Estado": "A"})
    seg.poner("Auditoria.ReglaAlerta", {"Codigo": "R"})

    with coop.motor.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE Parametros.Parametro(IdParametro int,Clave text)"
        )
    c = coop.poner
    agencia = {"Telefono": "022", "Direccion": "Calle"}
    c(
        "Organizacion.Agencia",
        {"IdAgencia": "001", "Codigo": "MAT", "TipoAgencia": "Matriz", **agencia},
        {"IdAgencia": "002", "Codigo": "SUC", "TipoAgencia": "Sucursal", **agencia},
    )
    # La hija antes que la madre
    c(
        "Contabilidad.CuentasContables",
        {"IdCuentaContable": 10, "CodigoCuenta": "11", "IdCuentaSuperior": 11}
        | {"Saldo": 500, "CreadoPor": 1},
        {"IdCuentaContable": 11, "CodigoCuenta": "1", "Saldo": 500, "CreadoPor": 1},
    )
    c(
        "Parametros.ParametroValor",
        {"IdParametro": 5, "Valor": 1, "VigenciaDesde": AYER, "Estado": "A"}
        | {"IdSolicitud": 77, "CreadoPor": "user_uno"},
        {"IdParametro": 6, "IdAgencia": "001", "Valor": 2, "VigenciaDesde": AYER}
        | {"Estado": "A"},
        {"IdParametro": 6, "IdAgencia": "002", "Valor": 3, "VigenciaDesde": AYER}
        | {"Estado": "A"},
    )
    c("ProductosFinancieros.Red", {"IdRed": 3, "CodigoRed": "R"})
    c("Tarjeta.BIN", {"IdBIN": 4, "CodigoBIN": "400000", "IdRed": 3})
    c("Credito.TipoCredito", {"IdTipoCredito": 20, "CodigoTipoCredito": "CON"})
    c(
        "Credito.TasaInteres",
        {"IdTasaInteres": 21, "TipoTasa": "CREDITO", "IdTipoCredito": 20}
        | {"TasaNominalAnual": 10, "VigenciaDesde": AYER},
    )
    c("Credito.Seguro", {"IdSeguro": 22, "CodigoSeguro": "S", "IdCuentaContable": 10})
    c(
        "ProductosFinancieros.Producto",
        {"IdProducto": 50, "CodigoProducto": "AHO", "IdTipoCredito": 20},
    )
    c(
        "ProductosFinancieros.SubProducto",
        {"IdSubProducto": 60, "IdProducto": 50, "CodigoSubProducto": "V", "IdBIN": 4},
    )
    c(
        "ProductosFinancieros.ProductoSeguro",
        {"IdSeguro": 22, "IdSubProducto": 60, "AsignadoPor": 1},
    )
    c(
        "ProductosFinancieros.ProductoTasaInteres",
        {"IdTasaInteres": 21, "IdSubProducto": 60},
    )
    rubros = [{"codigo": "S", "idCuentaContable": 10, "valor": "1"}]
    base = {"VigenciaDesde": AYER, "CreadoPor": "user_uno"}
    c(
        "Credito.Configuracion",
        {"Clase": "seguros", "Alcance": 60, "Filas": json.dumps(rubros), **base},
        {"Clase": "niveles", "Alcance": 20, "Filas": "[]", **base},
        {"Clase": "bandas", "Alcance": 0, "Filas": "[]", **base},
    )
    c("Transacciones.CategoriaServicio", {"Codigo": "DIF", "IdCuentaContable": 10})
    c(
        "Transacciones.Comisiones",
        {"IdComision": 30, "CodigoComision": "RET", "Categoria": "DIF", "Valor": 1}
        | {"VigenciaDesde": AYER},
    )
    # El disparador ya creó la versión inicial (1); la plantilla la cerró y subió a 2
    coop.sql("UPDATE Transacciones.ComisionValor SET VigenciaHasta = '2020-01-01'")
    c(
        "Transacciones.ComisionValor",
        {"IdComision": 30, "Valor": 2, "VigenciaDesde": HOY},
    )
    c(
        "ProductosFinancieros.ReglaNumeracion",
        {"IdReglaNumeracion": 70, "IdSubProducto": 60, "Prefijo": "22"}
        | {"LongitudSecuencia": 8, "VigenciaDesde": AYER, "Estado": "A", "Usada": 1},
    )
    c(
        "ProductosFinancieros.SecuenciaCuenta",
        {"IdReglaNumeracion": 70, "UltimoNumero": 987},
    )
    c(
        "Transacciones.SecuenciaComprobante",
        {"IdAgencia": "001", "IdCanal": 1, "UltimoNumero": 42},
        {"IdAgencia": "002", "IdCanal": 1, "UltimoNumero": 15},
    )
    c(
        "Transacciones.InterbancariaConfiguracion",
        {"IdOrganizacion": "org_uno", "IdAgencia": "001", "Hito": "I01"}
        | {"VigenciaDesde": AYER},
    )


@pytest.fixture
def bases(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[_Bd, _Bd]]:
    coop, seg = _Bd(COOPERATIVA), _Bd(SEGURIDAD)
    # Lo que hacen en SQL Server el disparador de comisiones y los índices únicos
    coop.sql(
        "CREATE TRIGGER Transacciones.valor_inicial AFTER INSERT ON Comisiones BEGIN "
        "INSERT INTO ComisionValor (IdEntidad, IdComision, Valor, VigenciaDesde) "
        "VALUES (new.IdEntidad, new.IdComision, new.Valor, new.VigenciaDesde); END"
    )
    coop.sql(
        "CREATE UNIQUE INDEX ProductosFinancieros.regla_activa ON ReglaNumeracion "
        "(IdEntidad, IdSubProducto) WHERE Estado = 'A'"
    )
    _plantilla(coop, seg)

    def _motor(base: str) -> Any:
        return (coop if base == "cooperativa" else seg).motor

    def _leer(conn: Any, esquema: str, tabla: str) -> semillas._Metadatos | None:
        bd = coop if conn.engine is coop.motor else seg
        return bd.meta.get(f"{esquema}.{tabla}")

    monkeypatch.setattr(semillas, "get_engine", _motor)
    monkeypatch.setattr(semillas, "_leer_metadatos", _leer)
    monkeypatch.setattr(semillas, "_con_permiso", lambda _conn, _clave: True)
    coop.accesos.clear()
    seg.accesos.clear()
    yield coop, seg
    coop.motor.dispose()
    seg.motor.dispose()


def _uno(bd: _Bd, nombre: str, entidad: int = 2) -> dict[str, Any]:
    filas = bd.filas(nombre, entidad)
    assert len(filas) == 1, filas
    return filas[0]


def test_cada_padre_va_antes_que_sus_hijos() -> None:
    for specs in (semillas.TABLAS_COOPERATIVA, semillas.TABLAS_SEGURIDAD):
        orden = [s.clave for s in specs]
        for pos, spec in enumerate(specs):
            for _, padre in spec.referencias:
                assert padre == spec.clave or orden.index(padre) < pos, spec.clave
    orden = [s.clave for s in semillas.TABLAS_COOPERATIVA]
    configuracion = orden.index(("Credito", "Configuracion"))
    assert orden.index(("ProductosFinancieros", "SubProducto")) < configuracion
    assert orden.index(("Credito", "TipoCredito")) < configuracion
    nombres = {".".join(c) for c in orden}
    assert "Credito.ParametroPolitica" not in nombres
    assert not nombres & {"Transacciones.ComisionValor", "Cuentas.Cuenta"}
    assert not any(n.startswith(("Clientes.", "Cuentas.", "ATM.")) for n in nombres)


def test_las_reglas_de_alerta_nacen_inactivas_y_sin_responsable(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    coop.poner(
        "Notificaciones.ReglaNegocio",
        {"Codigo": "SALDO_NEGATIVO", "Umbral": "5", "IdUsuarioResponsable": 7}
        | {"Activa": "1", "UltimaEvaluacionUtc": "2026-12-29", "Version": 4}
        | {"ModificadoPor": 7, "FechaModificacionUtc": HOY},
    )
    semillas.sembrar_entidad(2)
    regla = _uno(coop, "Notificaciones.ReglaNegocio")
    assert (regla["Codigo"], regla["Umbral"]) == ("SALDO_NEGATIVO", "5")
    assert (int(regla["Activa"]), regla["Version"]) == (0, 1)
    copiadas = ("Usuario", "Cargo")
    assert {regla[f"Id{c}Responsable"] for c in copiadas} == {None}
    assert regla["UltimaEvaluacionUtc"] is None
    assert (regla["ModificadoPor"], regla["FechaModificacionUtc"]) == (None, None)


def test_crea_el_perfil_en_cooperativa_antes_de_sembrar(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, seg = bases
    semillas.sembrar_entidad(2)
    perfil = _uno(coop, "Organizacion.Entidad")
    assert (perfil["RUC"], perfil["RazonSocial"]) == ("1790000000002", "Dos")
    assert perfil["RepresentanteLegal"] == semillas.PENDIENTE
    inserciones = [e for op, e in coop.accesos if op == "INSERT"]
    assert set(inserciones) == {2}
    assert {e for op, e in seg.accesos if op == "INSERT"} == {2}


def test_copia_remapea_y_no_arrastra_datos_de_la_plantilla(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    antes = {n: coop.filas(n, 1) for n in coop.meta if n != "Organizacion.Entidad"}
    resumen = semillas.sembrar(2)
    assert {n: coop.filas(n, 1) for n in antes} == antes

    agencia = _uno(coop, "Organizacion.Agencia")
    assert (agencia["Telefono"], agencia["Direccion"]) == (None, None)

    cuentas = {
        f["CodigoCuenta"]: f for f in coop.filas("Contabilidad.CuentasContables")
    }
    assert [f["Saldo"] for f in cuentas.values()] == [0, 0]
    assert cuentas["11"]["IdCuentaSuperior"] == cuentas["1"]["IdCuentaContable"]
    assert cuentas["11"]["CreadoPor"] is None
    cuenta = cuentas["11"]["IdCuentaContable"]

    valores = coop.filas("Parametros.ParametroValor")
    assert [(v["IdParametro"], v["IdAgencia"]) for v in valores] == [
        (5, None),
        (6, "001"),
    ]
    assert valores[0]["IdSolicitud"] is None and valores[0]["CreadoPor"] is None
    assert resumen.omitidas == {
        "Parametros.ParametroValor": 1,
        "Transacciones.SecuenciaComprobante": 1,
    }

    sub = _uno(coop, "ProductosFinancieros.SubProducto")
    tipo = _uno(coop, "Credito.TipoCredito")["IdTipoCredito"]
    assert sub["IdBIN"] == _uno(coop, "Tarjeta.BIN")["IdBIN"] != 4
    # Sin FK declarada igualmente se remapea
    assert _uno(coop, "Credito.TasaInteres")["IdTipoCredito"] == tipo != 20
    seguro = _uno(coop, "ProductosFinancieros.ProductoSeguro")
    assert seguro["IdSeguro"] == _uno(coop, "Credito.Seguro")["IdSeguro"] != 22
    assert seguro["AsignadoPor"] == semillas.USUARIO_SIEMBRA

    conf = {f["Clase"]: f for f in coop.filas("Credito.Configuracion")}
    assert conf["seguros"]["Alcance"] == sub["IdSubProducto"] != 60
    assert conf["niveles"]["Alcance"] == tipo
    assert conf["bandas"]["Alcance"] == 0
    assert json.loads(conf["seguros"]["Filas"])[0]["idCuentaContable"] == cuenta
    assert conf["seguros"]["CreadoPor"] is None

    # Una sola versión de tarifa: la vigente de la plantilla
    assert _uno(coop, "Transacciones.ComisionValor")["Valor"] == 2
    assert _uno(coop, "ProductosFinancieros.ReglaNumeracion")["Usada"] == 0
    assert _uno(coop, "ProductosFinancieros.SecuenciaCuenta")["UltimoNumero"] == 0
    assert _uno(coop, "Transacciones.SecuenciaComprobante")["UltimoNumero"] == 0
    org = _uno(coop, "Transacciones.InterbancariaConfiguracion")
    assert org["IdOrganizacion"] == "org_dos"


def test_repetir_tras_usar_la_entidad_no_inserta_ni_modifica(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, seg = bases
    semillas.sembrar(2, id_usuario=USUARIO)

    # La entidad nueva usa lo sembrado
    for sentencia in (
        "UPDATE Contabilidad.CuentasContables SET Saldo = 90 WHERE IdEntidad = 2",
        "UPDATE Organizacion.Agencia SET Telefono = '099' WHERE IdEntidad = 2",
        (
            "UPDATE ProductosFinancieros.SecuenciaCuenta SET UltimoNumero = 7 "
            "WHERE IdEntidad = 2"
        ),
        (
            "UPDATE Parametros.ParametroValor SET VigenciaHasta = '2019-12-31' "
            "WHERE IdEntidad = 2"
        ),
        (
            "UPDATE ProductosFinancieros.ReglaNumeracion SET Estado = 'I' "
            "WHERE IdEntidad = 2"
        ),
    ):
        coop.sql(sentencia)
    coop.poner(
        "Parametros.ParametroValor",
        {"IdParametro": 5, "Valor": 8, "VigenciaDesde": HOY, "Estado": "A"},
        entidad=2,
    )
    # Y la plantilla publica versiones nuevas
    coop.poner(
        "Parametros.ParametroValor",
        {"IdParametro": 5, "Valor": 4, "VigenciaDesde": date(2021, 1, 1)}
        | {"Estado": "A"},
    )
    coop.poner(
        "ProductosFinancieros.ReglaNumeracion",
        {"IdSubProducto": 60, "Prefijo": "23", "LongitudSecuencia": 8}
        | {"VigenciaDesde": HOY, "Estado": "I", "Usada": 0},
    )
    antes = (coop.todo(), seg.todo())

    resumen = semillas.sembrar(2, id_usuario=USUARIO)

    assert (coop.todo(), seg.todo()) == antes
    assert sum(resumen.insertadas.values()) == 0


@pytest.mark.parametrize(
    "sentencia",
    [
        "UPDATE ProductosFinancieros.SubProducto SET IdProducto = 999",
        "UPDATE ProductosFinancieros.ProductoSeguro SET IdSeguro = 999",
        "UPDATE Credito.Configuracion SET Alcance = 999 WHERE Clase = 'niveles'",
    ],
)
def test_padre_sin_equivalente_falla_y_no_deja_filas(
    bases: tuple[_Bd, _Bd], sentencia: str
) -> None:
    coop, _ = bases
    coop.sql(sentencia)
    with pytest.raises(semillas.SemillaError, match="sin equivalente"):
        semillas.sembrar_entidad(2)
    assert coop.filas("Contabilidad.CuentasContables") == []
    assert coop.filas("Organizacion.Entidad") == []


def test_accesos_por_rol_solo_con_un_usuario_de_la_entidad_nueva(
    bases: tuple[_Bd, _Bd],
) -> None:
    _, seg = bases
    resumen = semillas.sembrar(2)
    assert "Seguridad.AccesoFuncionRol" in resumen.excluidas
    assert "Seguridad.PestanaRol" in resumen.excluidas
    assert seg.filas("Seguridad.AccesoFuncionRol") == []
    assert "Sistema.TareaEntidad" in resumen.excluidas
    assert seg.filas("Sistema.TareaEntidad") == []

    semillas.sembrar(2, id_usuario=USUARIO)
    assert _uno(seg, "Seguridad.AccesoFuncionRol")["ModificadoPor"] == USUARIO
    assert _uno(seg, "Seguridad.PestanaRol")["ModificadoPor"] == USUARIO


def test_usuario_ajeno_falla_antes_de_escribir(bases: tuple[_Bd, _Bd]) -> None:
    coop, _ = bases
    with pytest.raises(semillas.SemillaError, match="no es de la entidad"):
        semillas.sembrar_entidad(2, id_usuario=1)
    assert coop.filas("Organizacion.Agencia") == []


def test_fallo_en_seguridad_se_completa_al_repetir(bases: tuple[_Bd, _Bd]) -> None:
    coop, seg = bases
    seg.sql(
        "CREATE TRIGGER Auditoria.falla BEFORE INSERT ON ReglaAlerta "
        "BEGIN SELECT RAISE(ABORT, 'fallo'); END"
    )
    with pytest.raises(DBAPIError):
        semillas.sembrar(2, id_usuario=USUARIO)
    sembrada = coop.todo()
    assert seg.filas("Seguridad.PestanaRol") == []

    seg.sql("DROP TRIGGER Auditoria.falla")
    semillas.sembrar(2, id_usuario=USUARIO)

    assert coop.todo() == sembrada
    assert len(seg.filas("Seguridad.PestanaRol")) == 1
    assert len(seg.filas("Auditoria.ReglaAlerta")) == 1


def test_la_matriz_no_choca_con_una_sucursal_de_la_entidad(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    coop.poner(
        "Organizacion.Agencia",
        {"IdAgencia": "001", "Codigo": "MAT", "TipoAgencia": "Sucursal"},
        entidad=2,
    )
    coop.poner(
        "Transacciones.SecuenciaComprobante",
        {"IdAgencia": "001", "IdCanal": "VEN", "UltimoNumero": 7},
    )

    semillas.sembrar(2)
    semillas.sembrar(2)

    agencias = {f["TipoAgencia"]: f for f in coop.filas("Organizacion.Agencia")}
    assert len(coop.filas("Organizacion.Agencia")) == 2
    assert agencias["Sucursal"]["IdAgencia"] == "001"
    assert agencias["Matriz"]["IdAgencia"] == "002"
    assert agencias["Matriz"]["Codigo"] == "MAT-002"
    # Lo que cuelga de la matriz la sigue
    secuencias = coop.filas("Transacciones.SecuenciaComprobante")
    assert {f["IdAgencia"] for f in secuencias} == {"002"}


def test_sin_organizacion_no_se_siembra_interbancaria(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, seg = bases
    seg.sql("UPDATE Organizacion.Entidad SET IdOrganizacionWorkOS = NULL")
    resumen = semillas.sembrar(2)
    assert "Transacciones.InterbancariaConfiguracion" in resumen.excluidas
    assert coop.filas("Transacciones.InterbancariaConfiguracion") == []


def test_valida_la_entidad(bases: tuple[_Bd, _Bd]) -> None:
    _, seg = bases
    with pytest.raises(ValueError, match="positivos"):
        semillas.sembrar_entidad(0)
    with pytest.raises(ValueError, match="distinta"):
        semillas.sembrar_entidad(1)
    with pytest.raises(semillas.SemillaError, match="destino 3 no existe"):
        semillas.sembrar_entidad(3)
    seg.sql("UPDATE Organizacion.Entidad SET RUC = NULL")
    with pytest.raises(semillas.SemillaError, match="RUC"):
        semillas.sembrar_entidad(2)


def test_cli_informa_lo_no_sembrado_y_falla_si_falta_una_tabla(
    bases: tuple[_Bd, _Bd], capsys: pytest.CaptureFixture[str]
) -> None:
    coop, _ = bases
    del coop.meta["Transacciones.ComisionValor"]
    assert script_sembrar.main(["2"]) == 1
    assert "Falta la tabla Transacciones.ComisionValor" in capsys.readouterr().err

    coop.meta["Transacciones.ComisionValor"] = _metadatos(
        "Transacciones.ComisionValor", COOPERATIVA["Transacciones.ComisionValor"]
    )
    assert script_sembrar.main(["2"]) == 0
    salida = capsys.readouterr().out
    assert "no sembrada: Credito.ParametroPolitica" in salida
    assert "descartadas: 1 de Parametros.ParametroValor" in salida


class _Inspector:
    def has_table(self, tabla: str, schema: str) -> bool:
        return tabla == "T"

    def get_columns(self, tabla: str, schema: str) -> list[dict[str, Any]]:
        def col(nombre: str, tipo: Any = None, **extra: Any) -> dict[str, Any]:
            return {
                "name": nombre,
                "type": tipo or Integer(),
                "nullable": False,
            } | extra

        return [
            col("Id", identity={"start": 1}),
            col("IdEntidad"),
            col("IdPadre"),
            col("Calculada"),
            col("Generada"),
            col("Version", mssql.TIMESTAMP()),
        ]

    def get_foreign_keys(self, tabla: str, schema: str) -> list[dict[str, Any]]:
        return [
            {
                "constrained_columns": ["IdPadre", "IdEntidad"],
                "referred_schema": "E",
                "referred_table": "Padre",
                "referred_columns": ["Id", "IdEntidad"],
            }
        ]


def test_metadatos_e_insercion_sin_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(semillas, "inspect", lambda conn: _Inspector())
    monkeypatch.setattr(semillas, "_generadas", lambda *args: {"Calculada", "Generada"})
    assert semillas._leer_metadatos(None, "E", "No") is None  # type: ignore[arg-type]
    meta = semillas._leer_metadatos(None, "E", "T")  # type: ignore[arg-type]
    assert meta is not None and meta.propia
    assert meta.identidad == "Id"
    assert meta.nombres == {"Id", "IdEntidad", "IdPadre"}
    assert meta.foraneas == (("IdPadre", ("E", "Padre"), "Id"),)
    sentencia = insert(meta.sql()).values(IdPadre=1)
    assert "OUTPUT" not in str(sentencia.compile(dialect=mssql.dialect()))
    assert meta.sql().implicit_returning is False


def test_las_calculadas_se_leen_del_catalogo_sin_depender_del_inspector() -> None:
    class _Conexion:
        sql = ""

        def execute(self, sentencia: Any) -> Any:
            self.sql = str(sentencia.compile(dialect=mssql.dialect()))
            return type("R", (), {"scalars": lambda _: ["Calculada"]})()

    conn = _Conexion()
    assert semillas._generadas(conn, "E", "T") == {"Calculada"}  # type: ignore[arg-type]
    assert "sys.columns" in conn.sql and "generated_always_type" in conn.sql


def test_fk_compuesta_solo_remapea_la_columna_del_id(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    nombre = "Transacciones.ComisionTipoTransaccion"
    padre = ("Transacciones", "Comisiones")
    coop.meta[nombre] = replace(
        coop.meta[nombre],
        foraneas=(("IdComision", padre, "IdComision"), ("IdCanal", padre, "IdCanal")),
    )
    coop.poner(
        nombre,
        {"CodigoTipoTransaccion": "RET", "IdCanal": 7, "IdComision": 30}
        | {"VigenciaDesde": AYER, "Estado": "A", "RegistradoPor": 1},
    )
    semillas.sembrar(2)
    fila = _uno(coop, nombre)
    assert fila["IdCanal"] == 7
    assert fila["IdComision"] == _uno(coop, "Transacciones.Comisiones")["IdComision"]


def test_tasas_de_igual_fecha_no_se_cruzan_al_repetir(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    coop.poner(
        "ProductosFinancieros.SubProducto",
        {"IdSubProducto": 61, "IdProducto": 50, "CodigoSubProducto": "W"},
    )
    for id_tasa, valor, sub in ((23, 3, 60), (24, 4, 61)):
        coop.poner(
            "Credito.TasaInteres",
            {"IdTasaInteres": id_tasa, "TipoTasa": "AHORRO"}
            | {"TasaNominalAnual": valor, "VigenciaDesde": AYER},
        )
        coop.poner(
            "ProductosFinancieros.ProductoTasaInteres",
            {"IdTasaInteres": id_tasa, "IdSubProducto": sub},
        )
    semillas.sembrar(2)
    antes = coop.todo()
    assert sum(semillas.sembrar(2).insertadas.values()) == 0
    assert coop.todo() == antes


def test_no_completa_una_plantilla_de_asiento_de_la_entidad(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    coop.poner(
        "Contabilidad.ConceptoContable",
        {"IdConceptoContable": 80, "CodigoConcepto": "C"},
    )
    coop.poner(
        "Contabilidad.PlantillaAsiento",
        {"IdPlantillaAsiento": 81, "CodigoPlantilla": "P", "Version": 1}
        | {"IdConceptoContable": 80},
    )
    detalle = {"IdPlantillaAsiento": 81, "IdCuentaContable": 10}
    coop.poner("Contabilidad.PlantillaAsientoDetalle", {**detalle, "Orden": 1})
    semillas.sembrar(2)
    # La plantilla suma una línea a la versión que la entidad ya tiene
    coop.poner("Contabilidad.PlantillaAsientoDetalle", {**detalle, "Orden": 2})
    semillas.sembrar(2)
    assert len(coop.filas("Contabilidad.PlantillaAsientoDetalle")) == 1


def test_no_restaura_lo_que_la_entidad_borro_o_movio(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, seg = bases
    seg.poner(
        "Seguridad.AccesoFuncionRol",
        {"Funcion": "g", "Rol": "ADMIN", "ModificadoPor": 1},
    )
    coop.poner(
        "Contabilidad.Feriado",
        {"IdFeriado": 90, "FechaDesde": AYER, "RegistradoPor": 1},
    )
    semillas.sembrar(2, id_usuario=USUARIO)
    seg.sql(
        "DELETE FROM Seguridad.AccesoFuncionRol WHERE IdEntidad = 2 AND Funcion = 'g'"
    )
    coop.sql(
        "UPDATE Contabilidad.Feriado SET FechaDesde = '2000-01-02' WHERE IdEntidad = 2"
    )
    assert sum(semillas.sembrar(2, id_usuario=USUARIO).insertadas.values()) == 0
    assert len(seg.filas("Seguridad.AccesoFuncionRol")) == 1
    assert len(coop.filas("Contabilidad.Feriado")) == 1


def test_los_nacionales_siguen_enlazados_en_la_entidad_nueva(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    feriado = {"IdFeriado": 90, "FechaDesde": AYER, "IdFeriadoNacional": 7}
    coop.poner("Contabilidad.Feriado", feriado | {"RegistradoPor": 1})
    coop.poner(
        "Contabilidad.FechaContable",
        {"IdFechaContable": 91, "Fecha": AYER, "IdFeriado": 90},
    )
    semillas.sembrar(2, id_usuario=USUARIO)

    copia = _uno(coop, "Contabilidad.Feriado")
    assert (copia["IdFeriadoNacional"], copia["RegistradoPor"]) == (7, USUARIO)
    dias = {
        f["Fecha"]: f["IdFeriado"] for f in coop.filas("Contabilidad.FechaContable")
    }
    assert dias[AYER] == copia["IdFeriado"] != 90


def test_la_comision_no_hereda_el_fin_de_su_primera_version(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    coop.sql("UPDATE Transacciones.Comisiones SET VigenciaHasta = '2020-01-01'")
    semillas.sembrar(2)
    assert _uno(coop, "Transacciones.Comisiones")["VigenciaHasta"] is None


def test_la_entidad_nueva_recibe_sus_meses_abiertos(bases: tuple[_Bd, _Bd]) -> None:
    coop, _ = bases
    coop.poner(
        "Contabilidad.PeriodoContable",
        {"Anio": "2026", "Mes": "11", "Estado": "CERRADO", "CerradoPor": 1},
        {"Anio": "2026", "Mes": "12", "Estado": "ABIERTO"},
    )
    antes = coop.filas("Contabilidad.PeriodoContable", 1)

    semillas.sembrar(2)

    assert coop.filas("Contabilidad.PeriodoContable", 1) == antes
    nuevos = coop.filas("Contabilidad.PeriodoContable")
    assert [(p["Mes"], p["Estado"], p["CerradoPor"]) for p in nuevos] == [
        ("11", "ABIERTO", None),
        ("12", "ABIERTO", None),
    ]


def test_la_entidad_con_algun_periodo_recibe_los_que_le_faltan(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    coop.poner(
        "Contabilidad.PeriodoContable",
        {"Anio": "2026", "Mes": "11", "Estado": "ABIERTO"},
        {"Anio": "2026", "Mes": "12", "Estado": "ABIERTO"},
    )
    coop.poner(
        "Contabilidad.PeriodoContable",
        {"Anio": "2026", "Mes": "11", "Estado": "CERRADO", "CerradoPor": USUARIO},
        entidad=2,
    )

    semillas.sembrar(2)

    nuevos = coop.filas("Contabilidad.PeriodoContable")
    assert [(p["Mes"], p["Estado"]) for p in nuevos] == [
        ("11", "CERRADO"),
        ("12", "ABIERTO"),
    ]


def _personalizar(coop: _Bd) -> None:
    coop.poner(
        "Parametros.CampoAdicional",
        {"IdCampo": 40, "Ambito": "CLIENTE", "Clave": "apodo", "Etiqueta": "Apodo"},
    )
    coop.poner("Parametros.CampoRol", {"IdCampo": 40, "Rol": "CAJERO"})
    coop.poner(
        "Parametros.CampoValor",
        {"IdCampo": 40, "ClaveRecurso": "cliente:1", "Valor": "dato de un socio"},
    )
    coop.poner("Parametros.Etiqueta", {"Clave": "k", "Idioma": "es", "Texto": "Socio"})
    coop.poner(
        "Parametros.Ayuda",
        {"Pantalla": "p", "Idioma": "es", "VersionApp": "1", "Texto": "Ayuda"},
    )
    coop.poner("Parametros.DisenoComprobante", {"Codigo": "DEP", "Titulo": "Uno"})


def test_personalizacion_copia_definiciones_y_no_valores_ni_identidad(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    _personalizar(coop)
    resumen = semillas.sembrar(2)
    campo = _uno(coop, "Parametros.CampoAdicional")["IdCampo"]
    assert campo != 40
    assert _uno(coop, "Parametros.CampoRol")["IdCampo"] == campo
    assert _uno(coop, "Parametros.Etiqueta")["Texto"] == "Socio"
    assert _uno(coop, "Parametros.Ayuda")["Texto"] == "Ayuda"
    for nombre in ("Parametros.CampoValor", "Parametros.DisenoComprobante"):
        assert coop.filas(nombre) == []
        assert nombre in resumen.excluidas


def test_personalizacion_retirada_por_la_entidad_no_vuelve(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    _personalizar(coop)
    coop.poner("Parametros.CampoRol", {"IdCampo": 40, "Rol": "ADMIN"})
    semillas.sembrar(2)
    coop.sql("DELETE FROM Parametros.CampoRol WHERE IdEntidad = 2 AND Rol = 'CAJERO'")
    assert sum(semillas.sembrar(2).insertadas.values()) == 0


def _calendario(coop: _Bd) -> None:
    coop.poner(
        "ProductosFinancieros.SubProductoCalendario",
        {"IdSubProducto": 60, "VigenciaDesde": AYER, "Revision": 1}
        | {"Desplazamiento": "NINGUNO"},
        {"IdSubProducto": 60, "VigenciaDesde": HOY, "Revision": 1}
        | {"Desplazamiento": "ANTERIOR"},
        {"IdSubProducto": 60, "VigenciaDesde": HOY, "Revision": 2}
        | {"Desplazamiento": "SIGUIENTE", "IdSolicitud": 9, "CreadoPor": "user_uno"},
    )
    coop.poner(
        "Parametros.SerieIndice", {"IdSerie": 80, "Codigo": "TPR", "Nombre": "T"}
    )
    coop.poner(
        "Parametros.SerieIndiceValor",
        {"IdSerie": 80, "Fecha": AYER, "Revision": 1, "Valor": 7},
        {"IdSerie": 80, "Fecha": HOY, "Revision": 1, "Valor": 80},
        {"IdSerie": 80, "Fecha": HOY, "Revision": 2, "Valor": 8}
        | {"CreadoPor": "user_uno"},
    )


def test_reglas_y_series_se_copian_con_su_historial_y_no_se_completan(
    bases: tuple[_Bd, _Bd],
) -> None:
    coop, _ = bases
    _calendario(coop)
    semillas.sembrar(2)

    sub = _uno(coop, "ProductosFinancieros.SubProducto")["IdSubProducto"]
    reglas = coop.filas("ProductosFinancieros.SubProductoCalendario")
    assert [
        (r["IdSubProducto"], r["Revision"], r["Desplazamiento"]) for r in reglas
    ] == [(sub, 1, "NINGUNO"), (sub, 1, "ANTERIOR"), (sub, 2, "SIGUIENTE")]
    assert all(r["IdSolicitud"] is None and r["CreadoPor"] is None for r in reglas)
    serie = _uno(coop, "Parametros.SerieIndice")["IdSerie"]
    valores = coop.filas("Parametros.SerieIndiceValor")
    assert serie != 80
    assert [
        (v["IdSerie"], v["Revision"], v["Valor"], v["CreadoPor"]) for v in valores
    ] == [(serie, 1, 7, None), (serie, 1, 80, None), (serie, 2, 8, None)]

    # La plantilla carga un valor más: la entidad ya lleva su propia serie
    coop.poner(
        "Parametros.SerieIndiceValor",
        {"IdSerie": 80, "Fecha": date(2021, 1, 1), "Revision": 1, "Valor": 9},
    )
    assert sum(semillas.sembrar(2).insertadas.values()) == 0


_GRUPOS = {
    "personalización": {
        "Parametros.CampoAdicional",
        "Parametros.CampoRol",
        "Parametros.Etiqueta",
        "Parametros.Ayuda",
    },
    "calendario y series de índices": {
        "ProductosFinancieros.SubProductoCalendario",
        "Parametros.SerieIndice",
        "Parametros.SerieIndiceValor",
    },
    "alertas de negocio": {"Notificaciones.ReglaNegocio"},
}


@pytest.mark.parametrize("por_permiso", [False, True])
@pytest.mark.parametrize(
    ("grupo", "causa"),
    [(g, t) for g, tablas in _GRUPOS.items() for t in sorted(tablas)],
)
def test_sin_una_migracion_opcional_se_siembra_lo_demas(
    bases: tuple[_Bd, _Bd],
    monkeypatch: pytest.MonkeyPatch,
    grupo: str,
    causa: str,
    por_permiso: bool,
) -> None:
    coop, _ = bases
    _personalizar(coop)
    _calendario(coop)
    regla = {"Codigo": "SALDO_NEGATIVO", "Umbral": "0", "Activa": "0", "Version": 1}
    coop.poner("Notificaciones.ReglaNegocio", regla)
    if por_permiso:
        monkeypatch.setattr(
            semillas, "_con_permiso", lambda _c, t: ".".join(t) != causa
        )
    else:
        del coop.meta[causa]

    resumen = semillas.sembrar(2)

    omitidas = _GRUPOS[grupo]
    assert all(grupo in resumen.excluidas[t] for t in omitidas)
    assert not omitidas & resumen.insertadas.keys()
    for nombre in omitidas & coop.meta.keys():
        assert coop.filas(nombre) == []
    # El otro grupo y todo lo demás no dependen de esa migración
    for otras in _GRUPOS.values():
        if otras is not omitidas:
            assert not otras & resumen.excluidas.keys()
            assert all(coop.filas(t) for t in otras)
    assert _uno(coop, "Organizacion.Agencia")
    assert resumen.insertadas["Transacciones.SecuenciaComprobante"] == 1


def test_el_permiso_se_consulta_para_leer_e_insertar() -> None:
    class _Conexion:
        def __init__(self) -> None:
            self.consultas: list[str] = []

        def scalar(self, sentencia: Any) -> int:
            compilada = sentencia.compile(dialect=mssql.dialect())
            self.consultas.append(str(compilada.params))
            return 1

    conn = _Conexion()
    assert semillas._con_permiso(conn, ("Parametros", "Ayuda"))  # type: ignore[arg-type]
    assert "SELECT" in conn.consultas[0] and "INSERT" in conn.consultas[1]


@pytest.mark.parametrize("clave", ["SEG_INTENTOS_MAX", "FUNCION_TRANSACCION_INUSUAL"])
def test_politicas_no_heredan_aprobacion(bases: tuple[_Bd, _Bd], clave: str) -> None:
    coop, _ = bases
    with coop.motor.begin() as conn:
        conn.exec_driver_sql(
            f"INSERT INTO Parametros.Parametro VALUES(5,'{clave}'),(6,'SES_INACTIVIDAD_MIN')"
        )
    semillas.sembrar(2)
    filas = coop.filas("Parametros.ParametroValor")
    assert [(f["IdParametro"], int(f["Valor"])) for f in filas] == [(6, 15)]
