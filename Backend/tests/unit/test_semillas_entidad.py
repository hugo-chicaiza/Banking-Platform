"""Pruebas unitarias para app.modules.plataforma.semillas y scripts.sembrar_entidad."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest

from app.core.database import entidad as entidad_ctx
from app.modules.plataforma import semillas
from scripts import sembrar_entidad as script_sembrar


@dataclass(frozen=True)
class _TablaFake:
    obj_id: int
    columnas: list[dict[str, Any]]
    foraneas: list[dict[str, Any]]
    indices: list[dict[str, Any]]


class _ResultadoFake:
    def __init__(self, filas: list[dict[str, Any]]) -> None:
        self._filas = filas

    def mappings(self) -> _ResultadoFake:
        return self

    def scalars(self) -> list[Any]:
        if not self._filas:
            return []
        clave = next(iter(self._filas[0]))
        return [f[clave] for f in self._filas]

    def scalar_one(self) -> Any:
        assert len(self._filas) == 1
        clave = next(iter(self._filas[0]))
        return self._filas[0][clave]

    def scalar_one_or_none(self) -> Any:
        if not self._filas:
            return None
        clave = next(iter(self._filas[0]))
        return self._filas[0][clave]

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self._filas)


class _EstadoBD:
    def __init__(self) -> None:
        self.entidades_registradas: set[int] = {1, 2}
        self.tablas: dict[tuple[str, str], _TablaFake] = {}
        self.filas: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.secuencias: dict[tuple[str, str], int] = {}
        self.contextos_lectura: list[int | None] = []
        self.contextos_verificacion: list[int | None] = []
        self.contextos_escritura: list[int | None] = []

    def registrar_tabla(
        self,
        esquema: str,
        tabla: str,
        columnas: list[dict[str, Any]],
        *,
        foraneas: list[dict[str, Any]] | None = None,
        indices: list[dict[str, Any]] | None = None,
        filas_iniciales: list[dict[str, Any]] | None = None,
        siguiente_id: int = 100,
    ) -> None:
        obj_id = len(self.tablas) + 1
        self.tablas[(esquema, tabla)] = _TablaFake(
            obj_id=obj_id,
            columnas=columnas,
            foraneas=foraneas or [],
            indices=indices or [],
        )
        self.filas[(esquema, tabla)] = [dict(f) for f in (filas_iniciales or [])]
        self.secuencias[(esquema, tabla)] = siguiente_id


class _ConexionFake:
    def __init__(self, estado: _EstadoBD, modo: str) -> None:
        self._estado = estado
        self._modo = modo
        actual = entidad_ctx.actual()
        self._entidad = actual.id if actual is not None else None

    def execute(
        self, sentencia: Any, params: dict[str, Any] | None = None
    ) -> _ResultadoFake:
        sql = str(sentencia)
        p = params or {}

        if "FROM Organizacion.Entidad" in sql:
            encontradas = sorted(
                e
                for e in self._estado.entidades_registradas
                if e in (p.get("plantilla"), p.get("nueva"))
            )
            return _ResultadoFake([{"IdEntidad": e} for e in encontradas])

        if "SELECT OBJECT_ID(:nombre" in sql:
            nombre = str(p["nombre"]).replace("[", "").replace("]", "")
            esq, tbl = nombre.split(".", 1)
            meta = self._estado.tablas.get((esq, tbl))
            return _ResultadoFake([{"id": meta.obj_id}] if meta else [])

        if "FROM sys.columns" in sql and "WHERE c.object_id = :obj_id" in sql:
            meta = self._buscar_por_obj_id(int(p["obj_id"]))
            return _ResultadoFake(meta.columnas)

        if "FROM sys.foreign_keys" in sql:
            meta = self._buscar_por_obj_id(int(p["obj_id"]))
            return _ResultadoFake(meta.foraneas)

        if "FROM sys.indexes" in sql:
            meta = self._buscar_por_obj_id(int(p["obj_id"]))
            return _ResultadoFake(meta.indices)

        if sql.lstrip().startswith("SELECT "):
            if self._modo == "connect":
                self._estado.contextos_lectura.append(self._entidad)
            else:
                self._estado.contextos_verificacion.append(self._entidad)
            return self._ejecutar_select(sql, p)

        if "INSERT INTO" in sql:
            self._estado.contextos_escritura.append(self._entidad)
            return self._ejecutar_insert(sql, p)

        raise AssertionError(f"SQL no soportado en prueba: {sql}")

    def _buscar_por_obj_id(self, obj_id: int) -> _TablaFake:
        for meta in self._estado.tablas.values():
            if meta.obj_id == obj_id:
                return meta
        raise AssertionError(f"obj_id desconocido: {obj_id}")

    def _extraer_tabla(self, sql: str, palabra_clave: str) -> tuple[str, str]:
        m = re.search(rf"{palabra_clave}\s+\[([^\]]+)\]\.\[([^\]]+)\]", sql)
        assert m is not None, f"No se pudo extraer tabla de: {sql}"
        return m.group(1), m.group(2)

    def _ejecutar_select(self, sql: str, params: dict[str, Any]) -> _ResultadoFake:
        clave = self._extraer_tabla(sql, "FROM")
        meta = self._estado.tablas[clave]
        filas = self._estado.filas[clave]

        if "IdEntidad = :plantilla" in sql:
            ent = params["plantilla"]
            coincidentes = [f for f in filas if f["IdEntidad"] == ent]
            if "TipoAgencia = 'Matriz'" in sql:
                coincidentes = [
                    f for f in coincidentes if f.get("TipoAgencia") == "Matriz"
                ]
            return _ResultadoFake([dict(f) for f in coincidentes])

        # Lookup de idempotencia
        m_where = re.search(r"WHERE\s+(.+)$", sql)
        assert m_where is not None
        clausulas = [c.strip() for c in m_where.group(1).split(" AND ")]
        coincidentes = []
        for fila in filas:
            ok = True
            for cl in clausulas:
                m_null = re.fullmatch(r"\[([^\]]+)\]\s+IS NULL", cl)
                if m_null:
                    if fila.get(m_null.group(1)) is not None:
                        ok = False
                        break
                    continue
                m_eq = re.fullmatch(r"\[([^\]]+)\]\s*=\s*:([A-Za-z0-9_]+)", cl)
                assert m_eq is not None, f"Cláusula no reconocida: {cl}"
                if fila.get(m_eq.group(1)) != params[m_eq.group(2)]:
                    ok = False
                    break
            if ok:
                coincidentes.append(fila)

        if not coincidentes:
            return _ResultadoFake([])
        id_col = next((c["nombre"] for c in meta.columnas if c["es_identidad"]), None)
        if id_col is not None:
            return _ResultadoFake([{id_col: coincidentes[0][id_col]}])
        return _ResultadoFake([{"existe": 1}])

    def _ejecutar_insert(self, sql: str, params: dict[str, Any]) -> _ResultadoFake:
        clave = self._extraer_tabla(sql, "INSERT INTO")
        meta = self._estado.tablas[clave]
        m_cols = re.search(r"INSERT INTO\s+\[[^\]]+\]\.\[[^\]]+\]\s*\(([^)]+)\)", sql)
        assert m_cols is not None
        cols = [c.strip().strip("[]") for c in m_cols.group(1).split(",")]
        nueva_fila: dict[str, Any] = {}
        for i, col in enumerate(cols):
            nueva_fila[col] = params[f"v_{i}"]

        id_col = next((c["nombre"] for c in meta.columnas if c["es_identidad"]), None)
        if id_col is not None:
            nuevo_id = self._estado.secuencias[clave]
            self._estado.secuencias[clave] += 1
            nueva_fila[id_col] = nuevo_id
            self._estado.filas[clave].append(nueva_fila)
            return _ResultadoFake([{id_col: nuevo_id}])

        self._estado.filas[clave].append(nueva_fila)
        return _ResultadoFake([])


class _EngineFake:
    def __init__(self, estado: _EstadoBD) -> None:
        self._estado = estado

    @contextmanager
    def connect(self) -> Iterator[_ConexionFake]:
        yield _ConexionFake(self._estado, "connect")

    @contextmanager
    def begin(self) -> Iterator[_ConexionFake]:
        yield _ConexionFake(self._estado, "begin")


def _col(
    nombre: str,
    *,
    es_identidad: bool = False,
    es_calculada: bool = False,
    generado_siempre: int = 0,
    es_rowversion: bool = False,
    anulable: bool = False,
) -> dict[str, Any]:
    return {
        "nombre": nombre,
        "es_identidad": es_identidad,
        "es_calculada": es_calculada,
        "generado_siempre": generado_siempre,
        "es_rowversion": es_rowversion,
        "anulable": anulable,
    }


def _construir_bd_prueba() -> tuple[_EstadoBD, _EstadoBD]:
    coop = _EstadoBD()
    seg = _EstadoBD()

    coop.registrar_tabla(
        "Organizacion",
        "Agencia",
        [
            _col("IdEntidad"),
            _col("IdAgencia"),
            _col("Codigo"),
            _col("TipoAgencia"),
            _col("VersionFila", es_rowversion=True),
        ],
        indices=[
            {"id_indice": 1, "es_pk": True, "columna": "IdAgencia"},
            {"id_indice": 1, "es_pk": True, "columna": "IdEntidad"},
        ],
        filas_iniciales=[
            {
                "IdEntidad": 1,
                "IdAgencia": "001",
                "Codigo": "MAT",
                "TipoAgencia": "Matriz",
            },
            {
                "IdEntidad": 1,
                "IdAgencia": "002",
                "Codigo": "SUC",
                "TipoAgencia": "Sucursal",
            },
        ],
    )
    coop.registrar_tabla(
        "Contabilidad",
        "CuentasContables",
        [
            _col("IdEntidad"),
            _col("IdCuentaContable", es_identidad=True),
            _col("CodigoCuenta"),
            _col("IdCuentaPadre", anulable=True),
        ],
        foraneas=[
            {
                "columna": "IdCuentaPadre",
                "ref_esquema": "Contabilidad",
                "ref_tabla": "CuentasContables",
                "ref_columna": "IdCuentaContable",
            }
        ],
        indices=[
            {"id_indice": 1, "es_pk": True, "columna": "IdCuentaContable"},
            {"id_indice": 2, "es_pk": False, "columna": "CodigoCuenta"},
        ],
        # Hija antes que padre para verificar el ordenamiento topológico
        filas_iniciales=[
            {
                "IdEntidad": 1,
                "IdCuentaContable": 11,
                "CodigoCuenta": "1.1",
                "IdCuentaPadre": 10,
            },
            {
                "IdEntidad": 1,
                "IdCuentaContable": 10,
                "CodigoCuenta": "1",
                "IdCuentaPadre": None,
            },
        ],
        siguiente_id=200,
    )
    coop.registrar_tabla(
        "Parametros",
        "ParametroValor",
        [
            _col("IdEntidad"),
            _col("IdParametroValor", es_identidad=True),
            _col("IdParametro"),
            _col("IdAgencia", anulable=True),
            _col("Valor"),
            _col("Calculada", es_calculada=True),
        ],
        foraneas=[
            {
                "columna": "IdAgencia",
                "ref_esquema": "Organizacion",
                "ref_tabla": "Agencia",
                "ref_columna": "IdAgencia",
            }
        ],
        indices=[{"id_indice": 1, "es_pk": True, "columna": "IdParametroValor"}],
        filas_iniciales=[
            {
                "IdEntidad": 1,
                "IdParametroValor": 1,
                "IdParametro": 5,
                "IdAgencia": None,
                "Valor": "A",
            },
            {
                "IdEntidad": 1,
                "IdParametroValor": 2,
                "IdParametro": 6,
                "IdAgencia": "001",
                "Valor": "B",
            },
            {
                "IdEntidad": 1,
                "IdParametroValor": 3,
                "IdParametro": 6,
                "IdAgencia": "002",
                "Valor": "C",
            },
        ],
        siguiente_id=300,
    )
    coop.registrar_tabla(
        "ProductosFinancieros",
        "Producto",
        [
            _col("IdEntidad"),
            _col("IdProducto", es_identidad=True),
            _col("Codigo"),
        ],
        indices=[
            {"id_indice": 1, "es_pk": True, "columna": "IdProducto"},
            {"id_indice": 2, "es_pk": False, "columna": "Codigo"},
        ],
        filas_iniciales=[{"IdEntidad": 1, "IdProducto": 50, "Codigo": "AHO"}],
        siguiente_id=500,
    )
    coop.registrar_tabla(
        "ProductosFinancieros",
        "SubProducto",
        [
            _col("IdEntidad"),
            _col("IdSubProducto", es_identidad=True),
            _col("IdProducto"),
            _col("Codigo"),
        ],
        foraneas=[
            {
                "columna": "IdProducto",
                "ref_esquema": "ProductosFinancieros",
                "ref_tabla": "Producto",
                "ref_columna": "IdProducto",
            }
        ],
        indices=[
            {"id_indice": 1, "es_pk": True, "columna": "IdSubProducto"},
            {"id_indice": 2, "es_pk": False, "columna": "Codigo"},
        ],
        filas_iniciales=[
            {
                "IdEntidad": 1,
                "IdSubProducto": 60,
                "IdProducto": 50,
                "Codigo": "AHO_VISTA",
            }
        ],
        siguiente_id=600,
    )
    coop.registrar_tabla(
        "ProductosFinancieros",
        "ReglaNumeracion",
        [
            _col("IdEntidad"),
            _col("IdReglaNumeracion", es_identidad=True),
            _col("IdSubProducto"),
            _col("IdReglaSecuencia", anulable=True),
            _col("Prefijo"),
            _col("Usada"),
        ],
        foraneas=[
            {
                "columna": "IdSubProducto",
                "ref_esquema": "ProductosFinancieros",
                "ref_tabla": "SubProducto",
                "ref_columna": "IdSubProducto",
            },
            {
                "columna": "IdReglaSecuencia",
                "ref_esquema": "ProductosFinancieros",
                "ref_tabla": "ReglaNumeracion",
                "ref_columna": "IdReglaNumeracion",
            },
        ],
        indices=[{"id_indice": 1, "es_pk": True, "columna": "IdReglaNumeracion"}],
        filas_iniciales=[
            {
                "IdEntidad": 1,
                "IdReglaNumeracion": 70,
                "IdSubProducto": 60,
                "IdReglaSecuencia": None,
                "Prefijo": "40",
                "Usada": True,
            }
        ],
        siguiente_id=700,
    )
    coop.registrar_tabla(
        "ProductosFinancieros",
        "SecuenciaCuenta",
        [
            _col("IdEntidad"),
            _col("IdReglaNumeracion"),
            _col("UltimoNumero"),
        ],
        foraneas=[
            {
                "columna": "IdReglaNumeracion",
                "ref_esquema": "ProductosFinancieros",
                "ref_tabla": "ReglaNumeracion",
                "ref_columna": "IdReglaNumeracion",
            }
        ],
        indices=[{"id_indice": 1, "es_pk": True, "columna": "IdReglaNumeracion"}],
        filas_iniciales=[
            {"IdEntidad": 1, "IdReglaNumeracion": 70, "UltimoNumero": 987}
        ],
    )
    coop.registrar_tabla(
        "Transacciones",
        "SecuenciaComprobante",
        [
            _col("IdEntidad"),
            _col("IdAgencia"),
            _col("IdCanal"),
            _col("UltimoNumero"),
        ],
        foraneas=[
            {
                "columna": "IdAgencia",
                "ref_esquema": "Organizacion",
                "ref_tabla": "Agencia",
                "ref_columna": "IdAgencia",
            }
        ],
        indices=[
            {"id_indice": 1, "es_pk": True, "columna": "IdAgencia"},
            {"id_indice": 1, "es_pk": True, "columna": "IdCanal"},
        ],
        filas_iniciales=[
            {"IdEntidad": 1, "IdAgencia": "001", "IdCanal": 1, "UltimoNumero": 42},
            {"IdEntidad": 1, "IdAgencia": "002", "IdCanal": 1, "UltimoNumero": 15},
        ],
    )

    seg.registrar_tabla(
        "Sistema",
        "TareaEntidad",
        [_col("IdEntidad"), _col("Codigo"), _col("Estado")],
        indices=[{"id_indice": 1, "es_pk": True, "columna": "Codigo"}],
        filas_iniciales=[{"IdEntidad": 1, "Codigo": "CRE_MORA", "Estado": "A"}],
    )
    return coop, seg


def test_lista_tablas_sin_socios_cuentas_ni_movimientos() -> None:
    nombres_coop = {t.nombre_completo for t in semillas.TABLAS_COOPERATIVA}
    nombres_seg = {t.nombre_completo for t in semillas.TABLAS_SEGURIDAD}

    prohibidas_prefijos = ("Clientes.", "Cuentas.", "Boveda.", "Caja.", "ATM.")
    for nombre in nombres_coop:
        assert not nombre.startswith(prohibidas_prefijos)
    assert "Transacciones.Transaccion" not in nombres_coop
    assert "Contabilidad.AsientoContable" not in nombres_coop
    assert "Contabilidad.MovimientosContables" not in nombres_coop
    assert "Organizacion.Usuarios" not in nombres_seg
    assert "Seguridad.Sesiones" not in nombres_seg
    assert "Auditoria.Auditoria" not in nombres_seg


def test_orden_dependencias_tablas() -> None:
    pos_coop = {
        t.nombre_completo: idx for idx, t in enumerate(semillas.TABLAS_COOPERATIVA)
    }
    assert pos_coop["Organizacion.Agencia"] < pos_coop["Parametros.ParametroValor"]
    assert (
        pos_coop["Organizacion.Agencia"]
        < pos_coop["Transacciones.SecuenciaComprobante"]
    )
    assert (
        pos_coop["Contabilidad.CuentasContables"]
        < pos_coop["Contabilidad.CuentaProducto"]
    )
    assert (
        pos_coop["Contabilidad.CuentasContables"] < pos_coop["Transacciones.Comisiones"]
    )
    assert pos_coop["Contabilidad.CuentasContables"] < pos_coop["Credito.Impuesto"]
    assert (
        pos_coop["Transacciones.Comisiones"]
        < pos_coop["ProductosFinancieros.ProductoComision"]
    )
    assert (
        pos_coop["ProductosFinancieros.Producto"]
        < pos_coop["ProductosFinancieros.SubProducto"]
    )
    assert (
        pos_coop["ProductosFinancieros.SubProducto"]
        < pos_coop["ProductosFinancieros.ReglaNumeracion"]
    )
    assert (
        pos_coop["ProductosFinancieros.ReglaNumeracion"]
        < pos_coop["ProductosFinancieros.SecuenciaCuenta"]
    )


def test_sembrar_entidad_valida_parametros() -> None:
    with pytest.raises(ValueError, match="positivos"):
        semillas.sembrar_entidad(0)
    with pytest.raises(ValueError, match="distinta"):
        semillas.sembrar_entidad(1)


def test_sembrar_entidad_verifica_existencia(monkeypatch: pytest.MonkeyPatch) -> None:
    coop, seg = _construir_bd_prueba()
    seg.entidades_registradas = {1}

    def _fake_engine(base: str) -> _EngineFake:
        return _EngineFake(coop if base == "cooperativa" else seg)

    monkeypatch.setattr(semillas, "get_engine", _fake_engine)

    with pytest.raises(ValueError, match="destino 2 no existe"):
        semillas.sembrar_entidad(2)


def test_sembrar_entidad_copia_remapea_y_es_idempotente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coop, seg = _construir_bd_prueba()

    def _fake_engine(base: str) -> _EngineFake:
        return _EngineFake(coop if base == "cooperativa" else seg)

    monkeypatch.setattr(semillas, "get_engine", _fake_engine)

    semillas.sembrar_entidad(2)

    # Lectura solo en plantilla 1, verificación y escritura solo en entidad 2
    assert coop.contextos_lectura and set(coop.contextos_lectura) == {1}
    assert coop.contextos_verificacion and set(coop.contextos_verificacion) == {2}
    assert coop.contextos_escritura and set(coop.contextos_escritura) == {2}
    assert seg.contextos_lectura and set(seg.contextos_lectura) == {1}
    assert seg.contextos_verificacion and set(seg.contextos_verificacion) == {2}
    assert seg.contextos_escritura and set(seg.contextos_escritura) == {2}

    # Agencia: solo Matriz en entidad 2
    agencias_2 = [
        f for f in coop.filas[("Organizacion", "Agencia")] if f["IdEntidad"] == 2
    ]
    assert [a["IdAgencia"] for a in agencias_2] == ["001"]
    assert "VersionFila" not in agencias_2[0]

    # CuentasContables: orden topológico y remapeo de IdCuentaPadre
    cuentas_2 = [
        f
        for f in coop.filas[("Contabilidad", "CuentasContables")]
        if f["IdEntidad"] == 2
    ]
    por_codigo = {c["CodigoCuenta"]: c for c in cuentas_2}
    assert por_codigo["1"]["IdCuentaContable"] == 200
    assert por_codigo["1"]["IdCuentaPadre"] is None
    assert por_codigo["1.1"]["IdCuentaContable"] == 201
    assert por_codigo["1.1"]["IdCuentaPadre"] == 200

    # ParametroValor: incluye global (NULL) y matriz (001), omite sucursal 002
    pv_2 = [
        f for f in coop.filas[("Parametros", "ParametroValor")] if f["IdEntidad"] == 2
    ]
    assert [(p["IdParametro"], p["IdAgencia"], p["Valor"]) for p in pv_2] == [
        (5, None, "A"),
        (6, "001", "B"),
    ]

    # Numeraciones: remapeadas y reiniciadas a sin uso / cero
    reglas_2 = [
        f
        for f in coop.filas[("ProductosFinancieros", "ReglaNumeracion")]
        if f["IdEntidad"] == 2
    ]
    assert len(reglas_2) == 1
    assert reglas_2[0]["IdSubProducto"] == 600
    assert reglas_2[0]["IdReglaNumeracion"] == 700
    assert reglas_2[0]["Usada"] is False

    sec_cta_2 = [
        f
        for f in coop.filas[("ProductosFinancieros", "SecuenciaCuenta")]
        if f["IdEntidad"] == 2
    ]
    assert sec_cta_2 == [{"IdEntidad": 2, "IdReglaNumeracion": 700, "UltimoNumero": 0}]

    sec_comp_2 = [
        f
        for f in coop.filas[("Transacciones", "SecuenciaComprobante")]
        if f["IdEntidad"] == 2
    ]
    assert sec_comp_2 == [
        {"IdEntidad": 2, "IdAgencia": "001", "IdCanal": 1, "UltimoNumero": 0}
    ]

    tareas_2 = [
        f for f in seg.filas[("Sistema", "TareaEntidad")] if f["IdEntidad"] == 2
    ]
    assert tareas_2 == [{"IdEntidad": 2, "Codigo": "CRE_MORA", "Estado": "A"}]

    # Idempotencia: segunda ejecución no duplica filas ni modifica entidad 1
    instantanea_coop = {k: [dict(r) for r in v] for k, v in coop.filas.items()}
    instantanea_seg = {k: [dict(r) for r in v] for k, v in seg.filas.items()}
    escrituras_antes = len(coop.contextos_escritura)

    semillas.sembrar_entidad(2)

    assert coop.filas == instantanea_coop
    assert seg.filas == instantanea_seg
    assert len(coop.contextos_escritura) == escrituras_antes


def test_script_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    llamadas: list[tuple[int, int]] = []

    def _fake_sembrar(id_entidad: int, *, plantilla: int = 1) -> None:
        if id_entidad == plantilla:
            raise ValueError("inválido")
        llamadas.append((id_entidad, plantilla))

    monkeypatch.setattr(script_sembrar, "sembrar_entidad", _fake_sembrar)

    assert script_sembrar.main(["3"]) == 0
    assert llamadas == [(3, 1)]
    assert script_sembrar.main(["1"]) == 1
